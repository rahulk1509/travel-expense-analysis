from django.db import models

# Shared by Bill and PolicyLimit, so the stored values always match
CATEGORY_CHOICES = [
    ("travel", "Travel"),
    ("hotel", "Hotel"),
    ("food", "Food"),
    ("local_transport", "Local transport"),
]


class Employee(models.Model):
    employee_code = models.CharField(max_length=20, unique=True)  # no repeats
    name = models.CharField(max_length=100)
    phone = models.CharField(max_length=10)
    email = models.EmailField()  # checks email format
    department = models.CharField(max_length=50)
    grade = models.CharField(max_length=10)  # e.g. M2, decides the limit

    def __str__(self):
        return f"{self.name} ({self.employee_code})"


class Trip(models.Model):
    # Many trips per employee, so the foreign key sits here
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT)
    source = models.CharField(max_length=100)
    city = models.CharField(max_length=100)  # decides the limit
    start_date = models.DateField()  # bills outside these dates get flagged
    end_date = models.DateField()
    advance_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    def __str__(self):
        return f"{self.employee.name}: {self.source} to {self.city}"


class Claim(models.Model):
    trip = models.ForeignKey(Trip, on_delete=models.PROTECT)
    submitted_on = models.DateField(auto_now_add=True)  # set automatically
    # submitted / flagged / approved / rejected / query
    status = models.CharField(max_length=20, default="submitted")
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

    def __str__(self):
        return f"Bill {self.id} - {self.category} - {self.amount}"


class PolicyLimit(models.Model):
    # HR edits this table; the policy check reads it
    grade = models.CharField(max_length=10)  # matches Employee.grade
    city = models.CharField(max_length=100)  # matches Trip.city
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES)
    limit_amount = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        # One limit per grade + city + category, no duplicates
        constraints = [
            models.UniqueConstraint(
                fields=["grade", "city", "category"],
                name="unique_policy_limit",
            )
        ]

    def __str__(self):
        return f"{self.grade} | {self.city} | {self.category}: {self.limit_amount}"


class Flag(models.Model):
    FLAG_TYPES = [
        ("over_limit", "Over limit"),
        ("duplicate", "Duplicate bill"),
        ("out_of_dates", "Outside trip dates"),
        ("missing", "Missing bill"),
        ("unclear", "Unclear or edited"),
    ]

    claim = models.ForeignKey(Claim, on_delete=models.PROTECT)
    # Optional: a "missing bill" flag has no bill to point at
    bill = models.ForeignKey(Bill, on_delete=models.PROTECT, null=True, blank=True)
    flag_type = models.CharField(max_length=20, choices=FLAG_TYPES)
    reason = models.TextField()  # text HR reads
    created_at = models.DateTimeField(auto_now_add=True)  # set automatically

    def __str__(self):
        return f"{self.flag_type} on claim {self.claim_id}"