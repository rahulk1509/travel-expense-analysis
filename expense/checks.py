from decimal import Decimal

from .models import Bill, Flag, PolicyLimit


def add_flag(claim, bill, flag_type, reason):
    # get_or_create: if this exact flag exists already, don't make a second one
    Flag.objects.get_or_create(
        claim=claim, bill=bill, flag_type=flag_type,
        defaults={"reason": reason},
    )


def check_claim(claim):
    # Rebuild flags every run, so a fixed bill loses its old flags
    Flag.objects.filter(claim=claim).delete()
    # No bills attached: flag it and stop, since the other checks need bills
    if not claim.bill_set.exists():
        add_flag(claim, None, "missing", "No bills attached to this claim")
        return

    trip = claim.trip
    for bill in claim.bill_set.all():
        unclear = []  # reasons why this bill cannot be fully checked

        # Date check
        if bill.bill_date is None:
            unclear.append("Bill date could not be read, needs manual entry")
        elif not (trip.start_date <= bill.bill_date <= trip.end_date):
            add_flag(claim, bill, "out_of_dates",
                     "Bill date is outside the trip dates")

        # Amount and policy check
        if bill.amount is None:
            unclear.append("Bill amount could not be read, needs manual entry")
        else:
            limit = PolicyLimit.objects.filter(
                grade=trip.employee.grade,
                city=trip.city,
                category=bill.category,
            ).first()
            if limit is None:
                add_flag(claim, bill, "policy_missing",
                         "No policy limit set for this grade, city and category")
            elif bill.amount > limit.limit_amount:
                add_flag(claim, bill, "over_limit",
                         f"Amount {bill.amount} exceeds the limit {limit.limit_amount}")

        # One unclear flag per bill, listing everything that is missing
        if unclear:
            add_flag(claim, bill, "unclear", "; ".join(unclear))

        # Duplicate check: same date, amount and GSTIN on an earlier bill
        if bill.bill_date is not None and bill.amount is not None:
            original = Bill.objects.filter(
                bill_date=bill.bill_date,
                amount=bill.amount,
                claim__trip__employee=trip.employee,
                gst_number=bill.gst_number,
                id__lt=bill.id,
            ).first()
            if original:
                add_flag(claim, bill, "duplicate",
                         f"Same date, amount and GSTIN as bill {original.id}")


def claim_settlement(claim):
    # Add up every bill amount; a bill with no amount counts as nothing
    total = Decimal("0")
    for bill in claim.bill_set.all():
        if bill.amount is not None:
            total += bill.amount

    advance = claim.trip.advance_amount  # the advance taken before the trip
    balance = total - advance
    return total, advance, balance