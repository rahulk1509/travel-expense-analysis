# HR User Guide

Employees request their own accounts and sign in after HR approves them. After
signing in, employees use **My claims** to see HR decisions and update bills
when HR asks for changes.

## Sign in and open the queue

1. Open `/login/` and sign in with an HR account (for example `hr_demo`,
   created by `scripts/setup_roles.py`).
2. The dashboard shows submitted spend, claim counts, flags, and charts by
   department, employee, category, and month. **Export claims CSV** downloads
   bill-level details.
3. Open **Claims** to review the queue. Use the status tabs or search by
   employee name, employee code, city, or claim ID.

## Approve employee accounts

1. Ask the employee to open `/employee/login/` and click **Create new
   employee**. They fill in their employee ID, name, department, phone, work
   email, grade, username, and password.
2. The request appears under **Pending account requests** on the **Employees**
   page (`/hr/employees/`). Review the details and click **Approve**. This
   activates the linked login.
3. The employee can now sign in at `/employee/login/`. Their name, department,
   and employee ID are filled from the saved profile and cannot be changed on
   the claim form.

Employee records and grades can also be edited in Django admin
(`/admin/expense/employee/`). The admin employee list has the same approval
action.

## Review a claim

Open a claim from **Claims**. The page shows trip and employee details, policy
findings, bills with OCR markers, document previews, settlement figures, and
previous decisions.

- **OCR check** tags mark fields that OCR filled in. Compare them with the
  original bill.
- Findings come from the policy check: over limit, outside trip dates,
  duplicate bill, unclear or changed bill, and missing policy limit.
- Document advisories (blur, metadata) are hints only, not proof of editing.

Use the **Claim decision** panel to enter an optional advance amount and a
comment, then choose **Approve**, **Send query**, or **Reject**. Query and
Reject require a comment. A query comment should say what the employee needs
to correct or provide.

## Query, employee edits, and review status

The employee signs in, opens **My claims**, and selects the queried claim.
They can **Add a bill** or **Edit** an existing bill while the claim is not
approved or rejected. Saving re-runs checks and moves the claim back to
**Submitted** or **Flagged** for HR review. There is no separate resubmit
button.

## Update policy values

Open `/admin/` and edit **City tiers** or **Policy limits**. Limits are keyed
by policy level (1-7), city tier (A/B/C), and category (accommodation or
boarding). A blank limit means "reasonable actuals": the app reports
`policy_missing` and leaves the decision to HR.

The grade-to-level mapping is in `expense/models.py` (`GRADE_TO_LEVEL`).
Changing it requires a code change.

## Data handling

- Bills are stored locally and read with local OCR by default.
- Employee access is scoped to their linked employee profile.
- The optional LLM integration is off unless explicitly enabled. When on, it
  sends OCR text, not images, to the configured provider.
- CSV exports contain employee and bill details; store them securely.
