# HR User Guide

This guide covers the HR review workflow. Employee submissions do not require
an account; employees use the private follow-up link issued after submission.

## Sign in and open the queue

1. Open `/login/` and sign in with the HR account created by
   `scripts/setup_roles.py`.
2. The dashboard summarizes spend, claims, flags, and bills with amounts.
   **Export claims CSV** downloads bill-level details for HR reporting.
3. Open **Claims** to review the queue. Filter by status or search by employee
   name, employee code, city, or claim ID.

![HR dashboard](screenshots/hr-dashboard.png)

![Claims queue](screenshots/hr-review-queue.png)

## Review a claim

Open a claim from the queue. The detail page shows trip information, bills,
OCR suggestions, policy findings, document previews, settlement, and previous
review decisions. OCR values are suggestions: compare them with the original
bill before deciding. Document-quality and file-metadata messages are
**advisories only**; they are not proof of editing and do not decide the claim.

Choose **Approve**, **Query**, or **Reject** in the decision panel. Query and
Reject require a comment. A query comment should say what the employee needs to
correct or provide; a rejection comment should explain the reason.

![Claim review](screenshots/hr-claim-review.png)

## Query, employee edits, and review status

The employee opens the private link and can add or correct bills. Saving an
edit reruns OCR and policy checks, then moves the claim back to **Submitted**
or **Flagged** automatically. There is no separate Resubmit button. This makes
the edited claim visible in HR's review queue instead of leaving it in Query.

## Replace a lost follow-up link

On the claim detail page, use **Regenerate follow-up link**. The app invalidates
the old link immediately and displays the replacement once. Copy it and send it
to the employee through the approved company channel; the app does not email
the link. Anyone with the replacement URL can view and update that claim, so
handle it like a password.

## Update policy values

Open `/admin/` as an HR administrator. Edit city tiers and policy limits there.
Limits are keyed by employee level, city tier, and expense category. A blank
limit means reasonable actuals and requires HR judgement; it is not treated as
a zero limit.

![Policy limits in Django admin](screenshots/hr-policy-admin.png)

## Data handling notes

- Bills are stored locally and read with local OCR by default.
- A follow-up URL is a bearer secret; only its hash is stored in the database.
- The optional LLM integration is disabled unless explicitly enabled. If
  enabled, it sends OCR text, not the bill image, to the configured provider.
- Downloaded CSVs contain employee and bill details; store them securely.
