# Travel Expense Analysis

Reads photographed travel bills from a windmill site visit, checks them against
HR's travel policy, and puts every claim on one screen so HR can approve, reject
or raise a query without reading each bill by hand.

Built for **Leapgreen Energy** as a one-month internship project (intern:
Rahul K; mentor: Muthukumar C).

## What it does

1. Employees submit trip details and multiple bills together at `/claims/new/`,
   without an account. They can add or correct bills later through a private
   follow-up link.
2. Tesseract reads each bill locally and suggests the date, amount, vendor,
   GSTIN and category. Suggestions fill only blank fields, so employee-entered
   values win. OCR suggestions are labelled for review; if OCR fails, the file
   is still saved for manual correction. GST tax amount is entered by hand.
3. Each bill is checked against the configured policy for the employee's grade,
   city tier and category. Findings become plain-English flags HR can review.
4. HR reviews the complete claim, records any advance already paid, then
   approves, rejects or queries it. Employees see the decision through their
   private follow-up link.

## Workflow

```
  EMPLOYEE                         APP                           HR
  ────────                         ───                           ──
  Trip details + bills → Tesseract + policy checks → review bills and flags
       │                    save private link                + record advance
       └── add/correct bills if queried ───────────────────→ Approve / Reject / Query
```

1. **Submit** — `/claims/new/` is public. One form records employee identity,
   trip details and multiple bill files. Reusing an employee code preserves the
   saved profile; HR verifies the self-reported identity.
2. **Analyze** — Tesseract processes each bill locally. The app checks
   extracted details against configured policy rules and shows flags for HR.
3. **Follow up** — after submission, the employee gets an unguessable private
   link. Save it: anyone with the link can see the claim and HR's comments, add
   or correct bills, and respond to a query. Only a hash of the token is stored;
   the link is not emailed. If it is lost, HR can generate a replacement; doing
   so immediately invalidates the old link, and the replacement is shown once.
   When an employee saves an added or corrected bill, the app reruns policy
   checks and automatically sends the claim back to HR as Submitted or Flagged;
   no separate resubmit action is needed.
4. **Review** — HR logs in at `/login/`, opens a claim from `/claims/`, records
   any advance paid and approves, rejects or queries the claim. Query and Reject
   decisions require a comment explaining what the employee needs to do or why
   the claim was rejected.

A claim with no bills says **"No bills to check yet"**, not "within policy":
nothing has been judged until a bill exists.

Bills are read **on this machine only**. No bill, image or OCR text is sent to
any online service by default. `expense/llm_extract.py` is an opt-in path that
sends OCR text (never the image) to an OpenRouter-compatible LLM; it stays off
unless `LLM_EXTRACTION=1` and `OPENROUTER_API_KEY` are set, and the local regex
reader still fills what it can first.

## Quick start

```powershell
# 1. Environment
.\venv\Scripts\Activate.ps1          # or create it: python -m venv venv
pip install -r requirements.txt

# 2. Tesseract OCR program (Windows installer)
#    https://github.com/UB-Mannheim/tesseract/wiki
#    Default path C:\Program Files\Tesseract-OCR\tesseract.exe
#    Set TESSERACT_CMD if yours differs, e.g.
#    $env:TESSERACT_CMD = "D:\Apps\Tesseract-OCR\tesseract.exe"

# 3. Database
.\venv\Scripts\python manage.py migrate
.\venv\Scripts\python manage.py shell -c "exec(open('scripts/setup_roles.py', encoding='utf-8').read())"
.\venv\Scripts\python manage.py shell -c "exec(open('scripts/seed_policy.py').read())"

# On first setup, choose the HR password:
.\venv\Scripts\python manage.py changepassword hr_demo

# Optional: ready-made demo claims C-20 to C-28 for a walkthrough
.\venv\Scripts\python manage.py shell -c "exec(open('scripts/demo_seed.py').read())"

# ...or clear all claims, bills, trips and employees (keeps HR accounts and policy)
.\venv\Scripts\python manage.py shell -c "exec(open('scripts/reset_data.py').read())"

# 4. Run
.\venv\Scripts\python manage.py runserver 8000
```

