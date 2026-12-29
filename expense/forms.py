from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth import authenticate
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.db import transaction

import pypdfium2 as pdfium

from .models import (
    CATEGORY_CHOICES,
    MAX_MONEY,
    Bill,
    Claim,
    Employee,
    GRADE_CHOICES,
    Profile,
    Trip,
)
from .ocr import GSTIN_RE, gstin_checksum_valid


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    widget = MultipleFileInput

    def clean(self, data, initial=None):
        if not data:
            if self.required:
                raise forms.ValidationError(
                    self.error_messages["required"], code="required"
                )
            return []
        uploads = data if isinstance(data, (list, tuple)) else [data]
        return [super().clean(upload, initial) for upload in uploads]


def validate_bill_file(uploaded):
    """Run the Bill.file validators and the PDF structure check on one upload."""
    Bill._meta.get_field("file").run_validators(uploaded)
    if uploaded.name.lower().endswith(".pdf"):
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


class EmployeeRegistrationForm(UserCreationForm):
    employee_code = forms.CharField(max_length=20, label="Employee ID")
    employee_name = forms.CharField(max_length=100, label="Full name")
    phone = forms.CharField(max_length=10)
    email = forms.EmailField(label="Work email")
    department = forms.CharField(max_length=50)
    grade = forms.ChoiceField(choices=GRADE_CHOICES)

    class Meta(UserCreationForm.Meta):
        model = get_user_model()
        fields = ("username",)

    def clean_employee_code(self):
        employee_code = self.cleaned_data["employee_code"].strip().upper()
        if Employee.objects.filter(employee_code__iexact=employee_code).exists():
            raise forms.ValidationError(
                "This employee ID is already registered. Contact HR."
            )
        return employee_code

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        user.is_active = False
        if commit:
            with transaction.atomic():
                user.save()
                Employee.objects.create(
                    employee_code=self.cleaned_data["employee_code"],
                    name=self.cleaned_data["employee_name"],
                    phone=self.cleaned_data["phone"],
                    email=self.cleaned_data["email"],
                    department=self.cleaned_data["department"],
                    grade=self.cleaned_data["grade"],
                    user=user,
                )
                Profile.objects.create(
                    user=user,
                    role=Profile.Role.EMPLOYEE,
                )
        return user


class HRAuthenticationForm(AuthenticationForm):
    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "Incorrect username or password.",
    }


class EmployeeAuthenticationForm(AuthenticationForm):
    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "Incorrect username/employee ID or password.",
    }

    def clean(self):
        username = self.cleaned_data.get("username")
        password = self.cleaned_data.get("password")
        if username and password:
            self.user_cache = authenticate(
                self.request,
                username=username,
                password=password,
            )
            if self.user_cache is None:
                employee = (
                    Employee.objects.select_related("user")
                    .filter(employee_code__iexact=username)
                    .first()
                )
                if employee and employee.user_id:
                    self.user_cache = authenticate(
                        self.request,
                        username=employee.user.get_username(),
                        password=password,
                    )

            if self.user_cache is None:
                raise self.get_invalid_login_error()
            self.confirm_login_allowed(self.user_cache)

        return self.cleaned_data


class EmployeeClaimForm(forms.Form):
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
            try:
                validate_bill_file(upload)
            except forms.ValidationError as exc:
                raise forms.ValidationError(
                    f"Bill {index} ({upload.name}): {'; '.join(exc.messages)}"
                ) from exc
        return uploads

    def save(self, employee):
        data = self.cleaned_data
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
        self.fields["nights"].required = False
        self.fields["category"].required = False

    def clean_file(self):
        uploaded = self.cleaned_data.get("file")
        if uploaded:
            validate_bill_file(uploaded)
        return uploaded

    def clean_nights(self):
        return self.cleaned_data.get("nights") or 1

    def clean_gst_number(self):
        gstin = (self.cleaned_data.get("gst_number") or "").strip().upper()
        if not gstin:
            return ""
        if not GSTIN_RE.fullmatch(gstin) or not gstin_checksum_valid(gstin):
            raise forms.ValidationError(
                "Enter a valid GSTIN with a correct check digit, for example "
                "27AAACR5055K1Z7."
            )
        return gstin

    def clean(self):
        data = super().clean()
        amount = data.get("amount")
        tax = data.get("tax_amount")

        if amount is not None and tax is not None and tax > amount:
            self.add_error(
                "tax_amount", "GST cannot be more than the bill amount."
            )

        if data.get("no_receipt_needed") and data.get("category") != "local_transport":
            self.add_error(
                "no_receipt_needed",
                "Only auto fare, tips and porter charges can skip the receipt.",
            )
        return data


