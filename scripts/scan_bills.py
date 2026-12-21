"""Read a folder of bill images and write what the OCR extracted.

    .\\venv\\Scripts\\python.exe scripts\\scan_bills.py

The folder is set below. Output goes to docs/sample_bill_reads.csv, with the
"true_*" columns filled from TRUTH: a human read the bills, the program did
not. Keeping the two side by side is what turns "it read something" into
"it read the right thing".

Four of the fourteen bills are handwritten notes. Tesseract is a printed-text
engine, so those rows are expected to be empty; they are marked kind=handwritten
and left out of the printed-bill accuracy line.
"""

import csv
from decimal import Decimal
from pathlib import Path
import sys

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from expense.ocr import (
    find_amount,
    find_date,
    find_gst,
    guess_category,
    guess_vendor,
    provider,
    read_bill,
)

FOLDER = BASE_DIR / "mentor_bills"
ENGINE = provider()
OUT = BASE_DIR / "docs" / (
    "sample_bill_reads.csv" if ENGINE == "tesseract"
    else f"sample_bill_reads_{ENGINE}.csv"
)

# Ground truth, read from the images by eye. file -> (kind, date, amount, vendor, gst)
TRUTH = {
    "WhatsApp Image 2026-12-10 at 10.21.50 AM (1).jpeg":
        ("handwritten", "2026-11-05", "50", "Coffee & vada", ""),
    "WhatsApp Image 2026-12-10 at 10.21.50 AM (2).jpeg":
        ("handwritten", "2026-11-05", "140", "Water bottle & juices", ""),
    "WhatsApp Image 2026-12-10 at 10.21.50 AM (3).jpeg":
        ("handwritten", "2026-11-05", "160", "Juices & ice cream", ""),
    "WhatsApp Image 2026-12-10 at 10.21.50 AM (4).jpeg":
        ("printed", "2026-11-05", "1046.00", "Appathaa Samayall", "33ACBFA2575R1Z3"),
    "WhatsApp Image 2026-12-10 at 10.21.50 AM (5).jpeg":
        ("printed", "2026-11-01", "990.00", "Selvi Mess", "33AFWPP6776P2Z4"),
    "WhatsApp Image 2026-12-10 at 10.21.50 AM (6).jpeg":
        ("printed", "2026-11-03", "1166.00", "Kongu Mess", "33AAJFK6348L1ZY"),
    "WhatsApp Image 2026-12-10 at 10.21.50 AM (7).jpeg":
        ("printed", "2026-11-03", "20.00", "Kongu Fresh Mart", "33ABAFK9143K1Z8"),
    "WhatsApp Image 2026-12-10 at 10.21.50 AM.jpeg":
        ("printed", "2026-11-04", "2536.00", "Hotel Ashoka", "33AAACM6041L1ZL"),
    "WhatsApp Image 2026-12-10 at 10.21.51 AM (1).jpeg":
        ("printed", "2026-11-04", "1569.05", "IRCTC", "07AAAGM0289C1ZL"),
    "WhatsApp Image 2026-12-10 at 10.21.51 AM (2).jpeg":
        ("printed", "2026-11-03", "20.00", "Kongu Fresh Mart", "33ABAFK9143K1Z8"),
    "WhatsApp Image 2026-12-10 at 10.21.51 AM (3).jpeg":
        ("printed", "2026-11-04", "8741.00", "Madras Hotel", "33AAACM6041L1ZL"),
    "WhatsApp Image 2026-12-10 at 10.21.51 AM (4).jpeg":
        ("printed", "2026-11-04", "110.00", "Hotel Archana", ""),
    "WhatsApp Image 2026-12-10 at 10.21.51 AM.jpeg":
        ("handwritten", "2026-11-04", "100", "Auto fare, Hotel Ashoka to Egmore", ""),
    "WhatsApp Image 2026-12-10 at 10.21.52 AM.jpeg":
        ("printed", "2026-11-04", "824.00", "Burma Kadai", "33ABAPV3475F1Z0"),
}
for index, truth_name in enumerate(sorted(TRUTH), start=1):
    TRUTH.setdefault(f"bill_{index:02d}.jpeg", TRUTH[truth_name])
    TRUTH.setdefault(f"bill_{index:02d}.jpg", TRUTH[truth_name])

COLUMNS = [
    "file", "provider", "kind", "ocr_date", "ocr_amount", "ocr_vendor",
    "ocr_gst", "ocr_category", "true_date", "true_amount", "true_vendor",
    "true_gst",
]


def _same_amount(got, want):
    # 1046 and 1046.00 are the same amount, so compare as numbers
    try:
        return Decimal(str(got)) == Decimal(str(want))
    except Exception:
        return False


def main():
    if not FOLDER.is_dir():
        raise FileNotFoundError(f"Mentor bill folder not found: {FOLDER}")

    rows = []
    for path in sorted(FOLDER.iterdir()):
        if not path.is_file():
            continue
        name = path.name
        try:
            text = read_bill(str(path))
        except Exception as exc:  # unreadable file must not kill the run
            print(f"{name}: FAILED ({exc})")
            continue
        kind, t_date, t_amount, t_vendor, t_gst = TRUTH.get(
            name, ("", "", "", "", "")
        )
        rows.append({
            "file": name,
            "provider": ENGINE,
            "kind": kind,
            "ocr_date": find_date(text) or "",
            "ocr_amount": find_amount(text) or "",
            "ocr_vendor": guess_vendor(text) or "",
            "ocr_gst": find_gst(text) or "",
            "ocr_category": guess_category(text) or "",
            "true_date": t_date,
            "true_amount": t_amount,
            "true_vendor": t_vendor,
            "true_gst": t_gst,
        })
        vendor = rows[-1]["ocr_vendor"][:22].encode("ascii", "replace").decode()
        print(f"{len(rows):2}. {name[-22:]:22} | {kind:11} "
              f"| date={rows[-1]['ocr_date']!s:10} "
              f"| amt={rows[-1]['ocr_amount']!s:>9} "
              f"| gst={rows[-1]['ocr_gst']!s:15} "
              f"| {vendor}")

    with open(OUT, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    # Score only the printed bills: the handwritten ones are out of scope for
    # Tesseract by design, not failing extraction. Each field is scored on the
    # bills where that field exists at all (one printed bill carries no GSTIN).
    printed = [row for row in rows if row["kind"] == "printed"]
    fields = [
        ("date", "true_date",
         lambda row: str(row["ocr_date"]) == row["true_date"]),
        ("amount", "true_amount",
         lambda row: _same_amount(row["ocr_amount"], row["true_amount"])),
        ("gst", "true_gst",
         lambda row: row["ocr_gst"] == row["true_gst"]),
        ("vendor", "true_vendor",
         lambda row: row["ocr_vendor"].strip().lower()
                     == row["true_vendor"].strip().lower()),
    ]
    print(f"\nprinted bills: {len(printed)}  (engine: {ENGINE})")
    for field, truth_key, check in fields:
        applicable = [row for row in printed if row[truth_key]]
        if not applicable:
            print(f"  {field:7} n/a (no labeled examples)")
            continue
        correct = sum(1 for row in applicable if check(row))
        print(f"  {field:7} {correct}/{len(applicable)} "
              f"({100 * correct / len(applicable):.0f}%)")
    print(f"\n{len(rows)} bills -> {OUT}")


main()
