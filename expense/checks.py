from .models import Flag, PolicyLimit

def add_flag(claim, bill, flag_type, reason):
    # get_or_create: if this exact flag exists already, don't make a second one
    Flag.objects.get_or_create(
        claim=claim, bill=bill, flag_type=flag_type,
        defaults={"reason": reason},
    )

def check_claim(claim):
    trip = claim.trip
    for bill in claim.bill_set.all():
        unclear = []  # reasons why this bill cannot be fully checked

        # Date check
        if bill.bill_date is None:
            unclear.append("Bill date could not be read, needs manual entry")
        elif not (trip.start_date <= bill.bill_date <= trip.end_date):
            add_flag(claim, bill, "out_of_dates", "Bill date is outside the trip dates")

        # Amount and policy check
        if bill.amount is None:
            unclear.append("Bill amount could not be read, needs manual entry")
        else:
            limit = PolicyLimit.objects.filter(
                grade=trip.employee.grade, city=trip.city, category=bill.category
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