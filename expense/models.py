from decimal import Decimal
import hashlib

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import (
    FileExtensionValidator,
    MaxValueValidator,
    MinValueValidator,
)
from django.db import models
from django.db.models import F

MAX_UPLOAD_BYTES = 10 * 1024 * 1024

# Largest value `decimal(10, 2)` can store.
MAX_MONEY = Decimal("9999999.99")


def validate_upload_size(upload):
    if upload.size > MAX_UPLOAD_BYTES:
        raise ValidationError("Keep the bill photo under 10 MB.")

CATEGORY_CHOICES = [
    ("travel", "Travel"),
    ("hotel", "Hotel"),
    ("food", "Food"),
    ("local_transport", "Local transport"),
]

GRADE_CHOICES = [
    ("M1", "M1"),
    ("M2", "M2"),
    ("M3", "M3"),
]
GRADE_VALUES = [value for value, _label in GRADE_CHOICES]

# Grade-to-policy-level mapping. Confirm with HR before production use.
GRADE_TO_LEVEL = {"M1": 2, "M2": 3, "M3": 4}

CITY_TIER_CHOICES = [("A", "Tier A"), ("B", "Tier B"), ("C", "Tier C")]


class Employee(models.Model):
    employee_code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=100)
    phone = models.CharField(max_length=10)
    email = models.EmailField()
    department = models.CharField(max_length=50)
    grade = models.CharField(max_length=10, choices=GRADE_CHOICES)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="employee",
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(grade__in=GRADE_VALUES),
                name="employee_grade_is_valid",
            )
        ]

    def __str__(self):
        return f"{self.name} ({self.employee_code})"

    @property
    def level(self):
        return GRADE_TO_LEVEL.get(self.grade)


class Profile(models.Model):
    """Workflow role for an authenticated account.

    HR users review claims. Employee accounts may submit claims and view or
    update claims only for their linked employee record.
    """

    class Role(models.TextChoices):
        EMPLOYEE = "employee", "Employee"
        HR = "hr", "HR"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    role = models.CharField(
        max_length=10, choices=Role.choices, default=Role.EMPLOYEE
    )

    def __str__(self):
        return f"{self.user.get_username()} ({self.get_role_display()})"


def role_for(user):
    """Return the workflow role for a logged-in user.

    A profile is authoritative. A superuser created without one is treated as
    HR, so a fresh ``createsuperuser`` account is not locked out of review.
    """
    if not getattr(user, "is_authenticated", False):
        return None
    profile = getattr(user, "profile", None)
    if profile is not None:
        return profile.role
    return Profile.Role.HR if user.is_superuser else Profile.Role.EMPLOYEE


class Trip(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Awaiting HR approval"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT)
    source = models.CharField(max_length=100)
    city = models.CharField(max_length=100)
    start_date = models.DateField()
    end_date = models.DateField()
    advance_amount = models.DecimalField(
        max_digits=10, decimal_places=2, default=0,
        validators=[MinValueValidator(0)],
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(advance_amount__gte=0),
                name="trip_advance_not_negative",
            ),
            models.CheckConstraint(
                condition=models.Q(advance_amount__lte=MAX_MONEY),
                name="trip_advance_fits_the_column",
            ),
            models.CheckConstraint(
                condition=models.Q(end_date__gte=F("start_date")),
                name="trip_end_not_before_start",
            ),
        ]

    def clean(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError(
                {"end_date": "The trip cannot end before it starts."}
            )

    def __str__(self):
        return f"{self.employee.name}: {self.source} to {self.city}"

    @property
    def nights(self):
        return max((self.end_date - self.start_date).days, 1)


class Claim(models.Model):
    class Status(models.TextChoices):
        SUBMITTED = "submitted", "Submitted"
        FLAGGED = "flagged", "Flagged"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        QUERY = "query", "Query"

    trip = models.ForeignKey(Trip, on_delete=models.PROTECT)
    submitted_on = models.DateField(auto_now_add=True)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.SUBMITTED
    )
    hr_comment = models.TextField(blank=True)

    def __str__(self):
        return f"Claim {self.id} - {self.trip}"


