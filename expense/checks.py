from collections import defaultdict
from decimal import Decimal

from .models import Bill, CityTier, Claim, Flag, PolicyLimit

# Which policy rule a bill is judged under. Travel and local transport have no
# per-day money limit in the policy: they are governed by mode entitlements
# (II AC, Indigo or equivalent), which this app does not model. So they are not
# compared against a rupee limit at all - inventing one would be worse than
# saying nothing.
LIMIT_CATEGORY = {
    "hotel": PolicyLimit.ACCOMMODATION,
    "food": PolicyLimit.BOARDING,
}


def add_flag(claim, bill, flag_type, reason):
    # get_or_create: if this exact flag exists already, don't make a second one
    Flag.objects.get_or_create(
        claim=claim, bill=bill, flag_type=flag_type,
        defaults={"reason": reason},
    )


def _tier_for(city):
    # The policy prices cities by tier: Tier C is "other cities", i.e. the
    # default bucket. Only the named A and B cities need a row, so an unlisted
    # city gets C rather than a flag - that is what the document says.
    # Strip and ignore case: "Chennai " typed into admin must not become Tier C.
    row = CityTier.objects.filter(city__iexact=(city or "").strip()).first()
    return row.tier if row else "C"


def _limit_for(level, tier, category):
    if level is None:
        return None
    return PolicyLimit.objects.filter(
        level=level, city_tier=tier, category=category
    ).first()


def _limit_problem(level, tier, limit, category):
    """Say why a limit cannot be applied, or None when it can be."""
    if level is None:
        return "This employee's grade has no policy level configured"
    if limit is None:
        return f"No {category} limit set for Level {level}, Tier {tier} city"
    if limit.limit_per_day is None:
        # The policy says "reasonable actuals" here. There is no number to
        # compare against, so HR decides; the app must not pretend otherwise.
        return (
            f"{category.capitalize()} for Level {level} is 'reasonable actuals' "
            f"in the policy - HR judgement required"
        )
    return None


def _biggest(bills):
    # A flag points at one bill, so point it at the one carrying the money
    return max(bills, key=lambda bill: bill.amount or 0)


