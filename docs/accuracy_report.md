# OCR Accuracy Report

**Project:** Travel Expense Bill Analysis
**Author:** Rahul K
**Updated:** 21 December 2026

## Summary

The app uses Tesseract by default to extract:

- Bill date
- Final amount
- Vendor name
- GSTIN
- Expense category

OCR is a suggestion only. The employee or HR should confirm values against
the original bill.

## Test samples

### Public SROIE sample

There are 30 Malaysian retail receipts in the public SROIE sample.

This sample tests OCR and parsing rules, but it is not representative of
Indian hotel or travel bills.

### Mentor sample

There are 14 bills supplied by the mentor:

- 10 printed bills
- 4 handwritten slips

Ground-truth values are stored in `sample_bill_reads.csv`.

## Current results

The current Tesseract pipeline was tested on the 10 printed mentor bills.

| Field | Correct | Percentage |
|---|---:|---:|
| Date | 7/10 | 70% |
| Amount | 8/10 | 80% |
| GSTIN | 5/9 | 56% |
| Vendor | 1/10 | 10% |

Notes:

- The GSTIN sample has nine applicable bills because one printed bill has no
  GSTIN.
- Handwritten bills are not included in these percentages.
- Vendor matching is exact, so small OCR differences count as a miss.

## Public receipt test results

For the 30 Malaysian SROIE receipts, the extraction rules reached:

| Field | Text mode | Image + OCR |
|---|---:|---:|
| Date | 30/30 (100%) | 26/30 (87%) |
| Amount | 28/30 (93%) | 15/30 (50%) |
| Vendor | 18/30 (60%) | 6/30 (20%) |

The vendor rule changed after this measurement, so the vendor score is only
historical.

## Improvements implemented

### Date parsing

- Accepts slash, hyphen, and dot separators
- Accepts month names
- Accepts two-digit years
- Ignores check-in and departure dates

### Amount parsing

- Reads labels such as Grand Total and Amount Payable
- Ignores subtotal and tax labels
- Repairs OCR decimal-point errors
- Handles Indian comma grouping

### GSTIN validation

- Requires 15 characters
- Checks fixed character positions
- Applies the base-36 mod-36 checksum
- Rejects invalid checksum values

### Image processing

- EXIF rotation
- Grayscale conversion
- Upscaling
- CLAHE contrast enhancement

### PDF processing

- Extracts selectable text first
- Uses Tesseract on scanned PDF pages
- Processes at most ten pages

## Current limitations

The latest 14-bill scan still has:

- Missing or wrong dates on several printed bills
- Wrong amount reads caused by glare or OCR layout errors
- Incomplete or misread GSTIN values
- Poor vendor names on letterheads
- No reliable handwritten-date or vendor extraction

Document blur and metadata checks are advisory only. They do not prove a
document was altered or decide a claim outcome.

## PaddleOCR comparison

PaddleOCR was tested as an optional engine.

Observed comparison:

- Tesseract: about 1–2 seconds per printed photo
- PaddleOCR: about 206 seconds for one printed photo
- PaddleOCR read one handwritten amount in a spot check

PaddleOCR remained too slow for the normal HR queue on this laptop.
Tesseract stays the default.
