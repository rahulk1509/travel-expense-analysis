import csv
import logging
from datetime import timedelta
from functools import wraps

from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.views import LoginView
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncMonth
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .checks import (
    check_claim,
    claim_settlement,
    sync_claim_status,
    DECISION_FLAG_TYPES,
)
from .forms import (
    BillEditForm,
    EmployeeAuthenticationForm,
    EmployeeBillForm,
    EmployeeClaimForm,
    EmployeeRegistrationForm,
    HRAuthenticationForm,
    HRClaimReviewForm,
)
from .llm_extract import extract_with_llm, is_enabled as llm_enabled
from .models import (
    Bill,
    CATEGORY_CHOICES,
    Claim,
    ClaimReview,
    Employee,
    MAX_MONEY,
    MAX_UPLOAD_BYTES,
    Profile,
    role_for,
)
from .ocr import (
    document_advisories,
    find_amount,
    find_date,
    find_gst,
    guess_category,
    guess_vendor,
    read_bill,
)

logger = logging.getLogger(__name__)


def is_hr(user):
    return role_for(user) == Profile.Role.HR


def is_employee(user):
    return (
        role_for(user) == Profile.Role.EMPLOYEE
        and Employee.objects.filter(user=user).exists()
    )


class HRLoginView(LoginView):
    authentication_form = HRAuthenticationForm

    def form_valid(self, form):
        if not is_hr(form.get_user()):
            form.add_error(
                None,
                "Use the employee sign-in page for employee accounts.",
            )
            return self.form_invalid(form)
        return super().form_valid(form)


class EmployeeLoginView(LoginView):
    template_name = "expense/employee_login.html"
    authentication_form = EmployeeAuthenticationForm

    def get_success_url(self):
        return reverse("claim_create")

    def form_valid(self, form):
        if not is_employee(form.get_user()):
            form.add_error(
                None,
                "This account is not linked to an employee profile.",
            )
            return self.form_invalid(form)
        return super().form_valid(form)


def employee_register(request):
    if request.user.is_authenticated:
        return redirect("dashboard" if is_hr(request.user) else "claim_create")

    form = EmployeeRegistrationForm(
        request.POST if request.method == "POST" else None
    )
    if request.method == "POST" and form.is_valid():
        try:
            form.save()
        except IntegrityError:
            form.add_error(
                "employee_code",
                "This employee ID is already registered. Contact HR.",
            )
        else:
            messages.success(
                request,
                "Your account request was sent to HR for approval. "
                "You can sign in after it is approved.",
            )
            return redirect("employee_login")

    response = render(
        request,
        "expense/employee_register.html",
        {"form": form},
    )
    response["Cache-Control"] = "no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


def hr_required(view_func):
    """Only HR users may call the view; employees get a clean 403."""
    @login_required
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not is_hr(request.user):
            raise PermissionDenied
        return view_func(request, *args, **kwargs)
    return wrapper


def employee_required(view_func):
    @login_required(login_url="employee_login")
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not is_employee(request.user):
            raise PermissionDenied
        return view_func(request, *args, **kwargs)
    return wrapper


@hr_required
def employee_accounts(request):
    if request.method == "POST":
        employee_id = request.POST.get("employee_id")
        if not employee_id:
            messages.error(request, "Choose an employee account to approve.")
            return redirect("employee_accounts")

        employee = get_object_or_404(
            Employee.objects.select_related("user"),
            pk=employee_id,
        )
        if not employee.user_id or employee.user.is_active:
            messages.error(
                request,
                "This employee does not have a pending account request.",
            )
        else:
            employee.user.is_active = True
            employee.user.save(update_fields=["is_active"])
            messages.success(
                request,
                f"Approved the employee account for {employee.name}.",
            )
        return redirect("employee_accounts")

    employees = Employee.objects.select_related("user").order_by("name", "employee_code")
    pending_employees = employees.filter(user__is_active=False)
    directory_employees = employees.filter(
        Q(user__is_active=True) | Q(user__isnull=True)
    )
    response = render(
        request,
        "expense/employee_accounts.html",
        {
            "pending_employees": pending_employees,
            "directory_employees": directory_employees,
            "total_employees": employees.count(),
            "pending_count": pending_employees.count(),
            "active_count": employees.filter(user__is_active=True).count(),
            "unlinked_count": employees.filter(user__isnull=True).count(),
        },
    )
    return _private_response(response)


