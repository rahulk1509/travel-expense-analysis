"""Wipe the working data, keep the policy, leave one blank claim to upload into.

Deletes every flag, bill, claim, trip and employee, then starts the ids again at
1 so the first claim is C-1. Policy limits, city tiers and login users stay:
without them there is nothing to check a new bill against.

Finally it creates one empty trip and claim, so /upload/ has somewhere to put a
bill on a clean database:

    EMP-001 / M2 / Level 3, Chennai, 3-5 November 2026, no bills yet.

Run it any time (it is safe to repeat):

    .\\venv\\Scripts\\python manage.py shell -c "exec(open('scripts/reset_data.py', encoding='utf-8').read())"

The demo can be put back afterwards with scripts/demo_seed.py.
"""

import datetime as dt
from decimal import Decimal

from django.db import connection

from expense.models import Bill, Claim, Employee, Flag, PolicyLimit, Trip

# demo_seed points every demo bill at this file; deleting it would leave the
# restored demo with broken images.
KEEP_FILE = "bills/bill_01.jpg"


def clear():
    # One pass over the bills: remove the upload from disk before the row goes,
    # otherwise the file is orphaned. Flags come after, because Flag.bill
    # protects its bill with PROTECT.
    for bill in Bill.objects.all():
        if bill.file and bill.file.name != KEEP_FILE:
            bill.file.delete(save=False)

    Flag.objects.all().delete()
    Bill.objects.all().delete()
    Claim.objects.all().delete()
    Trip.objects.all().delete()
    Employee.objects.all().delete()

    # SQLite's AUTOINCREMENT keeps counting after a delete. Clear the counter so
    # the first claim is C-1 rather than C-30.
    with connection.cursor() as cursor:
        cursor.execute(
            "DELETE FROM sqlite_sequence WHERE name IN "
            "('expense_flag', 'expense_bill', 'expense_claim', "
            "'expense_trip', 'expense_employee')"
        )


def starter_claim():
    employee = Employee.objects.create(
        employee_code="EMP-001",
        name="Test Employee",
        phone="9000000000",
        email="test@example.com",
        department="Operations",
        grade="M2",  # M2 is Level 3 in the policy
    )
    trip = Trip.objects.create(
        employee=employee,
        source="Coimbatore",
        city="Chennai",  # Tier A
        # The mentor's sample bills are mostly dated 4 November 2026, and a hotel
        # bill is judged per night, so a one-night trip gives the honest figure:
        # one bill divided by one night.
        start_date=dt.date(2026, 11, 4),
        end_date=dt.date(2026, 11, 5),
        advance_amount=Decimal("0"),
    )
    return Claim.objects.create(trip=trip)


def main():
    clear()
    claim = starter_claim()
    print("cleared: no bills, no flags, no demo claims")
    print(f"starter claim C-{claim.id}: {claim.trip.employee.name}, "
          f"{claim.trip.city}, {claim.trip.start_date} to {claim.trip.end_date}")
    print("policy limits kept:", PolicyLimit.objects.count())


main()
