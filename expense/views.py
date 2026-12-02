from django.shortcuts import render, redirect
from .models import Claim
from .forms import BillForm


def claim_list(request):
    claims = Claim.objects.all()        # get all claims from the database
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