def _private_response(response):
    response["Cache-Control"] = "no-store"
    response["Referrer-Policy"] = "no-referrer"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


def _bill_file_response(bill):
    extension = bill.file.name.rsplit(".", 1)[-1].lower()
    content_type = {
        "pdf": "application/pdf",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "png": "image/png",
        "webp": "image/webp",
    }.get(extension)
    if content_type is None:
        raise Http404
    response = FileResponse(
        bill.file.open("rb"),
        content_type=content_type,
        filename=bill.file.name.rsplit("/", 1)[-1],
    )
    response["X-Content-Type-Options"] = "nosniff"
    return response


@hr_required
def claim_list(request):
    claims = Claim.objects.select_related("trip__employee").prefetch_related(
        "bill_set"
    )
    summary = claims.aggregate(
        total=Count("id"),
        submitted=Count("id", filter=Q(status=Claim.Status.SUBMITTED)),
        flagged=Count("id", filter=Q(status=Claim.Status.FLAGGED)),
        approved=Count("id", filter=Q(status=Claim.Status.APPROVED)),
        rejected=Count("id", filter=Q(status=Claim.Status.REJECTED)),
        query=Count("id", filter=Q(status=Claim.Status.QUERY)),
    )

    status_filters = [
        {"value": "all", "label": "All", "count": summary["total"]},
        {"value": Claim.Status.SUBMITTED, "label": "Awaiting review",
         "count": summary["submitted"]},
        {"value": Claim.Status.FLAGGED, "label": "Flagged",
         "count": summary["flagged"]},
        {"value": Claim.Status.APPROVED, "label": "Approved",
         "count": summary["approved"]},
        {"value": Claim.Status.REJECTED, "label": "Rejected",
         "count": summary["rejected"]},
        {"value": Claim.Status.QUERY, "label": "Query",
         "count": summary["query"]},
    ]
    status = request.GET.get("status", "all")
    if status not in {item["value"] for item in status_filters}:
        status = "all"
    active_status_label = "All"
    for item in status_filters:
        item["active"] = item["value"] == status
        if item["active"]:
            active_status_label = item["label"]
    if status != "all":
        claims = claims.filter(status=status)
    search_query = request.GET.get("q", "").strip()[:100]
    if search_query:
        search_filter = (
            Q(trip__employee__name__icontains=search_query)
            | Q(trip__employee__employee_code__icontains=search_query)
            | Q(trip__city__icontains=search_query)
        )
        if search_query.isdecimal() and len(search_query) <= 19:
            search_filter |= Q(pk=int(search_query))
        claims = claims.filter(search_filter)
    claims = claims.order_by("-submitted_on", "-id")

    return render(
        request,
        "expense/claim_list.html",
        {
            "claims": claims,
            "summary": summary,
            "status_filters": status_filters,
            "current_status": status,
            "active_status_label": active_status_label,
            "search_query": search_query,
        },
    )


def _spreadsheet_safe(value):
    text = "" if value is None else str(value)
    if text.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text


