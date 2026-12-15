from django import forms
from django.core.validators import RegexValidator
from django.db import transaction

from .models import Bill, Claim, Employee, GRADE_CHOICES, Trip
from .ocr import GSTIN_RE


class ClaimCreateForm(forms.Form):
    """Open a claim in one form: the employee, the trip and the claim.

    Before this form the only way in was Django admin, which made the workflow
    invisible. The three records are still separate in the database; this just
    creates them in the order the foreign keys require.
    """

    employee_code = forms.CharField(
        max_length=20,
        help_text=(
            "An existing code adds this claim to that employee; a new code "
            "creates the employee."
        ),
    )
    employee_name = forms.CharField(max_length=100, label="Employee name")
    phone = forms.CharField(
        max_length=10,
        validators=[
            RegexValidator(r"^\d{10}$", "Enter a 10-digit phone number.")
        ],
    )
    email = forms.EmailField()
    department = forms.CharField(max_length=50)
    grade = forms.ChoiceField(
        choices=GRADE_CHOICES,
        help_text="M1 is Level 2, M2 is Level 3, M3 is Level 4 in the policy.",
    )

    source = forms.CharField(max_length=100, label="Travelled from")
    city = forms.CharField(
        max_length=100,
        label="Travelled to",
        help_text="The city sets the policy tier (A, B or C).",
    )
    start_date = forms.DateField(
        widget=forms.DateInput(attrs={"type": "date"})
    )
    end_date = forms.DateField(
        widget=forms.DateInput(attrs={"type": "date"})
    )
    advance_amount = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=0,
        initial=0,
        required=False,
        label="Advance paid (₹)",
        help_text="Money already given to the employee for this trip.",
    )

    def clean_employee_code(self):
        # Codes are identifiers, so trim and standardise the case. Otherwise
        # "emp-001" and "EMP-001" would create two employees for one person.
        return self.cleaned_data["employee_code"].strip().upper()

    def clean(self):
        data = super().clean()
        start = data.get("start_date")
        end = data.get("end_date")
        if start and end and end < start:
            self.add_error("end_date", "The trip cannot end before it starts.")
        return data

    def save(self):
        data = self.cleaned_data
        with transaction.atomic():
            # update_or_create: a second trip for the same employee reuses the
            # record instead of failing on the unique employee_code.
            employee, _created = Employee.objects.update_or_create(
                employee_code=data["employee_code"],
                defaults={
                    "name": data["employee_name"],
                    "phone": data["phone"],
                    "email": data["email"],
                    "department": data["department"],
                    "grade": data["grade"],
                },
            )
            trip = Trip.objects.create(
                employee=employee,
                source=data["source"],
                city=data["city"],
                start_date=data["start_date"],
                end_date=data["end_date"],
                advance_amount=data.get("advance_amount") or 0,
            )
            return Claim.objects.create(trip=trip)


class BillForm(forms.ModelForm):
    class Meta:
        model = Bill
        fields = [
            "claim",
            "category",
            "file",
            "bill_date",
            "amount",
            "vendor_name",
            "gst_number",
            "nights",
            "tax_amount",
            "no_receipt_needed",
        ]
        labels = {
            "tax_amount": "GST in this bill (₹)",
            "nights": "Nights covered by this bill",
            "no_receipt_needed": "Small charge, no receipt needed",
        }
        help_texts = {
            "tax_amount": (
                "Leave empty if the bill does not show it. "
                "Accommodation limits apply to room charges excluding tax."
            ),
            "no_receipt_needed": (
                "Auto fare, tips, porter charges only - the policy does not need "
                "a receipt for these, so a handwritten slip is fine."
            ),
        }
        widgets = {
            "nights": forms.NumberInput(attrs={"min": 1, "max": 365}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Most bills cover one night or are not hotel bills at all, so the field
        # never blocks an upload. Leaving it empty means one night.
        self.fields["nights"].required = False

    def clean_nights(self):
        return self.cleaned_data.get("nights") or 1

    def clean_gst_number(self):
        # Uppercase first: GSTINs are always printed in capitals, but people
        # type them in lowercase, and "27abc..." must match "27ABC...".
        gstin = (self.cleaned_data.get("gst_number") or "").strip().upper()

        # A blank is allowed on purpose: small hotels, autos and dhabas do
        # not issue a GST invoice, and that is not a problem by itself.
        if not gstin:
            return ""

        if not GSTIN_RE.match(gstin):
            raise forms.ValidationError(
                "Enter a valid 15-character GSTIN, for example 27ABCDE1234F1Z5."
            )
        return gstin

    def clean(self):
        # Cross-field rules the column validators cannot express
        data = super().clean()
        amount = data.get("amount")
        tax = data.get("tax_amount")

        # GST above the bill total would make the room charge negative and hide
        # an over-limit bill behind the clamp in the policy check.
        if amount is not None and tax is not None and tax > amount:
            self.add_error(
                "tax_amount", "GST cannot be more than the bill amount."
            )

        # The receipt exemption belongs to auto fare, tips and porter charges.
        # Letting a hotel bill tick it would silence its missing date.
        if data.get("no_receipt_needed") and data.get("category") != "local_transport":
            self.add_error(
                "no_receipt_needed",
                "Only auto fare, tips and porter charges can skip the receipt.",
            )
        return data


class BillEditForm(BillForm):
    """Correct what OCR misread on an uploaded bill.

    The claim and the image are deliberately absent: moving a bill to another
    claim would hide it from the claim it was filed against, and replacing the
    image is a separate job. Every field that can be read wrong is editable.
    Inherits clean_gst_number, so the GSTIN rule is the same on both forms.
    """

    class Meta(BillForm.Meta):
        fields = [
            "category", "bill_date", "amount", "vendor_name", "gst_number",
            "nights", "tax_amount", "no_receipt_needed",
        ]
        labels = {
            **BillForm.Meta.labels,
            "bill_date": "Bill date",
            "vendor_name": "Vendor",
            "gst_number": "GSTIN",
        }
