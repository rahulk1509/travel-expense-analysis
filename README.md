# Travel Expense Analysis

A Django web application for submitting, checking, and reviewing employee
travel expenses. It was built for Leapgreen Energy as an internship project.

## What the application does

1. An employee enters trip details and uploads several bills.
2. The app reads the bills locally with Tesseract OCR.
3. It checks the extracted details against travel policy limits.
4. HR reviews the claims and approves, rejects, or queries them.
5. The employee uses a private link to view the decision and update bills.

OCR results are suggestions, not confirmed facts. Employees and HR should
compare OCR values with the original bill.

## User roles

| Role | What they can do |
|---|---|
| Employee | Submit a claim; add or correct bills through a private link |
| HR | Log in, search claims, review bills, decide claims, and change policy limits |

Employees do not need accounts. An employee is identified by the information
entered in the claim form, so HR must verify it before approval.

## Claim workflow

```text
Employee submits trip + bills
          |
          v
Local OCR and policy checks
          |
          v
Private follow-up link issued
          |
          v
HR approves, rejects, or queries
          |
          v
Employee can add/correct bills if queried
          |
          v
Updated claim returns to HR review
```

For a query or rejection, HR must enter a comment. Editing and saving a bill
automatically reruns policy checks and returns a queried claim to the review
queue.

## Main features

- Multiple bill uploads for one claim
- JPG, PNG, WebP, and PDF support
- Local Tesseract OCR
- EXIF image rotation and OpenCV image preprocessing
- PDF selectable-text extraction
- GSTIN format and checksum validation
- Exact duplicate-bill detection
- Policy checks for hotel, food, travel, and local transport
- OCR, file, and policy findings shown clearly
- HR search and status filters
- Claims CSV export
- Private, token-based employee follow-up links
- HR link regeneration
- Claim decision history
- Advisory-only blur and document-metadata warnings

## Quick start

### 1. Install Python dependencies

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2. Install Tesseract OCR

Install Tesseract for Windows. The default executable is:

```text
C:\Program Files\Tesseract-OCR\tesseract.exe
```

If Tesseract is installed elsewhere, set:

```powershell
$env:TESSERACT_CMD="D:\Apps\Tesseract-OCR\tesseract.exe"
```

### 3. Prepare the database

```powershell
.\venv\Scripts\python.exe manage.py migrate
.\venv\Scripts\python.exe manage.py shell -c "exec(open(r'scripts/setup_roles.py', encoding='utf-8').read())"
.\venv\Scripts\python.exe manage.py shell -c "exec(open(r'scripts/seed_policy.py', encoding='utf-8').read())"
.\venv\Scripts\python.exe manage.py changepassword hr_demo
```

### 4. Start the application

```powershell
.\venv\Scripts\python.exe manage.py runserver 8000
```

Open:

- Employee submission: <http://127.0.0.1:8000/claims/new/>
- HR login: <http://127.0.0.1:8000/login/>

## Demo data

Create the demo claims:

```powershell
.\venv\Scripts\python.exe manage.py shell -c "import runpy; runpy.run_path(r'scripts/demo_seed.py')"
```

The script creates clearly marked synthetic demo bills and prints a one-time
private employee link for the query example. Copy that link before closing the
terminal if you want to show the employee follow-up step.
For a timed presentation script, see [Demo Walkthrough](docs/demo_walkthrough.md).

Clear claims, bills, trips, and employees:

```powershell
.\venv\Scripts\python.exe manage.py shell -c "exec(open(r'scripts/reset_data.py', encoding='utf-8').read())"
```

Reset and demo scripts keep policy settings and HR accounts.

## Important pages

| URL | Purpose |
|---|---|
| `/claims/new/` | Public employee claim submission |
| `/claims/<id>/access/<token>/` | Private employee follow-up page |
| `/login/` | HR login |
| `/` | HR dashboard |
| `/claims/` | HR claim queue, filters, and search |
| `/claims/<id>/` | Claim details and HR decision |
| `/reports/claims.csv` | Download claim and bill data as CSV |
| `/admin/` | Change policy limits and city tiers |

## Policy coverage

The app currently implements:

- Accommodation limits per bill night
- Boarding amounts summed by bill date
- Exact duplicate bill detection
- Bills outside trip dates
- Missing or unreadable bill values
- Missing policy-limit reporting
- HR comments and advance recording

The following are not fully implemented:

- Travel-mode entitlements
- TRF, HoD, or higher-mode approval chains
- Advance timing and clearing deadlines
- Submission deadlines
- Non-reimbursable expense categories
- Laundry, baggage, parking, conference, hospitality, and overseas rules

M1/M2/M3 is currently mapped to policy Levels 2/3/4. This mapping must be
confirmed by HR or the mentor before production use.

## OCR accuracy

The project contains 14 mentor-provided real bills: 10 printed and 4 handwritten.
On the 10 printed bills, the latest Tesseract rescan measured:

| Field | Result |
|---|---:|
| Date | 7/10 (70%) |
| Amount | 8/10 (80%) |
| GSTIN | 5/9 (56%) |
| Vendor | 1/10 (10%) |

Handwritten slips are not included in these percentages.
OCR values are always shown as suggestions.

Full details are in:

- [OCR accuracy report](docs/accuracy_report.md)
- [Per-bill OCR readings](docs/sample_bill_reads.csv)

## Optional LLM extraction

The optional LLM adapter is disabled by default. When enabled, it sends OCR
text, not bill images, to an OpenRouter-compatible provider.

```powershell
$env:LLM_EXTRACTION="1"
$env:OPENROUTER_API_KEY="your-key"
$env:OPENROUTER_MODEL="openrouter/auto"
```

Do not enable it for real bills unless the organisation accepts the external
text-processing privacy risk.

## Tests

Run all tests:

```powershell
.\venv\Scripts\python.exe manage.py test
```

The last full-suite run passed 188 tests; the two demo seed/reset integration
tests added afterwards also pass.

Check migrations:

```powershell
.\venv\Scripts\python.exe manage.py makemigrations --check --dry-run
```

Check Django configuration:

```powershell
.\venv\Scripts\python.exe manage.py check
```

## Documentation

- [HR user guide](docs/hr_user_guide.md)
- [5-minute demo walkthrough](docs/demo_walkthrough.md)
- [Technical design](docs/technical_design.md)
- [Progress report](docs/progress_report.md)
- [OCR accuracy report](docs/accuracy_report.md)

## Project structure

```text
expense/             Django application
expense_project/     settings and project URLs
scripts/             setup, policy, demo, reset, and OCR scripts
docs/                reports and user documentation
mentor_bills/        local mentor bill images
templates/           Django HTML pages
```