@hr_required
def claims_csv(request):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="travel-claims.csv"'
    writer = csv.writer(response)
    writer.writerow([
        "Claim ID", "Employee code", "Employee", "Department", "Destination",
        "Trip start", "Trip end", "Claim status", "Submitted", "Bill category",
        "Bill date", "Amount", "Vendor", "GSTIN", "Bill file", "SHA-256",
        "Document advisories",
    ])
    claims = (
        Claim.objects.select_related("trip__employee")
        .prefetch_related("bill_set")
        .order_by("id")
    )
    for claim in claims:
        employee = claim.trip.employee
        bills = list(claim.bill_set.all())
        if not bills:
            bills = [None]
        for bill in bills:
            writer.writerow([
                claim.id,
                _spreadsheet_safe(employee.employee_code),
                _spreadsheet_safe(employee.name),
                _spreadsheet_safe(employee.department),
                _spreadsheet_safe(claim.trip.city),
                claim.trip.start_date,
                claim.trip.end_date,
                claim.get_status_display(),
                claim.submitted_on,
                bill.get_category_display() if bill else "",
                bill.bill_date if bill else "",
                bill.amount if bill else "",
                _spreadsheet_safe(bill.vendor_name if bill else ""),
                _spreadsheet_safe(bill.gst_number if bill else ""),
                _spreadsheet_safe(bill.file.name if bill and bill.file else ""),
                _spreadsheet_safe(bill.file_sha256 if bill else ""),
                _spreadsheet_safe(bill.document_advisories if bill else ""),
            ])
    return response


def _announce_ocr(request, bill, filled):
    """Tell the employee what OCR suggested, or that it needs manual entry."""
    if bill.ocr_failed:
        messages.warning(
            request,
            "The photo could not be read. Your bill is saved; enter the "
            "bill date and amount by hand.",
        )
    elif filled:
        labels = ", ".join(bill.ocr_field_labels)
        messages.info(
            request,
            f"OCR filled {labels} as suggestions. Check them against "
            f"the photo and correct anything wrong.",
        )
    else:
        messages.info(
            request,
            "OCR found no bill date or amount to suggest. Enter them by "
            "hand if they are missing.",
        )


@employee_required
def claim_create(request):
    """Create a claim for the signed-in employee."""
    employee = request.user.employee
    claim_form = EmployeeClaimForm(
        request.POST if request.method == "POST" else None,
        request.FILES if request.method == "POST" else None,
    )
    if request.method == "POST":
        if claim_form.is_valid():
            bills = []
            with transaction.atomic():
                claim = claim_form.save(employee)
                for upload in claim_form.cleaned_data["bills"]:
                    bill = Bill.objects.create(
                        claim=claim,
                        file=upload,
                        ocr_status=Bill.OcrStatus.PENDING,
                    )
                    bill.file_sha256 = bill.calculate_file_sha256()
                    bill.save(update_fields=["file_sha256"])
                    bills.append(bill)
            if not bills:
                check_claim(claim)
                sync_claim_status(claim, force=True)
            response = redirect("employee_claim_detail", claim_id=claim.id)
            return _private_response(response)

    response = render(
        request,
        "expense/claim_create.html",
        {
            "form": claim_form,
            "employee": employee,
            "max_upload_bytes": MAX_UPLOAD_BYTES,
        },
    )
    response["Cache-Control"] = "no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


def _with_share(rows, key):
    """Add a percentage width relative to the largest row."""
    rows = list(rows)
    top = max((row["total"] for row in rows), default=0)
    for row in rows:
        row["label"] = row[key] or "Unspecified"
        row["pct"] = round(float(row["total"]) / float(top) * 100, 1) if top else 0
    return rows


def _category_rows(billed):
    by_category = _with_share(
        billed.values("category")
        .annotate(total=Sum("amount"), bills=Count("id"))
        .order_by("-total"),
        "category",
    )
    category_names = dict(CATEGORY_CHOICES)
    for row in by_category:
        row["label"] = category_names.get(row["category"], row["category"])
    return by_category


def dashboard(request):
    if not request.user.is_authenticated:
        return redirect("login")
    if request.user.is_authenticated and is_hr(request.user):
        return _hr_dashboard(request)
    if request.user.is_authenticated and is_employee(request.user):
        return redirect("claim_create")
    raise PermissionDenied


def home(request):
    logout(request)
    response = redirect("login")
    response["Cache-Control"] = "no-store"
    return response


