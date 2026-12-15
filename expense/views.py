import logging

from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncMonth
from django.shortcuts import render, redirect ,get_object_or_404

from .checks import (
    check_claim,
    claim_settlement,
    sync_claim_status,
    DECISION_FLAG_TYPES,
)
from .forms import BillEditForm, BillForm, ClaimCreateForm
from .models import Bill, CATEGORY_CHOICES, Claim, MAX_MONEY
from .ocr import find_amount, find_date, find_gst, guess_vendor, read_bill

logger = logging.getLogger(__name__)


def claim_list(request):
    # select_related follows the forward foreign keys in one join;
    # prefetch_related loads every claim's bills in a second query.
    # Without these the template runs a query per claim per bill (N+1):
    # fine with 3 claims, unusable with 300.
    claims = (
        Claim.objects.select_related("trip__employee")
        .prefetch_related("bill_set")
        .order_by("-submitted_on", "-id")  # newest first, stable when dates tie
    )
    # One aggregate query for the stat strip, instead of four separate .count()
    # queries. filter= keeps it to a single round trip.
    summary = claims.aggregate(
        total=Count("id"),
        submitted=Count("id", filter=Q(status=Claim.Status.SUBMITTED)),
        flagged=Count("id", filter=Q(status=Claim.Status.FLAGGED)),
        approved=Count("id", filter=Q(status=Claim.Status.APPROVED)),
    )
    return render(
        request, "expense/claim_list.html", {"claims": claims, "summary": summary}
    )


def claim_create(request):
    """Open a claim without touching Django admin."""
    if request.method == "POST":
        form = ClaimCreateForm(request.POST)
        if form.is_valid():
            claim = form.save()
            # Land on the claim so the employee can add the first bill.
            return redirect("claim_detail", claim_id=claim.id)
    else:
        form = ClaimCreateForm()
    return render(request, "expense/claim_create.html", {"form": form})


def _with_share(rows, key):
    """Add a bar width to each aggregate row.

    The biggest group fills the track, so every chart is read against its own
    leader. The rupee figure sits next to the bar, so a short bar is never
    mistaken for a small number.
    """
    rows = list(rows)
    top = max((row["total"] for row in rows), default=0)
    for row in rows:
        row["label"] = row[key] or "Unspecified"
        row["pct"] = round(float(row["total"]) / float(top) * 100, 1) if top else 0
    return rows


def dashboard(request):
    # A bill with no amount cannot be summed. Leaving it out is honest;
    # counting it as zero would understate the spend and hide the gap.
    billed = Bill.objects.filter(amount__isnull=False)

    totals = billed.aggregate(spend=Sum("amount"), bills=Count("id"))
    totals["claims"] = Claim.objects.count()
    totals["flagged"] = Claim.objects.filter(status=Claim.Status.FLAGGED).count()

    by_department = _with_share(
        billed.values("claim__trip__employee__department")
        .annotate(total=Sum("amount"), bills=Count("id"))
        .order_by("-total")[:8],
        "claim__trip__employee__department",
    )
    by_employee = _with_share(
        billed.values("claim__trip__employee__name")
        .annotate(total=Sum("amount"), bills=Count("id"))
        .order_by("-total")[:8],
        "claim__trip__employee__name",
    )
    by_category = _with_share(
        billed.values("category")
        .annotate(total=Sum("amount"), bills=Count("id"))
        .order_by("-total"),
        "category",
    )
    # values() gives back the stored key ("local_transport"), so swap in the
    # label HR reads ("Local transport").
    category_names = dict(CATEGORY_CHOICES)
    for row in by_category:
        row["label"] = category_names.get(row["category"], row["category"])

    by_month = _with_share(
        billed.filter(bill_date__isnull=False)
        .annotate(month=TruncMonth("bill_date"))
        .values("month")
        .annotate(total=Sum("amount"), bills=Count("id"))
        .order_by("-month")[:6],
        "month",
    )
    # Newest first keeps the slice to the last six months; reverse it so the
    # bars read left to right like a calendar.
    by_month.reverse()

    undated = billed.filter(bill_date__isnull=True).aggregate(total=Sum("amount"))

    most_flagged = (
        Claim.objects.annotate(
            flag_count=Count("flag", distinct=True),
            bill_count=Count("bill", distinct=True),
        )
        # Only the flags that need a decision; a missing policy limit is a note,
        # not a problem with the claim (see checks.DECISION_FLAG_TYPES).
        .filter(flag__flag_type__in=DECISION_FLAG_TYPES)
        .select_related("trip__employee")
        .order_by("-flag_count", "-id")[:6]
    )

    return render(request, "expense/dashboard.html", {
        "totals": totals,
        "by_department": by_department,
        "by_employee": by_employee,
        "by_category": by_category,
        "by_month": by_month,
        "undated": undated["total"],
        "most_flagged": most_flagged,
    })


