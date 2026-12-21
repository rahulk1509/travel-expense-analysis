import logging
import os
import re
import shutil
from datetime import datetime
from decimal import Decimal

import cv2
import numpy as np
import pytesseract
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

# Which OCR engine reads the image. Both engines return plain text, so every
# rule below works the same either way. PaddleOCR is chosen with
# OCR_PROVIDER=paddle; Tesseract stays the default because it needs no
# download, and it is the engine the accuracy report measures first.
def provider():
    return os.environ.get("OCR_PROVIDER", "tesseract").strip().lower()

# Format of an Indian GSTIN:
# 2 digit state code, 5 letters (the PAN), 4 digits, 1 letter,
# 1 alphanumeric, the letter Z, 1 alphanumeric. 15 characters in total.
GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
GSTIN_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
BLUR_VARIANCE_THRESHOLD = 50.0
EDITING_SOFTWARE_RE = re.compile(
    r"photoshop|gimp|affinity|canva|acrobat|pdf.?escape|smallpdf|ilovepdf|sejda|pixlr",
    re.IGNORECASE,
)


def gstin_checksum_valid(value):
    if not GSTIN_RE.fullmatch(value):
        return False

    checksum = 0
    for index, character in enumerate(value[:14]):
        product = GSTIN_ALPHABET.index(character) * (1 if index % 2 == 0 else 2)
        checksum += product // 36 + product % 36
    expected = GSTIN_ALPHABET[(36 - checksum % 36) % 36]
    return value[14] == expected


def _preprocess_image(image):
    image = ImageOps.exif_transpose(image).convert("RGB")
    gray = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2GRAY)
    scale = min(2.0, max(1.0, 1600 / max(gray.shape)))
    if scale > 1:
        gray = cv2.resize(
            gray,
            None,
            fx=scale,
            fy=scale,
            interpolation=cv2.INTER_CUBIC,
        )
    return cv2.createCLAHE(
        clipLimit=2.0,
        tileGridSize=(8, 8),
    ).apply(gray)


def _blur_variance(image):
    image = ImageOps.exif_transpose(image).convert("RGB")
    gray = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2GRAY)
    return cv2.Laplacian(gray, cv2.CV_64F).var()


def document_advisories(file_path):
    notes = []
    if str(file_path).lower().endswith(".pdf"):
        import pypdfium2 as pdfium

        document = pdfium.PdfDocument(file_path)
        metadata = document.get_metadata_dict()
        software = " ".join(
            str(metadata.get(key, "") or "")
            for key in ("Creator", "Producer")
        )
        if EDITING_SOFTWARE_RE.search(software):
            notes.append(
                "PDF metadata names editing software; inspect the original "
                "document (advisory only)."
            )
        created = str(metadata.get("CreationDate", "") or "")
        modified = str(metadata.get("ModDate", "") or "")
        if created and modified and created != modified:
            notes.append(
                "PDF creation and modification dates differ; inspect the "
                "original document (advisory only)."
            )
        if (
            len(document)
            and not document[0].get_textpage().get_text_range().strip()
            and _blur_variance(document[0].render(scale=1).to_pil())
            < BLUR_VARIANCE_THRESHOLD
        ):
            notes.append(
                "First PDF page may be blurred; inspect the original "
                "(advisory only)."
            )
        return notes

    with Image.open(file_path) as opened:
        software = str(opened.getexif().get(305, "") or "")
        if EDITING_SOFTWARE_RE.search(software):
            notes.append(
                "Image metadata names editing software; inspect the original "
                "photo (advisory only)."
            )
        if _blur_variance(opened) < BLUR_VARIANCE_THRESHOLD:
            notes.append(
                "Image may be blurred; inspect the original photo "
                "(advisory only)."
            )
    return notes


def _read_with_tesseract(image):
    pytesseract.pytesseract.tesseract_cmd = (
        os.environ.get("TESSERACT_CMD")
        or shutil.which("tesseract")
        or "tesseract"
    )
    return pytesseract.image_to_string(_preprocess_image(image))

CATEGORY_KEYWORDS = {
    "hotel": ["hotel", "room", "check-in", "tariff", "lodging", "resort"],
    "food": ["restaurant", "meal", "dine", "menu", "cafe", "mess", "canteen"],
    "travel": ["ticket", "pnr", "flight", "train", "bus", "railway"],
    "local_transport": ["taxi", "cab", "auto", "ride", "fare"],
}

