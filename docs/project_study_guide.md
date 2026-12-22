# Project Study Guide

Use this guide to understand the project and prepare for mentor questions. The
best answer is an accurate answer: explain what the app does, what it does not
do, and where the code lives.

## 1. Explain the project in 30 seconds

> “Travel Expense Analysis is a Django application for employee travel claims.
> Employees enter a trip and upload one or more bills without creating an
> account. Local OCR suggests bill details, and policy checks identify items
> HR should review. HR can approve, reject, or query the claim. Employees use
> a private follow-up link to see comments and correct bills. OCR and flags
> support the decision; they do not replace human review.”

## 2. Learn the workflow

```text
Employee form
  -> save employee, trip, claim, and bill files
  -> local OCR fills blank fields as suggestions
  -> policy checks create flags
  -> employee gets a private follow-up link
  -> HR reviews the bill and findings
  -> approve, reject, or query with a comment
  -> bill edits rerun checks and return the claim to HR
```

The workflow does not require pre-trip approval. The employee submits the trip
details and bills; HR reviews the expense claim afterwards.

### What to show while explaining

- Start with an empty claim list.
- Create a claim live using a bill you are allowed to show.
- Show OCR values as suggestions, then show policy findings in HR.
- Send a query with a useful comment.
- Use the employee follow-up link to correct a value.
- Return to HR and show the claim back in the review queue.

## 3. Understand the main models

| Model | Plain-language purpose |
|---|---|
| `Employee` | Employee code, contact details, department, and grade |
| `Trip` | Origin, destination, trip dates, and any recorded advance |
| `Claim` | The submitted claim and its current status |
| `Bill` | Uploaded file, extracted/corrected fields, and file hash |
| `Flag` | A reason HR should inspect a claim or bill |
| `ClaimReview` | History of HR claim decisions and comments |
| `PolicyLimit` | Limit for a policy level, city tier, and expense category |
| `CityTier` | City-to-tier mapping |
| `Profile` | Whether an authenticated user has the HR role |

Important relationships:

- One employee can have many trips.
- A trip can have claims.
- A claim has multiple bills and flags.
- Review records preserve status changes and comments.
- Foreign keys use `PROTECT` in important places so a referenced record cannot
  be accidentally deleted first.

## 4. How OCR works

1. The upload is validated and saved.
2. The app computes a SHA-256 hash of the uploaded file.
3. For an image, it applies EXIF rotation, grayscale conversion, upscaling,
   and contrast enhancement before Tesseract.
4. For a PDF, it first tries to read selectable text. Scanned pages are
   rendered and sent through OCR.
5. Parsing functions look for date, amount, GSTIN, vendor, and category.
6. OCR fills fields that are blank. It does not replace values the employee
   typed.
7. OCR-filled values are marked for checking. If OCR fails, the file is kept
   and the employee can enter the values manually.

Tesseract is the default because it runs locally and is much faster on this
computer than the optional PaddleOCR engine. The OCR accuracy report records
the benchmark and the sample size.

### Accuracy to remember

On the current sample of 10 printed mentor bills:

- Date: 7/10 correct
- Amount: 8/10 correct
- GSTIN: 5/9 correct; one printed bill has no GSTIN
- Vendor: 1/10 exact matches

Four handwritten bills are excluded. This is a small sample, not a guarantee of
production accuracy. Say that users must verify OCR against the source bill.

## 5. How policy checks work

The checks are in `expense/checks.py`.

### Accommodation

The app compares the room charge excluding tax, divided by the number of nights
the bill covers:

```text
per-night room amount = max(bill amount - tax, 0) / bill nights
```

It compares that amount with the configured accommodation limit for the
employee's policy level and the trip city's tier.

### Boarding / food

Food bills with a date are added together for that day, then compared with the
boarding limit for the employee's level and city tier.

### Other checks

- A bill outside the trip dates is flagged.
- Missing category, date, or amount is reported as unclear, except that a
  receipt-free local transport charge may omit a date.
- Duplicate details are compared using date, amount, and GSTIN for an
  employee's earlier bill.
- An exact SHA-256 file match is checked across bills, including across
  employees.
- Missing policy configuration is reported as `policy_missing`.

`policy_missing` means the app has no number to compare against; it does not
mean the employee violated the policy. HR must judge reasonable-actuals cases.
Travel-mode entitlements and local/outstation classifications are not
implemented.

## 6. Statuses and flags

Claim statuses:

- **Submitted** — waiting for HR review
- **Flagged** — a check found an issue requiring attention
- **Query** — HR asked the employee to clarify or correct something
- **Approved** — HR approved it
- **Rejected** — HR rejected it

Flags are evidence for HR, not automatic decisions. `policy_missing` is
deliberately excluded from the "needs a decision" flag count because no policy
number exists for that case.

After an employee saves a bill correction, the app reruns checks. It moves the
claim to Submitted or Flagged. This is the project's explicit resubmission
behavior; there is no separate Resubmit button.

## 7. Follow-up links and HR access

- Employees do not log in. The app gives each claim a random private URL.
- The database stores a SHA-256 hash of the token, not the token itself.
- Anyone who has the link can access that claim, so it must be handled like a
  password.
- HR can regenerate a lost link. Regeneration invalidates the old link and
  shows the replacement once.
- HR-only views use the `hr_required` decorator and the user's `Profile` role.
- Query and Reject decisions require an HR comment.