Open <http://127.0.0.1:8000/> to submit a claim, or log in at `/login/` as
`hr_demo` to review claims. Employees do not have accounts. The
public form issues a private follow-up link after submission; save it, because
the app does not email it. If an employee loses it, HR can generate a
replacement from the claim page; that invalidates the old link. The
`scripts/setup_roles.py` script creates the HR account if missing with an
unusable password; `changepassword hr_demo` sets it. Existing passwords are
not changed by the role setup script.

## Pages

| URL | What it is |
| --- | --- |
| `/login/` | HR login |
| `/` | HR dashboard when signed in; otherwise the public claim form |
| `/claims/` | HR: all claims with status filters and search |
| `/reports/claims.csv` | HR: download claims and bill details as CSV |
| `/claims/new/` | Public: submit employee, trip and multiple bill details |
| `/claims/<id>/access/<token>/` | Employee: follow status, manage bills and see HR comments |
| `/claims/<id>/` | HR: claim details, bills, flags, settlement and decision panel |
| `/claims/<id>/followup-link/regenerate/` | HR: replace a lost employee follow-up link |
| `/claims/<id>/review/` | HR only: record advance and approve / reject / query |
| `/admin/` | HR edits policy limits and city tiers |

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

## Policy coverage against the Travel Policy – Key Points

**Implemented** = the app compares a bill against the rule and a test proves it.
**Partial** = only part of the rule is checked. **Missing** = not modelled; do
not describe the app as fully policy-compliant.

| Policy rule | Status | Code / test evidence |
| --- | --- | --- |
| Accommodation per day, room charges excluding tax | Implemented | `checks.py` accommodation branch, `Bill.nights`, `tax_amount`; `test_bill_over_limit_is_flagged`, `test_tax_is_excluded_from_the_room_limit`, `test_one_night_bill_is_not_divided_by_the_trip_length`. Treats the policy's "per day" as per night the bill covers. |
| Boarding per day (Levels 5–7 numbers) | Implemented | Food summed per bill date (`test_boarding_is_summed_per_day`); undated food bills are reported `unclear` and never combined into a daily total (`test_undated_food_bills_are_not_summed_into_one_day`). |
| Boarding "reasonable actuals" (Levels 1–4) | Partial | `_limit_problem` reports `policy_missing` ("reasonable actuals — HR judgement required"); no number is invented (`test_reasonable_actuals_is_reported_not_judged`). |
| City tiers A/B/C; other cities = Tier C | Implemented | `CityTier`, `_tier_for`; unlisted city falls back to C (`test_unlisted_city_uses_tier_c`). The state-capital list in `scripts/seed_policy.py` still needs HR confirmation. |
| Own-arrangement overnight allowance as an alternative to actual food, not an extra | Missing | No field or check records own arrangement, and incidental/laundry exclusion is not modelled. |
| Local vs outstation travel (overnight stay or over 200 km) | Missing | No distance or local/outstation field; no rule switches on it. |
| Receipt exemptions (auto fare, tips, porter charges) | Partial | `no_receipt_needed` is allowed only on `local_transport` and only exempts a missing date; tips and porter are not separate categories. |
| Travel-mode entitlements (Table 6: air/train/road/local conveyance by level) | Missing | No mode field; `travel` and `local_transport` are not compared to any limit (see the note at the top of `checks.py`). |
| M1/M2/M3 → Level 2/3/4 mapping | Unconfirmed | `models.GRADE_TO_LEVEL`; needs mentor confirmation before it is changed or relied on. |
| Official approvals (TRF, HoD prior approval, higher-mode approval, recovery) | Missing | The app has HR final claim review, but does not implement the policy's official TRF/HoD or higher-mode approval chain. |
| Advance (TAF, request 2 days ahead, settle within 4 weeks, no new advance until cleared) | Partial | HR records the advance during claim review and settlement uses that amount; TAF timing, clearing deadlines and no-new-advance rules are not implemented. |
| Submit expenses within 5 working days | Missing | Not checked. |
| Non-reimbursable expenses (clothing, toiletries, home–office commute, personal entertainment, cancellation charges, …) | Missing | Not modelled; categories cannot express them. |
| Other reimbursable heads (laundry over 5 days, baggage, parking/tolls, office, phone/fax, conference fees, hospitality) | Missing | Only travel, hotel, food and local transport categories exist. |
| Overseas travel and accompanying guests | Missing | Deliberately out of scope for this MVP. |

Checks the app does that are **not** in the policy summary: duplicate bills,
bills outside the trip dates, missing amount/date (`unclear`), and a missing
policy limit (`policy_missing`, a note rather than a decision flag).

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

