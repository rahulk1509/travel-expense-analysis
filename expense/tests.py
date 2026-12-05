# expense/tests.py
import datetime
import shutil
import tempfile
from decimal import Decimal
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import TestCase, override_settings
from django.urls import reverse

from .checks import check_claim, claim_settlement
from .forms import BillForm
from .models import Bill, Claim, Employee, Flag, PolicyLimit, Trip
from .ocr import (
    find_amount,
    find_date,
    find_gst,
    guess_category,
    guess_vendor,
)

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
                self.assertNotIn("object (", text)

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
        # Helper: builds a BillForm with the given GSTIN and a fake file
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

    # Proves a mistyped grade on an Employee is rejected by the database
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

    # Proves a lowercase grade on a PolicyLimit is rejected by the database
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

    # Proves hotel words in the text give the hotel category
    def test_category_hotel_text(self):
        text = "Room tariff 2500, check-in 26-11-2026"
        self.assertEqual(guess_category(text), "hotel")

    # Proves text with no category words gives None
    def test_category_no_keywords_returns_none(self):
        self.assertIsNone(guess_category("invoice number 1234"))

    # Proves whole-word matching: "bus" must not match inside "business"
    def test_category_word_boundary(self):
        self.assertIsNone(guess_category("business centre, invoice 55"))

    # Proves the vendor is the first non-empty line, stripped
    def test_vendor_first_line(self):
        text = "\n\nHOTEL TAJ\nRoom 204\nTotal 4000"
        self.assertEqual(guess_vendor(text), "HOTEL TAJ")

    # Proves an amount printed on the line after TOTAL is still found
    def test_amount_on_next_line(self):
        self.assertEqual(find_amount("ROUND TOTAL (RM):\n9.00"), Decimal("9.00"))

    # Proves NETT TOTAL wins over TOTAL AMOUNT (7.72 vs the real 7.70)
    def test_amount_nett_total_beats_total_amount(self):
        text = "TOTAL AMOUNT: RM7.72\nROUNDING: -RM0.02\nNETT TOTAL: RM7.70"
        self.assertEqual(find_amount(text), Decimal("7.70"))

    # Proves a bill that only shows a subtotal still returns an amount
    def test_amount_falls_back_to_subtotal(self):
        self.assertEqual(find_amount("SUBTOTAL\nRM20.40\nCASH\nRM20.40"), Decimal("20.40"))

    # Proves TOTAL GST is not mistaken for the total
    def test_amount_ignores_total_gst(self):
        self.assertIsNone(find_amount("TOTAL GST :\n0.24"))

    # Proves a 2-digit year date is accepted
    def test_date_two_digit_year(self):
        self.assertEqual(find_date("BIZDATE: 12/03/18"), datetime.date(2018, 3, 12))

    # Proves a date is found even without the word "Date" on the line
    def test_date_without_label(self):
        self.assertEqual(find_date("04-05-2018 16:07"), datetime.date(2018, 5, 4))

    # Proves a date written with a month name is accepted
    def test_date_word_month(self):
        self.assertEqual(find_date("04 JUN 2018 18:28"), datetime.date(2018, 6, 4))


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class ClaimCheckTests(TestCase):
    def setUp(self):
        # M2 employee, Mumbai trip 1-3 Nov 2026, hotel limit 5000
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
        PolicyLimit.objects.create(
            grade="M2", city="Mumbai", category="hotel", limit_amount=5000
        )

    def make_bill(self, bill_date, amount, category="hotel"):
        # Helper: each test states only the values it cares about
        return Bill.objects.create(
            claim=self.claim,
            file=SimpleUploadedFile("bill.jpg", b"fake", content_type="image/jpeg"),
            bill_date=bill_date,
            amount=amount,
            category=category,
        )

    # Proves a bill inside the trip dates and under the limit raises no flags
    def test_valid_bill_creates_no_flags(self):
        self.make_bill(datetime.date(2026, 11, 2), 4000)
        check_claim(self.claim)
        self.assertEqual(Flag.objects.filter(claim=self.claim).count(), 0)

    # Proves a bill dated after the trip ended is flagged out_of_dates
    def test_bill_after_trip_is_flagged(self):
        bill = self.make_bill(datetime.date(2026, 11, 10), 4000)
        check_claim(self.claim)
        self.assertTrue(
            Flag.objects.filter(bill=bill, flag_type="out_of_dates").exists()
        )

    # Proves the trip start and end days themselves are valid (boundary check)
    def test_boundary_dates_not_flagged(self):
        self.make_bill(datetime.date(2026, 11, 1), 1000)
        self.make_bill(datetime.date(2026, 11, 3), 1000)
        check_claim(self.claim)
        self.assertFalse(Flag.objects.filter(flag_type="out_of_dates").exists())

    # Proves an amount above the policy limit is flagged over_limit
    def test_bill_over_limit_is_flagged(self):
        bill = self.make_bill(datetime.date(2026, 11, 2), 5001)
        check_claim(self.claim)
        self.assertTrue(Flag.objects.filter(bill=bill, flag_type="over_limit").exists())

    # Proves an amount exactly equal to the limit is allowed (boundary check)
    def test_bill_equal_to_limit_not_flagged(self):
        self.make_bill(datetime.date(2026, 11, 2), 5000)
        check_claim(self.claim)
        self.assertFalse(Flag.objects.filter(flag_type="over_limit").exists())

    # Proves a bill with no date or amount (OCR failed) does not crash the checks
    def test_missing_date_and_amount_does_not_crash(self):
        self.make_bill(None, None)
        check_claim(self.claim)  # must not raise a TypeError on None

    # Proves running the checks twice does not create duplicate flags
    def test_running_twice_does_not_duplicate_flags(self):
        self.make_bill(datetime.date(2026, 11, 10), 6000)
        check_claim(self.claim)
        first = Flag.objects.filter(claim=self.claim).count()
        check_claim(self.claim)
        self.assertEqual(Flag.objects.filter(claim=self.claim).count(), first)

    # Proves a category with no PolicyLimit row raises a policy_missing flag
    def test_no_policy_limit_raises_policy_missing(self):
        bill = self.make_bill(datetime.date(2026, 11, 2), 800, category="food")
        check_claim(self.claim)
        self.assertTrue(
            Flag.objects.filter(bill=bill, flag_type="policy_missing").exists()
        )

    # Proves a bill with no amount is flagged unclear
    def test_missing_amount_is_flagged_unclear(self):
        bill = self.make_bill(datetime.date(2026, 11, 2), None)
        check_claim(self.claim)
        self.assertTrue(Flag.objects.filter(bill=bill, flag_type="unclear").exists())

    # Proves a bill with no date is flagged unclear
    def test_missing_date_is_flagged_unclear(self):
        bill = self.make_bill(None, 4000)
        check_claim(self.claim)
        self.assertTrue(Flag.objects.filter(bill=bill, flag_type="unclear").exists())

    # Proves a second bill with the same date, amount and GSTIN is flagged duplicate
    def test_same_bill_twice_is_flagged_duplicate(self):
        first = self.make_bill(datetime.date(2026, 11, 2), 4000)
        second = self.make_bill(datetime.date(2026, 11, 2), 4000)
        check_claim(self.claim)
        self.assertTrue(Flag.objects.filter(bill=second, flag_type="duplicate").exists())
        self.assertFalse(Flag.objects.filter(bill=first, flag_type="duplicate").exists())

    # Proves bills with different amounts are not duplicates
    def test_different_amounts_are_not_duplicates(self):
        self.make_bill(datetime.date(2026, 11, 2), 4000)
        self.make_bill(datetime.date(2026, 11, 2), 4100)
        check_claim(self.claim)
        self.assertFalse(Flag.objects.filter(flag_type="duplicate").exists())

    # Proves a duplicate in a different claim is also caught
    def test_duplicate_across_claims_is_flagged(self):
        self.make_bill(datetime.date(2026, 11, 2), 4000)
        other_claim = Claim.objects.create(trip=self.trip)
        dup = Bill.objects.create(
            claim=other_claim,
            file=SimpleUploadedFile("b2.jpg", b"fake", content_type="image/jpeg"),
            bill_date=datetime.date(2026, 11, 2),
            amount=4000,
            category="hotel",
        )
        check_claim(other_claim)
        self.assertTrue(Flag.objects.filter(bill=dup, flag_type="duplicate").exists())

    # Proves bills with no amount are never called duplicates of each other
    def test_unreadable_bills_are_not_duplicates(self):
        self.make_bill(None, None)
        self.make_bill(None, None)
        check_claim(self.claim)
        self.assertFalse(Flag.objects.filter(flag_type="duplicate").exists())

    # Proves two bills with the same date and amount and no GSTIN are treated
    # as duplicates (decision: false alarms are cheaper than missed duplicates)
    def test_blank_gstin_same_date_and_amount_is_duplicate(self):
        self.make_bill(datetime.date(2026, 11, 2), 150, category="food")
        second = self.make_bill(datetime.date(2026, 11, 2), 150, category="food")
        check_claim(self.claim)
        self.assertTrue(Flag.objects.filter(bill=second, flag_type="duplicate").exists())

    # Proves identical bills from two different employees are not duplicates
    def test_same_bill_from_different_employees_is_not_duplicate(self):
        self.make_bill(datetime.date(2026, 11, 2), 4000)
        other_emp = Employee.objects.create(
            employee_code="E002",
            name="Ravi",
            phone="9000000002",
            email="ravi@example.com",
            department="Sales",
            grade="M2",
        )
        other_trip = Trip.objects.create(
            employee=other_emp,
            source="Chennai",
            city="Mumbai",
            start_date=datetime.date(2026, 11, 1),
            end_date=datetime.date(2026, 11, 3),
        )
        other_claim = Claim.objects.create(trip=other_trip)
        dup = Bill.objects.create(
            claim=other_claim,
            file=SimpleUploadedFile("b3.jpg", b"fake", content_type="image/jpeg"),
            bill_date=datetime.date(2026, 11, 2),
            amount=4000,
            category="hotel",
        )
        check_claim(other_claim)
        self.assertFalse(Flag.objects.filter(bill=dup, flag_type="duplicate").exists())

    # Proves a claim with no bills is flagged missing
    def test_claim_with_no_bills_is_flagged_missing(self):
        check_claim(self.claim)
        self.assertTrue(
            Flag.objects.filter(
                claim=self.claim, bill=None, flag_type="missing"
            ).exists()
        )

    # Proves settlement = bills total minus advance
    def test_settlement_balance(self):
        self.trip.advance_amount = 3000
        self.trip.save()
        self.make_bill(datetime.date(2026, 11, 2), 4000)
        self.make_bill(datetime.date(2026, 11, 3), 1000, category="food")
        total, advance, balance = claim_settlement(self.claim)
        self.assertEqual((total, advance, balance), (5000, 3000, 2000))

    # Proves a bigger advance than the bills gives a negative balance
    def test_settlement_negative_when_advance_is_bigger(self):
        self.trip.advance_amount = 6000
        self.trip.save()
        self.make_bill(datetime.date(2026, 11, 2), 4000)
        total, advance, balance = claim_settlement(self.claim)
        self.assertEqual(balance, -2000)

    # Proves a bill missing both date and amount gets one unclear flag naming both
    def test_missing_date_and_amount_gives_one_combined_unclear_flag(self):
        bill = self.make_bill(None, None)
        check_claim(self.claim)
        flags = Flag.objects.filter(bill=bill, flag_type="unclear")
        self.assertEqual(flags.count(), 1)
        self.assertIn("date", flags.first().reason)
        self.assertIn("amount", flags.first().reason)

    # Proves a bill with no amount adds nothing to the settlement total
    def test_settlement_ignores_bill_without_amount(self):
        self.make_bill(datetime.date(2026, 11, 2), None)
        self.make_bill(datetime.date(2026, 11, 3), 1000)
        total, _advance, _balance = claim_settlement(self.claim)
        self.assertEqual(total, Decimal("1000"))

    # Proves fixing a bill clears the flags from the previous run
    def test_fixed_bill_clears_flags(self):
        bill = self.make_bill(datetime.date(2026, 11, 10), 6000)
        check_claim(self.claim)
        self.assertTrue(Flag.objects.filter(bill=bill).exists())

        bill.bill_date = datetime.date(2026, 11, 2)
        bill.amount = 4000
        bill.save()
        check_claim(self.claim)
        self.assertFalse(Flag.objects.filter(bill=bill).exists())

    # Proves fixing a bill clears the flags from the previous run
    def test_fixed_bill_clears_flags(self):
        bill = self.make_bill(datetime.date(2026, 11, 10), 6000)
        check_claim(self.claim)
        self.assertTrue(Flag.objects.filter(bill=bill).exists())

        bill.bill_date = datetime.date(2026, 11, 2)
        bill.amount = 4000
        bill.save()
        check_claim(self.claim)
        self.assertFalse(Flag.objects.filter(bill=bill).exists())
    