Employee identity is self-reported; the app does not verify it with SSO, email,
or OTP. HR must check identity before approval.

## 8. Where to find things in the code

| File | What to look for |
|---|---|
| `expense/models.py` | Database models, status choices, file validation, grade mapping |
| `expense/forms.py` | Public form validation, multiple files, bill correction, HR comments |
| `expense/ocr.py` | Image/PDF OCR, parsing, GSTIN validation, document advisories |
| `expense/checks.py` | Policy calculations, flags, status synchronization, settlement |
| `expense/views.py` | Submission, OCR flow, follow-up links, HR decisions, dashboard, CSV |
| `expense/urls.py` | URL-to-view mapping |
| `expense/templates/expense/` | Pages rendered for employees and HR |
| `expense_project/settings.py` | Django settings, database, middleware, media |
| `scripts/seed_policy.py` | Initial policy limits and city tiers |
| `scripts/reset_data.py` | Empty demo-data reset |
| `expense/tests.py` | Workflow, OCR, policy, and access tests |

## 9. Mentor questions and suggested answers

### “Why don't employees have accounts?”

> “For this version I kept employee submission low-friction. Employees submit
> their details and use a high-entropy private link for follow-up. HR accounts
> protect review and administration. The trade-off is that identity is not
> verified automatically and the employee must keep the link private.”

### “Can OCR approve or reject a claim?”

> “No. OCR only suggests values. Policy checks create readable findings, but
> HR makes the decision after inspecting the bill.”

### “What happens when OCR cannot read the bill?”

> “The upload is kept. The app marks OCR as failed and asks the employee to
> enter the missing date or amount manually.”

### “How do you avoid overwriting what an employee typed?”

> “The OCR helper only fills fields that are blank. Typed values remain the
> source of truth, and suggested values are visibly marked for checking.”

### “How do you detect duplicate claims?”

> “There are two checks: matching date, amount, and GSTIN on an earlier bill
> from the same employee, and an exact SHA-256 match of the uploaded file
> across all employees. A hash finds byte-identical uploads; it cannot tell
> whether an image was edited before upload.”

### “Why does a query return to review after an edit?”

> “A saved edit is new evidence. The app reruns policy checks and uses the
> result to put the claim back as Submitted or Flagged, so HR sees the updated
> claim. The employee does not need a separate resubmit action.”

### “How is the hotel limit calculated?”

> “The app subtracts the GST amount, divides the room charge by the nights on
> that bill, and compares the per-night amount with the policy limit. That
> avoids dividing a one-night bill by the whole trip length.”

### “Does the dashboard show only approved or paid expenses?”

> “No. The spend chart sums bills that have an amount, regardless of claim
> status. It is submitted claim spend, not a payment ledger or a total of
> approved reimbursements.”

### “How is the settlement shown?”

> “The claim settlement is the sum of bill amounts minus the advance recorded
> by HR. It is a calculation for review; the app does not send a payment.”

### “What if the policy has no numeric limit?”

> “The app reports `policy_missing` and explains that HR judgement is needed.
> It does not invent a limit or treat the bill as automatically compliant.”

### “How accurate is the OCR?”

> “On the 10 printed mentor bills, the current result is 70% for dates, 80% for
> amounts, 56% for GSTINs, and 10% exact vendor matching. The sample is small,
> so those are indicative measurements, not a guarantee. HR and employees
> still verify the original bill.”

### “Does the GSTIN check prove it is a real registered GSTIN?”

> “No. The app checks the format and check digit. It does not query a
> government registry or prove that the GSTIN belongs to the vendor.”

### “Why use Tesseract?”

> “It is local, needs no external API, and was much faster on this computer.
> PaddleOCR is available as an optional engine, but it was too slow for the
> normal review queue in our test.”

### “What rules are still missing?”

> “Travel-mode entitlements, local/outstation rules, official TRF or HoD
> approvals, advance deadlines, submission deadlines, non-reimbursable items,
> and several special expense categories are not fully implemented. The app
> must not be presented as complete policy automation.”

### “Is the project production-ready?”

> “The application workflow is implemented and tested locally, but hosting is
> outside this project. A production deployment still needs secure
> configuration, HTTPS, a production database, backups, monitoring, and an
> agreed secure way to deliver private links.”

### “What is the grade-to-level mapping?”

> “The current code maps M1/M2/M3 to Levels 2/3/4. It is an assumption and
> needs HR or mentor confirmation before relying on it.”

### “Why SQLite?”

> “SQLite keeps local setup simple for a one-machine demo. It serializes
> concurrent writes, so a multi-user production deployment should use a
> production database such as PostgreSQL. PostgreSQL configuration is not
> included in this project.”

## 10. Questions you should ask the mentor

These are real decisions the project cannot safely guess:

1. Is the M1/M2/M3 mapping to Levels 2/3/4 correct?
2. Are the city tier lists correct?
3. Which missing policy rules are required for the assessment or real use?
4. Which employee identity checks and link-delivery channel should be used?
5. Which database and hosting environment are expected for deployment?

## 11. Study plan

1. Read the [README](../README.md) once to learn the user workflow.
2. Read this guide's sections 4–7, then open those functions in the source.
3. Practise the [live demo](demo_walkthrough.md) with an approved bill.
4. Answer the mentor questions aloud without claiming unsupported features.
5. Review the [policy coverage and OCR report](accuracy_report.md) before the
   meeting.
