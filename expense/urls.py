from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from . import views

urlpatterns = [
    path(
        "employee/register/",
        views.employee_register,
        name="employee_register",
    ),
    path(
        "employee/claims/",
        views.employee_claim_list,
        name="employee_claim_list",
    ),
    path(
        "employee/claims/<int:claim_id>/",
        views.employee_claim_detail,
        name="employee_claim_detail",
    ),
    path(
        "employee/claims/<int:claim_id>/analyze/",
        views.employee_claim_analyze,
        name="employee_claim_analyze",
    ),
    path(
        "employee/claims/<int:claim_id>/bills/add/",
        views.employee_claim_add_bill,
        name="employee_claim_add_bill",
    ),
    path(
        "employee/claims/<int:claim_id>/bills/<int:bill_id>/edit/",
        views.employee_claim_bill_edit,
        name="employee_claim_bill_edit",
    ),
    path(
        "employee/claims/<int:claim_id>/bills/<int:bill_id>/file/",
        views.employee_claim_bill_file,
        name="employee_claim_bill_file",
    ),
    path(
        "employee/login/",
        views.EmployeeLoginView.as_view(),
        name="employee_login",
    ),
    path(
        "employee/logout/",
        auth_views.LogoutView.as_view(
            next_page=reverse_lazy("employee_login")
        ),
        name="employee_logout",
    ),
    path(
        "hr/employees/",
        views.employee_accounts,
        name="employee_accounts",
    ),
    path(
        "login/",
        views.HRLoginView.as_view(template_name="expense/login.html"),
        name="login",
    ),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("", views.home, name="home"),
    path("hr/", views.dashboard, name="dashboard"),
    path("reports/claims.csv", views.claims_csv, name="claims_csv"),
    path("claims/", views.claim_list, name="claim_list"),
    path("claims/new/", views.claim_create, name="claim_create"),
    path("bills/<int:bill_id>/file/", views.bill_file, name="bill_file"),
    path("claims/<int:claim_id>/", views.claim_detail, name="claim_detail"),
    path("claims/<int:claim_id>/review/", views.review_claim, name="review_claim"),
]
