from django.urls import path
from . import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("claims/", views.claim_list, name="claim_list"),
    path("claims/new/", views.claim_create, name="claim_create"),
    path("upload/", views.upload_bill, name="upload_bill"),
    path("claims/<int:claim_id>/", views.claim_detail, name="claim_detail"),
    path("claims/<int:claim_id>/review/", views.review_claim, name="review_claim"),
    path("bills/<int:bill_id>/edit/", views.bill_edit, name="bill_edit"),
]