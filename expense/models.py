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

# A photo of a bill is a few MB at most. The cap keeps a stray 200 MB file from
# filling the disk, and the suffix list blocks HTML/SVG, which a browser would
# happily execute when the file is opened from /media/.
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

# amount and tax_amount are max_digits=10, decimal_places=2, so this is the
# largest value those columns can hold. The database refuses anything larger:
# an OCR misread written straight to the table would otherwise make every page
# that reads the column crash.
MAX_MONEY = Decimal("9999999.99")


def validate_upload_size(upload):
    if upload.size > MAX_UPLOAD_BYTES:
        raise ValidationError("Keep the bill photo under 10 MB.")

# Shared by Bill and PolicyLimit, so the stored values always match
CATEGORY_CHOICES = [
    ("travel", "Travel"),
    ("hotel", "Hotel"),
    ("food", "Food"),
    ("local_transport", "Local transport"),
]

# Shared by Employee and PolicyLimit. A grade that does not match a
# PolicyLimit row switches the policy check off silently - no error, no flag -
# so the allowed values are also enforced by the database.
GRADE_CHOICES = [
    ("M1", "M1"),
    ("M2", "M2"),
    ("M3", "M3"),
]
GRADE_VALUES = [value for value, _label in GRADE_CHOICES]

# The travel policy keys every entitlement by Level 1-7, but employee records
# keep the HR grade M1/M2/M3. This dict is the only bridge between them: change
# it when HR confirms the real mapping and nothing else needs touching.
GRADE_TO_LEVEL = {"M1": 2, "M2": 3, "M3": 4}

# The policy groups cities into three price tiers, not one limit per city.
CITY_TIER_CHOICES = [("A", "Tier A"), ("B", "Tier B"), ("C", "Tier C")]


class Employee(models.Model):
    employee_code = models.CharField(max_length=20, unique=True)  # no repeats
    name = models.CharField(max_length=100)
    phone = models.CharField(max_length=10)
    email = models.EmailField()  # checks email format
    department = models.CharField(max_length=50)
    grade = models.CharField(max_length=10, choices=GRADE_CHOICES)  # decides the limit
    # Kept for older local data. Current employee submissions use private
    # follow-up links rather than employee login accounts.
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="employee",
    )

    class Meta:
        constraints = [
            # choices only protect forms and admin; this protects the table
            models.CheckConstraint(
                condition=models.Q(grade__in=GRADE_VALUES),
                name="employee_grade_is_valid",
            )
        ]

    def __str__(self):
        return f"{self.name} ({self.employee_code})"

    @property
    def level(self):
        # The policy reads levels; the employee table stores grades. Returning
        # None keeps a bad grade visible instead of guessing a level.
        return GRADE_TO_LEVEL.get(self.grade)


