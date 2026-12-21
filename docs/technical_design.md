# Technical Design

## System overview

The application is a Django monolith. Public employee forms create a trip,
claim, and one or more bill records. Uploaded files stay in local media
storage. The local OCR and rule engine populate suggestions and policy flags;
HR uses authenticated pages to review the evidence and record an auditable
decision.

```mermaid
flowchart LR
    E[Employee browser] -->|trip + multiple bills| W[Django public workflow]
    W --> DB[(SQLite database)]
    W --> FS[(Local bill files)]
    FS --> OCR[PDF text extraction or local OCR]
    OCR --> EX[Field extraction + validation]
    EX --> CK[Policy checks]
    CK --> DB
    H[HR browser] -->|authenticated| R[Django review queue]
    R --> DB
    R --> FS
    R -->|approve / query / reject + comment| DB
    E -->|private follow-up link| W
```

## Data model

```mermaid
erDiagram
    USER ||--o| PROFILE : has
    USER ||--o{ CLAIM_REVIEW : records
    USER ||--o{ TRIP_REVIEW : records
    EMPLOYEE ||--o{ TRIP : takes
    USER o|--o| EMPLOYEE : legacy_account
    TRIP ||--o{ CLAIM : has
    TRIP ||--o{ TRIP_REVIEW : audit
    CLAIM ||--o{ BILL : contains
    CLAIM ||--o{ FLAG : raises
    CLAIM ||--o{ CLAIM_REVIEW : audit
    BILL o|--o{ FLAG : evidence
```

`Employee` stores identity and grade; `Trip` stores destination and dates;
`Claim` is the submitted expense set. `Bill` stores extracted/corrected fields,
the uploaded file's SHA-256, OCR provenance, and non-decisional document
advisories. `Flag` records policy findings. `ClaimReview` and `TripReview`
preserve reviewer, previous/new status, comment, and timestamp. `Profile`
distinguishes HR from legacy employee accounts. `PolicyLimit` and `CityTier`
hold editable policy configuration; `PolicyLimit` stores the tier code as a
choice rather than a foreign key to `CityTier`. A blank limit represents
reasonable actuals and requires HR judgement.

## OCR and policy pipeline

1. Validate file extension and size; store the file and compute its SHA-256.
2. For PDFs, extract selectable text from pages first. Render pages without
   selectable text for OCR; process at most ten pages.
3. For images, apply EXIF orientation, convert to grayscale, upscale small
   images, and use CLAHE contrast enhancement before Tesseract. `TESSERACT_CMD`
   overrides `shutil.which("tesseract")` when the executable is not on PATH.
4. Extract date, amount, vendor, GSTIN, and category. GSTIN candidates must
   satisfy both the expected shape and the mod-36 checksum. OCR only fills
   blanks; employee-entered values remain authoritative.
5. Run checks for policy limits, bill dates, and exact-file duplicates. OCR
   work and claim checks happen outside the short database transaction used to
   save uploads, avoiding a long SQLite write lock.
6. Store blur and PDF metadata observations in `document_advisories`. These
   checks are heuristic and advisory only: they never create a policy decision
   or automatically reject a claim.

Tesseract is the default local engine. PaddleOCR is an optional local engine
selected with `OCR_PROVIDER=paddle`; it can be slower and is not included in
the measured Tesseract accuracy results. The optional LLM path is disabled by
default; when explicitly configured, it sends OCR text and not source images.

## Access and security model

- HR pages, claim decisions, the admin, and CSV export require an HR role.
- Employee submissions are public, but follow-up access requires a random
  high-entropy token. The app stores only its SHA-256 hash and compares it
  safely; regenerating a link invalidates the previous token.
- Follow-up responses use `no-store`, `no-referrer`, and `noindex` headers.
- Upload suffixes and maximum size are restricted. Bill responses set
  `X-Content-Type-Options: nosniff`.
- Exact SHA-256 matching finds byte-identical uploads across employees. It
  cannot prove an image was not altered before upload.
- Review comments and status transitions are retained in review records.
- OCR and document metadata are not evidence of fraud. HR must inspect the
  source document and make the decision.

Production deployment still needs environment-specific secrets, HTTPS,
trusted hosts, email/link-delivery decisions, backups, and operational
monitoring. The development server is not a production server.

## Database choice

SQLite is the default for a single-machine demonstration and keeps setup
simple. OCR is deliberately outside write transactions, but SQLite still
serializes concurrent writers and is not the recommended database for a
multi-user production deployment. PostgreSQL is not currently configurable in
this project; production would require database settings via environment
variables, a PostgreSQL driver, migration testing, and backup/restore
procedures.
