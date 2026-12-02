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
        ]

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
