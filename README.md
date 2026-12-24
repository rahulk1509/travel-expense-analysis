# Travel Expense Analysis

A Django web application for submitting, checking, and reviewing employee
travel expense claims. Built for Leap Green Energy as an internship project.

## How it works

1. An employee requests an account and signs in after HR approves it.
2. The employee enters trip details and uploads bill photos or PDFs.
3. Tesseract OCR runs locally and suggests bill date, amount, vendor, GSTIN,
   and category. OCR results are suggestions; employees and HR verify them.
4. Policy checks compare bills with configured limits and flag out-of-date
   bills, duplicates, and missing details.
5. HR reviews the claim, bills, and flags, then approves, rejects, or queries it.
6. The employee signs in to see the decision, correct bills, or add bills.
   Saving a change re-runs the checks and returns the claim to HR's queue.

## Roles

| Role | What they can do |
|---|---|
| Employee | Request an account, sign in after HR approval, submit claims, and add or correct bills on their own claims |
| HR | Approve employee accounts, review and search claims, decide claims, export CSV, and edit policy limits in Django admin |

Employees request an account at `/employee/register/`. The account is inactive
until HR approves it on the **Employees** page. The employee's name,
department, and ID then come from the saved profile and cannot be changed on
the claim form.

## Features

- Multiple bill uploads per claim (JPG, PNG, WebP, PDF, up to 10 MB each)
- Local Tesseract OCR with EXIF rotation, upscaling, CLAHE contrast, and PDF
  text extraction
- Optional PaddleOCR engine (`OCR_PROVIDER=paddle`), with fallback to Tesseract
- GSTIN format and checksum validation
- Policy checks: hotel limit per night, food limit per day, trip dates,
  duplicate bills, missing details, missing policy configuration
- OCR suggestion markers so filled-in values are easy to spot
- Exact duplicate detection by file hash across all claims
- HR claim search, status filters, and CSV export
- Decision history with comment required for query or reject
- Advisory-only blur and document-metadata warnings

## Setup

### 1. Python environment

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2. Tesseract OCR

Install Tesseract for Windows. If it is not on `PATH`, set:

```powershell
$env:TESSERACT_CMD="C:\Program Files\Tesseract-OCR\tesseract.exe"
```

### 3. Database and accounts

```powershell
.\venv\Scripts\python.exe manage.py migrate
.\venv\Scripts\python.exe manage.py shell -c "exec(open(r'scripts/setup_roles.py', encoding='utf-8').read())"
.\venv\Scripts\python.exe manage.py shell -c "exec(open(r'scripts/seed_policy.py', encoding='utf-8').read())"
.\venv\Scripts\python.exe manage.py changepassword hr_demo
```

`setup_roles.py` creates an `hr_demo` HR login with no password until you set
one. `seed_policy.py` loads city tiers and policy limits.

### 4. Run

```powershell
.\venv\Scripts\python.exe manage.py runserver 8000
```

- Employee sign in: <http://127.0.0.1:8000/employee/login/>
- HR login: <http://127.0.0.1:8000/login/>

To clear claims, bills, trips, and employees before a demo:

```powershell
.\venv\Scripts\python.exe manage.py shell -c "exec(open(r'scripts/reset_data.py', encoding='utf-8').read())"
```

This also deletes uploaded bill files. Policy limits and HR accounts are kept.

## Pages

| URL | Purpose |
|---|---|
| `/employee/login/` | Employee sign in |
| `/employee/register/` | Request an employee account |
| `/employee/claims/` | Signed-in employee's claims |
| `/employee/claims/<id>/` | Claim detail for the signed-in employee |
| `/claims/new/` | Submit a claim |
| `/login/` | HR login |
| `/` | Clears the session and redirects to HR login |
| `/hr/` | HR dashboard |
| `/hr/employees/` | Approve employee accounts |
| `/claims/` | HR claim queue |
| `/claims/<id>/` | Claim detail and decision form |
| `/reports/claims.csv` | CSV export |
| `/admin/` | Employee records, policy limits, city tiers |

## Policy coverage and limits

Implemented:

- Accommodation limit per bill night (room charge excluding tax)
- Boarding limit per bill date
- Bills outside trip dates
- Exact duplicate files and matching date/amount/GSTIN within an employee's bills
- Missing bill details and changed files
- Missing policy configuration reported as `policy_missing` for HR judgement

Not implemented:

- Travel-mode entitlements
- TRF, HoD, or higher approval chains
- Advance timing and clearing deadlines
- Submission deadlines
- Non-reimbursable categories
- Laundry, baggage, parking, conference, hospitality, and overseas rules

Employee grades M1/M2/M3 map to policy Levels 2/3/4 in `GRADE_TO_LEVEL`
(`expense/models.py`). Confirm this mapping with HR before production use.
Grades and city tiers are edited in Django admin; an unlisted city uses Tier C.

## OCR accuracy

The test sample contains 14 bills (10 printed, 4 handwritten). On the 10
printed bills, the current Tesseract pipeline produces:

| Field | Result |
|---|---:|
| Date | 7/10 (70%) |
| Amount | 8/10 (80%) |
| GSTIN | 5/9 (56%) |
| Vendor | 1/10 (10%) |

Handwritten slips are excluded from these figures. The sample is small, so
treat the numbers as indicative. Details are in
[docs/accuracy_report.md](docs/accuracy_report.md) and
[docs/sample_bill_reads.csv](docs/sample_bill_reads.csv). Re-run the scan with
`scripts/scan_bills.py`.

## Optional LLM extraction

Off by default. When enabled, it sends OCR text (not images) to an
OpenRouter-compatible provider and only fills fields still left empty:

```powershell
$env:LLM_EXTRACTION="1"
$env:OPENROUTER_API_KEY="your-key"
$env:OPENROUTER_MODEL="openrouter/auto"
```

## Tests

```powershell
.\venv\Scripts\python.exe manage.py test
.\venv\Scripts\python.exe manage.py check
.\venv\Scripts\python.exe manage.py makemigrations --check --dry-run
```

The full suite has 204 tests covering models, OCR parsing, policy checks,
workflow, roles, private file access, and scripts.

## Project structure

```text
expense/             Django app (models, views, forms, OCR, checks, templates)
expense_project/     settings and URLs
scripts/             role setup, policy seed, reset, OCR evaluation scripts
docs/                technical design, HR guide, OCR accuracy report
sample_bills/        local bill images used for OCR checks (not committed)
```

## Documentation

- [HR user guide](docs/hr_user_guide.md)
- [Technical design](docs/technical_design.md)
- [OCR accuracy report](docs/accuracy_report.md)