@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class UploadBillOcrTests(TestCase):
    """The upload view: OCR fills empty fields and the checks run."""

    def setUp(self):
        employee = Employee.objects.create(
            employee_code="E500",
            name="OCR Tester",
            phone="9000000005",
            email="ocr@example.com",
            department="Sales",
            grade="M2",
        )
        trip = Trip.objects.create(
            employee=employee,
            source="Chennai",
            city="Mumbai",
            start_date=datetime.date(2026, 11, 1),
            end_date=datetime.date(2026, 11, 3),
        )
        self.claim = Claim.objects.create(trip=trip)

    def post_bill(self, **extra):
        # Helper: posts the upload form with a fake image
        data = {"claim": self.claim.pk, "category": "hotel"}
        data.update(extra)
        data["file"] = SimpleUploadedFile(
            "bill.jpg", b"fake image bytes", content_type="image/jpeg"
        )
        return self.client.post(reverse("upload_bill"), data)

    # Proves OCR fills the four empty fields after the upload
    @patch("expense.views.read_bill")
    def test_ocr_fills_empty_fields(self, mock_read):
        mock_read.return_value = (
            "HOTEL TAJ\n"
            "Bill Date: 02/11/2026\n"
            "Grand Total 4000.00\n"
            "GSTIN: 27ABCDE1234F1Z5\n"
        )
        response = self.post_bill()
        self.assertRedirects(response, reverse("claim_list"))
        bill = Bill.objects.get()
        self.assertEqual(bill.bill_date, datetime.date(2026, 11, 2))
        self.assertEqual(bill.amount, Decimal("4000.00"))
        self.assertEqual(bill.vendor_name, "HOTEL TAJ")
        self.assertEqual(bill.gst_number, "27ABCDE1234F1Z5")

    # Proves a broken OCR run still saves the bill instead of crashing
    @patch("expense.views.read_bill", side_effect=OSError("tesseract missing"))
    def test_ocr_failure_still_saves_the_bill(self, mock_read):
        response = self.post_bill()
        self.assertRedirects(response, reverse("claim_list"))
        bill = Bill.objects.get()
        self.assertIsNone(bill.bill_date)
        self.assertIsNone(bill.amount)

    # Proves a value typed by the employee is never replaced by OCR
    @patch("expense.views.read_bill")
    def test_typed_values_are_not_overwritten(self, mock_read):
        mock_read.return_value = "OTHER HOTEL\nDate: 09/11/2026\nGrand Total 9999.00"
        self.post_bill(
            bill_date="2026-11-02", amount="1500", vendor_name="Hotel Sun"
        )
        bill = Bill.objects.get()
        self.assertEqual(bill.bill_date, datetime.date(2026, 11, 2))
        self.assertEqual(bill.amount, Decimal("1500"))
        self.assertEqual(bill.vendor_name, "Hotel Sun")

    # Proves the upload runs check_claim, so the flags appear immediately
    @patch("expense.views.read_bill")
    def test_upload_runs_the_claim_checks(self, mock_read):
        PolicyLimit.objects.create(
            grade="M2", city="Mumbai", category="hotel", limit_amount=5000
        )
        mock_read.return_value = "HOTEL TAJ\nDate: 02/11/2026\nGrand Total 6000.00"
        self.post_bill()
        bill = Bill.objects.get()
        self.assertTrue(Flag.objects.filter(bill=bill, flag_type="over_limit").exists())




