# OCR Accuracy Report

**Project:** Travel Expense Bill Analysis
**Author:** Rahul (intern, Leapgreen Energy)
**Date:** 4 December 2026

## 1. Purpose

The app reads a travel bill image and fills in the date, amount, vendor name and
GSTIN automatically. This report measures how often that extraction is correct,
before and after improving the rules.

## 2. Sample

- **30 scanned receipts** from the SROIE dataset (ICDAR 2019).
- SROIE receipts are **Malaysian retail receipts**, not Indian hotel bills.
- Each receipt has a ground-truth row (company, date, total) in
  `ground_truth.csv`, so every extracted value can be checked automatically.
- The 25 real Indian GST invoices available locally have **no ground truth**, so
  they are not scored in this report.

Why this sample: it is the only labelled set available. It tests the extraction
pipeline (OCR, date, amount, vendor), which is the same code that will run on
Indian hotel bills. It cannot prove accuracy on Indian hotel bills.

## 3. Method

Every receipt is processed twice by `scripts/accuracy.py`:

| Mode | Input | What it tests |
|------|-------|---------------|
| Text | the dataset's correct text file | the extraction rules only |
| Image | the scanned image through Tesseract | OCR and the extraction rules together |

Comparing the two modes separates a rule bug from an OCR problem:

- text mode low, image mode low → the rules are wrong
- text mode high, image mode low → OCR is wrong

For each receipt the script compares the extracted date, amount and vendor with
the ground truth and prints correct / total / percentage, plus the first five
failures per field.

## 4. Results

| Field | Text, before fix | Text, after fix | Image, after fix |
|-------|------------------|-----------------|------------------|
| Date | 11/30 (36.7%) | 30/30 (100.0%) | 26/30 (86.7%) |
| Amount | 2/30 (6.7%) | 28/30 (93.3%) | 15/30 (50.0%) |
| Vendor | 18/30 (60.0%) | 18/30 (60.0%) | 6/30 (20.0%) |

Full output is saved by the script in `scripts/accuracy_text.txt` and
`scripts/accuracy_image.txt`.

## 5. What was fixed

### 5.1 Amount (6.7% → 93.3% in text mode)

The old rule only accepted a number on the **same line** as the word `TOTAL`.
Many receipts print the total on the **next line**:

```
TOTAL
77.20
```

The new rule reads the amount from the label line **or the next three lines**,
and ranks the labels:

- `GRAND TOTAL`, `NETT TOTAL`, `TOTAL INCLUSIVE`, `AMOUNT PAYABLE` win over a
  plain `TOTAL`
- `SUB TOTAL`, `TOTAL GST`, `TOTAL QUANTITY`, `TOTAL SAVING` are ignored
- if a receipt only shows a subtotal, that subtotal is used as a last resort
- `RM` and tax rates such as `6%` are removed first, so they are never read as
  money

Example that now works: `NETT TOTAL: RM7.70` is chosen instead of
`TOTAL AMOUNT: RM7.72`.

### 5.2 Date (36.7% → 100% in text mode)

Three problems, three fixes:

1. The old rule required a 4-digit year. Many receipts print `12/03/18`.
   Two-digit years are now accepted.
2. The old rule required the word `Date` on the line. Some receipts print a bare
   date. The new rule falls back to the first date in the text, and also accepts
   month names such as `04 JUN 2018`.
3. Check-in and check-out lines are skipped before any search, so a hotel
   check-in date is never mistaken for the bill date.

### 5.3 Vendor (unchanged, 60.0% in text mode)

The vendor is still the first non-empty line of the text. It was measured but not
changed: the first line is the letterhead on most invoices, so the rule is kept
simple on purpose. On SROIE receipts the first line is often a customer name or
`TAX INVOICE`, which is the main reason this score is low. Whether the first line
is the hotel name on Indian hotel bills is **not yet measured**.

## 6. Remaining failures

### Text mode: 2 of 30 amounts

- `bill_12.jpg` - expected 4.25, got 8. The total is printed in a column with no
  label beside it, and the quantity 8 was closer to the word `TOTAL`.
- `bill_21.jpg` - expected 110.00, got nothing. The amount is printed **above**
  the word `TOTAL`, with no number near the label.

Both need layout or position logic, not a better regex. This is the known limit
of a line-based extractor.

### Image mode: 15 of 30 amounts, 4 of 30 dates, 24 of 30 vendors

- **Dropped decimal points.** Tesseract sometimes reads `9.00` as `900` and
  `9.60` as `960`, so the amount is 100 times too large. Example:
  `bill_01.jpg` expected 9.00, got 900.
- **Unreadable dates.** On four receipts the OCR text contained no usable date at
  all (`bill_14`, `bill_17`, `bill_20`, `bill_29`).
- **Vendor noise.** The first line is frequently misread, e.g.
  `three stooges` became `hree stooges`, or the first line is `TAX INVOICE`
  instead of the shop name.

These are OCR quality problems. They are not fixed by changing the rules.

## 7. Limitations

- The sample is **Malaysian retail receipts**, not Indian hotel bills. Accuracy
  on the real use case is **not measured yet**.
- Only 30 receipts, so each mistake is worth 3.3 percentage points.
- The 25 Indian GST invoices on hand have no ground truth and are therefore
  excluded. They are also B2B supplier invoices, not hotel bills.
- GSTIN accuracy is **not** measured here: SROIE receipts carry Malaysian GST
  numbers, not 15-character Indian GSTINs.
- Vendor matching is exact after lowercasing, so `AEON CO. (M) BHD (126926-H)`
  counts as wrong against `AEON CO. (M) BHD` even though the shop is right.

## 8. Next steps

1. Get 10-15 real Indian hotel bills from HR and label date, amount, vendor and
   GSTIN by hand.
2. Run the same script on them and add a third results table. This is the number
   that matters for the project.
3. Try one OCR improvement on the decimal-point problem (for example, a higher
   `--psm` setting or a binarisation step with OpenCV) and record the before and
   after scores.
4. Leave vendor extraction as a suggestion that the employee can correct in the
   form, instead of claiming it is accurate.
