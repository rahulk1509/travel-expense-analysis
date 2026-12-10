import re

from django import forms

from .models import Bill

# Format of an Indian GSTIN:
# 2 digit state code, 5 letters (the PAN), 4 digits, 1 letter,
# 1 alphanumeric, the letter Z, 1 alphanumeric. 15 characters in total.
GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")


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
            "tax_amount",
            "no_receipt_needed",
        ]
        labels = {
            "tax_amount": "GST in this bill (₹)",
            "no_receipt_needed": "Small charge, no receipt needed",
        }
        help_texts = {
            "tax_amount": (
                "Leave empty if the bill does not show it. "
                "Accommodation limits apply to room charges excluding tax."
            ),
            "no_receipt_needed": (
                "Auto fare, tips, porter charges - the policy does not need a "
                "receipt for these, so a handwritten slip is fine."
            ),
        }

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
            "tax_amount", "no_receipt_needed",
        ]
        labels = {
            **BillForm.Meta.labels,
            "bill_date": "Bill date",
            "vendor_name": "Vendor",
            "gst_number": "GSTIN",
        }
