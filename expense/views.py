from django.shortcuts import render, redirect
from .models import Claim
from .forms import BillForm


def claim_list(request):
    # select_related follows the forward foreign keys in one join;
    # prefetch_related loads every claim's bills in a second query.
    # Without these the template runs a query per claim per bill (N+1):
    # fine with 3 claims, unusable with 300.
    claims = Claim.objects.select_related("trip__employee").prefetch_related("bill_set")
    return render(request, "expense/claim_list.html", {"claims": claims})


def upload_bill(request):
    if request.method == "POST":
        form = BillForm(request.POST, request.FILES)
        if form.is_valid():
            form.save()
            return redirect("claim_list")
    else:
        form = BillForm()
    return render(request, "expense/upload_bill.html", {"form": form})