# A number that looks like money: 7,840.00 or 450 (not 6% and not 00168397-H)
MONEY_RE = r"(?<![\w-])(\d[\d,]*(?:\.\d{1,2})?)(?![\w%])"
# The same, but requiring paise. Used when picking a value with no label to
# help: phone numbers, PIN codes and PNRs never carry a decimal point.
PAISE_RE = re.compile(r"(?<![\w-])(\d[\d,]*\.\d{2})(?![\d])")

# OCR writes a decimal point as a comma or leaves a space after it: "20. 00",
# "90,00". A comma is only a decimal separator when exactly two digits follow it
# and the number ends there; every other comma is grouping and must be removed
# without becoming a point ("1,04,600.00" must stay 1,04,600.00, not 1.04).
NUMBER_RUN_RE = re.compile(r"\d+(?:[.,]\s?\d+)*")


def _repair_numbers(text):
    """Normalise OCR's separators inside every number, Indian grouping included."""

    def fix(match):
        token = re.sub(r"\s+", "", match.group(0))
        token = re.sub(r",(?=\d{2}$)", ".", token)  # decimal comma
        return token.replace(",", "")  # thousands separators

    return NUMBER_RUN_RE.sub(fix, text)

# Words that mark the final amount the customer pays
STRONG_TOTAL_RE = re.compile(
    r"\b(?:nett?\s+total|net\s+total|grand\s+total|total\s+payable"
    r"|amount\s+payable|total\s+receivable|amount\s+receivable"
    r"|bill\s+total|total\s+fare|total\s+inclusive[^\n]*"
    r"|total\s+incl\.?[^\n]*|total\s+with\s+gst[^\n]*)\b",
    re.IGNORECASE,
)
TOTAL_RE = re.compile(r"\btotal\b", re.IGNORECASE)
# "SUB TOTAL", "TOTAL GST", "TOTAL QUANTITY" are not the final amount. Nor is
# "Total Refundable": on a hotel statement the refund is not the room charge.
IGNORE_TOTAL_RE = re.compile(
    r"\b(?:sub[\s-]?total|tax\s+total|total\s+"
    r"(?:quantity|items?|saving|savings|gst|discount|qty|q|refundable))\b"
    r"|\brefundable\b",
    re.IGNORECASE,
)
SUBTOTAL_RE = re.compile(r"\bsub[\s-]?total\b", re.IGNORECASE)

# A date after the word "Date" (also "BIZDATE"), day first. The middle part is
# a month number or a month name, and the separators may be - / . or a space,
# so "04-Nov-2026", "04/Nov/2026" and "04 NOV 2026" all match.
DATE_TOKEN = (
    r"\d{1,2}[-/.\s](?:\d{1,2}|[A-Za-z]{3,9})[-/.\s]\d{2,4}"
)
DATE_LABEL_RE = re.compile(
    rf"\b(?:biz\s*)?date\b\D*?({DATE_TOKEN})", re.IGNORECASE
)
NUM_DATE_RE = re.compile(rf"\b({DATE_TOKEN})\b")
# Hotel arrival and departure dates are not the bill date
SKIP_DATE_LINE_RE = re.compile(
    r"\b(?:check[\s-]?(?:in|out)|arrival|departure)\b",
    re.IGNORECASE,
)
DATE_FORMATS = [
    "%d-%m-%Y", "%d-%m-%y",
    "%d-%b-%Y", "%d-%b-%y",
    "%d-%B-%Y",
    "%d %b %Y", "%d %B %Y",
    "%Y-%m-%d",
]

def read_bill(image_path):
    if str(image_path).lower().endswith(".pdf"):
        import pypdfium2 as pdfium

        document = pdfium.PdfDocument(image_path)
        if len(document) > 10:
            logger.warning(
                "PDF has %s pages; OCR is limited to the first 10",
                len(document),
            )
        pages = []
        for page_index in range(min(len(document), 10)):
            page = document[page_index]
            text = page.get_textpage().get_text_range()
            if text.strip():
                pages.append(text)
            else:
                image = page.render(scale=2).to_pil()
                pages.append(_read_with_tesseract(image))
        return "\n".join(pages)

    with Image.open(image_path) as opened:
        image = ImageOps.exif_transpose(opened).convert("RGB")
        if provider() == "paddle":
            try:
                from .ocr_paddle import read_text

                return read_text(np.asarray(image))
            except Exception as exc:
                logger.warning(
                    "PaddleOCR failed (%s); falling back to Tesseract", exc
                )
        return _read_with_tesseract(image)


