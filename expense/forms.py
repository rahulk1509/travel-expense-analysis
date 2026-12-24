from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth import authenticate
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.db import transaction

import pypdfium2 as pdfium

from .models import (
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
            return []
        uploads = data if isinstance(data, (list, tuple)) else [data]
        return [super().clean(upload, initial) for upload in uploads]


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


class EmployeeAuthenticationForm(AuthenticationForm):
    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": (
            "Enter the username or employee ID linked to your account and "
            "its password. New accounts require HR approval before sign-in."
        ),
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
            bill_form = EmployeeBillForm(files={"file": upload})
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


class EmployeeBillForm(BillForm):
    """Bill uploaded by an employee to an existing claim."""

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