def check_claim(claim):
    # Rebuild flags every run, so a fixed bill loses its old flags
    Flag.objects.filter(claim=claim).delete()
    # No bills attached: flag it and stop, since the other checks need bills
    if not claim.bill_set.exists():
        add_flag(claim, None, "missing", "No bills attached to this claim")
        return

    trip = claim.trip
    level = trip.employee.level
    tier = _tier_for(trip.city)

    accommodation = []
    # Boarding is limited per day, so food bills are grouped by their date
    boarding = defaultdict(list)

    for bill in claim.bill_set.all():
        unclear = []  # reasons why this bill cannot be fully checked

        if not bill.category:
            unclear.append("Bill category could not be determined")

        if bill.file_sha256 and bill.calculate_file_sha256() != bill.file_sha256:
            unclear.append(
                "Uploaded file changed after it was first received; inspect it"
            )

        # Date check
        if bill.bill_date is None:
            # A receipt-free small charge is written by hand, so nothing can be
            # read from it; that is expected, not a problem to report. The
            # exemption only covers auto fare, tips and porter charges: a hotel
            # bill ticking the box must not silence its missing date.
            exempt = (
                bill.no_receipt_needed and bill.category == "local_transport"
            )
            if not exempt:
                unclear.append("Bill date could not be read, needs manual entry")
        elif not (trip.start_date <= bill.bill_date <= trip.end_date):
            add_flag(claim, bill, "out_of_dates",
                     "Bill date is outside the trip dates")

        # The amount is needed whatever the policy says about receipts: a claim
        # cannot be totalled without it.
        if bill.amount is None:
            unclear.append("Bill amount not entered")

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
                # Name the claim, not a database id: HR reads this reason and
                # needs to know where to look, and bill ids mean nothing on screen.
                where = ("another bill in this claim" if original.claim_id == claim.id
                         else f"a bill already in claim C-{original.claim_id}")
                add_flag(claim, bill, "duplicate",
                         f"Same date, amount and GSTIN as {where}")

        if bill.file_sha256:
            original_file = Bill.objects.filter(
                file_sha256=bill.file_sha256,
                id__lt=bill.id,
            ).first()
            if original_file:
                where = (
                    "another bill in this claim"
                    if original_file.claim_id == claim.id
                    else f"a bill already in claim C-{original_file.claim_id}"
                )
                add_flag(
                    claim,
                    bill,
                    "duplicate",
                    f"Exact same uploaded file as {where}",
                )

        # Route the bill to its money rule. Bills with no amount cannot be
        # judged, and were already reported as unclear above.
        rule = LIMIT_CATEGORY.get(bill.category)
        if rule is None or bill.amount is None:
            continue
        if rule == PolicyLimit.ACCOMMODATION:
            accommodation.append(bill)
        elif bill.bill_date is None:
            # Already reported as unclear above. A bill with no date cannot be
            # assigned to a day, so it must not be added to another day's total:
            # that would charge one day for money that may belong to another.
            continue
        else:
            boarding[bill.bill_date].append(bill)

    # Accommodation: the policy caps room charges per night, excluding taxes.
    # Each hotel bill is judged on the nights it covers. Dividing the total by
    # the trip length would let a single night of a long trip pass unnoticed.
    if accommodation:
        limit = _limit_for(level, tier, PolicyLimit.ACCOMMODATION)
        problem = _limit_problem(level, tier, limit, "accommodation")
        if problem:
            add_flag(claim, _biggest(accommodation), "policy_missing", problem)
        else:
            for bill in accommodation:
                room = bill.amount - (bill.tax_amount or Decimal("0"))
                room = max(room, Decimal("0"))
                nights = bill.nights or 1
                per_night = room / nights
                if per_night > limit.limit_per_day:
                    add_flag(
                        claim, bill, "over_limit",
                        f"Rs {per_night:,.0f} per night exceeds the "
                        f"Rs {limit.limit_per_day:,.0f} accommodation limit for "
                        f"Level {level}, Tier {tier} city",
                    )

    # Boarding: the same daily cap applies to each day of the trip, so the day
    # is the unit, not the bill. Two meals on one day are added together.
    if boarding:
        limit = _limit_for(level, tier, PolicyLimit.BOARDING)
        problem = _limit_problem(level, tier, limit, "boarding")
        if problem:
            all_bills = [bill for bills in boarding.values() for bill in bills]
            add_flag(claim, _biggest(all_bills), "policy_missing", problem)
        else:
            for day, bills in boarding.items():
                total = sum((bill.amount for bill in bills), Decimal("0"))
                if total > limit.limit_per_day:
                    when = day.strftime("%d %b %Y")
                    add_flag(
                        claim, _biggest(bills), "over_limit",
                        f"Rs {total:,.0f} on {when} exceeds the "
                        f"Rs {limit.limit_per_day:,.0f} boarding limit for "
                        f"Level {level}, Tier {tier} city",
                    )


# Flags that are somebody's fault or somebody's problem. policy_missing is
# neither: the policy simply has no number for that cell, and the app says so
# instead of guessing. Counting it as "flagged" would fill HR's queue with
# normal meal bills and make the Flagged counter meaningless.
DECISION_FLAG_TYPES = ("over_limit", "duplicate", "out_of_dates", "missing", "unclear")


def sync_claim_status(claim, force=False):
    """Point a waiting claim's status at what the last policy check found.

    Only a claim still waiting for HR moves. Once a person has approved,
    rejected or queried it, that decision stands against the bills it saw:
    correcting a typo afterwards must not silently reopen the claim.

    A new bill is different evidence, so the upload view passes force=True and
    the claim goes back into the queue.
    """
    if not force and claim.status not in (
        Claim.Status.SUBMITTED, Claim.Status.FLAGGED
    ):
        return claim.status

    claim.status = (
        Claim.Status.FLAGGED if claim.flag_set.filter(
            flag_type__in=DECISION_FLAG_TYPES
        ).exists() else Claim.Status.SUBMITTED
    )
    claim.save(update_fields=["status"])
    return claim.status


def claim_settlement(claim):
    # Add up every bill amount; a bill with no amount counts as nothing
    total = Decimal("0")
    for bill in claim.bill_set.all():
        if bill.amount is not None:
            total += bill.amount

    advance = claim.trip.advance_amount  # the advance taken before the trip
    balance = total - advance
    return total, advance, balance
