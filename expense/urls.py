from django.urls import path
from . import views

urlpatterns = [
    path("claims/", views.claim_list, name="claim_list"),
    path("upload/", views.upload_bill, name="upload_bill"),
    path("claims/<int:claim_id>/", views.claim_detail, name="claim_detail"),
    path("claims/<int:claim_id>/review/", views.review_claim, name="review_claim"),
]