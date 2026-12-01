from django.shortcuts import render
from .models import Claim
# Create your views here.

def claim_list(request):
    claims = Claim.objects.all()        # get all claims from the database
    return render(request, "expense/claim_list.html", {"claims": claims})