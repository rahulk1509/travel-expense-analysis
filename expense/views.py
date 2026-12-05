from django.shortcuts import render, redirect ,get_object_or_404

from .checks import check_claim , claim_settlement
from .forms import BillForm
from .models import Claim
from .ocr import find_amount, find_date, find_gst, guess_vendor, read_bill


def claim_list(request):
    # select_related follows the forward foreign keys in one join;
    # prefetch_related loads every claim's bills in a second query.
    # Without these the template runs a query per claim per bill (N+1):
    # fine with 3 claims, unusable with 300.
    claims = Claim.objects.select_related("trip__employee").prefetch_related("bill_set")
    return render(request, "expense/claim_list.html", {"claims": claims})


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
        bill.amount = find_amount(text)
    if not bill.vendor_name:
        # Cut to 150 characters: vendor_name is max_length=150
        bill.vendor_name = (guess_vendor(text) or "")[:150]
    if not bill.gst_number:
        bill.gst_number = find_gst(text) or ""
    bill.save()


def upload_bill(request):
    if request.method == "POST":
        form = BillForm(request.POST, request.FILES)
        if form.is_valid():
            bill = form.save()  # writes the row and the file to media/
            fill_from_ocr(bill)
            check_claim(bill.claim)  # refresh the flags for this claim
            return redirect("claim_list")
    else:
        form = BillForm()
    return render(request, "expense/upload_bill.html", {"form": form})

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
            # Accept only the values the model knows about
            if new_status in Claim.Status:
                claim.status = new_status
                claim.hr_comment = request.POST.get("hr_comment", "").strip()
                claim.save()
            return redirect("claim_detail", claim_id=claim.id)
    
    return redirect("claim_detail", claim_id=claim.id)
    