class ClaimReview(models.Model):
    claim = models.ForeignKey(
        Claim, on_delete=models.PROTECT, related_name="reviews"
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT
    )
    previous_status = models.CharField(
        max_length=20, choices=Claim.Status.choices
    )
    new_status = models.CharField(max_length=20, choices=Claim.Status.choices)
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class Bill(models.Model):
    class OcrStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        COMPLETE = "complete", "Complete"

    claim = models.ForeignKey(Claim, on_delete=models.PROTECT)
    file = models.FileField(
        upload_to="bills/",
        validators=[
            FileExtensionValidator(
                ["jpg", "jpeg", "png", "webp", "pdf"],
                message=(
                    "Upload a bill photo (JPG, PNG or WebP) or a PDF."
                ),
            ),
            validate_upload_size,
        ],
        help_text="JPG, PNG or WebP photo, or PDF, up to 10 MB.",
    )
    bill_date = models.DateField(null=True, blank=True)
    amount = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(0)],
    )
    vendor_name = models.CharField(max_length=150, blank=True)
    gst_number = models.CharField(max_length=15, blank=True)
    category = models.CharField(
        max_length=20, choices=CATEGORY_CHOICES, blank=True
    )
    # Number of nights this bill covers; used by the per-night hotel limit.
    nights = models.PositiveSmallIntegerField(
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(365)],
        help_text="Nights this bill covers. Only used for hotel bills.",
    )
    # Tax portion of amount; hotel limits apply to the room charge excluding tax.
    tax_amount = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(0)],
    )
    no_receipt_needed = models.BooleanField(default=False)
    # Comma-separated keys of fields filled by OCR: date, amount, vendor, gst, category.
    ocr_suggested_fields = models.CharField(max_length=100, blank=True)
    ocr_failed = models.BooleanField(default=False)
    ocr_status = models.CharField(
        max_length=12,
        choices=OcrStatus.choices,
        default=OcrStatus.COMPLETE,
    )
    ocr_started_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
    )
    # SHA-256 of the uploaded file; used for duplicate detection.
    file_sha256 = models.CharField(max_length=64, blank=True, editable=False)
    document_advisories = models.TextField(
        blank=True,
        default="",
        editable=False,
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gte=0) | models.Q(amount__isnull=True),
                name="bill_amount_not_negative",
            ),
            models.CheckConstraint(
                condition=models.Q(amount__lte=MAX_MONEY) | models.Q(amount__isnull=True),
                name="bill_amount_fits_the_column",
            ),
            models.CheckConstraint(
                condition=models.Q(tax_amount__gte=0) | models.Q(tax_amount__isnull=True),
                name="bill_tax_not_negative",
            ),
            models.CheckConstraint(
                condition=models.Q(tax_amount__lte=MAX_MONEY) | models.Q(tax_amount__isnull=True),
                name="bill_tax_fits_the_column",
            ),
        ]

    def __str__(self):
        return f"Bill {self.id} - {self.category} - {self.amount}"

    OCR_FIELD_LABELS = {
        "date": "Bill date",
        "amount": "Amount",
        "vendor": "Vendor",
        "gst": "GSTIN",
        "category": "Category",
    }

    @property
    def ocr_fields(self):
        """Keys of the values OCR suggested, e.g. ["date", "amount"]."""
        return [field for field in self.ocr_suggested_fields.split(",") if field]

    @property
    def ocr_field_labels(self):
        return [self.OCR_FIELD_LABELS.get(field, field) for field in self.ocr_fields]

    def ocr_suggested(self, field):
        return field in self.ocr_fields

    @property
    def ocr_date(self):
        return self.ocr_suggested("date")

    @property
    def ocr_amount(self):
        return self.ocr_suggested("amount")

    @property
    def ocr_vendor(self):
        return self.ocr_suggested("vendor")

    @property
    def ocr_gst(self):
        return self.ocr_suggested("gst")

    @property
    def ocr_category(self):
        return self.ocr_suggested("category")

    def calculate_file_sha256(self):
        if not self.file:
            return ""
        digest = hashlib.sha256()
        self.file.open("rb")
        try:
            for chunk in self.file.chunks():
                digest.update(chunk)
        finally:
            self.file.close()
        return digest.hexdigest()


class CityTier(models.Model):
    """City-to-tier mapping. Unlisted cities default to Tier C in checks.py."""

    city = models.CharField(max_length=100, unique=True)
    tier = models.CharField(max_length=1, choices=CITY_TIER_CHOICES)

    def __str__(self):
        return f"{self.city} (Tier {self.tier})"


class PolicyLimit(models.Model):
    ACCOMMODATION = "accommodation"
    BOARDING = "boarding"
    LIMIT_CATEGORIES = [
        (ACCOMMODATION, "Accommodation"),
        (BOARDING, "Boarding"),
    ]

    level = models.PositiveSmallIntegerField()
    city_tier = models.CharField(max_length=1, choices=CITY_TIER_CHOICES)
    category = models.CharField(max_length=20, choices=LIMIT_CATEGORIES)
    # Rupees per day. Blank means "reasonable actuals" (HR judgement).
    limit_per_day = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["level", "city_tier", "category"],
                name="unique_policy_limit",
            ),
            models.CheckConstraint(
                condition=models.Q(level__gte=1, level__lte=7),
                name="policylimit_level_is_valid",
            ),
        ]

    def __str__(self):
        return (
            f"L{self.level} | Tier {self.city_tier} | "
            f"{self.category}: {self.limit_per_day}"
        )


class Flag(models.Model):
    FLAG_TYPES = [
        ("over_limit", "Over limit"),
        ("duplicate", "Duplicate bill"),
        ("out_of_dates", "Outside trip dates"),
        ("missing", "Missing bill"),
        ("unclear", "Unclear or edited"),
        ("policy_missing", "No policy limit set"),
    ]

    claim = models.ForeignKey(Claim, on_delete=models.PROTECT)
    bill = models.ForeignKey(Bill, on_delete=models.PROTECT, null=True, blank=True)
    flag_type = models.CharField(max_length=20, choices=FLAG_TYPES)
    reason = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.flag_type} on claim {self.claim_id}"
