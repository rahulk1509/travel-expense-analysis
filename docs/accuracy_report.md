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
- A second, smaller sample of **14 real bills** from the mentor is measured
  separately in section 8. Ten are printed; four are handwritten notes.

Why this sample: it is the only fully labelled public set available. It tests
the extraction pipeline (OCR, date, amount, vendor), which is the same code that
runs on Indian hotel bills. Section 8 is the sample that reflects the real use
case.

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

> The vendor row measures the first-line rule that was in use on 4 December. It
> was replaced on 15 December with a line-scoring rule (section 8.5); the vendor
> figure has not been re-measured on SROIE because the dataset is no longer on
> this laptop. The date and amount rows are unaffected by that change.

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

Indian grouping is also handled: `1,04,600.00` is read as **104,600**, not
**1.04**. A comma becomes a decimal point only when exactly two digits follow it
and the number ends there; every other comma is a thousands separator and is
removed.

### 5.2 Date (36.7% → 100% in text mode)

Three problems, three fixes:

1. The old rule required a 4-digit year. Many receipts print `12/03/18`.
   Two-digit years are now accepted.
2. The old rule required the word `Date` on the line. Some receipts print a bare
   date. The new rule falls back to the first date in the text, and also accepts
   month names such as `04 JUN 2018`.
3. Check-in and check-out lines are skipped before any search, so a hotel
   check-in date is never mistaken for the bill date.

### 5.3 Vendor (first-line rule, 60.0% in text mode)

At the time of this measurement the vendor was the first non-empty line of the
text. It was measured but not changed: the first line is the letterhead on most
invoices, so the rule was kept simple on purpose. On SROIE receipts that line is
often a customer name or `TAX INVOICE`, which is the main reason this score is
low.

That rule was replaced on **15 December 2026** by the line-scoring rule measured
in section 8.5. The vendor row in section 4 predates the change; date and amount
are untouched by it.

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

- The SROIE sample is **Malaysian retail receipts**, not Indian hotel bills. It
  measures the rule engine, not the real use case; section 8 covers Indian bills.
- Only 30 receipts, so each mistake is worth 3.3 percentage points.
- GSTIN accuracy is **not** measurable on SROIE: those receipts carry Malaysian
  GST numbers, not 15-character Indian GSTINs.
- Vendor matching is exact after lowercasing, so `AEON CO. (M) BHD (126926-H)`
  counts as wrong against `AEON CO. (M) BHD` even though the shop is right.
- The real-bill sample in section 8 is 10 printed bills with one annotator. A
  single mistake is worth 10 percentage points, so the percentage is indicative,
  not statistically strong.

## 8. Real bills from the mentor (10 printed, 4 handwritten)

**Measured 10 December 2026** on the 14 bills supplied for the internship. The
ground truth was filled in by reading each bill by eye and is stored next to the
OCR values in `docs/sample_bill_reads.csv`.

Two runs are compared. "Before" is the extractor as it stood on 4 December;
"after" is the same extractor with the four fixes below. Handwritten bills are
excluded from the percentage: Tesseract is a printed-text engine, so no rule
change can read them (section 8.3).

| Field | Before | After | Notes |
|-------|--------|-------|-------|
| Date | 5/10 (50%) | **7/10 (70%)** | `04-Nov-2026` was not in the date formats |
| Amount | 2/10 (20%) | **8/10 (80%)** | label variants and unlabelled totals |
| GSTIN | 1/9 (11%) | **5/9 (56%)** | character confusion, supplier vs customer |
| Vendor | 0/10 (0%) | **1/10 (10%)** | line-scoring rule, 15 December: section 8.5 |

The GSTIN column has 9 instead of 10 because one printed bill (Hotel Archana)
carries no GSTIN at all.

### 8.1 The four fixes

1. **Hyphenated month dates.** `%d %b %Y` accepted `04 JUN 2018` but not
   `04-Nov-2026`, which is how Indian Railways prints its ticket date. Month
   names are now accepted with a hyphen, a slash or a space between the parts.
2. **Amount label variants.** `TOTAL RECEIVABLE` (hotel statements),
   `TOTAL FARE` (rail tickets) and `BILL TOTAL` are now treated as final
   amounts. `TOTAL REFUNDABLE` is explicitly ignored: on a hotel statement the
   refund is money going back, not the room charge.
3. **Unlabelled amounts.** When no word marks the total, the largest amount
   carrying paise is used. Requiring paise is what keeps phone numbers, PIN
   codes and PNRs out of the result.
4. **Decimal repair.** OCR writes `20.00` as `20,00` or `20. 00`. Both are
   repaired before matching, which alone fixed three bills.

### 8.2 GSTIN: supplier versus customer

Hotel invoices print the guest's company GSTIN in the "Bill To" block as well
as the hotel's own GSTIN. The old rule returned the first valid number, so
Madras Hotel was stored with **Leap Green's own GSTIN** (`33AAHCD6972G1ZI`)
instead of the hotel's (`33AAACM6041L1ZL`). That would have poisoned the
duplicate check, which compares GSTINs.

The rule now prefers a number that sits beside a `GSTIN` / `GST No.` label and
takes the last such number: suppliers print their own after the customer block.
Fixed-position character confusion (`O`/`0`, `I`/`1`, `S`/`5`, `B`/`8`,
`Z`/`2`) is corrected before the 15-character format check.

### 8.3 Handwritten bills are out of scope by policy