def _normalise_gst(value):
    """Turn an OCR reading of a GSTIN into the 15-character form, or None.

    Tesseract confuses letters and digits in fixed positions: O for 0, I or L
    for 1, S for 5, B for 8, Z for 2. A GSTIN has a known shape, so each
    position can be corrected before the strict format check.
    """
    digits = str.maketrans({"O": "0", "Q": "0", "I": "1", "L": "1",
                            "S": "5", "B": "8", "Z": "2", "G": "6"})
    letters = str.maketrans({"0": "O", "1": "I", "5": "S", "8": "B",
                             "2": "Z", "6": "G"})

    cleaned = re.sub(r"[^A-Za-z0-9]", "", value).upper()
    if len(cleaned) != 15:
        return None

    chars = list(cleaned)
    for i in (0, 1, 7, 8, 9, 10, 12):  # positions that must be digits
        chars[i] = chars[i].translate(digits)
    for i in (2, 3, 4, 5, 6, 11):  # positions that must be letters
        chars[i] = chars[i].translate(letters)
    chars[13] = "Z"  # the GSTIN always carries Z here
    fixed = "".join(chars)

    return fixed if gstin_checksum_valid(fixed) else None


# 15 alphanumeric characters, allowing the spaces and slashes the printer puts
# inside them ("33AAACM6041L1 ZL", "33ACBFA25/5R12Z3").
GSTIN_RUN_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:[A-Za-z0-9][ /\\|\-]{0,2}){14}[A-Za-z0-9]"
    r"(?![A-Za-z0-9])"
)

# A GSTIN is normally printed beside a label. The same bill often carries the
# employee's company GSTIN as well, so a labelled one is preferred, and among
# those the last is used: suppliers print their own after the customer block.
GST_LABEL_RE = re.compile(r"\bgst(?:in)?\b|\bgst\s*no\.?", re.IGNORECASE)


def find_gst(text):
    # Collect every candidate, remembering whether a GST label was nearby
    labelled = []
    for line_no, line in enumerate(text.splitlines()):
        for match in GSTIN_RUN_RE.finditer(line):
            fixed = _normalise_gst(match.group())
            if not fixed:
                continue
            near_label = bool(GST_LABEL_RE.search(line))
            if not near_label and line_no:
                near_label = bool(
                    GST_LABEL_RE.search(text.splitlines()[line_no - 1])
                )
            labelled.append((near_label, fixed))

    for near_label, fixed in reversed(labelled):
        if near_label:
            return fixed
    if labelled:
        return labelled[0][1]
    return None  # not found: field stays empty for manual entry


def _to_decimal(number):
    # "7,840.00" -> Decimal("7840.00"); junk -> None
    try:
        return Decimal(number.replace(",", ""))
    except Exception:
        return None


def _value_near(lines, index):
    # The amount can sit on the label line, or on a line containing only the
    # amount just above or below it (two-column receipts print it that way).
    same = PAISE_RE.search(lines[index]) or re.search(MONEY_RE, lines[index])
    if same:
        value = _to_decimal(same.group(1))
        # A lone 0 beside "Total" is a column that was left empty, not a bill
        if value and value > 0:
            return value

    for step in (1, -1):
        for offset in range(1, 5):
            j = index + step * offset
            if not (0 <= j < len(lines)):
                break
            # A line that is only an amount, allowing a currency symbol before it
            only_money = re.match(r"^\W*(\d[\d,]*\.\d{2})\s*$", lines[j])
            if only_money:
                return _to_decimal(only_money.group(1))
    return None


def _largest_paise(lines):
    """Largest amount that carries paise, used when no total is labelled.

    Requiring a decimal point is what keeps PNRs, phone numbers and PIN codes
    out: none of those are written with paise.
    """
    best = None
    for line in lines:
        if "%" in line:  # a tax rate, not an amount
            continue
        if re.search(r"\b(?:cgst|sgst|igst|gst|tax)\b", line, re.IGNORECASE):
            continue  # a tax figure is part of the bill, not the bill
        for match in PAISE_RE.finditer(line):
            value = _to_decimal(match.group(1))
            # A single paise figure alone is a tax line, not a bill
            if value is not None and value >= 1 and (best is None or value > best):
                best = value
    return best


