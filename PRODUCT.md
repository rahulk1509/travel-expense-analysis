# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Two equal users:

- **Employees on field visits** — upload photos of travel bills against a trip and need to know quickly whether a bill will be reimbursed.
- **HR / finance reviewers** — work through submitted claims, decide approve / reject / query, and need violations already found and explained rather than hunting for them by eye.

## Product Purpose

Turn a pile of scanned travel bills from a windmill site visit into reviewed claims without HR reading every bill. The app extracts bill data, checks it against HR's travel policy, and presents each claim with its flags and settlement so HR can decide from one screen.

Success: HR spends minutes per claim instead of reading each bill, and out-of-policy or wrong bills are caught before payment.

## Positioning

The rulebook is data, not code. HR configures limits per **grade × city × category** in `PolicyLimit`; the app resolves the limit for the employee and the trip city, compares every bill against it, and writes a `Flag` carrying a readable reason. A spreadsheet cannot do this because the limit depends on three dimensions at once and must be re-evaluated on every upload.

## Operating Context

- Travel is grouped into trips (`Trip`): employee, source → city, date range, advance paid.
- The trip city selects the limit; bill dates outside the trip window are flagged.
- Employees are graded M1–M3; grade decides the limit.
- Categories: travel, hotel, food, local transport.
- Bills arrive as phone photos (JPG, PNG or WebP, 10 MB max), taken informally on site, often poor quality.
- HR owns the policy numbers and edits them in Django admin.

## Capabilities and Constraints

- Django + SQLite, server-rendered templates. No SPA, no UI build step.
- OCR runs locally through Tesseract (`expense/ocr.py`), with PaddleOCR as an optional second local engine (`OCR_PROVIDER=paddle`). **Hard constraint: bills never leave the machine.** Any future feature that ships a bill or its text to a third party breaks this.
- OCR only fills fields the employee left blank; typed values win.
- Flag types: `over_limit`, `duplicate`, `out_of_dates`, `missing`, `unclear`, `policy_missing`.
- A grade/city/category with no `PolicyLimit` row silently disables the check — hence a dedicated `policy_missing` flag.
- **Undecided:** authentication and roles. Review actions are currently unauthenticated, and no decision has been recorded on whether that is acceptable for real use.

## Evidence on Hand

- `docs/accuracy_report.md` — measured OCR accuracy on 30 SROIE receipts (Malaysian retail receipts, *not* Indian hotel bills): date 86.7%, amount 50.0%, vendor 20.0% in image mode (first-line rule, since replaced); plus 14 real Indian bills (10 printed, 4 handwritten) supplied by the mentor.
- `scripts/accuracy.py` with saved runs in `scripts/accuracy_text.txt` and `scripts/accuracy_image.txt`.
- `mentor_bills/` — the 14 real bill photos, kept local (not committed).

Absent, and must not be invented in copy or UI: any accuracy figure beyond the small 14-bill sample, any GSTIN accuracy number, customer names, testimonials, or time-savings claims. The report's own next step is to label 10–15 real Indian hotel bills before quoting any number.

## Product Principles

1. **Flag with a reason, not a score.** Every automated judgement says why, in words HR can paste into a query to the employee.
2. **The rulebook belongs to HR.** Limits come from data HR edits; never hardcode one, never guess a default.
3. **Unreadable is not wrong.** OCR failure and policy failure are different states and must look different.
4. **Never lose an upload.** A broken scan or a missing Tesseract must not cost the employee their bill.
5. **Bills stay on the machine.** Local processing is a product guarantee, not an implementation detail.
