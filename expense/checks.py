from collections import defaultdict
from decimal import Decimal

from .models import Bill, CityTier, Claim, Flag, PolicyLimit

# Travel and local transport have no per-day rupee limit in this app.
LIMIT_CATEGORY = {
    "hotel": PolicyLimit.ACCOMMODATION,
    "food": PolicyLimit.BOARDING,
}


def add_flag(claim, bill, flag_type, reason):
    Flag.objects.get_or_create(
        claim=claim, bill=bill, flag_type=flag_type,
        defaults={"reason": reason},
    )


def _tier_for(city):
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
        return (
            f"{category.capitalize()} for Level {level} is 'reasonable actuals' "
            f"in the policy - HR judgement required"
        )
    return None


def _biggest(bills):
    return max(bills, key=lambda bill: bill.amount or 0)


def check_claim(claim):
    Flag.objects.filter(claim=claim).delete()
    if not claim.bill_set.exists():
        add_flag(claim, None, "missing", "No bills attached to this claim")
        return

    trip = claim.trip
    level = trip.employee.level
    tier = _tier_for(trip.city)

    accommodation = []
    boarding = defaultdict(list)

    for bill in claim.bill_set.all():
        unclear = []

        if not bill.category:
            unclear.append("Bill category could not be determined")

        if bill.file_sha256 and bill.calculate_file_sha256() != bill.file_sha256:
            unclear.append(
                "Uploaded file changed after it was first received; inspect it"
            )

        if bill.bill_date is None:
            # No-receipt exemption applies only to local transport.
            exempt = (
                bill.no_receipt_needed and bill.category == "local_transport"
            )
            if not exempt:
                unclear.append("Bill date could not be read, needs manual entry")
        elif not (trip.start_date <= bill.bill_date <= trip.end_date):
            add_flag(claim, bill, "out_of_dates",
                     "Bill date is outside the trip dates")

        if bill.amount is None:
            unclear.append("Bill amount not entered")

        if unclear:
            add_flag(claim, bill, "unclear", "; ".join(unclear))

        # Matching date, amount and GSTIN on an earlier bill for this employee.
        if bill.bill_date is not None and bill.amount is not None:
            original = Bill.objects.filter(
                bill_date=bill.bill_date,
                amount=bill.amount,
                claim__trip__employee=trip.employee,
                gst_number=bill.gst_number,
                id__lt=bill.id,
            ).first()
            if original:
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

        rule = LIMIT_CATEGORY.get(bill.category)
        if rule is None or bill.amount is None:
            continue
        if rule == PolicyLimit.ACCOMMODATION:
            accommodation.append(bill)
        elif bill.bill_date is None:
            continue
        else:
            boarding[bill.bill_date].append(bill)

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


# policy_missing is excluded: it signals a missing configuration, not a
# claim problem, so it does not put the claim in the Flagged queue.
DECISION_FLAG_TYPES = ("over_limit", "duplicate", "out_of_dates", "missing", "unclear")


def sync_claim_status(claim, force=False):
    """Set claim status from its current flags.

    Without force, only claims in Submitted or Flagged are updated. Upload and
    edit views pass force=True so a queried claim returns to the review queue.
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
    total = Decimal("0")
    for bill in claim.bill_set.all():
        if bill.amount is not None:
            total += bill.amount

    advance = claim.trip.advance_amount
    balance = total - advance
    return total, advance, balance