Four of the fourteen bills are handwritten slips: coffee and vada (₹50), water
and juices (₹140), juices and ice cream (₹160), and an auto fare (₹100). All
four returned no text, because Tesseract does not read handwriting.

The travel policy covers this case: *"Small charges like auto fare, tips and
porter charges do not need receipts."* These are entered manually, with the
`no_receipt_needed` option so the claim is not flagged "unclear". OCR is not
the right tool, and the policy says a receipt is not required.

### 8.4 Current printed-bill failures (21 December 2026)

| Bill | Field | What happened |
|------|-------|---------------|
| IRCTC | date | OCR returned 3 November instead of 4 November. |
| Kongu Fresh Mart (second) | date, amount | OCR returned 9 November and ₹1 instead of 3 November and ₹20. |
| Madras Hotel | date | OCR returned 3 November instead of the bill date, 4 November. |
| Hotel Archana | date | The bill date was not detected. |
| Burma Kadai | amount | OCR returned ₹749 instead of ₹824. |
| Appathaa, Kongu Mess, Kongu Fresh Mart (first), Burma Kadai | GSTIN | The format/checksum validation rejected the misread or incomplete value. |

These are the failures in the latest `sample_bill_reads.csv`. EXIF orientation,
grayscale/upscale/CLAHE preprocessing, PDF text extraction, and advisory
heuristics are now implemented. On this 10-bill printed sample, preprocessing
did not change aggregate scores: date 7/10, amount 8/10, GSTIN 5/9, vendor
1/10. More labelled examples are needed before claiming an accuracy gain.

### 8.5 Vendor: 1/10 exact, and why it stays a suggestion

The first-line rule scored 0/10 on these bills. On a photographed letterhead the
first OCR line is often a logo fragment: `a` above the Ashoka logo, `MESS*` for
Selvi Mess, `Booked from` for the IRCTC ticket.

On 15 December that rule was replaced with a line-scoring rule. A line is a
candidate only if it carries at least three letters, is mostly letters rather
than digits, and is neither a document title (`Statement of Bills`,
`TAX INVOICE`) nor an identifier line (`CIN`, `GST No.`, `SINo.`). A line naming a
kind of business (`HOTEL`, `MESS`, `MART`, `CAFE`…) beats an earlier line without
one.

Measured on the same ten printed bills: 0/10 exact → **1/10 exact**
(`KONGU FRESH MART`). Three more are close: `MADRAS HOTEL /[sHok-A PRIVATE LTD.`
contains the right name, `BURMA KADAL` is one letter from `Burma Kadai`, and
`MESS*` is part of `Selvi Mess`.

The remaining misses are OCR limits, not rule limits. On the Hotel Ashoka bill the
logo runs off the left edge of the photo and Tesseract reads `Ashoka` as `Broka`,
so no line-scoring rule can recover the name.

The vendor therefore stays what the form treats it as: a suggestion the employee
corrects, never something the policy decision depends on.

## 9. A second engine: PaddleOCR

Tesseract is a printed-text engine and misses handwriting entirely, so a second
local engine was tried: PaddleOCR, which runs offline like Tesseract and needs no
account or key (`OCR_PROVIDER=paddle`, adapter in `expense/ocr_paddle.py`).

Getting it to run on this laptop needed three environment flags, because
PaddlePaddle 3.3.1 crashes on CPU-only Windows in its oneDNN path
(`ConvertPirAttribute2RuntimeAttribute not support`): `FLAGS_enable_pir_api=0`,
`FLAGS_use_mkldnn=0`, `PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True`, and
`enable_mkldnn=False` on the engine.

Spot checks looked promising: the printed Selvi Mess bill returned the correct
date, amount and GSTIN, and the handwritten coffee-and-vada slip returned `50`
and the words `Coffee vada` — the first time any engine read a handwritten
amount.

Speed is the problem. The same printed photo that Tesseract reads in about
1–2 seconds (5.6 s including Python startup) took **206 s** with PaddleOCR, a
factor of roughly 40. A full 14-bill scan was still running after 50 minutes and
was stopped. At three minutes per bill, an HR reviewer cannot use it in a queue.

Decision: **Tesseract stays the default.** PaddleOCR remains available as an
opt-in engine for handwritten slips on better hardware, and none of the accuracy
percentages in this report come from it. Before judging its accuracy, retry with
the mobile detection/recognition models (`PP-OCRv6_mobile_*`) or a GPU; the
medium models are simply too heavy for this CPU.

## 10. Limitations and next steps

Done since the first draft:

- Real Indian bills were obtained and labelled (section 8).
- The date, amount and GSTIN rules were improved, and each change is measured
  before and after.
- Handwritten small charges were handled the way the policy handles them:
  manual entry, no receipt flag.

Still open:

1. **More printed bills.** Ten is enough to guide work, not enough to quote a
   confident percentage. Twenty or thirty would be better.
2. **Vendor extraction.** Done for the first pass: the first-line rule was
   replaced with the line-scoring rule and measured (section 8.5, 1/10 exact).
   The next gain needs better OCR on logos, not another rule.
3. **Handwriting**, only if the mentor asks for it: Azure Document Intelligence
   `prebuilt-read`, measured against ₹50 / ₹140 / ₹160 / ₹100. It sends bill
   images to a cloud service, which is a data-handling decision for HR.

Implemented since the previous report: EXIF/OpenCV preprocessing, selectable
PDF text extraction before OCR, and blur/PDF metadata checks stored as
advisory-only notes. The current sample shows no aggregate accuracy gain from
preprocessing.
