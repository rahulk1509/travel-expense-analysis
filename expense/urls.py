from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path(
        "login/",
        views.HRLoginView.as_view(template_name="expense/login.html"),
        name="login",
    ),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("", views.dashboard, name="dashboard"),
    path("reports/claims.csv", views.claims_csv, name="claims_csv"),
    path("claims/", views.claim_list, name="claim_list"),
    path("claims/new/", views.claim_create, name="claim_create"),
    path(
        "claims/<int:claim_id>/access/<str:token>/",
        views.claim_followup,
        name="claim_followup",
    ),
    path(
        "claims/<int:claim_id>/access/<str:token>/analyze/",
        views.claim_followup_analyze,
        name="claim_followup_analyze",
    ),
    path(
        "claims/<int:claim_id>/access/<str:token>/bills/add/",
        views.claim_followup_add_bill,
        name="claim_followup_add_bill",
    ),
    path(
        "claims/<int:claim_id>/access/<str:token>/bills/<int:bill_id>/edit/",
        views.claim_followup_bill_edit,
        name="claim_followup_bill_edit",
    ),
    path(
        "claims/<int:claim_id>/access/<str:token>/bills/<int:bill_id>/file/",
        views.claim_followup_bill_file,
        name="claim_followup_bill_file",
    ),
    path("bills/<int:bill_id>/file/", views.bill_file, name="bill_file"),
    path("claims/<int:claim_id>/", views.claim_detail, name="claim_detail"),
    path(
        "claims/<int:claim_id>/followup-link/regenerate/",
        views.regenerate_followup_link,
        name="regenerate_followup_link",
    ),
    path("claims/<int:claim_id>/review/", views.review_claim, name="review_claim"),
]
