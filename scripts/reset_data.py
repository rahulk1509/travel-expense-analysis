"""Wipe claims and uploads while keeping policy settings and HR accounts.

Deletes every flag, bill, claim, trip and employee, then starts the ids again at
1. Policy limits, city tiers and login users stay, but no sample claim or
employee is created. Employees submit a new claim through the public form.

Run it any time (it is safe to repeat):

    .\\venv\\Scripts\\python manage.py shell -c "exec(open('scripts/reset_data.py', encoding='utf-8').read())"

The demo can be put back afterwards with scripts/demo_seed.py.
"""

from django.db import connection

from expense.models import (
    Bill,
    Claim,
    ClaimReview,
    Employee,
    Flag,
    PolicyLimit,
    Trip,
    TripReview,
)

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

    ClaimReview.objects.all().delete()
    TripReview.objects.all().delete()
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


def main():
    clear()
    print("cleared: no bills, claims, trips, or employees")
    print("policy limits kept:", PolicyLimit.objects.count())


main()
