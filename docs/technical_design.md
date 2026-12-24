# Technical Design

## Overview

Travel Expense Analysis is a server-rendered Django application using SQLite
and local file storage. The browser submits forms and bill files; Django stores
the files, runs local OCR, validates values, creates policy flags, and renders
pages for employees and HR.

Main components:

| Component | Location |
|---|---|
| Data models | `expense/models.py` |
| Views and workflow | `expense/views.py` |
| Forms and validation | `expense/forms.py` |
| Policy checks | `expense/checks.py` |
| OCR and parsing | `expense/ocr.py`, `expense/ocr_paddle.py` |
| Optional LLM extraction | `expense/llm_extract.py` |
| Roles and access | `expense/models.py` (`Profile`, `role_for`), `expense/views.py` decorators |
| Admin | `expense/admin.py` |
| Templates and CSS | `expense/templates/`, `expense/static/expense/` |

## Data model

```text
User 1--1 Profile (role: employee | hr)
User 1--0..1 Employee (employee_code, name, phone, email, department, grade)
Employee 1--* Trip (source, city, start_date, end_date, advance_amount, status)
Trip 1--* Claim (status, hr_comment, submitted_on)
Claim 1--* Bill (file, bill_date, amount, tax_amount, vendor_name, gst_number,
                 category, nights, ocr_* fields, file_sha256, document_advisories)
Claim 1--* Flag (flag_type, reason, optional bill)
Claim 1--* ClaimReview (reviewer, previous_status, new_status, comment, created_at)
CityTier (city, tier A/B/C)
PolicyLimit (level 1-7, city_tier, category accommodation/boarding, limit_per_day)
```

Core records use `PROTECT` foreign keys. Database `CheckConstraint`s enforce
valid grades, non-negative money values within the decimal column range,
`end_date >= start_date`, valid policy levels, and unique policy limits per
(level, tier, category).

`Profile.role` decides the workflow role. A superuser without a profile is
treated as HR so `createsuperuser` works.

## Claim lifecycle

1. **Account request.** `EmployeeRegistrationForm` creates an inactive `User`,
   an `Employee`, and an employee `Profile` in one transaction.
2. **Approval.** HR approves the account from `/hr/employees/` or through the
   admin action "Approve selected employee accounts", which sets
   `user.is_active = True`.
3. **Sign in.** Employees use `/employee/login/` (username or employee code);
   HR uses `/login/`. Role checks reject the wrong account type.
4. **Claim creation.** `claim_create` uses `request.user.employee`, never
   identity fields from POST data. The trip and claim are saved atomically,
   each uploaded bill is stored with `ocr_status = PENDING` and a SHA-256 file
   hash, and the browser is redirected to the claim page.
5. **OCR and checks.** If any bill is pending, the claim page posts to
   `employee_claim_analyze` and polls until done. The endpoint claims pending
   bills (`PROCESSING` with a 15-minute stale reset), calls `fill_from_ocr`,
   then runs `check_claim`, `sync_claim_status`, and marks bills `COMPLETE`.
6. **HR review.** HR opens the claim, sees bills, flags, settlement, and
   history, and submits an allowed decision (`approved`, `rejected`, `query`).
   Comment is required for query and reject. Each decision writes a
   `ClaimReview` row.
7. **Follow-up.** Employees view their own claims only. They can add or edit
   bills while a claim is not approved or rejected. Saving re-runs checks and
   uses `sync_claim_status(force=True)` so a queried claim returns to
   `SUBMITTED` or `FLAGGED`.

## OCR pipeline

### Reading bills

- **Images:** apply EXIF orientation, convert to RGB/grayscale, upscale toward
  a 1600 px longest side (at most 2x), apply CLAHE contrast enhancement, and
  pass to Tesseract. The executable comes from `TESSERACT_CMD`, `PATH`, or the
  default command name.
- **PDFs:** use `pypdfium2`. Pages with selectable text use it; image-only pages
  are rendered at scale 2 and OCR'd. At most 10 pages are read.
- **PaddleOCR:** selected with `OCR_PROVIDER=paddle`; any failure falls back to
  Tesseract. Tesseract is the default.

