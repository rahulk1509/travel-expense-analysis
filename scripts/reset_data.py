"""Wipe claims, bills, trips and employees while keeping policy and HR accounts.

Run with:

    .\\venv\\Scripts\\python.exe manage.py shell -c "exec(open('scripts/reset_data.py', encoding='utf-8').read())"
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
)


def clear():
    for bill in Bill.objects.all():
        if bill.file:
            bill.file.delete(save=False)

    ClaimReview.objects.all().delete()
    Flag.objects.all().delete()
    Bill.objects.all().delete()
    Claim.objects.all().delete()
    Trip.objects.all().delete()
    Employee.objects.all().delete()

    # Reset sqlite autoincrement counters so the next claim is C-1.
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
