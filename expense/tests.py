# expenses/tests.py
import datetime
import shutil
import tempfile
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import TestCase, override_settings

from .forms import BillForm
from .models import Bill, Claim, Employee, Flag, PolicyLimit, Trip
from .ocr import find_amount,find_date,find_gst

# Uploaded files go to a throwaway folder, not your real media folder
TEMP_MEDIA = tempfile.mkdtemp()


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class ExpenseModelTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_MEDIA, ignore_errors=True)  # delete the temp folder

    def setUp(self):
        # Runs fresh before every test: one employee, trip, claim and bill
        self.employee = Employee.objects.create(
            employee_code="E001",
            name="Asha Rao",
            phone="9876543210",
            email="asha@example.com",
            department="Sales",
            grade="M2",
        )
        self.trip = Trip.objects.create(
            employee=self.employee,
            source="Chennai",
            city="Mumbai",
            start_date=datetime.date(2026, 11, 1),
            end_date=datetime.date(2026, 11, 3),
        )
        self.claim = Claim.objects.create(trip=self.trip)
        self.bill = Bill.objects.create(
            claim=self.claim,
            file=SimpleUploadedFile(
                "bill.jpg", b"fake image bytes", content_type="image/jpeg"
            ),
            bill_date=datetime.date(2026, 11, 2),
            amount=1500,
            vendor_name="Hotel Sun",
            gst_number="27ABCDE1234F1Z5",
            category="hotel",
        )

    # Proves the four main records save and link to each other correctly
    def test_objects_are_created(self):
        self.assertIsNotNone(self.employee.pk)
        self.assertIsNotNone(self.trip.pk)
        self.assertIsNotNone(self.claim.pk)
        self.assertIsNotNone(self.bill.pk)
        self.assertEqual(self.bill.claim, self.claim)
        self.assertEqual(self.claim.trip, self.trip)
        self.assertEqual(self.trip.employee, self.employee)

    # Proves every __str__ gives readable text, not Django's "object (1)" default
    def test_str_methods_return_sensible_strings(self):
        for obj in (self.employee, self.trip, self.claim, self.bill):
            with self.subTest(model=type(obj).__name__):
                text = str(obj)
                self.assertTrue(text.strip())
                self.assertNotIn("object (", text)  # Django's unhelpful default

    # Proves two employees cannot share an employee_code
    def test_duplicate_employee_code_raises_integrity_error(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Employee.objects.create(
                    employee_code="E001",  # same as the employee in setUp
                    name="Someone Else",
                    phone="9000000000",
                    email="other@example.com",
                    department="HR",
                    grade="M1",
                )

    # Proves the unique rule blocks two limits for the same grade + city + category
    def test_duplicate_policy_limit_raises_integrity_error(self):
        PolicyLimit.objects.create(
            grade="M2", city="Mumbai", category="hotel", limit_amount=5000
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PolicyLimit.objects.create(
                    grade="M2", city="Mumbai", category="hotel", limit_amount=6000
                )

    # Proves PROTECT stops deleting an employee who still has a trip
    def test_deleting_employee_with_trip_raises_protected_error(self):
        with self.assertRaises(ProtectedError):
            self.employee.delete()
        # The employee must still exist afterwards
        self.assertTrue(Employee.objects.filter(pk=self.employee.pk).exists())

    # Proves a bill can be saved with no date or amount (OCR may fail to read them)
    def test_bill_allows_empty_date_and_amount(self):
        bill = Bill.objects.create(
            claim=self.claim,
            file=SimpleUploadedFile(
                "blurry.jpg", b"unreadable bytes", content_type="image/jpeg"
            ),
            bill_date=None,
            amount=None,
            category="food",
        )
        bill.refresh_from_db()  # re-read from the database to be sure
        self.assertIsNone(bill.bill_date)
        self.assertIsNone(bill.amount)

    # Proves a flag can exist with no bill, e.g. a "missing bill" problem
    def test_flag_allows_no_bill(self):
        flag = Flag.objects.create(
            claim=self.claim,
            bill=None,
            flag_type="missing",  # one of the choices in your Flag model
            reason="No bill uploaded for this claim",
        )
        flag.refresh_from_db()
        self.assertIsNone(flag.bill)
        self.assertEqual(flag.claim, self.claim)

    # Proves a new claim gets the status "submitted" without us setting it
    def test_new_claim_defaults_to_submitted(self):
        self.assertEqual(self.claim.status, "submitted")
        self.claim.refresh_from_db()
        self.assertEqual(self.claim.status, "submitted")


class BillFormGSTINTests(TestCase):
    """The form, not the model: a bad GSTIN must be refused before saving."""

    def setUp(self):
        employee = Employee.objects.create(
            employee_code="E900",
            name="GST Tester",
            phone="9000000000",
            email="gst@example.com",
            department="Sales",
            grade="M1",
        )
        trip = Trip.objects.create(
            employee=employee,
            source="Chennai",
            city="Mumbai",
            start_date=datetime.date(2026, 11, 1),
            end_date=datetime.date(2026, 11, 3),
        )
        self.claim = Claim.objects.create(trip=trip)

    def make_form(self, gstin):
        return BillForm(
            data={
                "claim": self.claim.pk,
                "category": "hotel",
                "gst_number": gstin,
            },
            files={
                "file": SimpleUploadedFile(
                    "bill.jpg", b"fake", content_type="image/jpeg"
                )
            },
        )

    # Proves a lowercase GSTIN is accepted and stored in capitals, so the
    # same bill always produces the same string for duplicate detection
    def test_lowercase_gstin_is_accepted_and_uppercased(self):
        form = self.make_form("27abcde1234f1z5")
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["gst_number"], "27ABCDE1234F1Z5")

    # Proves the 9-character junk value that used to save is now refused
    def test_invalid_gstin_is_rejected(self):
        form = self.make_form("9809ijhoh")
        self.assertFalse(form.is_valid())
        self.assertIn("gst_number", form.errors)

    # Proves a blank GSTIN is still allowed (auto, dhaba, small hotel)
    def test_blank_gstin_is_allowed(self):
        form = self.make_form("")
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["gst_number"], "")