### Field extraction

All parsing in `expense/ocr.py` is deterministic regex and heuristics:

- `find_date`: day-first dates and month names; skips check-in, check-out,
  arrival, and departure lines; prefers lines labelled Date.
- `find_amount`: strips tax rates and currency prefixes, repairs OCR decimal
  separators, then prefers strong total labels, then total, then subtotal, then
  the largest paise figure, then a lone plain integer (handwritten slips).
- `find_gst`: finds 15-character GSTIN candidates, corrects common OCR letter
  and digit confusions by position, validates the base-36 checksum, and prefers
  a labelled GSTIN (last one on the bill).
- `guess_vendor`: prefers name-like lines containing a business word, then the
  first name-like line, then the first line.
- `guess_category`: keyword scores; returns a category only on a unique top
  score.

`fill_from_ocr` fills only empty bill fields, stores which fields came from OCR
in `ocr_suggested_fields`, and marks unreadable bills with `ocr_failed`.

`document_advisories` checks for editing software in metadata, differing PDF
creation/modification dates, and low Laplacian variance (blur). These are
advisory only and never block a claim.

### Optional LLM extraction

Disabled unless `LLM_EXTRACTION=1` and `OPENROUTER_API_KEY` are set. It sends
OCR text, not images, and only fills fields still empty after local parsing.
Invalid or failed responses are ignored.

## Policy checks

`expense/checks.py` rebuilds all flags for a claim on every run.

- **Limits.** `hotel` maps to accommodation, `food` to boarding. Travel and
  local transport have no per-day limit in this app.
- **Accommodation.** Room charge is `max(amount - tax_amount, 0)`, divided by
  `bill.nights or 1`; flagged `over_limit` above the configured limit.
- **Boarding.** Food bills with dates are summed by bill date; flagged
  `over_limit` above the daily limit.
- **Dates.** A bill dated outside the trip is `out_of_dates`.
- **Unclear.** Missing category, missing date (unless exempted for local
  transport with no receipt needed), missing amount, or a file whose current
  SHA-256 no longer matches the stored hash.
- **Duplicates.** Same employee + date + amount + GSTIN on an earlier bill, or
  the same file SHA-256 as an earlier bill anywhere.
- **Missing policy.** Missing level, missing limit row, or a blank limit
  ("reasonable actuals") raises `policy_missing`. It is not counted in
  `DECISION_FLAG_TYPES` and does not set a claim to Flagged.

`sync_claim_status` sets Flagged when any decision flag exists, otherwise
Submitted. Without `force=True` it only updates claims already in Submitted or
Flagged. `claim_settlement` returns bills total, trip advance, and balance.

## Access and security

- HR views require an HR profile; employee views require an employee profile
  linked to the signed-in user. Employee queries are scoped to
  `trip__employee__user=request.user`.
- Bill files are served through views with an explicit extension-to-content-type
  map, `X-Content-Type-Options: nosniff`, and private cache headers
  (`no-store`, `no-referrer`, `noindex`).
- Uploads are limited to JPG, JPEG, PNG, WebP, or PDF, up to 10 MB. PDFs must
  start with `%PDF-` and open with at least one page.
- CSRF protection is enabled. `LocalNullOriginCsrfViewMiddleware` allows
  `Origin: null` only in DEBUG for local hostnames with a matching referer;
  the CSRF token is still required.
- CSV exports prefix text cells starting with `=`, `+`, `-`, `@`, tab, or CR
  with an apostrophe to prevent spreadsheet formula injection.
- Admin users can edit policy limits and city tiers; trips, claims, bills,
  flags, and reviews are read-only in admin.
- Non-debug settings enable SSL redirect, secure cookies, HSTS, and nosniff.

## Current limitations

- SQLite and local file storage suit a single-machine demo; there is no
  production deployment configuration (HTTPS hosting, PostgreSQL, backups,
  monitoring).
- Policy coverage is partial (see README).
- Employee grade is chosen at registration and approved by HR; HR does not
  edit the grade on the approval page.
