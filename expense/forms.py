from django import forms

import pypdfium2 as pdfium

from .models import (
    MAX_MONEY,
    Bill,
    Claim,
    Employee,
    GRADE_CHOICES,
    Trip,
)
from .ocr import GSTIN_RE, gstin_checksum_valid


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    widget = MultipleFileInput

    def clean(self, data, initial=None):
        if not data:
            return []
        uploads = data if isinstance(data, (list, tuple)) else [data]
        return [super().clean(upload, initial) for upload in uploads]


class PublicClaimForm(forms.Form):
    employee_code = forms.CharField(max_length=20, label="Employee code")
    employee_name = forms.CharField(max_length=100, label="Employee name")
    phone = forms.CharField(max_length=10)
    email = forms.EmailField()
    department = forms.CharField(max_length=50)
    grade = forms.ChoiceField(choices=GRADE_CHOICES)
    source = forms.CharField(max_length=100, label="Trip starts from")
    city = forms.CharField(max_length=100, label="Trip destination")
    start_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    end_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    bills = MultipleFileField(
        required=False,
        label="Bill documents",
        widget=MultipleFileInput(
            attrs={
                "multiple": True,
                "accept": ".jpg,.jpeg,.png,.webp,.pdf",
            }
        ),
    )

    def clean_employee_code(self):
        return self.cleaned_data["employee_code"].strip().upper()

    def clean(self):
        data = super().clean()
        start = data.get("start_date")
        end = data.get("end_date")
        if start and end and end < start:
            self.add_error("end_date", "The trip cannot end before it starts.")
        return data

    def clean_bills(self):
        uploads = self.cleaned_data.get("bills", [])
        for index, upload in enumerate(uploads, start=1):
            bill_form = FollowupBillForm(files={"file": upload})
            bill_form.fields["file"].required = True
            if not bill_form.is_valid():
                errors = [
                    str(error)
                    for field_errors in bill_form.errors.values()
                    for error in field_errors
                ]
                raise forms.ValidationError(
                    f"Bill {index}: {'; '.join(errors)}"
                )
        return uploads

    def save(self):
        data = self.cleaned_data
        employee, _created = Employee.objects.get_or_create(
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
            status=Trip.Status.COMPLETED,
        )
        return Claim.objects.create(trip=trip)


class HRClaimReviewForm(forms.Form):
    advance_amount = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=0,
        max_value=MAX_MONEY,
        required=False,
        label="Advance paid by HR (₹)",
    )
    hr_comment = forms.CharField(
        required=False,
        strip=True,
        widget=forms.Textarea(attrs={"rows": 3}),
        label="Comment to the employee",
    )

    def clean(self):
        cleaned_data = super().clean()
        if self.data.get("status") in {
            Claim.Status.QUERY,
            Claim.Status.REJECTED,
        } and not cleaned_data.get("hr_comment"):
            self.add_error(
                "hr_comment",
                "Add a comment before sending a query or rejecting the claim.",
            )
        return cleaned_data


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
        self.fields["category"].required = False

    def clean_file(self):
        uploaded = self.cleaned_data.get("file")
        if uploaded and uploaded.name.lower().endswith(".pdf"):
            content = uploaded.read()
            uploaded.seek(0)
            if not content.startswith(b"%PDF-"):
                raise forms.ValidationError(
                    "The uploaded file is not a valid PDF."
                )
            try:
                document = pdfium.PdfDocument(content)
                if len(document) == 0:
                    raise forms.ValidationError(
                        "The PDF must contain at least one page."
                    )
            except pdfium.PdfiumError as exc:
                raise forms.ValidationError(
                    "The uploaded PDF could not be opened."
                ) from exc
        return uploaded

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

        if not GSTIN_RE.fullmatch(gstin) or not gstin_checksum_valid(gstin):
            raise forms.ValidationError(
                "Enter a valid GSTIN with a correct check digit, for example "
                "27AAACR5055K1Z7."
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


class FollowupBillForm(BillForm):
    """Bill uploaded through an employee's private follow-up link.

    The view attaches it to the existing claim. If OCR cannot suggest the
    category, the employee can enter it afterwards.
    """

    class Meta(BillForm.Meta):
        fields = [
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

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["file"].required = False
        self.fields["category"].required = False

    def clean(self):
        return super().clean()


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