class GradeConstraintTests(TestCase):
    """Proves the database itself refuses a grade outside GRADE_CHOICES."""

    def test_bad_grade_raises_integrity_error(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Employee.objects.create(
                    employee_code="E901",
                    name="Typo Tester",
                    phone="9000000001",
                    email="typo@example.com",
                    department="IT",
                    grade="M@",  # the exact typo found in the real data
                )

    def test_bad_grade_on_policy_limit_raises_integrity_error(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PolicyLimit.objects.create(
                    grade="m2",  # lowercase: a limit nobody would ever match
                    city="Mumbai",
                    category="hotel",
                    limit_amount=4000,
                )

class OcrExtractionTests(TestCase):
    # Proves the grand total is picked, not the sub total
    def test_amount_takes_last_total(self):
        text = "SUB TOTAL 7,000.00\nGRAND TOTAL 7,840.00"
        self.assertEqual(find_amount(text), Decimal("7840.00"))

    # Proves an amount without decimals still works
    def test_amount_without_decimals(self):
        self.assertEqual(find_amount("Total: 450"), Decimal("450"))

    # Proves no TOTAL line gives None instead of a crash
    def test_amount_missing_returns_none(self):
        self.assertIsNone(find_amount("CGST @6% 420.00"))

    # Proves a valid 15-character GSTIN is found
    def test_gst_valid(self):
        self.assertEqual(find_gst("GSTIN: 33ABCDE1234F1Z5"), "33ABCDE1234F1Z5")

    # Proves a 16-character GSTIN is rejected
    def test_gst_too_long_returns_none(self):
        self.assertIsNone(find_gst("GSTIN: 33ABCDE1234F12Z5"))

    # Proves the Date line is used, with slashes allowed
    def test_date_with_slashes(self):
        self.assertEqual(find_date("Bill Date: 05/12/2026"), datetime.date(2026, 12, 5))

    # Proves check-in dates are ignored
    def test_date_ignores_checkin(self):
        self.assertIsNone(find_date("Check-in: 26-11-2026"))

    # Proves an impossible date returns None
    def test_date_impossible_returns_none(self):
        self.assertIsNone(find_date("Date 31-02-2026"))