"""Build a repeatable demo dataset for the travel expense app.

Only touches employees whose employee_code starts with DEMO-, so your own
records are never deleted. Run it before every demo; it wipes and rebuilds
just the demo rows, so the story is always the same.

    .\\venv\\Scripts\\python manage.py shell -c "exec(open('scripts/demo_seed.py').read())"

The flags are not written by hand: check_claim() runs the real policy rules
against the limits loaded by scripts/seed_policy.py, so what you see on screen
is what the application actually decided.
"""

import datetime as dt
import hashlib
import secrets
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from PIL import Image, ImageDraw, ImageFont

from expense.checks import check_claim, sync_claim_status
from expense.models import (
    Bill,
    Claim,
    ClaimReview,
    Employee,
    Flag,
    Trip,
    TripReview,
)

PREFIX = "DEMO-"
SAMPLE_BILL = "bills/bill_01.jpg"  # the receipt already sitting in media/
BASE_DIR = Path(__file__).resolve().parent.parent


def reset_demo_rows():
    """Delete only DEMO- rows. Child first: the foreign keys use PROTECT.

    Flags first: Flag.bill protects the bill it points at, so deleting bills
    while a flag still references them raises ProtectedError.
    """
    employees = Employee.objects.filter(employee_code__startswith=PREFIX)
    claims = Claim.objects.filter(trip__employee__in=employees)
    ClaimReview.objects.filter(claim__in=claims).delete()
    TripReview.objects.filter(trip__employee__in=employees).delete()
    Flag.objects.filter(claim__in=claims).delete()
    Bill.objects.filter(claim__in=claims).delete()
    claims.delete()
    Trip.objects.filter(employee__in=employees).delete()
    employees.delete()