class Profile(models.Model):
    """Workflow role for an authenticated account.

    HR users review claims. Employee-role accounts are retained for existing
    data but cannot log in; employees use private claim follow-up links.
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

    # Many trips per employee, so the foreign key sits here
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT)
    source = models.CharField(max_length=100)
    city = models.CharField(max_length=100)  # decides the limit
    start_date = models.DateField()  # bills outside these dates get flagged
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
            # A reversed trip is also rejected by clean() for admin forms; the
            # constraint protects imports and shell scripts that skip validation.
            models.CheckConstraint(
                condition=models.Q(end_date__gte=F("start_date")),
                name="trip_end_not_before_start",
            ),
        ]

    def clean(self):
        # Admin forms run full_clean, so a reversed trip is rejected before it
        # can turn every bill into "outside trip dates".
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError(
                {"end_date": "The trip cannot end before it starts."}
            )

    def __str__(self):
        return f"{self.employee.name}: {self.source} to {self.city}"

    @property
    def nights(self):
        # 1 Nov to 3 Nov is two nights, which is what a hotel charges for.
        # A same-day trip still needs a divisor, so the floor is 1.
        return max((self.end_date - self.start_date).days, 1)


class Claim(models.Model):
    class Status(models.TextChoices):
        SUBMITTED = "submitted", "Submitted"
        FLAGGED = "flagged", "Flagged"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        QUERY = "query", "Query"

    trip = models.ForeignKey(Trip, on_delete=models.PROTECT)
    submitted_on = models.DateField(auto_now_add=True)  # set automatically
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.SUBMITTED
    )
    hr_comment = models.TextField(blank=True)  # optional
    followup_token_hash = models.CharField(
        max_length=64, blank=True, editable=False
    )

    def __str__(self):
        return f"Claim {self.id} - {self.trip}"


class TripReview(models.Model):
    trip = models.ForeignKey(
        Trip, on_delete=models.PROTECT, related_name="reviews"
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT
    )
    previous_status = models.CharField(max_length=20, choices=Trip.Status.choices)
    new_status = models.CharField(max_length=20, choices=Trip.Status.choices)
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]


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
    # null + blank so a bill can be saved even if OCR can't read these
    bill_date = models.DateField(null=True, blank=True)
    amount = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(0)],
    )
    vendor_name = models.CharField(max_length=150, blank=True)
    gst_number = models.CharField(max_length=15, blank=True)  # GSTIN is 15 characters
    category = models.CharField(
        max_length=20, choices=CATEGORY_CHOICES, blank=True
    )
    # A hotel bill usually covers the whole stay, but a single night of a longer
    # trip is normal too. The policy limit is per night, so the bill says how
    # many nights it pays for; dividing by the trip length would let a one-night
    # stay hide behind a four-night trip.
    nights = models.PositiveSmallIntegerField(
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(365)],
        help_text="Nights this bill covers. Only used for hotel bills.",
    )
    # The policy caps room charges *excluding* taxes, while the bill prints the
    # grand total. Keeping the tax apart is what makes the two comparable.
    tax_amount = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(0)],
    )
    # Not every bill needs a receipt: the policy exempts auto fare, tips and
    # porter charges. Those are written on a slip, so OCR will never read them
    # and flagging them as unreadable would be wrong.
    no_receipt_needed = models.BooleanField(default=False)
    # OCR fills blanks, but a misread is worse than a blank when HR pays against
    # it. These keys say which values came from the photo, so the page can ask
    # the employee to check them. Cleared once the bill is edited.
    ocr_suggested_fields = models.CharField(max_length=100, blank=True)
    # A failed read is recorded instead of swallowed: the upload is kept and the
    # employee is told the date and amount need typing by hand.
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
    # SHA-256 detects exact duplicate uploads and changes made after upload.
    # It cannot establish whether an image was altered before it was uploaded.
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

    # Display names for the four values OCR can fill. The stored keys are short
    # so the column stays small; the labels are what the employee reads.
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

    # Templates cannot pass an argument to a method, so each field gets a flag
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
    """Which price tier a city sits in.

    The policy names the Tier A and Tier B cities and puts everything else in
    Tier C. Only the named cities need a row here; an unlisted city falls back
    to Tier C in the check itself.
    """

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

    # HR edits this table; the policy check reads it. The keys are the policy's
    # own: level and city tier, not the employee's grade or a city name.
    level = models.PositiveSmallIntegerField()  # 1-7
    city_tier = models.CharField(max_length=1, choices=CITY_TIER_CHOICES)
    category = models.CharField(max_length=20, choices=LIMIT_CATEGORIES)
    # Rupees per day, as the policy states. Null means "reasonable actuals":
    # no number is set, so the app must say so instead of judging the bill.
    limit_per_day = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True
    )

    class Meta:
        # One limit per level + tier + category, no duplicates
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
        # HR forgot to configure a limit for this grade/city/category.
        # Not "unclear": the bill is readable, the rulebook is incomplete.
        ("policy_missing", "No policy limit set"),
    ]

    claim = models.ForeignKey(Claim, on_delete=models.PROTECT)
    # Optional: a "missing bill" flag has no bill to point at
    bill = models.ForeignKey(Bill, on_delete=models.PROTECT, null=True, blank=True)
    flag_type = models.CharField(max_length=20, choices=FLAG_TYPES)
    reason = models.TextField()  # text HR reads
    created_at = models.DateTimeField(auto_now_add=True)  # set automatically

    def __str__(self):
        return f"{self.flag_type} on claim {self.claim_id}"
