# Technical Design

## Architecture

The project is a server-rendered Django application.

```mermaid
flowchart LR
    E[Employee] -->|Trip and bills| P[Public submission]
    P --> O[Local OCR]
    O --> C[Policy checks]
    C --> D[(Django database)]
    D --> H[HR review]
    H --> R[Decision and review history]
    R --> E
```

The browser submits files to Django. Django stores the bill files locally,
runs OCR, validates extracted values, creates policy findings, and returns
pages for HR review.

## Main data

| Model | Purpose |
|---|---|
| Employee | Employee code, name, department, grade |
| Trip | Source, destination, dates, advance |
| Claim | Submitted claim and status |
| Bill | Uploaded file and bill details |
| Flag | Policy finding linked to a claim or bill |
| ClaimReview | HR decision history |
| PolicyLimit | Limit for grade level, city tier, and category |
| CityTier | City-to-tier mapping |

```mermaid
erDiagram
    EMPLOYEE ||--o{ TRIP : takes
    TRIP ||--o{ CLAIM : has
    CLAIM ||--o{ BILL : contains
    CLAIM ||--o{ FLAG : raises
    CLAIM ||--o{ CLAIM_REVIEW : records
    BILL o|--o{ FLAG : supports
```

## Claim processing

1. The public form validates employee and trip information.
2. Bill files are checked for allowed types and maximum size.
3. Django saves the claim and bill records.
4. The bill's SHA-256 hash is calculated.
5. OCR reads the bill and fills blank fields only.
6. Employee-entered values remain unchanged.
7. GSTIN values are checked for shape and checksum.
8. Policy checks create or remove flags.
9. HR receives the claim for review.

OCR work happens outside the database transaction used to save uploads.

## OCR pipeline

### Images

1. Apply EXIF orientation.
2. Convert to grayscale.
3. Upscale small images.
4. Improve local contrast with CLAHE.
5. Run Tesseract.

`TESSERACT_CMD` can select an executable. The system also checks `PATH`.

### PDFs

1. Try to extract selectable text.
2. If a page has no selectable text, render it and run OCR.
3. Process at most ten pages.

### Optional PaddleOCR

Set `OCR_PROVIDER=paddle` to use PaddleOCR instead of Tesseract.
PaddleOCR is slower on the internship laptop and remains optional.

## Policy engine

Policy limits are data in `PolicyLimit`, not hard-coded rules.

The policy lookup uses:

- Employee grade
- Grade-to-policy-level mapping
- City tier
- Expense category

Rules include:

- Hotel room charge compared per bill night
- Boarding amounts summed per date
- Trip-date validation
- Exact duplicate hash detection
- Missing policy-limit reporting

The app does not automatically decide when a rule is not configured.
It reports `policy_missing` for HR judgement.

## Duplicate detection

The app stores a SHA-256 hash for every bill.

It detects byte-identical files:

- Across employees
- Across claims
- Inside the same claim

It does not prove that an image was edited before upload.

## Document advisories

The app can report:

- Low image sharpness
- Editing software in image metadata
- PDF creation/modification date differences
- PDF editor software names

These are advisory only. They are not proof of alteration and never block or
automatically reject a claim.

## Security

- Only HR profiles can open HR pages and review claims.
- Employee pages require a random high-entropy follow-up token.
- The database stores only a SHA-256 hash of the token.
- Regenerating a link invalidates the previous link.
- Bill responses use private cache and content-type protections.
- Upload size and file extensions are validated.
- CSV text fields are protected against spreadsheet formula injection.
- Query and rejection decisions require a comment.

## Database choice

SQLite is the default local database. It is suitable for demonstration and
one-machine use.

PostgreSQL is not currently configured. A production deployment would require:

- Environment-based database settings
- PostgreSQL driver and hosting
- Migration testing
- Backups
- Concurrent-user testing

## Production items not completed

- HTTPS and secure cookies
- Production secret key
- Trusted host configuration
- HSTS
- Production database
- Backup and restore
- Email or secure link delivery
- Monitoring and logging
- Hosting and deployment process