def create_sample_bill():
    """Write an obviously synthetic receipt used by demo claims."""
    path = Path(settings.MEDIA_ROOT) / SAMPLE_BILL
    path.parent.mkdir(parents=True, exist_ok=True)

    image = Image.new("RGB", (720, 900), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default()
    lines = [
        "SAMPLE RECEIPT - DEMO DATA ONLY",
        "",
        "Travel Expense Analysis",
        "Coimbatore",
        "",
        "Room charge                 Rs 3,200.00",
        "GST                            Rs 400.00",
        "-----------------------------------------",
        "TOTAL                        Rs 3,600.00",
        "",
        "Date: 21 Dec 2026",
        "",
        "Synthetic image; claim amounts vary by example.",
        "Not a real vendor invoice.",
    ]
    for index, line in enumerate(lines):
        draw.text((40, 45 + index * 48), line, fill="black", font=font)
    image.save(path, format="JPEG", quality=90)


def seed_limits():
    # The limits come from the policy document, not from this file. Running the
    # seeder here keeps the demo reproducible with one command.
    with open(BASE_DIR / "scripts" / "seed_policy.py", encoding="utf-8") as handle:
        exec(compile(handle.read(), "scripts/seed_policy.py", "exec"),
             {"__name__": "__demo__"})


def make_employee(code, name, grade, department):
    return Employee.objects.create(
        employee_code=PREFIX + code,
        name=name,
        phone="9000000000",
        email=f"{code.lower()}@leapgreenenergy.com",
        department=department,
        grade=grade,
    )


def make_claim(employee, city, start, nights, bills, advance=0, status=None,
               claim_id=None):
    trip = Trip.objects.create(
        employee=employee,
        # Demo trips are intercity: a same-city "Coimbatore to Coimbatore"
        # route reads like a bug on screen.
        source="Chennai" if city == "Coimbatore" else "Coimbatore",
        city=city,
        start_date=start,
        end_date=start + dt.timedelta(days=nights),
        advance_amount=Decimal(advance),
        status=Trip.Status.COMPLETED,
    )
    # A fixed id keeps the demo script honest: reseeding the night before a
    # walkthrough must not renumber the claims the script tells the mentor to
    # open. AUTOINCREMENT would otherwise hand out C-29 the second time.
    # If a real claim already owns that id, leave it alone and take the next.
    if claim_id and Claim.objects.filter(pk=claim_id).exists():
        print(f"  ! claim {claim_id} is taken; this one gets a new id")
        claim_id = None
    claim = Claim.objects.create(id=claim_id, trip=trip) if claim_id else (
        Claim.objects.create(trip=trip)
    )
    for bill in bills:
        Bill.objects.create(
            claim=claim,
            file=SAMPLE_BILL,
            category=bill["category"],
            bill_date=bill.get("date", start),
            amount=Decimal(bill["amount"]),
            vendor_name=bill.get("vendor", "Sample Vendor"),
            gst_number=bill.get("gst", ""),
            nights=bill.get("nights", 1),
            tax_amount=Decimal(bill["tax"]) if bill.get("tax") else None,
            no_receipt_needed=bill.get("small", False),
        )
    check_claim(claim)
    if status:
        claim.status = status
        if status == Claim.Status.QUERY:
            token = secrets.token_urlsafe(32)
            claim.followup_token_hash = hashlib.sha256(
                token.encode("utf-8")
            ).hexdigest()
            claim.hr_comment = (
                "Please check the bill details and correct any missing "
                "information."
            )
        claim.save(
            update_fields=["status", "followup_token_hash", "hr_comment"]
        )
        if status == Claim.Status.QUERY:
            print(
                f"Demo employee link for C-{claim.id} "
                f"(copy now): /claims/{claim.id}/access/{token}/"
            )
    return claim


def main():
    reset_demo_rows()
    seed_limits()
    create_sample_bill()

    day = dt.date.today() - dt.timedelta(days=3)

    # 1. Clean claim: a 3-night stay at 933 a night against a 5,000 a night
    #    limit for Level 3 in an "other city". Nothing to do but approve.
    clean = make_claim(
        make_employee("01", "Priya Raman", "M2", "Sales"),
        "Coimbatore", day, 3,
        [{"category": "hotel", "amount": "3200", "tax": "400", "nights": 3,
          "vendor": "Hotel Annapoorna"}],
        claim_id=20,
    )

    # 2. Over limit: Level 2 in an other city may spend 6,000 a night. Two
    #    nights at 28,000 including tax is 11,250 a night after tax.
    over = make_claim(
        make_employee("02", "Arjun Menon", "M1", "Projects"),
        "Coimbatore", day, 2,
        [{"category": "hotel", "amount": "28000", "tax": "2500", "nights": 2,
          "vendor": "Le Meridien"}],
        claim_id=21,
    )

    # 3. Duplicate: the same bill submitted twice.
    dup = make_claim(
        make_employee("04", "Karthik Iyer", "M2", "Operations"),
        "Coimbatore", day, 3,
        [
            {"category": "travel", "amount": "2400", "vendor": "IndiGo",
             "date": day, "gst": "33ABCDE1234F1Z7"},
            {"category": "travel", "amount": "2400", "vendor": "IndiGo",
             "date": day, "gst": "33ABCDE1234F1Z7"},
        ],
        claim_id=22,
    )

    # 4. Out of dates: a taxi bill from before the trip began.
    dated = make_claim(
        make_employee("05", "Sneha Pillai", "M1", "Sales"),
        "Coimbatore", day, 2,
        [{"category": "local_transport", "amount": "280", "vendor": "Ola",
          "date": day - dt.timedelta(days=9), "small": True}],
        claim_id=23,
    )

    # 5. A limit the policy does not set: boarding for Levels 1-4 is
    #    "reasonable actuals", so the app reports that instead of guessing.
    no_policy = make_claim(
        make_employee("06", "Vignesh Kumar", "M2", "Field Service"),
        "Chennai", day, 3,
        [{"category": "food", "amount": "600", "vendor": "Saravana Bhavan"}],
        claim_id=24,
    )

    # 6. Two problems at once, plus a real advance to show the settlement.
    mixed = make_claim(
        make_employee("07", "Naveen Prasad", "M3", "Operations"),
        "Coimbatore", day, 2,
        [
            {"category": "hotel", "amount": "34000", "tax": "3000", "nights": 2,
             "vendor": "Radisson"},
            {"category": "food", "amount": "1200", "vendor": "Copper Chimney",
             "date": day - dt.timedelta(days=6)},
        ],
        advance=5000,
        claim_id=25,
    )

    # Already decided, so the list looks like a working queue rather than a
    # fresh install: one approved, one rejected, one out for query.
    make_claim(
        make_employee("03", "Divya Suresh", "M3", "Finance"),
        "Coimbatore", day, 2,
        [{"category": "travel", "amount": "1800", "vendor": "Air India"}],
        status=Claim.Status.APPROVED,
        claim_id=26,
    )
    make_claim(
        make_employee("08", "Lakshmi Nair", "M1", "HR"),
        "Coimbatore", day, 1,
        [{"category": "food", "amount": "700", "vendor": "Saravana Bhavan"}],
        status=Claim.Status.REJECTED,
        claim_id=27,
    )
    make_claim(
        make_employee("09", "Suresh Babu", "M2", "Field Service"),
        "Coimbatore", day, 2,
        [{"category": "local_transport", "amount": "520", "vendor": "Fast Track",
          "small": True}],
        status=Claim.Status.QUERY,
        claim_id=28,
    )

    # Point the fresh findings at the claims that need a decision, using the
    # same rule the upload view uses: a policy gap alone is a note, not a flag.
    for claim in (clean, over, dup, dated, no_policy, mixed):
        sync_claim_status(claim)

    print("demo claims:", Claim.objects.filter(
        trip__employee__employee_code__startswith=PREFIX).count())
    for claim in Claim.objects.filter(
            trip__employee__employee_code__startswith=PREFIX).order_by("-id"):
        kinds = ", ".join(sorted({f.flag_type for f in claim.flag_set.all()})) or "clean"
        print(f"  C-{claim.id:<4} {claim.trip.employee.name:<16} "
              f"{claim.status:<10} {claim.trip.city:<12} {kinds}")


main()
