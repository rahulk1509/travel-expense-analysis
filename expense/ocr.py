import re
from datetime import datetime
from decimal import Decimal

import pytesseract
from PIL import Image

# Where the Tesseract program is installed
pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

CATEGORY_KEYWORDS = {
    "hotel": ["room", "check-in", "tariff", "lodging"],
    "food": ["restaurant", "meal", "dine", "menu"],
    "travel": ["ticket", "pnr", "flight", "train", "bus"],
    "local_transport": ["taxi", "cab", "auto", "ride", "fare"],
}

def read_bill(image_path):
    # Open the image given by the caller and return the text Tesseract reads
    image = Image.open(image_path)
    return pytesseract.image_to_string(image)


def find_gst(text):
    # 15 characters: 2 digits, 5 letters, 4 digits, letter, digit/letter, Z, digit/letter
    match = re.search(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b", text)
    if match:
        return match.group()
    return None  # not found: field stays empty for manual entry


def find_amount(text):
    # After the word TOTAL (same line), grab a number like 7,840.00 or 450
    matches = re.findall(
        r"\bTOTAL\b[^\d\n]*(\d[\d,]*(?:\.\d{1,2})?)", text, re.IGNORECASE
    )
    if matches:
        # Take the last match: the grand total comes after any sub total
        number = matches[-1].replace(",", "")  # "7,840.00" -> "7840.00"
        return Decimal(number)
    return None  # not found: field stays empty for manual entry


def find_date(text):
    # After the word "Date", grab a day-month-year with -, / or . between the parts
    match = re.search(
        r"\bDate\b\D*(\d{1,2}[-/.]\d{1,2}[-/.]\d{4})", text, re.IGNORECASE
    )
    if match:
        # strptime below expects dashes, so swap / and . for -
        text_date = match.group(1).replace("/", "-").replace(".", "-")
        try:
            return datetime.strptime(text_date, "%d-%m-%Y").date()  # day first
        except ValueError:
            return None  # looks like a date but isn't one, e.g. 31-02-2026
    return None  # not found: field stays empty for manual entry

def guess_category(text):
    # Look for category keywords; return the first match, else None
    lowered = text.lower()
    for category, words in CATEGORY_KEYWORDS.items():
        if any(re.search(rf"\b{w}\b", lowered) for w in words):
            return category
    return None