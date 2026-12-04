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

# A number that looks like money: 7,840.00 or 450 (not 6% and not 00168397-H)
MONEY_RE = r"(?<![\w-])(\d[\d,]*(?:\.\d{1,2})?)(?![\w%])"

# Words that mark the final amount the customer pays
STRONG_TOTAL_RE = re.compile(
    r"\b(?:nett?\s+total|net\s+total|grand\s+total|total\s+payable"
    r"|amount\s+payable|total\s+inclusive[^\n]*|total\s+incl\.?[^\n]*"
    r"|total\s+with\s+gst[^\n]*)\b",
    re.IGNORECASE,
)
TOTAL_RE = re.compile(r"\btotal\b", re.IGNORECASE)
# "SUB TOTAL", "TOTAL GST", "TOTAL QUANTITY" are not the final amount
IGNORE_TOTAL_RE = re.compile(
    r"\b(?:sub[\s-]?total|tax\s+total|total\s+"
    r"(?:quantity|items?|saving|savings|gst|discount|qty))\b",
    re.IGNORECASE,
)
SUBTOTAL_RE = re.compile(r"\bsub[\s-]?total\b", re.IGNORECASE)

# A date after the word "Date" (also "BIZDATE"), day first
DATE_LABEL_RE = re.compile(
    r"\b(?:biz\s*)?date\b\D*?(\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4})", re.IGNORECASE
)
NUM_DATE_RE = re.compile(r"\b(\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4})\b")
WORD_DATE_RE = re.compile(r"\b(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})\b")
# Check-in / check-out dates are not the bill date
SKIP_DATE_LINE_RE = re.compile(r"check[\s-]?(?:in|out)", re.IGNORECASE)
DATE_FORMATS = ["%d-%m-%Y", "%d-%m-%y", "%d %b %Y", "%d %B %Y"]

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


def _to_decimal(number):
    # "7,840.00" -> Decimal("7840.00"); junk -> None
    try:
        return Decimal(number.replace(",", ""))
    except Exception:
        return None


def _value_near(lines, index):
    # The amount sits on the label line or on one of the next few lines
    for offset in range(4):
        if index + offset >= len(lines):
            break
        match = re.search(MONEY_RE, lines[index + offset])
        if match:
            return _to_decimal(match.group(1))
    return None


def find_amount(text):
    # Remove "RM" and tax rates like "6%" so they cannot be read as money
    clean = re.sub(r"\bRM\s*", " ", text)
    clean = re.sub(r"\d+\s*%", " ", clean)
    lines = [line.strip() for line in clean.splitlines()]

    strong, weak, subs = [], [], []
    for i, line in enumerate(lines):
        value = _value_near(lines, i)
        if value is None:
            continue
        if SUBTOTAL_RE.search(line):
            subs.append(value)  # last resort: a bill that only shows a subtotal
        elif IGNORE_TOTAL_RE.search(line):
            continue  # "TOTAL GST" and friends are not the total
        elif STRONG_TOTAL_RE.search(line):
            strong.append(value)  # GRAND TOTAL / NETT TOTAL win over plain TOTAL
        elif TOTAL_RE.search(line):
            weak.append(value)

    if strong:
        return max(strong)
    if weak:
        return max(weak)
    if subs:
        return max(subs)
    return None  # not found: field stays empty for manual entry


def _parse_date(value):
    # Try day-first formats with 2 or 4 digit years, and "04 JUN 2018"
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def find_date(text):
    # Skip check-in / check-out lines: those dates are not the bill date
    lines = [line for line in text.splitlines() if not SKIP_DATE_LINE_RE.search(line)]

    # 1. a line with the word "Date" on it
    for line in lines:
        match = DATE_LABEL_RE.search(line)
        if match:
            found = _parse_date(match.group(1).replace("/", "-").replace(".", "-"))
            if found:
                return found

    # 2. any date in the text, e.g. 12/03/18 or 04 JUN 2018
    for line in lines:
        for pattern in (NUM_DATE_RE, WORD_DATE_RE):
            match = pattern.search(line)
            if match:
                found = _parse_date(match.group(1).replace("/", "-").replace(".", "-"))
                if found:
                    return found
    return None  # not found: field stays empty for manual entry

def guess_category(text):
    # Look for category keywords; return the first match, else None
    lowered = text.lower()
    for category, words in CATEGORY_KEYWORDS.items():
        if any(re.search(rf"\b{w}\b", lowered) for w in words):
            return category
    return None

def guess_vendor(text):
    # First non-empty line is usually the hotel or shop name
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return None