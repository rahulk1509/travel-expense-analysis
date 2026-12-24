# OCR Accuracy Report

**Project:** Travel Expense Analysis  
**Author:** Rahul K  
**Updated:** 23 December 2026

## Summary

By default the app uses Tesseract to suggest:

- Bill date
- Final amount
- Vendor name
- GSTIN
- Expense category

OCR output is a suggestion. Employees and HR should check each value against
the original bill.

## Sample

The evaluation set contains 14 bills: 10 printed receipts and 4 handwritten
slips. Ground-truth values are stored in `docs/sample_bill_reads.csv` and are
compared by `scripts/scan_bills.py`.

The four handwritten slips are excluded from the percentages because Tesseract
is a printed-text engine.

## Results on printed bills

The 10 printed bills were run through the image pipeline in `scripts/scan_bills.py`:

| Field | Correct | Percentage |
|---|---:|---:|
| Date | 7/10 | 70% |
| Amount | 8/10 | 80% |
| GSTIN | 5/9 | 56% |
| Vendor | 1/10 | 10% |

Notes:

- One printed bill has no GSTIN, so the GSTIN sample has 9 applicable bills.
- Vendor matching is exact, so small OCR differences count as misses.
- The sample is small and manually labelled; treat these figures as indicative.

## SROIE public receipts

`scripts/accuracy.py` also evaluates 30 Malaysian SROIE receipts. Its default
`USE_TEXT = True` mode reads supplied receipt text and measures field
extraction only. The image + OCR column runs the full pipeline.

| Field | Text mode | Image + OCR |
|---|---:|---:|
| Date | 30/30 (100%) | 26/30 (87%) |
| Amount | 28/30 (93%) | 15/30 (50%) |
| Vendor | 18/30 (60%) | 6/30 (20%) |

The vendor rule changed after this run, so the vendor figure is historical.

## Processing steps

- **Images:** EXIF rotation, grayscale, upscaling up to 2x toward 1600 px,
  CLAHE contrast enhancement, Tesseract OCR.
- **PDFs:** selectable text is used when present; image-only pages are rendered
  and OCR'd; at most 10 pages.
- **Dates:** slash, hyphen, dot, and space separators; month names; two-digit
  years; check-in, check-out, arrival, and departure lines skipped.
- **Amounts:** strong total labels first, then total, subtotal, largest paise
  figure, and a lone plain integer; ignores subtotal and tax labels; repairs
  OCR decimal errors and Indian comma grouping.
- **GSTIN:** 15-character format check, OCR confusion correction by position,
  and base-36 checksum validation.
- **Categories:** keyword scoring, returned only on a unique top score.

## Known limitations

- Dates and amounts still fail on some printed bills with glare, folds, or
  layout problems.
- GSTIN is sometimes incomplete or misread.
- Vendor names on letterheads are often wrong.
- Handwritten slips are not reliably read.
- Blur and metadata advisories are hints only, not proof of alteration.

## PaddleOCR comparison

PaddleOCR was tested as an optional engine (`OCR_PROVIDER=paddle`):

- Tesseract: roughly 1-2 seconds per printed photo
- PaddleOCR: roughly 206 seconds for one photo
- PaddleOCR read one handwritten amount in a spot check

PaddleOCR remains optional because of its speed; Tesseract is the default.