## Optional LLM extraction (off by default)

Two optional approaches were considered:

1. **Fine-tune an OCR model through OpenRouter.** Not implemented: OpenRouter
   routes LLM chat completions and does not provide OCR model fine-tuning.
   Improving the local reader means more parsing rules or a locally trained OCR
   model.
2. **OCR text → JSON → LLM → structured JSON → website.** Implemented as an
   opt-in adapter in `expense/llm_extract.py`. It sends the local OCR text as
   JSON (never the image) to an OpenRouter-compatible chat completion and asks
   for `{date, amount, vendor, gst}` as JSON. The response is validated and
   only fills fields the local regex reader and the employee both left empty;
   every LLM value is still marked as an "OCR check" suggestion. A network
   error, bad JSON or invalid value is logged and the local result is kept.

```powershell
$env:LLM_EXTRACTION="1"
$env:OPENROUTER_API_KEY="..."          # never commit this
$env:OPENROUTER_MODEL="openrouter/auto" # optional; default shown
.\venv\Scripts\python manage.py runserver 8000
```

Enabling this **sends bill text off the machine**. Keep it off for real bills
unless the privacy trade-off is accepted.

## Tests

```powershell
.\venv\Scripts\python manage.py test expense
```

The suite covers the policy engine (limits, nights, tax exclusion, per-day
sums, undated boarding bills, missing limits), OCR parsing (dates, amounts,
GSTIN, handwriting fallbacks), OCR suggestion marking and failure reporting,
public claims with multiple bill uploads, private token follow-up, per-bill
Tesseract/policy checks, HR-only final review and advance recording, the optional
LLM adapter, and the OCR provider switch.

## Layout

```
expense/            the app
  models.py         Trip, Bill, Claim, Flag, PolicyLimit, CityTier, Employee
  checks.py         policy engine — turns bills into flags and a settlement
  ocr.py            OCR entry point, parsing rules, provider switch
  ocr_paddle.py     optional PaddleOCR adapter
  llm_extract.py    optional OCR-text -> LLM field extraction (off by default)
  context_processors.py  exposes the user's workflow role to templates
  views.py          HR dashboard/review, public claim submission and private follow-up
  tests.py          automated unit and workflow tests
expense_project/    settings and root URLs
scripts/            seed_policy, demo_seed, scan_bills, accuracy
docs/               accuracy report and raw OCR readings
```

## Known limits

- **Policy coverage is partial.** The policy rules marked Missing or Partial in
  the coverage table above are not enforced; the app must not be described as
  fully policy-compliant.
- **PDF extraction depends on local OCR support.** PDFs are accepted and
  rasterized locally for reading; unreadable files remain saved for manual
  correction.
- **Grade mapping is unconfirmed.** M1/M2/M3 are mapped to Levels 2/3/4 in
  `models.GRADE_TO_LEVEL`; this is an assumption to confirm with the mentor.
- **Employee identity is not verified automatically.** Employees submit
  without accounts and get a random private follow-up link. Anyone who obtains
  that link can view the claim and update its bills until HR makes a final
  decision. HR must verify the self-reported employee details. The link is
  shown once and not emailed; HR can generate a replacement, which invalidates
  the old link and is itself shown only once.
- **HR authentication is basic.** Only HR logs in; there is no SSO or
  per-manager hierarchy. HR accounts are created by the setup script and their
  passwords are managed locally with Django's `changepassword`.
- **Optional LLM extraction is off by default.** Turning it on sends OCR text
  (not the image) to OpenRouter, which breaks the local-only guarantee; review
  privacy first. The local regex reader remains the fallback.
- **Decision history is basic.** The app stores reviewer, time, status and
  comment for each HR decision; there is no exportable audit report.
- **OCR is a suggestion, not a verification.** OCR-filled fields are marked
  "OCR check" until the employee saves the edit form. OCR does not read GST
  (tax amount) or nights, and nothing checks the vendor against the trip.
- SQLite and the Django dev server — suitable for one HR reviewer, not a team.
- Handwriting is still the weakest case; the four handwritten slips are read
  for amount but not reliably for date.
- Vendor names are read from the letterhead and often come out wrong (`Broka`
  for a clipped `Ashoka` logo), so the form shows them as a suggestion and
  nothing checks vendor against the trip.
