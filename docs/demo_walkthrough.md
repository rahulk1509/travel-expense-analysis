# 5-Minute Demo Walkthrough

## Before the presentation

### Start from a fresh checkout

Open PowerShell in the project folder:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Install Tesseract OCR and make sure it runs:

```powershell
tesseract --version
```

If it is installed but not on `PATH`, set its executable:

```powershell
$env:TESSERACT_CMD="C:\Program Files\Tesseract-OCR\tesseract.exe"
```

Prepare the application:

```powershell
.\venv\Scripts\python.exe manage.py migrate
.\venv\Scripts\python.exe manage.py shell -c "exec(open(r'scripts/setup_roles.py', encoding='utf-8').read())"
.\venv\Scripts\python.exe manage.py shell -c "exec(open(r'scripts/seed_policy.py', encoding='utf-8').read())"
.\venv\Scripts\python.exe manage.py changepassword hr_demo
.\venv\Scripts\python.exe manage.py shell -c "import runpy; runpy.run_path(r'scripts/demo_seed.py')"
```

**Keep the terminal open.** The demo seed prints a one-time employee follow-up
link for the Query claim. Copy that link before you continue.

Start the app:

```powershell
.\venv\Scripts\python.exe manage.py runserver 8000
```

Open two browser windows:

- HR: <http://127.0.0.1:8000/login/>
- Employee submission: <http://127.0.0.1:8000/claims/new/>

Log in as `hr_demo` with the password you just set. The seeded bills are
synthetic and are clearly marked as demo data; they do not contain real
employee receipts.

## Five-minute presentation

### 0:00–0:40 — Problem and purpose

> “Travel claims often arrive as several bill photos. HR has to read each one,
> compare it with policy, and ask employees to fix missing details. This app
> brings the submission, bill checks, and HR decision into one workflow.”

Open the HR dashboard. Point out total spend, bills counted, and flagged claims.

### 0:40–1:25 — Claim queue

Open **Claims**. Show the status filters and search box.

> “HR can focus on the claims that need attention and search by employee,
> employee code, city, or claim number.”

### 1:25–2:20 — OCR and policy finding

Open claim **C-21**. Show its bill and the over-limit finding.

> “The app reads the bill locally and suggests values. It compares eligible
> costs with configured policy limits. OCR is not treated as proof: HR checks
> the original bill before deciding.”

Expand **Preview** to show the bill image. Mention that demo bills are
synthetic.

### 2:20–3:10 — HR decision

Show the decision panel and the comment field.

> “HR can approve, query, or reject. A query or rejection requires a comment,
> so the employee knows what to fix or why the claim was declined.”

Do not submit a final decision unless you intend to change the demo state.

### 3:10–4:10 — Employee follow-up

Open the one-time employee link printed by the seeder (C-28). Show the HR
comment and the option to add or edit a bill.

> “Employees do not need an account. The private link is a secret for this
> claim. When an employee changes a bill, the app rechecks it and returns the
> claim to HR as Submitted or Flagged.”

Optionally demonstrate the edit if you have time. Make a small correction and
save; the claim status will change and the link remains usable until a final
decision.

### 4:10–5:00 — Controls and close

Return to HR. Point out the **Regenerate follow-up link** button, CSV export,
and optional policy admin.

> “If a link is lost, HR can replace it; the old link stops working. The app
> also exports claim data for reporting. Some travel-policy rules are not
> implemented yet, so HR remains responsible for confirming policy coverage
> and the final decision.”

## If something goes wrong

- **No Tesseract:** demo the seeded claims; their bill values are already
  prepared. Explain that OCR will ask for manual entry if it cannot read a
  live upload.
- **Wrong claim IDs:** open the IDs printed by the seed script; an existing
  non-demo record may already use C-20 to C-28.
- **Lost employee link:** rerun the demo seed and copy the new link it prints.
- **Changed demo data:** reseeding replaces only records whose employee code
  starts with `DEMO-`.
- **Start over after the demo:** run the reset command in the README. It
  removes claims, bills, trips, and employees but keeps policy and HR accounts.

## Important points to say accurately

- Tesseract runs locally by default. The optional LLM feature is disabled.
- OCR values are suggestions that require a human check.
- Blur and document-metadata messages are advisory only, not proof of editing.
- The policy engine covers only the rules listed in the README.
- This project is locally tested; production hosting and deployment are separate.