def fill_from_ocr(bill):
    # OCR only fills fields the employee left empty, so typed values win
    try:
        text = read_bill(bill.file.path)
    except Exception:
        # A broken scan or a missing Tesseract must not lose the upload
        return

    if bill.bill_date is None:
        bill.bill_date = find_date(text)
    if bill.amount is None:
        amount = find_amount(text)
        # A number the column cannot hold would crash the claim page and the
        # claims list. Leaving the field empty gives the employee an "amount
        # not entered" flag instead, which is recoverable.
        if amount is not None and amount <= MAX_MONEY:
            bill.amount = amount
        elif amount is not None:
            logger.warning(
                "OCR read an amount too large for the column (%s); left blank",
                amount,
            )
    if not bill.vendor_name:
        # Cut to 150 characters: vendor_name is max_length=150
        bill.vendor_name = (guess_vendor(text) or "")[:150]
    if not bill.gst_number:
        gst = find_gst(text) or ""
        bill.gst_number = gst[:15]  # gst_number is max_length=15
    bill.save()


def upload_bill(request):
    if request.method == "POST":
        form = BillForm(request.POST, request.FILES)
        if form.is_valid():
            bill = form.save()  # writes the row and the file to media/
            fill_from_ocr(bill)
            check_claim(bill.claim)  # refresh the flags for this claim
            # force=True: new evidence reopens a claim HR had already decided,
            # because that decision was made without this bill.
            sync_claim_status(bill.claim, force=True)
            # Land on the claim, not the list: the uploader wants to see what
            # the policy check made of the bill they just added.
            return redirect("claim_detail", claim_id=bill.claim_id)
    else:
        # "Add a bill" on a claim links here with ?claim=<id>, so the claim is
        # already chosen instead of asking the employee to pick it again.
        initial = {}
        claim_id = request.GET.get("claim")
        if claim_id and claim_id.isdigit():
            initial["claim"] = claim_id
        form = BillForm(initial=initial)
    return render(
        request,
        "expense/upload_bill.html",
        {"form": form, "has_claims": Claim.objects.exists()},
    )

def bill_edit(request, bill_id):
    """Correct a bill the OCR read wrongly, then recheck its claim."""
    bill = get_object_or_404(Bill, pk=bill_id)

    if request.method == "POST":
        form = BillEditForm(request.POST, instance=bill)
        if form.is_valid():
            bill = form.save()
            check_claim(bill.claim)  # the old flags are rebuilt from the new values
            sync_claim_status(bill.claim)  # a correction does not reopen a decision
            return redirect("claim_detail", claim_id=bill.claim_id)
    else:
        form = BillEditForm(instance=bill)

    return render(
        request, "expense/bill_edit.html", {"form": form, "bill": bill}
    )


def claim_detail(request, claim_id):
    # 404 instead of a crash when the id does not exist
    claim = get_object_or_404(Claim, pk=claim_id)
    return render(request, "expense/claim_detail.html", {
        "claim": claim,
        "bills": claim.bill_set.all(),          # all bills of this claim
        "flags": claim.flag_set.all(),          # all flags of this claim
        "settlement": claim_settlement(claim),
    })


def review_claim(request, claim_id):
    claim = get_object_or_404(Claim, pk=claim_id)

    if request.method == "POST":
        new_status = request.POST.get("status")
        # Only the three decisions the buttons offer. Accepting any value in
        # Claim.Status would let a crafted POST quietly un-approve a claim.
        allowed = {
            Claim.Status.APPROVED,
            Claim.Status.REJECTED,
            Claim.Status.QUERY,
        }
        if new_status in allowed:
            claim.status = new_status
            claim.hr_comment = request.POST.get("hr_comment", "").strip()
            claim.save()
        return redirect("claim_detail", claim_id=claim.id)

    return redirect("claim_detail", claim_id=claim.id)
    