@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class ReviewClaimTests(TestCase):
    """The HR decision: only valid statuses, comment saved, redirect after POST."""

    def setUp(self):
        employee = Employee.objects.create(
            employee_code="E700",
            name="Review Tester",
            phone="9000000007",
            email="review@example.com",
            department="HR",
            grade="M2",
        )
        trip = Trip.objects.create(
            employee=employee,
            source="Chennai",
            city="Mumbai",
            start_date=datetime.date(2026, 11, 1),
            end_date=datetime.date(2026, 11, 3),
        )
        self.claim = Claim.objects.create(trip=trip)

    def review(self, **extra):
        # Helper: POSTs a decision to the review URL
        data = {"status": "approved", "hr_comment": "Looks fine"}
        data.update(extra)
        return self.client.post(
            reverse("review_claim", args=[self.claim.id]), data
        )

    # Proves Approve saves the status and the comment, then redirects
    def test_approve_saves_status_and_comment(self):
        response = self.review()
        self.assertRedirects(
            response, reverse("claim_detail", args=[self.claim.id])
        )
        self.claim.refresh_from_db()
        self.assertEqual(self.claim.status, "approved")
        self.assertEqual(self.claim.hr_comment, "Looks fine")

    # Proves Reject saves its own status and comment
    def test_reject_saves_status(self):
        self.review(status="rejected", hr_comment="No invoice attached")
        self.claim.refresh_from_db()
        self.assertEqual(self.claim.status, "rejected")
        self.assertEqual(self.claim.hr_comment, "No invoice attached")

    # Proves a made-up status is not saved, and the comment is not saved either
    def test_junk_status_is_ignored(self):
        self.review(status="hacked")
        self.claim.refresh_from_db()
        self.assertEqual(self.claim.status, "submitted")
        self.assertEqual(self.claim.hr_comment, "")

    # Proves a plain GET changes nothing (only POST is accepted)
    def test_get_does_not_change_anything(self):
        response = self.client.get(reverse("review_claim", args=[self.claim.id]))
        self.assertRedirects(
            response, reverse("claim_detail", args=[self.claim.id])
        )
        self.claim.refresh_from_db()
        self.assertEqual(self.claim.status, "submitted")

    # Proves an id that does not exist gives a clean 404, not a crash
    def test_missing_claim_returns_404(self):
        response = self.client.get(reverse("review_claim", args=[9999]))
        self.assertEqual(response.status_code, 404)