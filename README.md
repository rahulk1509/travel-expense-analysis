# Travel Expense Analysis

Reads photographed travel bills from a windmill site visit, checks them against
HR's travel policy, and puts every claim on one screen so HR can approve, reject
or raise a query without reading each bill by hand.

Built for **Leapgreen Energy** as a one-month internship project.

## What it does

1. An employee opens a claim for a trip, then uploads bill photos against it.
2. OCR reads the bill date, amount, vendor, GSTIN and GST, and fills only the
   fields the employee left blank — anything typed by hand always wins.
3. The bill is compared with the policy limit for the employee's grade, the
   trip city's tier and the bill category, per day or per night as the policy
   says.
4. Each problem becomes a `Flag` with a plain-English reason HR can paste into a
   query.
5. HR sees the claim, its flags and the settlement amount, then approves,
   rejects or queries it in one click.

## Workflow

```
  EMPLOYEE                         APP                         HR
  ────────                         ───                         ──
  New claim        →   policy check runs on upload   →   read flags
  (employee,           (no bills = nothing to judge)      │
   trip, dates)                                             │
       │                                                    │
       └── Upload bill photos ──────────────────────────────┘
                                                       Approve / Reject / Query
```

1. **Open a claim** — `/claims/new/`. One form creates the employee, the trip and
   the claim. Grade and city decide which policy limits apply.
2. **Upload bills** — `/upload/` (or **+ Add a bill** on the claim). OCR fills the
   blank fields and the policy check runs immediately.
3. **Decide** — `/claims/<id>/`. Every bill, every flag with its reason, and the
   settlement, with Approve / Send query / Reject in one click.

A claim with no bills says **"No bills to check yet"**, not "within policy":
nothing has been judged until a bill exists.

Bills are read **on this machine only**. No bill, image or OCR text is sent to
any online service.

## Quick start

```powershell
# 1. Environment
.\venv\Scripts\Activate.ps1          # or create it: python -m venv venv
pip install -r requirements.txt

# 2. Tesseract OCR program (Windows installer)
#    https://github.com/UB-Mannheim/tesseract/wiki
#    Default path C:\Program Files\Tesseract-OCR\tesseract.exe
#    Change the path at the top of expense/ocr.py if yours differs.

# 3. Database
.\venv\Scripts\python manage.py migrate
.\venv\Scripts\python manage.py shell -c "exec(open('scripts/seed_policy.py').read())"

# Optional: ready-made demo claims C-20 to C-28 for a walkthrough
.\venv\Scripts\python manage.py shell -c "exec(open('scripts/demo_seed.py').read())"

# ...or start blank: wipes bills/claims and leaves one empty claim C-1
.\venv\Scripts\python manage.py shell -c "exec(open('scripts/reset_data.py').read())"

# 4. Run
.\venv\Scripts\python manage.py runserver 8000
```

Open <http://127.0.0.1:8000/>.

## Pages

| URL | What it is |
| --- | --- |
| `/` | Dashboard: claim counts by status, flagged bills, money totals |
| `/claims/` | All claims, with their flags and settlement |
| `/claims/new/` | Open a claim: employee, trip and dates in one form |
| `/upload/` | Phone-friendly upload form — pick a trip, take or choose a JPG/PNG/WebP photo (10 MB max) |
| `/claims/<id>/` | One claim: every bill, its flags with reasons, the decision panel |
| `/claims/<id>/review/` | Approve / reject / query action |
| `/bills/<id>/edit/` | Correct anything OCR read wrongly |
| `/admin/` | HR edits policy limits and city tiers here |

Demo data creates claims **C-20 … C-28**, a mix of clean bills, over-limit
bills, duplicate bills, out-of-date bills and one claim that needs a query.

## How the policy works

The rulebook is data, not code. `PolicyLimit` holds one row per
**level × city tier × category**, with a limit per day and a note on the unit:

- Levels come from `Employee.level` (1–7; M1 → 2, M2 → 3, M3 → 4).
- City tier comes from `CityTier` for the trip city; unknown cities fall to C.
- Categories: travel, hotel, food, local transport.

Rules already encoded in `expense/checks.py`:

- **Hotel** compares room charges **excluding GST**, divided by the nights the
  bill itself covers (one night by default), not by the whole trip. A one-night
  stay inside a longer trip is therefore judged on that one night.
- **Food / boarding** is summed **per day** across the trip, not per bill.
- A category whose limit is blank means "reasonable actuals" — it is reported,
  not judged.
- Auto fare, tips and porter charges are exempt from the receipt requirement,
  so a handwritten slip can be entered with **no receipt needed**.
- A missing limit row raises `policy_missing` instead of silently passing.

HR can change any number in `/admin/`; a claim re-checks when a bill is uploaded
or edited.

## OCR accuracy

Two local engines are available:

| Provider | How to use | Notes |
| --- | --- | --- |
| Tesseract | default | Small install, fast (1–2 s per photo), weaker on handwriting |
| PaddleOCR | `OCR_PROVIDER=paddle` | Optional, reads some handwriting, ~3.4 min per bill on this CPU |

```powershell
pip install -r requirements-paddle.txt
$env:OCR_PROVIDER="paddle"
.\venv\Scripts\python manage.py runserver 8000
```

Measured on the 14 real bills supplied by the mentor (10 printed, 4 handwritten
slips), Tesseract improved from date 50% / amount 20% / GSTIN 11% / vendor 0%
to date 70% / amount 80% / GSTIN 56% / vendor 0% after the parsing fixes in
`expense/ocr.py`. The vendor rule was replaced afterwards and now names 1 of the
10 printed bills exactly (section 8.5). Full before/after, the fixes, the GSTIN
trap and the remaining failures are in `docs/accuracy_report.md` (section 8).
Raw per-bill values are in `docs/sample_bill_reads.csv`.

Re-measure at any time:

```powershell
# Tesseract
.\venv\Scripts\python manage.py shell -c "exec(open('scripts/scan_bills.py', encoding='utf-8').read())"
# Paddle
$env:OCR_PROVIDER="paddle"
.\venv\Scripts\python manage.py shell -c "exec(open('scripts/scan_bills.py', encoding='utf-8').read())"
```

The script writes a per-engine CSV and a summary so the two can be compared
honestly.

## Tests

```powershell
.\venv\Scripts\python manage.py test expense
```

137 tests cover the policy engine (limits, nights, tax exclusion, per-day
sums, missing limits), OCR parsing (dates, amounts, GSTIN, handwriting
fallbacks), the claim and upload forms, the review actions and the OCR provider
switch.

## Layout

```
expense/            the app
  models.py         Trip, Bill, Claim, Flag, PolicyLimit, CityTier, Employee
  checks.py         policy engine — turns bills into flags and a settlement
  ocr.py            OCR entry point, parsing rules, provider switch
  ocr_paddle.py     optional PaddleOCR adapter
  views.py          dashboard, claims, new claim, upload, detail, review, edit
  tests.py          the 137 tests
expense_project/    settings and root URLs
scripts/            seed_policy, demo_seed, scan_bills, accuracy
docs/               accuracy report and raw OCR readings
```

## Known limits

- No login. Review actions are unauthenticated; fine for a demo, not for real
  use until roles are added.
- SQLite and the Django dev server — suitable for one HR reviewer, not a team.
- Handwriting is still the weakest case; the four handwritten slips are read
  for amount but not reliably for date.
- Vendor names are read from the letterhead and often come out wrong (`Broka`
  for a clipped `Ashoka` logo), so the form shows them as a suggestion and
  nothing checks vendor against the trip.