def _largest_plain_amount(lines):
    """A bare number standing alone, e.g. a handwritten slip that says `50`.

    Only whole lines are accepted and the number is capped at five digits, so
    phone numbers, PIN codes and years embedded in text cannot win.
    """
    best = None
    for line in lines:
        match = re.fullmatch(r"\W*(?:rs\.?\s*)?(\d{1,5})", line, re.IGNORECASE)
        if not match:
            continue
        value = _to_decimal(match.group(1))
        if value and (best is None or value > best):
            best = value
    return best


def find_amount(text):
    # Remove "RM" so it cannot be read as money, and repair decimal points that
    # OCR wrote as a comma or split with a space
    clean = re.sub(r"\bRM\s*", " ", text)
    clean = _repair_numbers(clean)
    # Remove tax rates like "6%" but keep the rest of the line ("total 1,046.00")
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
    # No word marks the total: some receipts print just the amount, or OCR
    # lost the label. The largest paise figure is the best remaining guess.
    found = _largest_paise(lines)
    if found is not None:
        return found
    # Handwritten slips print a bare number with no paise and no label
    return _largest_plain_amount(lines)


def _parse_date(value):
    # Normalise separators: "04/Nov/2026" and "04 Nov 2026" both become
    # "04-Nov-2026", which is the form datetime.strptime expects
    value = re.sub(r"[/.]", "-", value.strip())
    value = re.sub(r"\s+", "-", value)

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
            found = _parse_date(match.group(1))
            if found:
                return found

    # 2. any date in the text, e.g. 12/03/18 or 04-Nov-2026
    for line in lines:
        match = NUM_DATE_RE.search(line)
        if match:
            found = _parse_date(match.group(1))
            if found:
                return found
    return None  # not found: field stays empty for manual entry

def guess_category(text):
    # Suggest a category only when one category has the most keyword matches.
    lowered = text.lower()
    scores = {
        category: sum(
            bool(re.search(rf"\b{re.escape(word)}\b", lowered))
            for word in words
        )
        for category, words in CATEGORY_KEYWORDS.items()
    }
    top = max(scores.values(), default=0)
    if not top or list(scores.values()).count(top) != 1:
        return None
    return max(scores, key=scores.get)

# A document header names the paper, not the business that issued it
DOCUMENT_HEADER_RE = re.compile(
    r"\b(?:tax\s+invoice|invoice|statement\s+of\s+bills|bill\s+of\s+supply"
    r"|cash\s+memo|receipt|duplicate|original|customer\s+copy|proforma)\b",
    re.IGNORECASE,
)

# A line carrying one of these is an identifier, a phone number or an address
LABEL_LINE_RE = re.compile(
    r"\b(?:cin|gst|gstin|pan|tin|msme|udyam|sl\.?\s*no|phone|email|web"
    r"|tel|fax|website)\b",
    re.IGNORECASE,
)

# Words that say what kind of business this is, so a line carrying one is more
# likely the shop or hotel name than a line without
BUSINESS_WORD_RE = re.compile(
    r"\b(?:hotel|lodge|residency|inn|restaurant|mess|cafe|coffee|canteen"
    r"|bakery|stores?|mart|supermarket|super\s+market|bazaar|travels"
    r"|transport|taxi|cabs?|laundry|resort|suites?)\b",
    re.IGNORECASE,
)


def _letter_count(line):
    return sum(1 for char in line if char.isalpha())


def _looks_like_a_name(line):
    """True when a line reads like a business name rather than a label.

    The first line of a photographed bill is often OCR noise: a single letter
    from a logo, or a stray "sino. 15737". A name has words in it.
    """
    text = line.strip()
    if _letter_count(text) < 3:
        return False
    # Mostly digits means a serial number, a date or a price
    if _letter_count(text) < len(text.replace(" ", "")) * 0.5:
        return False
    if LABEL_LINE_RE.search(text) or DOCUMENT_HEADER_RE.search(text):
        return False
    return True


def guess_vendor(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]

    # 1. a line that names the kind of business, e.g. "ASHOKA HOTEL"
    for line in lines:
        if BUSINESS_WORD_RE.search(line) and _looks_like_a_name(line):
            return line

    # 2. otherwise the first line that reads like a name, not a label
    for line in lines:
        if _looks_like_a_name(line):
            return line

    # 3. nothing name-like (a handwritten slip): the first line is all we have
    return lines[0] if lines else None