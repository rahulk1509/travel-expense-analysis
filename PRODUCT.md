# Product Summary

## Purpose

Travel Expense Analysis reduces manual work in employee travel reimbursement.
Employees submit trip details and bills. The system reads the bills, applies
policy rules, and presents findings to HR for a decision.

## Users

### Employee

- Enter employee and trip details
- Upload multiple bills
- Review OCR suggestions
- Add or correct bills through a private link
- View HR comments and decisions

### HR

- Review the claim queue
- Inspect bills and OCR results
- Check policy findings
- Record an advance
- Approve, reject, or query a claim
- Replace lost employee follow-up links
- Edit policy limits

## Core process

```text
Submit claim -> Read bills -> Check policy -> HR review -> Final decision
```

If HR sends a query, employee edits return the claim to the HR review queue.
A query or rejection requires a comment.

## Implemented capabilities

- Local Tesseract OCR
- Optional PaddleOCR adapter
- OpenCV image preprocessing
- PDF selectable-text extraction
- GSTIN checksum validation
- Multiple bill uploads
- Exact duplicate detection
- Trip-date checks
- Policy-limit checks
- Bill previews
- Private follow-up links
- HR search and CSV export
- Review history
- Advisory document-quality warnings

## Important constraints

- OCR is a suggestion and can make mistakes.
- Employee identity is self-reported.
- HR must verify the employee and bill details.
- The app is for a local demonstration and uses SQLite.
- The Django development server is not for production use.
- Bill images and OCR text stay local unless the optional LLM is enabled.
- Policy coverage is partial. Missing rules are not silently invented.

## Policy limitations

The app does not fully implement:

- Travel-mode entitlements
- TRF or higher-mode approval
- Advance deadlines
- Five-working-day submission deadlines
- Own-arrangement allowances
- Non-reimbursable expense categories
- Overseas travel and guest expenses

These areas must not be presented as fully policy-compliant.
