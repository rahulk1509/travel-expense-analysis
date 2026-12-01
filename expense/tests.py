# expenses/tests.py
import datetime
import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import TestCase, override_settings

from .models import Bill, Claim, Employee, Flag, PolicyLimit, Trip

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