# Project Progress Report

**Project:** Travel Expense Analysis  
**Reporting date:** 21 December 2026

## Weekly milestone checkpoints

These are implementation checkpoints from the repository history, not time
sheet entries.

| Checkpoint | Work completed |
|---|---|
| Week of 10 Dec | Added policy checks and safety constraints for money, uploads, missing policy limits, and reset behavior; established the first OCR accuracy baseline. |
| Week of 15 Dec | Added claim detail and bill thumbnails, replaced first-line vendor extraction with line scoring, and kept mentor-provided bill images local and out of Git. |
| Week of 16 Dec | Implemented HR-only login and review access, public multi-bill claim submission, private employee follow-up links, review comments, and query/edit return to the queue. |
| Week of 21 Dec | Added PDF selectable-text extraction, EXIF/OpenCV preprocessing, GSTIN checksum validation, advisory-only quality/metadata checks, cross-employee exact-file checks, bill previews, search, CSV export, and submission guides. |

## OCR engine benchmark

The timing below is the previously measured local CPU comparison documented in
`accuracy_report.md`: a printed bill took about 5.6 seconds with Tesseract
including Python startup and 206 seconds with PaddleOCR, roughly 40 times
slower. A handwritten slip was unreadable to Tesseract but PaddleOCR read the
amount in a spot check. The full 14-bill PaddleOCR scan exceeded 50 minutes and
was stopped. Tesseract remains the default; PaddleOCR is optional and its
accuracy was not used for the reported percentages.

## Current labelled-bill result

The 14 locally available mentor bills were rescanned on 21 December 2026 with
the current Tesseract pipeline. Four handwritten bills are excluded from
printed-bill scoring. Results are unchanged in aggregate from the prior
measurement:

| Field | Correct | Notes |
|---|---:|---|
| Date | 7/10 (70%) | Four printed bills had a wrong or missing date. |
| Amount | 8/10 (80%) | The second Kongu Fresh Mart and Burma Kadai amounts were wrong. |
| GSTIN | 5/9 (56%) | The sample contains nine printed bills with GSTIN ground truth. |
| Vendor | 1/10 (10%) | Exact matching is strict; the OCR vendor remains a suggestion. |

The generated per-bill values are in `sample_bill_reads.csv`. This small,
single-annotator sample is indicative only and is not a production accuracy
claim.

## Validation and remaining release work

The automated Django suite passes **186 tests**, covering end-to-end workflow,
OCR, policy, and access behavior. Production deployment is not yet cleared:
the deployment checklist still needs environment-specific secret, HTTPS,
HSTS, secure-cookie, host, and email configuration. SQLite is appropriate for
the local demo, not concurrent production writes. A production database,
backup plan, and secure delivery channel for follow-up links remain deployment
decisions.
