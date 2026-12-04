import csv
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path

# Make the repo root importable when run as: python scripts\accuracy.py
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from expense.ocr import find_amount, find_date, guess_vendor, read_bill

# Data stays outside the repo (do not commit bills)
DATA = Path(r"C:\Users\Lil_r\Downloads\sample_bills_extracted")
IMAGES = DATA / "images"
TEXTS = DATA / "text"
TRUTH = DATA / "ground_truth.csv"

# True: use the provided correct text (tests extraction only)
# False: OCR the images (tests OCR + extraction)
USE_TEXT = True

MODE = "text" if USE_TEXT else "image"
RESULTS = Path(__file__).resolve().parent / f"accuracy_{MODE}.txt"


def parse_truth_date(text):
    # CSV has 25/12/2018, 12/03/18, 04 JUN 2018 ...
    cleaned = text.strip().replace("/", "-").replace(".", "-")
    formats = ["%d-%m-%Y", "%d-%m-%y", "%d %b %Y", "%d %B %Y"]
    for fmt in formats:
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def parse_truth_amount(text):
    # "RM8.60" -> Decimal("8.60"), "1,234.50" -> Decimal("1234.50")
    cleaned = text.replace("RM", "").replace(",", "").strip()
    try:
        return Decimal(cleaned)
    except Exception:
        return None


def main():
    with open(TRUTH, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    stats = {
        "date": {"correct": 0, "total": 0},
        "amount": {"correct": 0, "total": 0},
        "vendor": {"correct": 0, "total": 0},
    }
    failures = {"date": [], "amount": [], "vendor": []}

    for row in rows:
        # 1. text: provided file or OCR
        if USE_TEXT:
            text_path = TEXTS / (Path(row["file"]).stem + ".txt")
            text = text_path.read_text(encoding="utf-8", errors="replace")
        else:
            text = read_bill(str(IMAGES / row["file"]))

        # 2. date
        expected_date = parse_truth_date(row["date"])
        got_date = find_date(text)
        stats["date"]["total"] += 1
        if expected_date is not None and got_date == expected_date:
            stats["date"]["correct"] += 1
        else:
            failures["date"].append((row["file"], expected_date, got_date))

        # 3. amount
        expected_amount = parse_truth_amount(row["total"])
        got_amount = find_amount(text)
        stats["amount"]["total"] += 1
        if expected_amount is not None and got_amount == expected_amount:
            stats["amount"]["correct"] += 1
        else:
            failures["amount"].append((row["file"], expected_amount, got_amount))

        # 4. vendor (exact match, lowercased)
        expected_vendor = row["company"].strip().lower()
        got_vendor = (guess_vendor(text) or "").strip().lower()
        stats["vendor"]["total"] += 1
        if expected_vendor and got_vendor == expected_vendor:
            stats["vendor"]["correct"] += 1
        else:
            failures["vendor"].append((row["file"], expected_vendor, got_vendor))

    # Build the report text
    lines = [f"mode: {MODE}", f"bills: {len(rows)}", ""]

    for field, s in stats.items():
        pct = 100 * s["correct"] / s["total"] if s["total"] else 0
        lines.append(f"{field.upper():8} {s['correct']:>2}/{s['total']}  {pct:5.1f}%")

    for field, items in failures.items():
        lines.append(f"\n--- {field} failures (first 5) ---")
        for name, expected, got in items[:5]:
            lines.append(f"{name}  expected={expected!r}  got={got!r}")

    output = "\n".join(lines)
    print(output)
    RESULTS.write_text(output, encoding="utf-8")
    print(f"\nSaved to {RESULTS.resolve()}")


if __name__ == "__main__":
    main()