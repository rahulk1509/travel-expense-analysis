from django import forms

from .models import Bill
from .ocr import GSTIN_RE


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
