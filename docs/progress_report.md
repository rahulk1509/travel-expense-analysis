# Project Progress Report

**Project:** Travel Expense Analysis  
**Reporting date:** 22 December 2026

## Milestones

| Period | Work completed |
|---|---|
| 10 December | Policy checks, data safety, and the first OCR accuracy baseline |
| 15 December | Bill thumbnails, claim detail pages, and improved vendor extraction |
| 16 December | HR login, public submission, private links, review comments, and query workflow |
| 21–22 December | PDF text extraction, image preprocessing, GSTIN checks, advisory checks, search, CSV, screenshots, and empty-demo setup |

## Features completed

- Employee trip and multi-bill submission
- Tesseract OCR
- Optional PaddleOCR adapter
- PDF text extraction and image preprocessing
- GSTIN format and checksum validation
- Policy checks and flags
- Cross-employee exact duplicate detection
- Private follow-up links
- HR regenerate-link action
- Query and reject comments
- Bill previews
- Claim search
- CSV export
- Demo and reset scripts
- HR guide and technical documentation

## OCR benchmark

The current Tesseract scan of 14 mentor bills produced the following results:

- 10 printed bills
- 4 handwritten bills
- 7/10 date results correct
- 8/10 amount results correct
- 5/9 GSTIN results correct
- 1/10 vendor names exact

Handwritten bills are outside the printed-bill percentages. These results are
based on a small, one-annotator sample and should not be presented as
production accuracy.

PaddleOCR was tested but was too slow on this laptop. Tesseract remains the
default.

Full details are in [accuracy_report.md](accuracy_report.md).

## Validation

As of 22 December 2026:

- The last full Django suite passed **188 tests**; two demo seed/reset
  integration tests added afterwards also pass
- Django system check passes
- Migration check finds no missing migrations
- Demo reseed and reset behavior is covered by tests
- Temporary demo data was cleared
- Four HR guide screenshots were added
- A timed walkthrough for creating a claim live is ready; no sample claims or bills are seeded
- Git changes were committed in logical commits

## Remaining deployment work

The mentor-requested software features are complete. Deployment is separate
work and is not implemented:

- Choose a hosting platform
- Configure HTTPS
- Set production environment secrets
- Configure trusted hosts
- Configure secure cookies and HSTS
- Move to PostgreSQL for concurrent production use
- Configure backups
- Configure secure bill storage
- Choose a follow-up-link delivery method
- Add monitoring and logging