def _hr_dashboard(request):
    # Only bills with an amount can be summed into spend.
    billed = Bill.objects.filter(amount__isnull=False)

    totals = billed.aggregate(spend=Sum("amount"), bills=Count("id"))
    totals["claims"] = Claim.objects.count()
    totals["flagged"] = Claim.objects.filter(status=Claim.Status.FLAGGED).count()
    totals["submitted"] = Claim.objects.filter(
        status=Claim.Status.SUBMITTED
    ).count()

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
    by_category = _category_rows(billed)

    by_month = _with_share(
        billed.filter(bill_date__isnull=False)
        .annotate(month=TruncMonth("bill_date"))
        .values("month")
        .annotate(total=Sum("amount"), bills=Count("id"))
        .order_by("-month")[:6],
        "month",
    )
    by_month.reverse()  # oldest first for display

    undated = billed.filter(bill_date__isnull=True).aggregate(total=Sum("amount"))

    most_flagged = (
        Claim.objects.annotate(
            flag_count=Count("flag", distinct=True),
            bill_count=Count("bill", distinct=True),
        )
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


def fill_from_ocr(bill, *, mark_complete=True):
    """Fill empty bill fields from OCR and record which fields were filled."""
    try:
        bill.document_advisories = "; ".join(
            document_advisories(bill.file.path)
        )
        bill.save(update_fields=["document_advisories"])
    except Exception as exc:
        logger.warning(
            "Document advisory check failed for bill %s (%s)",
            bill.pk,
            exc,
        )

    try:
        text = read_bill(bill.file.path)
    except Exception as exc:
        logger.warning("OCR failed for bill %s (%s); upload kept", bill.pk, exc)
        bill.ocr_failed = True
        bill.ocr_suggested_fields = ""
        update_fields = ["ocr_failed", "ocr_suggested_fields"]
        if mark_complete:
            bill.ocr_status = Bill.OcrStatus.COMPLETE
            bill.ocr_started_at = None
            update_fields.extend(["ocr_status", "ocr_started_at"])
        bill.save(update_fields=update_fields)
        return []

    filled = []
    if bill.bill_date is None:
        found_date = find_date(text)
        if found_date:
            bill.bill_date = found_date
            filled.append("date")
    if bill.amount is None:
        amount = find_amount(text)
        if amount is not None and amount <= MAX_MONEY:
            bill.amount = amount
            filled.append("amount")
        elif amount is not None:
            logger.warning(
                "OCR read an amount too large for the column (%s); left blank",
                amount,
            )
    if not bill.vendor_name:
        vendor = (guess_vendor(text) or "")[:150]
        if vendor:
            bill.vendor_name = vendor
            filled.append("vendor")
    if not bill.gst_number:
        gst = find_gst(text) or ""
        if gst:
            bill.gst_number = gst[:15]
            filled.append("gst")
    if not bill.category:
        category = guess_category(text)
        if category:
            bill.category = category
            filled.append("category")

    needs_llm = (
        (bill.bill_date is None)
        or (bill.amount is None)
        or (not bill.vendor_name)
        or (not bill.gst_number)
    )
    if needs_llm and llm_enabled():
        extra = extract_with_llm(text) or {}
        if bill.bill_date is None and extra.get("date"):
            bill.bill_date = extra["date"]
            filled.append("date")
        if bill.amount is None and extra.get("amount") is not None:
            bill.amount = extra["amount"]
            filled.append("amount")
        if not bill.vendor_name and extra.get("vendor"):
            bill.vendor_name = extra["vendor"][:150]
            filled.append("vendor")
        if not bill.gst_number and extra.get("gst"):
            bill.gst_number = extra["gst"][:15]
            filled.append("gst")

    bill.ocr_failed = False
    bill.ocr_suggested_fields = ",".join(filled)
    if mark_complete:
        bill.ocr_status = Bill.OcrStatus.COMPLETE
        bill.ocr_started_at = None
    bill.save()
    return filled


def _employee_claim_for_user(request, claim_id):
    return get_object_or_404(
        Claim.objects.select_related("trip__employee"),
        pk=claim_id,
        trip__employee__user=request.user,
    )


@employee_required
def employee_claim_list(request):
    claims = (
        Claim.objects.filter(trip__employee__user=request.user)
        .select_related("trip")
        .annotate(bill_count=Count("bill"))
        .order_by("-submitted_on", "-id")
    )
    return _private_response(
        render(request, "expense/employee_claim_list.html", {"claims": claims})
    )


@employee_required
def employee_claim_detail(request, claim_id):
    claim = _employee_claim_for_user(request, claim_id)
    bills = claim.bill_set.all()
    response = render(
        request,
        "expense/claim_detail.html",
        {
            "employee_view": True,
            "claim": claim,
            "bills": bills,
            "flags": claim.flag_set.all(),
            "settlement": claim_settlement(claim),
            "can_upload_bills": _can_upload_bills(claim),
            "analysis_pending": bills.filter(
                ocr_status__in=[
                    Bill.OcrStatus.PENDING,
                    Bill.OcrStatus.PROCESSING,
                ]
            ).exists(),
        },
    )
    return _private_response(response)


@employee_required
@require_POST
def employee_claim_analyze(request, claim_id):
    claim = _employee_claim_for_user(request, claim_id)
    now = timezone.now()
    stale_before = now - timedelta(minutes=15)

    claim.bill_set.filter(
        ocr_status=Bill.OcrStatus.PROCESSING,
        ocr_started_at__lt=stale_before,
    ).update(
        ocr_status=Bill.OcrStatus.PENDING,
        ocr_started_at=None,
    )
    pending_ids = list(
        claim.bill_set.filter(ocr_status=Bill.OcrStatus.PENDING)
        .values_list("id", flat=True)
    )
    bill_ids = []
    for bill_id in pending_ids:
        claimed = Bill.objects.filter(
            id=bill_id,
            claim=claim,
            ocr_status=Bill.OcrStatus.PENDING,
        ).update(
            ocr_status=Bill.OcrStatus.PROCESSING,
            ocr_started_at=now,
        )
        if claimed:
            bill_ids.append(bill_id)

    for bill in Bill.objects.filter(id__in=bill_ids, claim=claim).order_by("id"):
        filled = fill_from_ocr(bill, mark_complete=False)
        _announce_ocr(request, bill, filled)

    if bill_ids:
        check_claim(claim)
        sync_claim_status(claim, force=True)
        Bill.objects.filter(id__in=bill_ids, claim=claim).update(
            ocr_status=Bill.OcrStatus.COMPLETE,
            ocr_started_at=None,
        )

    active = claim.bill_set.filter(
        ocr_status__in=[
            Bill.OcrStatus.PENDING,
            Bill.OcrStatus.PROCESSING,
        ]
    ).exists()
    response = JsonResponse({"processing": active})
    return _private_response(response)


def _can_upload_bills(claim):
    return claim.status not in (
        Claim.Status.APPROVED,
        Claim.Status.REJECTED,
    )


@employee_required
def employee_claim_add_bill(request, claim_id):
    claim = _employee_claim_for_user(request, claim_id)
    if not _can_upload_bills(claim):
        return _private_response(
            redirect("employee_claim_detail", claim_id=claim.id)
        )

    if request.method == "POST":
        form = EmployeeBillForm(request.POST, request.FILES)
        form.fields["file"].required = True
        if form.is_valid():
            uploads = form.cleaned_data["file"]
            fields = form.bill_fields()
            batch = len(uploads) > 1
            created = []
            with transaction.atomic():
                for upload in uploads:
                    bill = Bill(
                        claim=claim,
                        file=upload,
                        ocr_status=(
                            Bill.OcrStatus.PENDING
                            if batch
                            else Bill.OcrStatus.COMPLETE
                        ),
                        **fields,
                    )
                    bill.save()
                    bill.file_sha256 = bill.calculate_file_sha256()
                    bill.save(update_fields=["file_sha256"])
                    created.append(bill)
            if batch:
                # The claim page reads queued bills one by one via the
                # analyze endpoint, the same way a new claim is processed.
                return _private_response(
                    redirect("employee_claim_detail", claim_id=claim.id)
                )
            bill = created[0]
            filled = fill_from_ocr(bill)
            check_claim(claim)
            sync_claim_status(claim, force=True)
            _announce_ocr(request, bill, filled)
            return _private_response(
                redirect("employee_claim_detail", claim_id=claim.id)
            )
    else:
        form = EmployeeBillForm()
        form.fields["file"].required = True

    response = render(request, "expense/upload_bill.html", {
        "employee_view": True,
        "form": form,
        "has_claims": True,
        "claim": claim,
        "max_upload_bytes": MAX_UPLOAD_BYTES,
    })
    return _private_response(response)


@employee_required
def employee_claim_bill_edit(request, claim_id, bill_id):
    claim = _employee_claim_for_user(request, claim_id)
    bill = get_object_or_404(Bill, pk=bill_id, claim=claim)
    if not _can_upload_bills(claim):
        return _private_response(
            redirect("employee_claim_detail", claim_id=claim.id)
        )

    if request.method == "POST":
        form = BillEditForm(request.POST, instance=bill)
        if form.is_valid():
            bill = form.save(commit=False)
            bill.ocr_suggested_fields = ""
            bill.ocr_failed = False
            bill.save()
            check_claim(claim)
            sync_claim_status(claim, force=True)
            return _private_response(
                redirect("employee_claim_detail", claim_id=claim.id)
            )
    else:
        form = BillEditForm(instance=bill)

    response = render(request, "expense/bill_edit.html", {
        "employee_view": True,
        "form": form,
        "bill": bill,
    })
    return _private_response(response)


@employee_required
def employee_claim_bill_file(request, claim_id, bill_id):
    claim = _employee_claim_for_user(request, claim_id)
    bill = get_object_or_404(Bill, pk=bill_id, claim=claim)
    return _private_response(_bill_file_response(bill))


@hr_required
def claim_detail(request, claim_id):
    claim = get_object_or_404(Claim, pk=claim_id)
    context = _claim_detail_context(claim)
    response = render(request, "expense/claim_detail.html", context)
    return response


def _claim_detail_context(claim, review_form=None):
    return {
        "claim": claim,
        "bills": claim.bill_set.all(),
        "flags": claim.flag_set.all(),
        "settlement": claim_settlement(claim),
        "reviews": claim.reviews.select_related("reviewer").all(),
        "review_form": review_form or HRClaimReviewForm(
            initial={
                "advance_amount": claim.trip.advance_amount,
                "hr_comment": claim.hr_comment,
            }
        ),
        "can_review_claim": claim.status in (
            Claim.Status.SUBMITTED,
            Claim.Status.FLAGGED,
            Claim.Status.QUERY,
        ),
    }


@hr_required
def bill_file(request, bill_id):
    bill = get_object_or_404(Bill, pk=bill_id)
    return _bill_file_response(bill)


@hr_required
def review_claim(request, claim_id):
    claim = get_object_or_404(Claim, pk=claim_id)

    if request.method == "POST" and claim.status in (
        Claim.Status.SUBMITTED,
        Claim.Status.FLAGGED,
        Claim.Status.QUERY,
    ):
        new_status = request.POST.get("status")
        allowed_decisions = {
            Claim.Status.APPROVED,
            Claim.Status.REJECTED,
            Claim.Status.QUERY,
        }
        if new_status in allowed_decisions:
            review_form = HRClaimReviewForm(request.POST)
            if not review_form.is_valid():
                return render(
                    request,
                    "expense/claim_detail.html",
                    _claim_detail_context(claim, review_form=review_form),
                )
            comment = review_form.cleaned_data["hr_comment"]
            with transaction.atomic():
                advance = review_form.cleaned_data["advance_amount"]
                if advance is not None:
                    claim.trip.advance_amount = advance
                    claim.trip.save(update_fields=["advance_amount"])
                ClaimReview.objects.create(
                    claim=claim,
                    reviewer=request.user,
                    previous_status=claim.status,
                    new_status=new_status,
                    comment=comment,
                )
                claim.status = new_status
                claim.hr_comment = comment
                claim.save(update_fields=["status", "hr_comment"])
        return redirect("claim_detail", claim_id=claim.id)

    return redirect("claim_detail", claim_id=claim.id)
