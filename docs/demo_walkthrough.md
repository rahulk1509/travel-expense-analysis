# 5-Minute Live Demo

This walkthrough starts with **no claims, employees, or bills**. You create
one claim during the presentation and upload a real bill that you are allowed
to show. The app does not load sample or synthetic receipts.

## Prepare before presenting

### 1. Set up the project

In PowerShell, from the project folder:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Install Tesseract OCR. Check that PowerShell can find it:

```powershell
tesseract --version
```

If needed, set the executable path:

```powershell
$env:TESSERACT_CMD="C:\Program Files\Tesseract-OCR\tesseract.exe"
```

### 2. Prepare an empty application

```powershell
.\venv\Scripts\python.exe manage.py migrate
.\venv\Scripts\python.exe manage.py shell -c "exec(open(r'scripts/setup_roles.py', encoding='utf-8').read())"
.\venv\Scripts\python.exe manage.py shell -c "exec(open(r'scripts/seed_policy.py', encoding='utf-8').read())"
.\venv\Scripts\python.exe manage.py changepassword hr_demo
```

For an existing demo database, clear its claims and uploaded bills first:

```powershell
.\venv\Scripts\python.exe manage.py shell -c "exec(open(r'scripts/reset_data.py', encoding='utf-8').read())"
```

**Warning:** reset removes every claim, bill, trip, and employee from the
database, as well as uploaded bill files. It keeps the HR account and policy
settings. Use it only on the demo database.

Start the app:

```powershell
.\venv\Scripts\python.exe manage.py runserver 8000
```

Open two browser windows:

- Employee form: <http://127.0.0.1:8000/claims/new/>
- HR login: <http://127.0.0.1:8000/login/>

Log in as `hr_demo` using the password you set. Keep a real, non-confidential
bill photo or PDF ready on the presentation computer. Do not use a private
employee receipt unless you have permission to display it.

## Five-minute presentation

### 0:00–0:35 — Introduce the problem

> “Travel claims often arrive with several bill photos. HR has to read each
> bill, compare it with policy, and ask employees to correct missing details.
> This app brings bill submission, policy checks, and HR review into one
> workflow.”

Start on the empty HR dashboard. Point out that there are no preloaded claims.

### 0:35–1:45 — Create a claim live

Open **Submit a claim**. Enter the employee and trip details, then upload your
prepared bill. If you have more than one bill, use **Add another bill**.
Submit the form.

> “The employee enters the trip and can attach multiple bills in one claim.
> The employee does not need an account.”

The claim page opens first; a progress message appears while OCR and policy
checks run. Copy the private follow-up URL shown after submission; you will use
it in the employee part. Treat the URL like a password.

### Show a small bill photo

There is no separate workflow or minimum amount for a small receipt. Use a
real, non-confidential receipt photo that you are allowed to show. Photograph
the whole receipt in focus with the date and total readable, then upload it as
you would any other bill. OCR may miss small or faint text; verify its
suggestions and enter missing values manually. Do not use a generated or
synthetic receipt for the demo.

### 1:45–2:30 — Explain OCR suggestions

Show the new claim and its bill details. Point out the OCR fields and tell the
audience to compare them with the original bill.

> “OCR runs locally by default. It suggests the date, amount, vendor, GSTIN,
> and category. It can be wrong, so the employee or HR must check the values
> against the actual bill.”

If the scan is poor, correct the values manually instead of waiting for OCR to
be perfect.

### 2:30–3:35 — Review as HR

Switch to the HR browser. Open **Claims**, select the new claim, inspect the
bill preview and any policy flags. Show the search/filter controls and decision
panel.

> “HR sees the source bill, OCR suggestions, and policy findings together.
> A flag explains what needs attention; it does not make the decision for HR.”

Choose **Query** and add a clear comment, for example: “Please confirm the
bill date.” Do not submit a final decision yet.

### 3:35–4:25 — Show employee follow-up

Open the private follow-up URL copied after submission. Show the HR comment.
Correct the bill detail requested by HR and save.

> “The employee can return using this private link without creating an account.
> Saving a correction reruns the checks and moves the claim back to the HR
> queue as Submitted or Flagged.”

### 4:25–5:00 — Close

Switch back to HR and refresh the claim. Show that it is back in the review
queue. Point out the approve, query, and reject controls, CSV export, and
follow-up-link regeneration action.

> “The app helps collect and check claims, but HR remains responsible for
> verifying the employee, checking the bill, and making the final decision.
> Some policy rules and production deployment are outside this demo.”

## If something goes wrong

- **OCR cannot read the bill:** enter the date and amount manually; the upload
  should still be available.
- **Tesseract is missing:** show the claim form and HR workflow with manual
  entry. Do not claim OCR worked during this run.
- **The employee link is lost:** HR can regenerate it from the claim page.
  The new link invalidates the old one.
- **Need a clean start:** run `reset_data.py` using the command above. It
  permanently removes demo claims and uploaded bill files from that database.

## Notes

- Do not enable the optional LLM feature for this demo; it sends OCR text to an
  external provider.
- Blur and document-metadata messages are advisory only, not proof of editing.
- The policy engine covers only the rules listed in the README.
- Screenshots in the HR guide are documentation examples, not records loaded
  into the live application.
