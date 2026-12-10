from django.db import models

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


class Trip(models.Model):
    class Status(models.TextChoices):
        APPROVED = "approved", "Approved"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    # Many trips per employee, so the foreign key sits here
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT)
    source = models.CharField(max_length=100)
    city = models.CharField(max_length=100)  # decides the limit
    start_date = models.DateField()  # bills outside these dates get flagged
    end_date = models.DateField()
    advance_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.APPROVED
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

    def __str__(self):
        return f"Claim {self.id} - {self.trip}"


class Bill(models.Model):
    claim = models.ForeignKey(Claim, on_delete=models.PROTECT)
    file = models.FileField(upload_to="bills/")  # uploaded image or PDF
    # null + blank so a bill can be saved even if OCR can't read these
    bill_date = models.DateField(null=True, blank=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    vendor_name = models.CharField(max_length=150, blank=True)
    gst_number = models.CharField(max_length=15, blank=True)  # GSTIN is 15 characters
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES)
    # The policy caps room charges *excluding* taxes, while the bill prints the
    # grand total. Keeping the tax apart is what makes the two comparable.
    tax_amount = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True
    )
    # Not every bill needs a receipt: the policy exempts auto fare, tips and
    # porter charges. Those are written on a slip, so OCR will never read them
    # and flagging them as unreadable would be wrong.
    no_receipt_needed = models.BooleanField(default=False)

    def __str__(self):
        return f"Bill {self.id} - {self.category} - {self.amount}"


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