class EmployeeBillForm(forms.Form):
    """One or more bills uploaded by an employee to an existing claim.

    The detail fields are optional and apply to every bill in the upload. Left
    empty, each bill is filled from its own OCR result instead.
    """

    category = forms.ChoiceField(
        choices=[("", "Select category"), *CATEGORY_CHOICES],
        required=False,
        label="Category",
    )
    file = MultipleFileField(
        required=False,
        label="Bill documents",
        help_text=Bill._meta.get_field("file").help_text,
        widget=MultipleFileInput(
            attrs={"accept": ".jpg,.jpeg,.png,.webp,.pdf"}
        ),
    )
    bill_date = forms.DateField(
        required=False,
        label="Bill date",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    amount = forms.DecimalField(
        required=False,
        max_digits=10,
        decimal_places=2,
        min_value=0,
        max_value=MAX_MONEY,
        label="Amount (₹)",
        widget=forms.NumberInput(attrs={"step": "0.01", "min": 0}),
    )
    vendor_name = forms.CharField(
        required=False, max_length=150, label="Vendor"
    )
    gst_number = forms.CharField(
        required=False, max_length=15, label="GSTIN"
    )
    nights = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=365,
        label="Nights covered by this bill",
        help_text=Bill._meta.get_field("nights").help_text,
        widget=forms.NumberInput(attrs={"min": 1, "max": 365}),
    )
    tax_amount = forms.DecimalField(
        required=False,
        max_digits=10,
        decimal_places=2,
        min_value=0,
        max_value=MAX_MONEY,
        label=BillForm.Meta.labels["tax_amount"],
        help_text=BillForm.Meta.help_texts["tax_amount"],
        widget=forms.NumberInput(attrs={"step": "0.01", "min": 0}),
    )
    no_receipt_needed = forms.BooleanField(
        required=False,
        label=BillForm.Meta.labels["no_receipt_needed"],
        help_text=BillForm.Meta.help_texts["no_receipt_needed"],
    )

    def clean_file(self):
        uploads = self.cleaned_data.get("file") or []
        for upload in uploads:
            try:
                validate_bill_file(upload)
            except forms.ValidationError as exc:
                raise forms.ValidationError(
                    f"{upload.name}: {'; '.join(exc.messages)}"
                ) from exc
        return uploads

    def clean_nights(self):
        return self.cleaned_data.get("nights") or 1

    def clean_gst_number(self):
        gstin = (self.cleaned_data.get("gst_number") or "").strip().upper()
        if not gstin:
            return ""
        if not GSTIN_RE.fullmatch(gstin) or not gstin_checksum_valid(gstin):
            raise forms.ValidationError(
                "Enter a valid GSTIN with a correct check digit, for example "
                "27AAACR5055K1Z7."
            )
        return gstin

    def clean(self):
        data = super().clean()
        amount = data.get("amount")
        tax = data.get("tax_amount")
        if amount is not None and tax is not None and tax > amount:
            self.add_error(
                "tax_amount", "GST cannot be more than the bill amount."
            )
        if data.get("no_receipt_needed") and data.get("category") != "local_transport":
            self.add_error(
                "no_receipt_needed",
                "Only auto fare, tips and porter charges can skip the receipt.",
            )
        return data

    def bill_fields(self):
        """Cleaned values shared by every Bill created from this upload."""
        data = self.cleaned_data
        return {
            "category": data.get("category") or "",
            "bill_date": data.get("bill_date"),
            "amount": data.get("amount"),
            "vendor_name": data.get("vendor_name") or "",
            "gst_number": data.get("gst_number") or "",
            "nights": data.get("nights") or 1,
            "tax_amount": data.get("tax_amount"),
            "no_receipt_needed": bool(data.get("no_receipt_needed")),
        }


class BillEditForm(BillForm):
    """Correct OCR values on an uploaded bill; claim and file are not editable."""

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
