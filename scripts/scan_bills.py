"""Read a folder of bill images and write what the OCR extracted.

    .\\venv\\Scripts\\python manage.py shell -c "exec(open('scripts/scan_bills.py').read())"

The folder is set below. Output goes to docs/sample_bill_reads.csv, with empty
"true_*" columns: those are filled by looking at the bill, not by the program.
Keeping the two side by side is what turns "it read something" into "it read
the right thing".
"""

import csv
import os

from expense.ocr import (
    find_amount,
    find_date,
    find_gst,
    guess_category,
    guess_vendor,
    read_bill,
)

FOLDER = r"C:\Users\Lil_r\Downloads\sample_bills"
OUT = os.path.join("docs", "sample_bill_reads.csv")

COLUMNS = [
    "file", "ocr_date", "ocr_amount", "ocr_vendor", "ocr_gst", "ocr_category",
    "true_date", "true_amount", "true_vendor", "true_gst",
]


def main():
    rows = []
    for name in sorted(os.listdir(FOLDER)):
        path = os.path.join(FOLDER, name)
        if not os.path.isfile(path):
            continue
        try:
            text = read_bill(path)
        except Exception as exc:  # unreadable file must not kill the run
            print(f"{name}: FAILED ({exc})")
            continue
        rows.append({
            "file": name,
            "ocr_date": find_date(text) or "",
            "ocr_amount": find_amount(text) or "",
            "ocr_vendor": guess_vendor(text) or "",
            "ocr_gst": find_gst(text) or "",
            "ocr_category": guess_category(text) or "",
            "true_date": "", "true_amount": "", "true_vendor": "", "true_gst": "",
        })
        print(f"{len(rows):2}. {name[:44]:44} | date={rows[-1]['ocr_date']!s:10} "
              f"| amt={rows[-1]['ocr_amount']!s:>9} | gst={rows[-1]['ocr_gst']!s:15} "
              f"| cat={rows[-1]['ocr_category']!s:10} | {rows[-1]['ocr_vendor'][:24]}")

    with open(OUT, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"\n{len(rows)} bills -> {OUT}")


main()
