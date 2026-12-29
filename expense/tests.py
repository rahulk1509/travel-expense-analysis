# expense/tests.py
import datetime
import csv
import io
import json
import os
import shutil
import tempfile
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.contrib.admin.sites import AdminSite
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from PIL import Image

from .admin import EmployeeAdmin
from .checks import check_claim, claim_settlement, sync_claim_status
from .forms import BillEditForm, BillForm
from .models import (
    Bill,
    CityTier,
    Claim,
    ClaimReview,
    Employee,
    Flag,
    PolicyLimit,
    Profile,
    Trip,
)
from .ocr import (
    find_amount,
    find_date,
    find_gst,
    guess_category,
    guess_vendor,
    read_bill,
)

# Uploaded files go to a throwaway folder, not your real media folder
TEMP_MEDIA = tempfile.mkdtemp()


def valid_pdf_upload(name="bill.pdf"):
    output = io.BytesIO()
    Image.new("RGB", (16, 16), "white").save(output, format="PDF")
    return SimpleUploadedFile(
        name, output.getvalue(), content_type="application/pdf"
    )


def make_login(username="tester", role=Profile.Role.EMPLOYEE):
    """Create a login with a workflow role, for view tests.

    No password is set because the tests use force_login; skipping the hash
    keeps the suite fast.
    """
    user = User.objects.create_user(username=username)
    user.set_unusable_password()
    user.save(update_fields=["password"])
    Profile.objects.create(user=user, role=role)
    return user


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
            gst_number="27ABCDE1234F1Z0",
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

    # Proves the unique rule blocks two limits for the same level + tier + category
    def test_duplicate_policy_limit_raises_integrity_error(self):
        PolicyLimit.objects.create(
            level=3, city_tier="A", category="accommodation", limit_per_day=5000
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PolicyLimit.objects.create(
                    level=3, city_tier="A", category="accommodation",
                    limit_per_day=6000,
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

    # Proves an amount larger than the column can hold cannot be stored at all,
    # so a bad OCR read can never make the claims pages crash on read
    def test_oversized_amount_is_rejected_by_the_database(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Bill.objects.create(
                    claim=self.claim,
                    file=SimpleUploadedFile(
                        "huge.jpg", b"x", content_type="image/jpeg"
                    ),
                    bill_date=datetime.date(2026, 11, 2),
                    amount=Decimal("123456789012.34"),
                    category="hotel",
                )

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

    # Proves a trip cannot end before it starts, which would put every bill
    # outside the trip dates and turn a real stay into a fake violation
    def test_reversed_trip_dates_are_rejected(self):
        trip = Trip(
            employee=self.employee,
            source="Chennai",
            city="Mumbai",
            start_date=datetime.date(2026, 11, 5),
            end_date=datetime.date(2026, 11, 3),
        )
        with self.assertRaises(ValidationError):
            trip.full_clean()

    # Proves a negative advance cannot inflate the balance the company owes
    def test_negative_advance_is_rejected(self):
        trip = Trip(
            employee=self.employee,
            source="Chennai",
            city="Mumbai",
            start_date=datetime.date(2026, 11, 1),
            end_date=datetime.date(2026, 11, 3),
            advance_amount=Decimal("-1000"),
        )
        with self.assertRaises(ValidationError):
            trip.full_clean()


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
        form = self.make_form("27abcde1234f1z0")
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["gst_number"], "27ABCDE1234F1Z0")

    def test_bad_gstin_checksum_is_rejected(self):
        form = self.make_form("27ABCDE1234F1Z5")
        self.assertFalse(form.is_valid())
        self.assertIn("gst_number", form.errors)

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

    # Proves a level outside the policy's 1-7 range is rejected by the database
    def test_level_outside_the_policy_raises_integrity_error(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PolicyLimit.objects.create(
                    level=9,  # the policy only defines levels 1 to 7
                    city_tier="A",
                    category="accommodation",
                    limit_per_day=4000,
                )


class OcrExtractionTests(TestCase):
    # Proves the grand total is picked, not the sub total
    def test_amount_takes_last_total(self):
        text = "SUB TOTAL 7,000.00\nGRAND TOTAL 7,840.00"
        self.assertEqual(find_amount(text), Decimal("7840.00"))

    # Proves Indian lakh grouping is read as one number, not cut at the first
    # comma: "1,04,600.00" is 104,600, not 1.04
    def test_amount_indian_grouping(self):
        self.assertEqual(
            find_amount("Grand Total 1,04,600.00"), Decimal("104600.00")
        )
        self.assertEqual(find_amount("Total 2,50,000.00"), Decimal("250000.00"))

    # Proves a comma with no label and no paise is still an amount (1,999)
    def test_amount_comma_without_paise(self):
        self.assertEqual(find_amount("Rs 1,999"), Decimal("1999"))

    # Proves an amount without decimals still works
    def test_amount_without_decimals(self):
        self.assertEqual(find_amount("Total: 450"), Decimal("450"))

    # Proves no TOTAL line gives None instead of a crash
    def test_amount_missing_returns_none(self):
        self.assertIsNone(find_amount("CGST @6% 420.00"))

    # Proves a valid 15-character GSTIN is found
    def test_gst_valid(self):
        self.assertEqual(find_gst("GSTIN: 33ABCDE1234F1Z7"), "33ABCDE1234F1Z7")

    def test_gst_bad_checksum_is_rejected(self):
        self.assertIsNone(find_gst("GSTIN: 22ABAFK9143K1Z8"))

    def test_image_exif_orientation_and_preprocessing(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "oriented.jpg")
            image = Image.new("RGB", (20, 10), "white")
            exif = image.getexif()
            exif[274] = 6
            image.save(path, exif=exif)

            with patch(
                "expense.ocr.pytesseract.image_to_string",
                return_value="rotated",
            ) as mock_ocr:
                from .ocr import read_bill

                self.assertEqual(read_bill(path), "rotated")

        processed = mock_ocr.call_args.args[0]
        self.assertEqual(processed.ndim, 2)
        self.assertGreater(processed.shape[0], processed.shape[1])

    def test_pdf_selectable_text_skips_ocr(self):
        from .ocr import read_bill

        page = MagicMock()
        page.get_textpage.return_value.get_text_range.return_value = (
            "Digital invoice\nTotal 450.00"
        )
        document = MagicMock()
        document.__len__.return_value = 1
        document.__getitem__.return_value = page

        with (
            patch("pypdfium2.PdfDocument", return_value=document),
            patch("expense.ocr.pytesseract.image_to_string") as mock_ocr,
        ):
            text = read_bill("digital.pdf")

        self.assertIn("Digital invoice", text)
        mock_ocr.assert_not_called()

    def test_scanned_pdf_falls_back_to_preprocessed_tesseract(self):
        from .ocr import read_bill

        page = MagicMock()
        page.get_textpage.return_value.get_text_range.return_value = "   "
        page.render.return_value.to_pil.return_value = Image.new(
            "RGB", (20, 10), "white"
        )
        document = MagicMock()
        document.__len__.return_value = 1
        document.__getitem__.return_value = page

        with (
            patch("pypdfium2.PdfDocument", return_value=document),
            patch(
                "expense.ocr.pytesseract.image_to_string",
                return_value="scanned text",
            ) as mock_ocr,
        ):
            self.assertEqual(read_bill("scanned.pdf"), "scanned text")

        self.assertEqual(mock_ocr.call_count, 1)
        self.assertEqual(mock_ocr.call_args.args[0].ndim, 2)

    def test_blur_and_image_editor_metadata_are_advisory(self):
        from .ocr import document_advisories

        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "edited.jpg")
            image = Image.new("RGB", (32, 32), "white")
            exif = image.getexif()
            exif[305] = "Adobe Photoshop"
            image.save(path, exif=exif)

            notes = document_advisories(path)

        self.assertEqual(len(notes), 2)
        self.assertTrue(all("advisory only" in note for note in notes))

    def test_pdf_edit_metadata_is_reported_as_advisory(self):
        from .ocr import document_advisories

        page = MagicMock()
        page.get_textpage.return_value.get_text_range.return_value = "digital text"
        document = MagicMock()
        document.__len__.return_value = 1
        document.__getitem__.return_value = page
        document.get_metadata_dict.return_value = {
            "Creator": "Adobe Acrobat",
            "CreationDate": "D:20260101000000",
            "ModDate": "D:20260102000000",
        }

        with patch("pypdfium2.PdfDocument", return_value=document):
            notes = document_advisories("edited.pdf")

        self.assertEqual(len(notes), 2)
        self.assertTrue(all("advisory only" in note for note in notes))

    # Proves a 16-character GSTIN is rejected
    def test_gst_too_long_returns_none(self):
        self.assertIsNone(find_gst("GSTIN: 33ABCDE1234F12Z5"))

    # Proves the Date line is used, with slashes allowed
    def test_date_with_slashes(self):
        self.assertEqual(find_date("Bill Date: 05/12/2026"), datetime.date(2026, 12, 5))

    # Proves check-in dates are ignored
    def test_date_ignores_checkin(self):
        self.assertIsNone(find_date("Check-in: 26-11-2026"))

    def test_date_ignores_arrival_and_departure_lines(self):
        text = (
            "Arrival Date: 01/11/2026\n"
            "Departure Date: 03/11/2026\n"
            "Invoice Date: 04/11/2026"
        )
        self.assertEqual(find_date(text), datetime.date(2026, 11, 4))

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

    # Proves a one-letter fragment of a logo is not taken for the vendor name,
    # which is what a photographed letterhead produces ("a" above "Broka...")
    def test_vendor_skips_a_one_letter_noise_line(self):
        text = "a\n\nBroka PRIVATE LTD.\nGST No. 33AAACM6041L1ZL"
        self.assertEqual(guess_vendor(text), "Broka PRIVATE LTD.")

    # Proves the document title is not mistaken for the business that issued it
    def test_vendor_skips_document_headers(self):
        text = "Statement of Bills\nASHOKA HOTEL\nTotal 2536.00"
        self.assertEqual(guess_vendor(text), "ASHOKA HOTEL")

    # Proves a line naming a kind of business beats an earlier company-suffix
    # line, because the business word is the strongest evidence on the page
    def test_vendor_prefers_a_business_word_line(self):
        text = "SRI BALAJI ENTERPRISES\nSRI BALAJI HOTEL\n1,200.00"
        self.assertEqual(guess_vendor(text), "SRI BALAJI HOTEL")

    # Proves serial numbers and registrations are skipped
    def test_vendor_skips_identifier_lines(self):
        text = "SINo. 15737\nCIN : U55101TN1973PTC006323\nCafe Coffee Day"
        self.assertEqual(guess_vendor(text), "Cafe Coffee Day")

    # Proves a slip with no name still returns a line for the form to show
    def test_vendor_falls_back_to_the_first_line(self):
        self.assertIsNotNone(guess_vendor("12/03/18\nRs 50"))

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

    # Proves a hyphenated month name is accepted, as Indian Railways prints it
    def test_date_hyphen_month(self):
        self.assertEqual(
            find_date("Start Date* 04-Nov-2026"), datetime.date(2026, 11, 4)
        )

    # Proves mixed separators around a month name are accepted
    def test_date_slash_month(self):
        self.assertEqual(
            find_date("DATE :04/Nov/2026 TIME:14:27:30"),
            datetime.date(2026, 11, 4),
        )

    # Proves a receipt with no total label still yields its amount
    def test_amount_without_a_total_label(self):
        self.assertEqual(find_amount("GST CASH\nRs.990.00"), Decimal("990.00"))

    # Proves a decimal point read as a comma is repaired
    def test_amount_comma_decimal(self):
        self.assertEqual(find_amount("GST CASH\n20,00"), Decimal("20.00"))

    # Proves a decimal point split by a space is repaired
    def test_amount_spaced_decimal(self):
        self.assertEqual(find_amount("Total\n20. 00"), Decimal("20.00"))

    # Proves "Total Refundable" is not used as the bill amount: the room
    # charge is the subtotal, the refundable figure is money going back
    def test_amount_ignores_total_refundable(self):
        text = "Subtotal 8741.00\nAdvance -11465.00\nTotal Refundable 2724.00"
        self.assertEqual(find_amount(text), Decimal("8741.00"))

    # Proves "Total Receivable" is recognised as a final amount
    def test_amount_total_receivable(self):
        self.assertEqual(
            find_amount("Subtotal 2536.00\nTotal Receivable\n2536.00"),
            Decimal("2536.00"),
        )

    # Proves O/I/S/Z confusions are corrected inside a GSTIN
    def test_gst_letter_digit_confusion(self):
        self.assertEqual(find_gst("GSTIN: O7AAAGMO2B9C12L"), "07AAAGM0289C1ZL")

    # Proves a handwritten slip with a bare number is still read
    def test_amount_bare_number_on_a_slip(self):
        self.assertEqual(
            find_amount("05/11/20\n50\nCoffee\nvada"), Decimal("50")
        )

    # Proves a phone number in text is not mistaken for a bare amount
    def test_amount_ignores_phone_number(self):
        self.assertIsNone(find_amount("Call 9842993077 for orders"))

    # Proves "Rs. 110" with no label and no paise is read
    def test_amount_rupees_prefix_without_paise(self):
        self.assertEqual(find_amount("Rs. 110"), Decimal("110"))

    # Proves a GSTIN printed with a space inside it is still read
    def test_gst_with_space(self):
        self.assertEqual(find_gst("GST: 33AAACM6041L1 ZL"), "33AAACM6041L1ZL")

    # Proves the supplier's GSTIN is preferred over the customer's when a bill
    # prints both, which hotel invoices do
    def test_gst_prefers_the_supplier(self):
        text = (
            "Bill To\n"
            "LEAP GREEN ENERGY PVT LTD\n"
            "GST No: 33AAHCD6972G1ZI\n"
            "...\n"
            "GST : 33AAACM6041L1ZL\n"
        )
        self.assertEqual(find_gst(text), "33AAACM6041L1ZL")


class OcrProviderTests(SimpleTestCase):
    """Choosing the engine: the env switch, and Tesseract as the safety net."""

    def _temporary_image(self, directory):
        path = os.path.join(directory, "bill.jpg")
        Image.new("RGB", (20, 10), "white").save(path)
        return path

    def test_paddle_is_used_when_selected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._temporary_image(directory)
            with (
                patch.dict(os.environ, {"OCR_PROVIDER": "paddle"}),
                patch(
                    "expense.ocr_paddle.read_text",
                    return_value="PADDLE TEXT",
                ) as mock_read,
            ):
                self.assertEqual(read_bill(path), "PADDLE TEXT")

        image = mock_read.call_args.args[0]
        self.assertEqual(image.shape, (10, 20, 3))

    def test_paddle_failure_falls_back_to_tesseract(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._temporary_image(directory)
            with (
                patch.dict(os.environ, {"OCR_PROVIDER": "paddle"}),
                patch(
                    "expense.ocr_paddle.read_text",
                    side_effect=RuntimeError("no models"),
                ),
                patch(
                    "expense.ocr.pytesseract.image_to_string",
                    return_value="TESS TEXT",
                ) as mock_tess,
            ):
                self.assertEqual(read_bill(path), "TESS TEXT")

        self.assertEqual(mock_tess.call_args.args[0].ndim, 2)

    def test_tesseract_is_the_default(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._temporary_image(directory)
            with (
                patch.dict(os.environ, {}, clear=False),
                patch(
                    "expense.ocr.pytesseract.image_to_string",
                    return_value="TESS TEXT",
                ) as mock_tess,
            ):
                os.environ.pop("OCR_PROVIDER", None)
                self.assertEqual(read_bill(path), "TESS TEXT")

        self.assertEqual(mock_tess.call_count, 1)


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class ClaimCheckTests(TestCase):
    def setUp(self):
        # M2 employee (policy Level 3), Mumbai trip 1-3 Nov 2026 = 2 nights,
        # accommodation limit 5000 per night, so 10,000 for the stay.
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
        # Mumbai is a Tier A city in the policy; the check reads the tier from
        # this table, so it has to exist before a limit can be looked up.
        CityTier.objects.create(city="Mumbai", tier="A")
        PolicyLimit.objects.create(
            level=3, city_tier="A", category="accommodation", limit_per_day=5000
        )
        self.client.force_login(make_login("hr_checks", Profile.Role.HR))

    def make_bill(self, bill_date, amount, category="hotel", tax_amount=None,
                  nights=1):
        # Helper: each test states only the values it cares about
        return Bill.objects.create(
            claim=self.claim,
            file=SimpleUploadedFile("bill.jpg", b"fake", content_type="image/jpeg"),
            bill_date=bill_date,
            amount=amount,
            category=category,
            tax_amount=tax_amount,
            nights=nights,
        )

    # Proves an admin-created claim with no bills is not presented as compliant:
    # it says there is nothing to check, rather than "every bill is within policy"
    def test_empty_claim_page_does_not_claim_it_is_clean(self):
        response = self.client.get(reverse("claim_detail", args=[self.claim.id]))
        self.assertContains(response, "No bills to check yet")
        self.assertNotContains(
            response, "No flags. Every bill is within policy"
        )

    # Proves a bill inside the trip dates and under the limit raises no flags
    def test_valid_bill_creates_no_flags(self):
        self.make_bill(datetime.date(2026, 11, 2), 4000)
        check_claim(self.claim)
        self.assertEqual(Flag.objects.filter(claim=self.claim).count(), 0)

    # Proves the employee grade is translated to the policy's level numbering
    def test_grade_maps_to_policy_level(self):
        self.assertEqual(self.employee.level, 3)  # M2 maps to Level 3

    # Proves a city with no CityTier row is priced as "other cities" (Tier C),
    # which is what the policy document says, rather than being left unchecked
    def test_unlisted_city_uses_tier_c(self):
        CityTier.objects.all().delete()  # Mumbai is no longer listed
        PolicyLimit.objects.create(
            level=3, city_tier="C", category="accommodation", limit_per_day=2000
        )
        bill = self.make_bill(datetime.date(2026, 11, 2), 9000, nights=2)  # 4,500/night
        check_claim(self.claim)
        self.assertTrue(Flag.objects.filter(bill=bill, flag_type="over_limit").exists())

    # Proves the city name is stripped and matched case-insensitively, so an
    # admin typing "Mumbai " does not silently move the claim to Tier C
    def test_city_trailing_space_keeps_its_tier(self):
        Bill.objects.create(
            claim=self.claim,
            file=SimpleUploadedFile("b.jpg", b"fake", content_type="image/jpeg"),
            bill_date=datetime.date(2026, 11, 2),
            amount=Decimal("9000"),
            category="hotel",
            nights=2,
        )
        # 9,000 over two nights is 4,500, inside Mumbai Tier A's 5,000 cap
        self.claim.trip.city = "Mumbai "
        self.claim.trip.save(update_fields=["city"])
        check_claim(self.claim)
        self.assertFalse(Flag.objects.filter(flag_type="over_limit").exists())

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

    # Proves the limit is applied per night: 9,000 for two nights is 4,500 a
    # night, inside the 5,000 cap, so it must not be flagged
    def test_total_under_limit_when_spread_over_nights(self):
        self.make_bill(datetime.date(2026, 11, 2), 9000, nights=2)
        check_claim(self.claim)
        self.assertFalse(Flag.objects.filter(flag_type="over_limit").exists())

    # Proves a single night in a longer trip is judged on that one night, not
    # divided by the whole trip: 20,000 for one night is 4x the 5,000 cap
    def test_one_night_bill_is_not_divided_by_the_trip_length(self):
        bill = self.make_bill(datetime.date(2026, 11, 2), 20000)
        check_claim(self.claim)
        self.assertTrue(Flag.objects.filter(bill=bill, flag_type="over_limit").exists())

    # Proves room spend above the per-night limit is flagged over_limit
    def test_bill_over_limit_is_flagged(self):
        bill = self.make_bill(datetime.date(2026, 11, 2), 10001, nights=2)
        check_claim(self.claim)
        self.assertTrue(Flag.objects.filter(bill=bill, flag_type="over_limit").exists())

    # Proves an amount exactly equal to the limit is allowed (boundary check)
    def test_bill_equal_to_limit_not_flagged(self):
        self.make_bill(datetime.date(2026, 11, 2), 10000, nights=2)
        check_claim(self.claim)
        self.assertFalse(Flag.objects.filter(flag_type="over_limit").exists())

    # Proves the GST on a hotel bill is taken off before the room limit is
    # applied, because the policy caps room charges excluding taxes
    def test_tax_is_excluded_from_the_room_limit(self):
        # 10,400 including 900 tax = 9,500 room charge, 4,750 a night
        self.make_bill(datetime.date(2026, 11, 2), 10400, tax_amount=900, nights=2)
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

    # Proves a missing policy limit alone does not mark the claim as a problem:
    # the finding is shown, but HR's Flagged queue stays for real violations
    def test_policy_missing_alone_leaves_the_claim_submitted(self):
        self.claim.status = Claim.Status.SUBMITTED
        self.claim.save(update_fields=["status"])
        self.make_bill(datetime.date(2026, 11, 2), 800, category="food")
        check_claim(self.claim)
        sync_claim_status(self.claim)
        self.claim.refresh_from_db()
        self.assertEqual(self.claim.status, Claim.Status.SUBMITTED)

    # Proves a real violation still flags the claim when a policy gap is also
    # reported on the same claim
    def test_policy_missing_does_not_hide_a_real_violation(self):
        self.claim.status = Claim.Status.SUBMITTED
        self.claim.save(update_fields=["status"])
        self.make_bill(datetime.date(2026, 11, 2), 800, category="food")
        self.make_bill(datetime.date(2026, 11, 2), 20000, category="hotel")
        check_claim(self.claim)
        sync_claim_status(self.claim)
        self.claim.refresh_from_db()
        self.assertEqual(self.claim.status, Claim.Status.FLAGGED)

    # Proves a category the policy has no daily figure for (levels 1-4 again)
    # is reported as not checkable, not approved and not failed
    def test_reasonable_actuals_is_reported_not_judged(self):
        PolicyLimit.objects.create(
            level=3, city_tier="A", category="boarding", limit_per_day=None
        )
        bill = self.make_bill(datetime.date(2026, 11, 2), 5000, category="food")
        check_claim(self.claim)
        flag = Flag.objects.get(bill=bill, flag_type="policy_missing")
        self.assertIn("reasonable actuals", flag.reason)
        self.assertFalse(Flag.objects.filter(flag_type="over_limit").exists())

    # Proves two meals on the same day are added together against the daily
    # boarding limit, instead of each being judged on its own
    def test_boarding_is_summed_per_day(self):
        PolicyLimit.objects.create(
            level=3, city_tier="A", category="boarding", limit_per_day=500
        )
        self.make_bill(datetime.date(2026, 11, 2), 300, category="food")
        second = self.make_bill(datetime.date(2026, 11, 2), 400, category="food")
        check_claim(self.claim)
        self.assertTrue(
            Flag.objects.filter(bill=second, flag_type="over_limit").exists()
        )

    # Proves two meals on different days are judged separately, not added
    def test_boarding_on_different_days_is_not_added(self):
        PolicyLimit.objects.create(
            level=3, city_tier="A", category="boarding", limit_per_day=500
        )
        self.make_bill(datetime.date(2026, 11, 1), 300, category="food")
        self.make_bill(datetime.date(2026, 11, 2), 300, category="food")
        check_claim(self.claim)
        self.assertFalse(Flag.objects.filter(flag_type="over_limit").exists())

    # Regression: food bills with no date must not be merged into one daily
    # total. They were already reported as unclear; summing them would judge a
    # day that does not exist and could flag an over-limit that is not real.
    def test_undated_food_bills_are_not_summed_into_one_day(self):
        PolicyLimit.objects.create(
            level=3, city_tier="A", category="boarding", limit_per_day=500
        )
        first = self.make_bill(None, 300, category="food")
        second = self.make_bill(None, 400, category="food")
        check_claim(self.claim)
        self.assertFalse(Flag.objects.filter(flag_type="over_limit").exists())
        # The missing-date finding is kept, one per bill
        self.assertTrue(Flag.objects.filter(bill=first, flag_type="unclear").exists())
        self.assertTrue(Flag.objects.filter(bill=second, flag_type="unclear").exists())

    # Proves an undated food bill is not folded into another day's total
    # either: the dated day stays judged on its own bills only
    def test_undated_food_bill_is_not_added_to_a_dated_day(self):
        PolicyLimit.objects.create(
            level=3, city_tier="A", category="boarding", limit_per_day=500
        )
        self.make_bill(datetime.date(2026, 11, 2), 300, category="food")
        undated = self.make_bill(None, 300, category="food")
        check_claim(self.claim)
        self.assertFalse(Flag.objects.filter(flag_type="over_limit").exists())
        self.assertTrue(
            Flag.objects.filter(bill=undated, flag_type="unclear").exists()
        )

    # Proves the receipt exemption cannot hide a missing date on a hotel bill:
    # the exemption is for auto fare, tips and porter charges only
    def test_no_receipt_needed_does_not_hide_a_missing_hotel_date(self):
        bill = Bill.objects.create(
            claim=self.claim,
            file=SimpleUploadedFile("bill.jpg", b"fake", content_type="image/jpeg"),
            category="hotel",
            amount=9000,
            no_receipt_needed=True,
        )
        check_claim(self.claim)
        self.assertTrue(Flag.objects.filter(bill=bill, flag_type="unclear").exists())

    # Proves a small charge the policy exempts from receipts is not reported as
    # unreadable just because OCR could not read a handwritten slip
    def test_small_charge_is_not_flagged_unclear(self):
        bill = Bill.objects.create(
            claim=self.claim,
            file=SimpleUploadedFile("slip.jpg", b"fake", content_type="image/jpeg"),
            category="local_transport",
            amount=100,
            no_receipt_needed=True,
        )
        check_claim(self.claim)
        self.assertFalse(Flag.objects.filter(bill=bill, flag_type="unclear").exists())

    # Proves the same slip is flagged unclear without the exemption, so the
    # exemption is doing work rather than switching the check off
    def test_small_charge_without_the_exemption_is_flagged_unclear(self):
        bill = Bill.objects.create(
            claim=self.claim,
            file=SimpleUploadedFile("slip.jpg", b"fake", content_type="image/jpeg"),
            category="local_transport",
            amount=100,
        )
        check_claim(self.claim)
        self.assertTrue(Flag.objects.filter(bill=bill, flag_type="unclear").exists())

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
        flag = Flag.objects.get(bill=dup, flag_type="duplicate")
        # The reason names the claim to open, not a bill id nobody can see
        self.assertIn(f"claim C-{self.claim.id}", flag.reason)

    # Proves a duplicate inside one claim says "this claim" rather than naming itself
    def test_duplicate_reason_points_at_this_claim(self):
        self.make_bill(datetime.date(2026, 11, 2), 4000)
        second = self.make_bill(datetime.date(2026, 11, 2), 4000)
        check_claim(self.claim)
        flag = Flag.objects.get(bill=second, flag_type="duplicate")
        self.assertIn("another bill in this claim", flag.reason)
        self.assertNotIn(f"C-{self.claim.id}", flag.reason)

    def test_exact_file_duplicate_in_same_claim_uses_local_reason(self):
        first = self.make_bill(datetime.date(2026, 11, 2), 4000)
        second = self.make_bill(datetime.date(2026, 11, 3), 4500)
        for bill in (first, second):
            bill.file_sha256 = bill.calculate_file_sha256()
            bill.save(update_fields=["file_sha256"])

        check_claim(self.claim)

        flag = Flag.objects.get(bill=second, flag_type="duplicate")
        self.assertIn("another bill in this claim", flag.reason)
        self.assertNotIn(f"C-{self.claim.id}", flag.reason)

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

    # Proves same details alone do not flag cross-employee duplicate bills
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

    def test_exact_file_duplicate_across_employees_is_flagged(self):
        first = self.make_bill(datetime.date(2026, 11, 2), 4000)
        first.file_sha256 = first.calculate_file_sha256()
        first.save(update_fields=["file_sha256"])
        other_emp = Employee.objects.create(
            employee_code="E003",
            name="Ravi",
            phone="9000000003",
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
        duplicate = Bill.objects.create(
            claim=other_claim,
            file=SimpleUploadedFile("same.jpg", b"fake", content_type="image/jpeg"),
            bill_date=datetime.date(2026, 11, 2),
            amount=Decimal("900.00"),
            category="food",
        )
        duplicate.file_sha256 = duplicate.calculate_file_sha256()
        duplicate.save(update_fields=["file_sha256"])

        check_claim(other_claim)

        flag = Flag.objects.get(bill=duplicate, flag_type="duplicate")
        self.assertIn(f"claim C-{self.claim.id}", flag.reason)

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

@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class ClaimCreateTests(TestCase):
    """Signed-in employees create claims using their saved HR profile."""

    def setUp(self):
        self.employee = Employee.objects.create(
            employee_code="EMP-100",
            name="New Person",
            phone="9876543210",
            email="new@example.com",
            department="Sales",
            grade="M2",
        )
        self.user = make_login("claim_employee", Profile.Role.EMPLOYEE)
        self.employee.user = self.user
        self.employee.save(update_fields=["user"])
        self.client.force_login(self.user)

    def data(self, **extra):
        data = {
            "source": "Chennai",
            "city": "Mumbai",
            "start_date": "2026-11-04",
            "end_date": "2026-11-05",
        }
        data.update(extra)
        return data

    def submit(self, data=None, **extra):
        post_data = self.data(**extra) if data is None else data
        return self.client.post(reverse("claim_create"), post_data)

    def test_employee_profile_is_locked_and_autofilled(self):
        response = self.client.get(reverse("claim_create"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "upload your bills")
        self.assertContains(response, "New Person")
        self.assertContains(response, "Sales")
        self.assertContains(response, "EMP-100")
        self.assertNotContains(response, 'name="employee_code"')

    @override_settings(DEBUG=True)
    @patch("expense.views.read_bill", return_value="HOTEL TAJ")
    def test_employee_upload_succeeds_when_referrer_is_suppressed(self, mock_read):
        response = self.submit()
        claim = Claim.objects.get()
        url = reverse(
            "employee_claim_add_bill",
            kwargs={"claim_id": claim.id},
        )
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(self.user)
        browser.get(url, HTTP_HOST="localhost:8000")
        data = {
            "csrfmiddlewaretoken": browser.cookies["csrftoken"].value,
            "file": SimpleUploadedFile(
                "hotel.jpg", b"hotel bill", content_type="image/jpeg"
            ),
        }

        response = browser.post(
            url,
            data,
            HTTP_HOST="localhost:8000",
            HTTP_ORIGIN="null",
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Bill.objects.filter(claim=claim).count(), 1)
        mock_read.assert_called_once()

    def test_submission_uses_employee_profile_and_redirects_to_my_claim(self):
        response = self.submit()
        claim = Claim.objects.get()
        claim.refresh_from_db()
        self.assertEqual(claim.trip.employee, self.employee)
        self.assertEqual(claim.trip.source, "Chennai")
        self.assertEqual(claim.trip.city, "Mumbai")
        self.assertEqual(claim.trip.status, Trip.Status.COMPLETED)
        self.assertEqual(claim.trip.advance_amount, Decimal("0"))
        self.assertEqual(claim.status, Claim.Status.FLAGGED)
        self.assertEqual(claim.bill_set.count(), 0)
        self.assertTrue(
            Flag.objects.filter(claim=claim, flag_type="missing").exists()
        )
        self.assertRedirects(
            response,
            reverse("employee_claim_detail", args=[claim.id]),
            fetch_redirect_response=False,
        )

    def test_employee_cannot_set_the_hr_advance(self):
        response = self.submit(advance_amount="9000")
        claim = Claim.objects.get()
        self.assertEqual(claim.trip.advance_amount, Decimal("0"))
        self.assertEqual(
            response["Location"],
            reverse("employee_claim_detail", args=[claim.id]),
        )

    def test_posted_identity_cannot_change_the_employee_profile(self):
        response = self.submit(
            employee_code="OTHER-EMPLOYEE",
            employee_name="Someone Else",
            department="Finance",
            grade="M3",
        )
        claim = Claim.objects.get()
        self.assertEqual(claim.trip.employee, self.employee)
        self.assertEqual(self.employee.name, "New Person")
        self.assertEqual(self.employee.department, "Sales")
        self.assertEqual(
            response["Location"],
            reverse("employee_claim_detail", args=[claim.id]),
        )

    def test_reversed_dates_are_rejected_without_creating_data(self):
        response = self.submit(end_date="2026-11-03")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "cannot end before it starts")
        self.assertEqual(Claim.objects.count(), 0)
        self.assertEqual(Trip.objects.count(), 0)

    def test_claim_form_has_multiple_bill_input_and_no_advance_field(self):
        response = self.client.get(reverse("claim_create"))
        self.assertNotContains(response, "advance_amount")
        self.assertContains(response, 'name="bills"')
        self.assertContains(response, "multiple")
        self.assertContains(response, "data-bill-uploader")
        self.assertContains(response, "Drag &amp; drop your bills here")

    def test_one_invalid_bill_rejects_the_whole_batch(self):
        response = self.submit(
            bills=[
                SimpleUploadedFile(
                    "hotel.jpg", b"hotel bill", content_type="image/jpeg"
                ),
                SimpleUploadedFile(
                    "notes.html", b"<html>bad</html>", content_type="text/html"
                ),
            ]
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Bill 2 (notes.html)")
        self.assertContains(response, "JPG, PNG or WebP")
        self.assertEqual(Claim.objects.count(), 0)
        self.assertEqual(Trip.objects.count(), 0)
        self.assertEqual(Bill.objects.count(), 0)

    @patch("expense.views.read_bill", return_value="HOTEL TAJ")
    def test_three_bills_upload_in_one_request(self, mock_read):
        response = self.submit(
            bills=[
                SimpleUploadedFile(
                    f"bill{i}.jpg", f"bill {i}".encode(),
                    content_type="image/jpeg",
                )
                for i in range(1, 4)
            ]
        )
        self.assertEqual(response.status_code, 302)
        claim = Claim.objects.get()
        self.assertEqual(claim.bill_set.count(), 3)
        for bill in claim.bill_set.all():
            self.assertEqual(bill.ocr_status, Bill.OcrStatus.PENDING)
            self.assertEqual(len(bill.file_sha256), 64)
        mock_read.assert_not_called()

    def test_invalid_bill_file_prevents_claim_creation(self):
        response = self.submit(
            bills=SimpleUploadedFile(
                "bill.html", b"<html>not a bill</html>",
                content_type="text/html",
            )
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "JPG, PNG or WebP")
        self.assertEqual(Claim.objects.count(), 0)

    @patch("expense.views.read_bill")
    def test_multiple_bills_each_run_tesseract_and_policy_checks(self, mock_read):
        CityTier.objects.create(city="Mumbai", tier="A")
        PolicyLimit.objects.create(
            level=3, city_tier="A", category="accommodation", limit_per_day=2000
        )
        PolicyLimit.objects.create(
            level=3, city_tier="A", category="boarding", limit_per_day=1000
        )
        mock_read.side_effect = [
            "TAJ HOTEL\nBill Date: 04/11/2026\nGrand Total 6000.00",
            "ANNA RESTAURANT\nBill Date: 05/11/2026\nGrand Total 1200.00",
        ]
        response = self.submit(
            bills=[
                SimpleUploadedFile(
                    "hotel.jpg", b"hotel bill", content_type="image/jpeg"
                ),
                SimpleUploadedFile(
                    "meal.jpg", b"meal bill", content_type="image/jpeg"
                ),
            ]
        )
        claim = Claim.objects.get()
        claim_page = self.client.get(response["Location"])
        self.assertContains(claim_page, "Analyzing your bills")
        self.assertEqual(mock_read.call_count, 0)
        analysis = self.client.post(reverse(
            "employee_claim_analyze",
            kwargs={"claim_id": claim.id},
        ))
        self.assertEqual(analysis.status_code, 200)
        self.assertFalse(analysis.json()["processing"])
        self.client.post(reverse(
            "employee_claim_analyze",
            kwargs={"claim_id": claim.id},
        ))
        self.assertEqual(mock_read.call_count, 2)

        bills = list(claim.bill_set.order_by("id"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(bills), 2)
        self.assertEqual([bill.category for bill in bills], ["hotel", "food"])
        self.assertEqual([bill.amount for bill in bills], [
            Decimal("6000.00"), Decimal("1200.00")
        ])
        self.assertEqual(mock_read.call_count, 2)
        self.assertTrue(
            Flag.objects.filter(claim=claim, flag_type="over_limit").exists()
        )
        claim.refresh_from_db()
        self.assertEqual(claim.status, Claim.Status.FLAGGED)


@override_settings(MEDIA_ROOT=TEMP_MEDIA, DEBUG=True)
class LocalNullOriginCsrfTests(TestCase):
    def setUp(self):
        employee = Employee.objects.create(
            employee_code="CSRF-1",
            name="CSRF Tester",
            phone="9000000202",
            email="csrf@example.com",
            department="Operations",
            grade="M2",
        )
        user = make_login("csrf_employee", Profile.Role.EMPLOYEE)
        employee.user = user
        employee.save(update_fields=["user"])
        self.browser = Client(enforce_csrf_checks=True)
        self.browser.force_login(user)
        self.url = reverse("claim_create")
        self.browser.get(self.url, HTTP_HOST="localhost:8000")
        self.csrf_token = self.browser.cookies["csrftoken"].value
        self.data = {
            "csrfmiddlewaretoken": self.csrf_token,
            "source": "Chennai",
            "city": "Mumbai",
            "start_date": "2026-11-04",
            "end_date": "2026-11-05",
        }

    def run_analysis(self, submission_response):
        self.browser.get(
            submission_response["Location"],
            HTTP_HOST="localhost:8000",
        )
        claim = Claim.objects.get()
        url = reverse("employee_claim_analyze", args=[claim.id])
        return self.browser.post(
            url,
            {"csrfmiddlewaretoken": self.browser.cookies["csrftoken"].value},
            HTTP_HOST="localhost:8000",
            HTTP_ORIGIN="http://localhost:8000",
            HTTP_REFERER=(
                "http://localhost:8000" + submission_response["Location"]
            ),
        )

    @patch("expense.views.read_bill", return_value="HOTEL TAJ")
    def test_local_null_origin_with_same_origin_referrer_accepts_bill(self, mock_read):
        response = self.browser.post(
            self.url,
            {
                **self.data,
                "bills": SimpleUploadedFile(
                    "hotel.jpg", b"hotel bill", content_type="image/jpeg"
                ),
            },
            HTTP_HOST="localhost:8000",
            HTTP_ORIGIN="null",
            HTTP_REFERER="http://localhost:8000/claims/new/",
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Bill.objects.count(), 1)
        mock_read.assert_not_called()
        analysis = self.run_analysis(response)
        self.assertEqual(analysis.status_code, 200)
        mock_read.assert_called_once()

    @patch("expense.views.read_bill", return_value="HOTEL TAJ")
    def test_normal_same_origin_upload_still_accepts_bill(self, mock_read):
        response = self.browser.post(
            self.url,
            {
                **self.data,
                "bills": SimpleUploadedFile(
                    "hotel.jpg", b"hotel bill", content_type="image/jpeg"
                ),
            },
            HTTP_HOST="localhost:8000",
            HTTP_ORIGIN="http://localhost:8000",
            HTTP_REFERER="http://localhost:8000/claims/new/",
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Bill.objects.count(), 1)
        mock_read.assert_not_called()
        analysis = self.run_analysis(response)
        self.assertEqual(analysis.status_code, 200)
        mock_read.assert_called_once()

    def test_local_null_origin_with_cross_origin_referrer_is_rejected(self):
        response = self.browser.post(
            self.url,
            self.data,
            HTTP_HOST="localhost:8000",
            HTTP_ORIGIN="null",
            HTTP_REFERER="http://attacker.example/claims/new/",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Claim.objects.count(), 0)

        response = self.browser.post(
            self.url,
            self.data,
            HTTP_HOST="localhost:8000",
            HTTP_ORIGIN="null",
            HTTP_REFERER="http://localhost:invalid/claims/new/",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Claim.objects.count(), 0)

    def test_local_null_origin_still_requires_a_csrf_token(self):
        response = self.browser.post(
            self.url,
            {"employee_code": "CSRF-1"},
            HTTP_HOST="localhost:8000",
            HTTP_ORIGIN="null",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Claim.objects.count(), 0)


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class HRAdvanceReviewTests(TestCase):
    def setUp(self):
        employee = Employee.objects.create(
            employee_code="FLOW-1",
            name="Flow Tester",
            phone="9000000201",
            email="flow@example.com",
            department="Operations",
            grade="M2",
        )
        trip = Trip.objects.create(
            employee=employee,
            source="Chennai",
            city="Mumbai",
            start_date=datetime.date(2026, 11, 4),
            end_date=datetime.date(2026, 11, 5),
            status=Trip.Status.COMPLETED,
        )
        self.claim = Claim.objects.create(trip=trip)
        self.client.force_login(make_login("workflow_hr", Profile.Role.HR))

    def test_hr_records_advance_during_final_claim_review(self):
        self.client.post(
            reverse("review_claim", args=[self.claim.id]),
            {
                "status": Claim.Status.APPROVED,
                "advance_amount": "3000",
                "hr_comment": "Approved.",
            },
        )
        self.claim.refresh_from_db()
        self.claim.trip.refresh_from_db()
        self.assertEqual(self.claim.trip.advance_amount, Decimal("3000"))
        self.assertEqual(self.claim.status, Claim.Status.APPROVED)
        self.assertEqual(claim_settlement(self.claim)[1], Decimal("3000"))

    def test_negative_hr_advance_prevents_claim_decision(self):
        response = self.client.post(
            reverse("review_claim", args=[self.claim.id]),
            {
                "status": Claim.Status.APPROVED,
                "advance_amount": "-1",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ensure this value is greater than or equal to 0")
        self.claim.refresh_from_db()
        self.claim.trip.refresh_from_db()
        self.assertEqual(self.claim.status, Claim.Status.SUBMITTED)
        self.assertEqual(self.claim.trip.advance_amount, Decimal("0"))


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
        self.user = make_login("ocr_tester", Profile.Role.EMPLOYEE)
        employee.user = self.user
        employee.save(update_fields=["user"])
        trip = Trip.objects.create(
            employee=employee,
            source="Chennai",
            city="Mumbai",
            start_date=datetime.date(2026, 11, 1),
            end_date=datetime.date(2026, 11, 3),
            status=Trip.Status.COMPLETED,
        )
        self.claim = Claim.objects.create(trip=trip)
        self.client.force_login(self.user)
        CityTier.objects.create(city="Mumbai", tier="A")

    def post_bill(self, **extra):
        # Helper: posts the employee bill upload form with a fake image
        follow = extra.pop("follow", False)
        data = {"category": "hotel"}
        data.update(extra)
        data["file"] = SimpleUploadedFile(
            "bill.jpg", b"fake image bytes", content_type="image/jpeg"
        )
        return self.client.post(
            reverse("employee_claim_add_bill", args=[self.claim.pk]),
            data,
            follow=follow,
        )

    # Proves OCR fills the four empty fields after the upload
    @patch("expense.views.read_bill")
    def test_ocr_fills_empty_fields(self, mock_read):
        mock_read.return_value = (
            "HOTEL TAJ\n"
            "Bill Date: 02/11/2026\n"
            "Grand Total 4000.00\n"
            "GSTIN: 27ABCDE1234F1Z0\n"
        )
        response = self.post_bill()
        # The uploader lands on the claim so the new findings are visible
        self.assertRedirects(
            response,
            reverse("employee_claim_detail", args=[self.claim.pk]),
        )
        bill = Bill.objects.get()
        self.assertEqual(bill.bill_date, datetime.date(2026, 11, 2))
        self.assertEqual(bill.amount, Decimal("4000.00"))
        self.assertEqual(bill.vendor_name, "HOTEL TAJ")
        self.assertEqual(bill.gst_number, "27ABCDE1234F1Z0")
        # The four prefilled values are recorded as OCR suggestions to verify
        self.assertEqual(
            bill.ocr_suggested_fields, "date,amount,vendor,gst"
        )
        self.assertFalse(bill.ocr_failed)

    # Proves the upload tells the employee what OCR filled, and that it is a
    # suggestion to check rather than a final value
    @patch("expense.views.read_bill")
    def test_ocr_suggestions_are_announced_and_marked(self, mock_read):
        mock_read.return_value = (
            "HOTEL TAJ\n"
            "Bill Date: 02/11/2026\n"
            "Grand Total 4000.00\n"
            "GSTIN: 27ABCDE1234F1Z0\n"
        )
        response = self.post_bill(follow=True)
        self.assertContains(response, "as suggestions")
        self.assertContains(response, "OCR check")

    # Proves a broken OCR run still saves the bill instead of crashing, is
    # recorded as failed, and the employee is told manual entry is needed
    @patch("expense.views.read_bill", side_effect=OSError("tesseract missing"))
    def test_ocr_failure_still_saves_the_bill(self, mock_read):
        response = self.post_bill(follow=True)
        self.assertEqual(
            response.redirect_chain,
            [(
                reverse("employee_claim_detail", args=[self.claim.pk]),
                302,
            )],
        )
        bill = Bill.objects.get()
        self.assertIsNone(bill.bill_date)
        self.assertIsNone(bill.amount)
        self.assertTrue(bill.ocr_failed)
        self.assertEqual(bill.ocr_suggested_fields, "")
        self.assertContains(response, "The photo could not be read")
        self.assertContains(response, "enter the bill date and amount by hand")
        self.assertContains(response, "OCR failed")

    # Proves a value typed by the employee is never replaced by OCR and is
    # never marked as an OCR suggestion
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
        self.assertEqual(bill.ocr_suggested_fields, "")

    # Proves only the fields OCR actually filled are marked, so a typed date
    # is not labelled as a suggestion the employee should double-check
    @patch("expense.views.read_bill")
    def test_only_ocr_filled_fields_are_marked_as_suggestions(self, mock_read):
        mock_read.return_value = (
            "HOTEL TAJ\n"
            "Bill Date: 02/11/2026\n"
            "Grand Total 4000.00\n"
            "GSTIN: 27ABCDE1234F1Z0\n"
        )
        self.post_bill(bill_date="2026-11-02", amount="1500")
        bill = Bill.objects.get()
        self.assertEqual(bill.ocr_suggested_fields, "vendor,gst")

    # Proves the edit page lists the OCR suggestions and marks the fields, and
    # that saving the edit (the employee checking them) clears the markers
    @patch("expense.views.read_bill")
    def test_edit_page_marks_ocr_suggestions_and_save_clears_them(self, mock_read):
        mock_read.return_value = (
            "HOTEL TAJ\n"
            "Bill Date: 02/11/2026\n"
            "Grand Total 4000.00\n"
            "GSTIN: 27ABCDE1234F1Z0\n"
        )
        self.post_bill()
        bill = Bill.objects.get()
        edit_url = reverse(
            "employee_claim_bill_edit",
            args=[self.claim.pk, bill.id],
        )
        page = self.client.get(edit_url)
        self.assertContains(page, "Check OCR suggestions")
        self.assertContains(page, "OCR check")
        response = self.client.post(
            edit_url,
            {
                "category": "hotel",
                "bill_date": "2026-11-02",
                "amount": "4000.00",
                "vendor_name": "HOTEL TAJ",
                "gst_number": "27ABCDE1234F1Z0",
            },
        )
        self.assertRedirects(
            response,
            reverse("employee_claim_detail", args=[self.claim.pk]),
        )
        bill.refresh_from_db()
        self.assertEqual(bill.ocr_suggested_fields, "")
        self.assertFalse(bill.ocr_failed)

    # Proves the upload runs check_claim, so the flags appear immediately
    @patch("expense.views.read_bill")
    def test_upload_runs_the_claim_checks(self, mock_read):
        PolicyLimit.objects.create(
            level=3, city_tier="A", category="accommodation", limit_per_day=2000
        )
        mock_read.return_value = "HOTEL TAJ\nDate: 02/11/2026\nGrand Total 6000.00"
        self.post_bill()
        bill = Bill.objects.get()
        self.assertTrue(Flag.objects.filter(bill=bill, flag_type="over_limit").exists())

    # Proves a bill that breaks policy moves the claim to Flagged, so the
    # list and the counter agree with the findings page
    @patch("expense.views.read_bill")
    def test_flagged_upload_marks_the_claim_flagged(self, mock_read):
        PolicyLimit.objects.create(
            level=3, city_tier="A", category="accommodation", limit_per_day=2000
        )
        mock_read.return_value = "HOTEL TAJ\nDate: 02/11/2026\nGrand Total 6000.00"
        self.post_bill()
        self.claim.refresh_from_db()
        self.assertEqual(self.claim.status, Claim.Status.FLAGGED)
        self.assertTrue(
            Flag.objects.filter(claim=self.claim, flag_type="over_limit").exists()
        )

    # Proves a clean upload leaves the claim waiting for HR, not flagged
    @patch("expense.views.read_bill")
    def test_clean_upload_leaves_the_claim_submitted(self, mock_read):
        PolicyLimit.objects.create(
            level=3, city_tier="A", category="accommodation", limit_per_day=2000
        )
        mock_read.return_value = "HOTEL TAJ\nDate: 02/11/2026\nGrand Total 1200.00"
        self.post_bill()
        self.claim.refresh_from_db()
        self.assertEqual(self.claim.status, Claim.Status.SUBMITTED)

    # Final decisions stay attached to the evidence HR reviewed.
    @patch("expense.views.read_bill")
    def test_upload_is_blocked_after_a_final_decision(self, mock_read):
        self.claim.status = Claim.Status.APPROVED
        self.claim.save(update_fields=["status"])
        before = Bill.objects.count()
        response = self.post_bill()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Bill.objects.count(), before)
        self.claim.refresh_from_db()
        self.assertEqual(self.claim.status, Claim.Status.APPROVED)

    # Proves a long number OCR read as money is left blank instead of poisoning
    # the amount column, and the claim page still opens with a clear finding.
    @patch("expense.views.read_bill")
    def test_oversized_ocr_amount_is_left_blank(self, mock_read):
        mock_read.return_value = "Grand Total 999999999999.99"
        response = self.post_bill()
        self.assertRedirects(
            response,
            reverse("employee_claim_detail", args=[self.claim.pk]),
        )
        bill = Bill.objects.get()
        self.assertIsNone(bill.amount)
        # An amount too large to store is not recorded as a suggestion either
        self.assertNotIn("amount", bill.ocr_fields)
        page = self.client.get(
            reverse("employee_claim_detail", args=[self.claim.pk])
        )
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Bill amount not entered")

    @patch("expense.views.read_bill", return_value="Bill Date: 02/11/2026\nTotal 450")
    def test_pdf_upload_is_supported(self, mock_read):
        response = self.client.post(
            reverse("employee_claim_add_bill", args=[self.claim.pk]),
            {
                "category": "hotel",
                "file": valid_pdf_upload(),
            },
        )
        self.assertRedirects(
            response,
            reverse("employee_claim_detail", args=[self.claim.pk]),
        )
        bill = Bill.objects.get()
        self.assertEqual(bill.file.name.rsplit(".", 1)[-1], "pdf")
        self.assertEqual(bill.amount, Decimal("450.00"))
        mock_read.assert_called_once()

    def test_malformed_pdf_is_rejected(self):
        response = self.client.post(
            reverse("employee_claim_add_bill", args=[self.claim.pk]),
            {
                "category": "hotel",
                "file": SimpleUploadedFile(
                    "bill.pdf", b"%PDF-1.4 fake", content_type="application/pdf"
                ),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "could not be opened")
        self.assertEqual(Bill.objects.count(), 0)

    # Proves HTML is refused: served from /media/ it would run on this origin
    def test_html_upload_is_rejected(self):
        upload = SimpleUploadedFile(
            "page.html", b"<script>alert(1)</script>", content_type="text/html"
        )
        response = self.client.post(
            reverse("employee_claim_add_bill", args=[self.claim.pk]),
            {"category": "hotel", "file": upload},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "JPG, PNG or WebP")
        self.assertEqual(Bill.objects.count(), 0)

    # Proves a negative amount is refused by the form, so it cannot cancel a
    # real overrun in the settlement
    def test_negative_amount_is_rejected(self):
        response = self.post_bill(amount="-5000", bill_date="2026-11-02")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Bill.objects.count(), 0)

    # Proves the receipt exemption cannot be ticked on a hotel bill from the form
    def test_no_receipt_needed_on_a_hotel_bill_is_rejected(self):
        response = self.post_bill(
            bill_date="2026-11-02", amount="9000", no_receipt_needed="on"
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Only auto fare")
        self.assertEqual(Bill.objects.count(), 0)

    def add_bill_url(self):
        return reverse("employee_claim_add_bill", args=[self.claim.pk])

    def test_add_bill_page_supports_multiple_files(self):
        response = self.client.get(self.add_bill_url())
        self.assertContains(response, 'name="file"')
        self.assertContains(response, "multiple")
        self.assertContains(response, "data-bill-uploader")
        self.assertContains(response, "Upload one or more bills")

    def test_empty_add_bill_upload_is_rejected(self):
        response = self.client.post(self.add_bill_url(), {"category": "hotel"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This field is required")
        self.assertEqual(self.claim.bill_set.count(), 0)

    def test_one_bad_file_rejects_the_whole_add_bill_batch(self):
        response = self.client.post(
            self.add_bill_url(),
            {
                "file": [
                    SimpleUploadedFile(
                        "bill.jpg", b"bill", content_type="image/jpeg"
                    ),
                    SimpleUploadedFile(
                        "bad.html", b"<script></script>", content_type="text/html"
                    ),
                ],
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "bad.html")
        self.assertContains(response, "JPG, PNG or WebP")
        self.assertEqual(self.claim.bill_set.count(), 0)

    @patch("expense.views.read_bill")
    def test_multiple_added_bills_are_queued_then_analyzed(self, mock_read):
        mock_read.side_effect = [
            "HOTEL TAJ\nBill Date: 02/11/2026\nGrand Total 4000.00",
            "ANNA RESTAURANT\nBill Date: 03/11/2026\nGrand Total 600.00",
        ]
        response = self.client.post(
            self.add_bill_url(),
            {
                "file": [
                    SimpleUploadedFile(
                        "hotel.jpg", b"hotel bytes", content_type="image/jpeg"
                    ),
                    SimpleUploadedFile(
                        "meal.jpg", b"meal bytes", content_type="image/jpeg"
                    ),
                ],
            },
        )
        self.assertRedirects(
            response,
            reverse("employee_claim_detail", args=[self.claim.pk]),
        )
        bills = list(self.claim.bill_set.order_by("id"))
        self.assertEqual(len(bills), 2)
        self.assertEqual(
            [bill.ocr_status for bill in bills],
            [Bill.OcrStatus.PENDING, Bill.OcrStatus.PENDING],
        )
        mock_read.assert_not_called()

        claim_page = self.client.get(response["Location"])
        self.assertContains(claim_page, "Analyzing your bills")
        analysis = self.client.post(reverse(
            "employee_claim_analyze", kwargs={"claim_id": self.claim.pk}
        ))
        self.assertFalse(analysis.json()["processing"])
        self.assertEqual(mock_read.call_count, 2)
        bills = list(self.claim.bill_set.order_by("id"))
        self.assertEqual(
            [bill.amount for bill in bills],
            [Decimal("4000.00"), Decimal("600.00")],
        )
        self.assertEqual(
            [bill.category for bill in bills], ["hotel", "food"]
        )
        self.assertEqual(
            [bill.ocr_status for bill in bills],
            [Bill.OcrStatus.COMPLETE, Bill.OcrStatus.COMPLETE],
        )

    @patch("expense.views.read_bill", return_value="HOTEL TAJ")
    def test_shared_details_apply_to_every_added_bill(self, mock_read):
        response = self.client.post(
            self.add_bill_url(),
            {
                "category": "food",
                "file": [
                    SimpleUploadedFile(
                        "first.jpg", b"first", content_type="image/jpeg"
                    ),
                    SimpleUploadedFile(
                        "second.jpg", b"second", content_type="image/jpeg"
                    ),
                ],
            },
        )
        self.assertEqual(response.status_code, 302)
        bills = list(self.claim.bill_set.order_by("id"))
        self.assertEqual([bill.category for bill in bills], ["food", "food"])
        self.assertEqual(
            [bill.ocr_status for bill in bills],
            [Bill.OcrStatus.PENDING, Bill.OcrStatus.PENDING],
        )
        mock_read.assert_not_called()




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
            status=Trip.Status.COMPLETED,
        )
        self.claim = Claim.objects.create(
            trip=trip, status=Claim.Status.SUBMITTED
        )
        self.client.force_login(make_login("hr_review", Profile.Role.HR))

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

    def test_query_and_reject_require_a_nonblank_comment(self):
        for status in (Claim.Status.QUERY, Claim.Status.REJECTED):
            with self.subTest(status=status):
                response = self.review(status=status, hr_comment="   ")
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Add a comment before sending")
                self.claim.refresh_from_db()
                self.assertEqual(self.claim.status, Claim.Status.SUBMITTED)
                self.assertEqual(self.claim.reviews.count(), 0)

    def test_hr_claim_detail_no_longer_offers_private_followup_links(self):
        response = self.client.get(reverse("claim_detail", args=[self.claim.id]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Regenerate follow-up link")
        self.assertNotContains(response, "Private follow-up link")

    # Proves a made-up status is not saved, and the comment is not saved either
    def test_junk_status_is_ignored(self):
        self.review(status="hacked")
        self.claim.refresh_from_db()
        self.assertEqual(self.claim.status, "submitted")
        self.assertEqual(self.claim.hr_comment, "")

    # Proves a valid status no button offers ("submitted") cannot un-approve a
    # claim that HR already approved
    def test_submitted_status_is_not_accepted_from_a_crafted_post(self):
        self.claim.status = Claim.Status.APPROVED
        self.claim.save(update_fields=["status"])
        self.review(status="submitted")
        self.claim.refresh_from_db()
        self.assertEqual(self.claim.status, Claim.Status.APPROVED)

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


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class BillEditTests(TestCase):
    """Correcting a misread bill: it saves, rechecks the claim, and never lies."""

    def setUp(self):
        employee = Employee.objects.create(
            employee_code="E800",
            name="Edit Tester",
            phone="9000000008",
            email="edit@example.com",
            department="Finance",
            grade="M2",
        )
        self.trip = Trip.objects.create(
            employee=employee,
            source="Chennai",
            city="Mumbai",
            start_date=datetime.date(2026, 11, 1),
            end_date=datetime.date(2026, 11, 3),
            status=Trip.Status.COMPLETED,
        )
        self.claim = Claim.objects.create(
            trip=self.trip, status=Claim.Status.SUBMITTED
        )
        self.user = make_login("edit_employee", Profile.Role.EMPLOYEE)
        self.trip.employee.user = self.user
        self.trip.employee.save(update_fields=["user"])
        self.client.force_login(self.user)
        CityTier.objects.create(city="Mumbai", tier="A")
        PolicyLimit.objects.create(
            level=3, city_tier="A", category="accommodation", limit_per_day=2000
        )
        # A bill OCR read as 6000, which is over the 5000 limit for this grade
        self.bill = Bill.objects.create(
            claim=self.claim,
            file=SimpleUploadedFile("bill.jpg", b"fake", content_type="image/jpeg"),
            category="hotel",
            bill_date=datetime.date(2026, 11, 2),
            amount=Decimal("6000.00"),
            vendor_name="Misread Hotel",
        )
        check_claim(self.claim)
        sync_claim_status(self.claim)

    def edit(self, **extra):
        data = {
            "category": "hotel",
            "bill_date": "2026-11-02",
            "amount": "6000.00",
            "vendor_name": "Misread Hotel",
            "gst_number": "",
        }
        data.update(extra)
        return self.client.post(
            reverse(
                "employee_claim_bill_edit",
                args=[self.claim.id, self.bill.id],
            ),
            data,
        )

    # Proves the page opens with the bill already loaded
    def test_get_shows_the_form(self):
        response = self.client.get(reverse(
            "employee_claim_bill_edit",
            args=[self.claim.id, self.bill.id],
        ))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Misread Hotel")

    # Proves a corrected amount is saved
    def test_amount_is_saved(self):
        self.edit(amount="1500.00")
        self.bill.refresh_from_db()
        self.assertEqual(self.bill.amount, Decimal("1500.00"))

    # Proves fixing the amount removes the over-limit flag and returns the
    # claim to the queue instead of leaving it stuck on Flagged
    def test_fixing_the_bill_clears_the_flag_and_the_status(self):
        self.assertEqual(self.claim.status, Claim.Status.FLAGGED)
        self.edit(amount="1500.00")
        self.assertFalse(Flag.objects.filter(claim=self.claim).exists())
        self.claim.refresh_from_db()
        self.assertEqual(self.claim.status, Claim.Status.SUBMITTED)

    # Proves editing to a value over the limit raises the flag and the status
    def test_editing_over_the_limit_flags_the_claim(self):
        self.edit(amount="9000.00")
        self.assertTrue(
            Flag.objects.filter(claim=self.claim, flag_type="over_limit").exists()
        )
        self.claim.refresh_from_db()
        self.assertEqual(self.claim.status, Claim.Status.FLAGGED)

    # Proves the edit form cannot move a bill to a different claim
    def test_claim_cannot_be_changed_through_the_form(self):
        other = Claim.objects.create(trip=self.trip)
        self.edit(claim=other.id)
        self.bill.refresh_from_db()
        self.assertEqual(self.bill.claim_id, self.claim.id)

    # Proves a bad GSTIN is still rejected on the edit form
    def test_invalid_gstin_is_rejected(self):
        response = self.edit(gst_number="not-a-gstin")
        self.assertEqual(response.status_code, 200)
        self.bill.refresh_from_db()
        self.assertEqual(self.bill.gst_number, "")

    # Proves editing redirects back to the claim, not to the list
    def test_edit_redirects_to_the_claim(self):
        response = self.edit()
        self.assertRedirects(
            response,
            reverse("employee_claim_detail", args=[self.claim.id]),
        )

    # Proves a missing bill gives 404 rather than a crash
    def test_missing_bill_returns_404(self):
        response = self.client.get(reverse(
            "employee_claim_bill_edit",
            args=[self.claim.id, 9999],
        ))
        self.assertEqual(response.status_code, 404)


class DashboardTests(TestCase):
    """Spend is grouped four ways, and every figure is a sum, not a count."""

    def setUp(self):
        sales = Employee.objects.create(
            employee_code="D001", name="Asha Rao", phone="9000000021",
            email="asha@example.com", department="Sales", grade="M2")
        ops = Employee.objects.create(
            employee_code="D002", name="Bala Krish", phone="9000000022",
            email="bala@example.com", department="Operations", grade="M2")
        self.sales_claim = Claim.objects.create(trip=Trip.objects.create(
            employee=sales, source="Chennai", city="Coimbatore",
            start_date=datetime.date(2026, 11, 1),
            end_date=datetime.date(2026, 11, 5)))
        self.ops_claim = Claim.objects.create(trip=Trip.objects.create(
            employee=ops, source="Chennai", city="Coimbatore",
            start_date=datetime.date(2026, 12, 1),
            end_date=datetime.date(2026, 12, 5)))
        # November: Sales 3000. December: Sales 1000 + Operations 6000.
        self.make_bill(self.sales_claim, "hotel", "3000.00",
                       datetime.date(2026, 11, 2))
        self.make_bill(self.sales_claim, "food", "1000.00",
                       datetime.date(2026, 12, 3))
        self.make_bill(self.ops_claim, "travel", "6000.00",
                       datetime.date(2026, 12, 4))
        self.client.force_login(make_login("hr_dash", Profile.Role.HR))

    def make_bill(self, claim, category, amount, bill_date):
        return Bill.objects.create(
            claim=claim, file="bills/bill_01.jpg", category=category,
            amount=Decimal(amount) if amount is not None else None,
            bill_date=bill_date)

    def context(self):
        return self.client.get(reverse("dashboard")).context

    # Proves the page opens
    def test_page_renders(self):
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Travel")

    def test_dashboard_links_to_employee_account_approvals(self):
        response = self.client.get(reverse("dashboard"))

        self.assertContains(response, "Employees &amp; account approvals")
        self.assertContains(
            response,
            reverse("employee_accounts"),
        )

    # Proves the headline figure is the sum of the amounts
    def test_total_spend_is_the_sum_of_bills(self):
        totals = self.context()["totals"]
        self.assertEqual(totals["spend"], Decimal("10000.00"))
        self.assertEqual(totals["bills"], 3)

    # Proves the department split adds up and leads with the biggest
    def test_department_totals(self):
        rows = self.context()["by_department"]
        self.assertEqual(rows[0]["label"], "Operations")
        self.assertEqual(rows[0]["total"], Decimal("6000.00"))
        self.assertEqual(rows[1]["label"], "Sales")
        self.assertEqual(rows[1]["total"], Decimal("4000.00"))

    # Proves the category key is shown as the label HR reads
    def test_category_uses_the_readable_label(self):
        self.make_bill(self.ops_claim, "local_transport", "300.00",
                       datetime.date(2026, 12, 4))
        labels = [row["label"] for row in self.context()["by_category"]]
        self.assertIn("Local transport", labels)

    # Proves months are oldest first, so the bars read like a calendar
    def test_month_bars_run_oldest_to_newest(self):
        rows = self.context()["by_month"]
        self.assertEqual(
            [row["label"].strftime("%Y-%m") for row in rows],
            ["2026-11", "2026-12"],
        )
        self.assertEqual(rows[1]["total"], Decimal("7000.00"))

    # Proves an undated bill lands in the total and is reported as excluded
    # from the month chart, instead of vanishing without a word
    def test_undated_bill_is_reported_not_hidden(self):
        self.make_bill(self.sales_claim, "food", "500.00", None)
        context = self.context()
        self.assertEqual(context["undated"], Decimal("500.00"))
        self.assertEqual(len(context["by_month"]), 2)  # still two months
        self.assertEqual(context["totals"]["spend"], Decimal("10500.00"))

    # Proves a bill with no amount is left out of the sum and the count,
    # rather than being treated as zero spend
    def test_bill_without_an_amount_is_not_counted(self):
        self.make_bill(self.sales_claim, "hotel", None,
                       datetime.date(2026, 11, 3))
        totals = self.context()["totals"]
        self.assertEqual(totals["bills"], 3)
        self.assertEqual(totals["spend"], Decimal("10000.00"))

    # Proves the flagged list is ordered by how bad the claim is
    def test_most_flagged_lists_the_worst_claim_first(self):
        for flag_type in ("over_limit", "out_of_dates"):
            Flag.objects.create(claim=self.ops_claim, flag_type=flag_type,
                                reason="test")
        Flag.objects.create(claim=self.sales_claim, flag_type="over_limit",
                            reason="test")
        rows = list(self.context()["most_flagged"])
        self.assertEqual([r.id for r in rows], [self.ops_claim.id,
                                                self.sales_claim.id])
        self.assertEqual(rows[0].flag_count, 2)
        self.assertEqual(rows[0].bill_count, 1)

    # Proves a policy gap does not put a claim on the "most flagged" list:
    # the list is for claims with something HR must act on
    def test_policy_missing_alone_is_not_listed_as_flagged(self):
        Flag.objects.create(claim=self.sales_claim, flag_type="policy_missing",
                            reason="Boarding is reasonable actuals")
        rows = list(self.context()["most_flagged"])
        self.assertNotIn(self.sales_claim.id, [r.id for r in rows])

    # Proves a bar is never wider than the track
    def test_shares_are_percentages_of_the_leader(self):
        rows = self.context()["by_department"]
        self.assertEqual(rows[0]["pct"], 100.0)
        self.assertEqual(rows[1]["pct"], 66.7)


class EmptyDashboardTests(TestCase):
    """A fresh install has no bills: the page must still open."""

    def setUp(self):
        self.client.force_login(make_login("hr_empty", Profile.Role.HR))

    def test_empty_database_still_renders(self):
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["by_month"]), [])
        self.assertEqual(list(response.context["most_flagged"]), [])
        self.assertContains(response, "Total spend")


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class RoleAccessTests(TestCase):
    """Separate HR and employee logins with private employee follow-up."""

    def setUp(self):
        self.hr = make_login("hr_role", Profile.Role.HR)
        self.employee_user = make_login("legacy_employee")
        self.employee = Employee.objects.create(
            employee_code="R001",
            name="Role Employee",
            phone="9000000101",
            email="role@example.com",
            department="Sales",
            grade="M2",
        )
        self.employee.user = self.employee_user
        self.employee.save(update_fields=["user"])
        self.trip = Trip.objects.create(
            employee=self.employee,
            source="Chennai",
            city="Mumbai",
            start_date=datetime.date(2026, 11, 1),
            end_date=datetime.date(2026, 11, 3),
            status=Trip.Status.COMPLETED,
        )
        self.claim = Claim.objects.create(trip=self.trip)
        self.other_employee = Employee.objects.create(
            employee_code="R002",
            name="Other Employee",
            phone="9000000102",
            email="other@example.com",
            department="Ops",
            grade="M2",
        )
        self.other_trip = Trip.objects.create(
            employee=self.other_employee,
            source="Chennai",
            city="Mumbai",
            start_date=datetime.date(2026, 11, 1),
            end_date=datetime.date(2026, 11, 3),
            status=Trip.Status.COMPLETED,
        )
        self.other_claim = Claim.objects.create(trip=self.other_trip)
        self.bill = Bill.objects.create(
            claim=self.claim,
            file=SimpleUploadedFile(
                "own.jpg", b"fake", content_type="image/jpeg"
            ),
            category="hotel",
            bill_date=datetime.date(2026, 11, 2),
            amount=Decimal("1000.00"),
        )

    def as_user(self, user):
        self.client.force_login(user)

    def test_employee_can_open_claim_submission(self):
        self.as_user(self.employee_user)
        response = self.client.get(reverse("claim_create"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "upload your bills")

    def test_only_hr_accounts_can_log_in(self):
        self.employee_user.set_password("secret-pass-123")
        self.employee_user.save(update_fields=["password"])
        response = self.client.post(
            reverse("login"),
            {
                "username": "legacy_employee",
                "password": "secret-pass-123",
            },
        )
        self.assertContains(response, "employee sign-in page")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_employee_self_signup_page_is_not_available(self):
        response = self.client.get("/employee/signup/")
        self.assertEqual(response.status_code, 404)

    def test_employee_registration_stays_pending_until_hr_approval(self):
        registration = {
            "employee_code": "R003",
            "employee_name": "Pending Employee",
            "phone": "9000000103",
            "email": "pending@example.com",
            "department": "Operations",
            "grade": "M2",
            "username": "pending_employee",
            "password1": "Long-unique-password-830!",
            "password2": "Long-unique-password-830!",
        }
        response = self.client.post(reverse("employee_register"), registration)

        self.assertRedirects(response, reverse("employee_login"))
        user = User.objects.get(username="pending_employee")
        employee = Employee.objects.get(employee_code="R003")
        self.assertFalse(user.is_active)
        self.assertEqual(employee.user, user)
        self.assertEqual(user.profile.role, Profile.Role.EMPLOYEE)

        blocked_login = self.client.post(
            reverse("employee_login"),
            {
                "username": "r003",
                "password": registration["password1"],
            },
        )
        self.assertEqual(blocked_login.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

        employee_admin = EmployeeAdmin(Employee, AdminSite())
        employee_admin.message_user = MagicMock()
        employee_admin.approve_employee_accounts(
            None,
            Employee.objects.filter(pk=employee.pk),
        )
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertRedirects(
            self.client.post(
                reverse("employee_login"),
                {
                    "username": "pending_employee",
                    "password": registration["password1"],
                },
            ),
            reverse("claim_create"),
        )

    def test_employee_login_page_links_to_employee_registration(self):
        response = self.client.get(reverse("employee_login"))
        self.assertContains(response, "Employee sign in")
        self.assertContains(
            response,
            f'href="{reverse("employee_register")}"',
        )
        self.assertNotContains(response, 'name="employee_code"')

    def test_employee_registration_opens_on_its_own_page(self):
        response = self.client.get(reverse("employee_register"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Create a new employee account")
        self.assertContains(response, 'name="employee_code"')

    def test_hr_can_approve_a_pending_account_from_employee_accounts_page(self):
        self.employee_user.is_active = False
        self.employee_user.save(update_fields=["is_active"])
        self.client.force_login(self.hr)

        page = self.client.get(reverse("employee_accounts"))
        self.assertContains(page, "Pending account requests")
        self.assertContains(page, "legacy_employee")
        response = self.client.post(
            reverse("employee_accounts"),
            {"employee_id": self.employee.pk},
        )

        self.assertRedirects(response, reverse("employee_accounts"))
        self.employee_user.refresh_from_db()
        self.assertTrue(self.employee_user.is_active)

    def test_employee_cannot_open_hr_employee_accounts_page(self):
        self.client.force_login(self.employee_user)
        response = self.client.get(reverse("employee_accounts"))
        self.assertEqual(response.status_code, 403)

    def test_hr_linking_user_to_employee_assigns_employee_role(self):
        employee_user = User.objects.create_user(username="r002_login")
        self.other_employee.user = employee_user
        employee_admin = EmployeeAdmin(Employee, AdminSite())

        employee_admin.save_model(None, self.other_employee, None, change=True)

        self.assertEqual(
            Profile.objects.get(user=employee_user).role,
            Profile.Role.EMPLOYEE,
        )

    def test_wrong_credentials_show_short_error(self):
        self.employee_user.set_password("employee-secret-123")
        self.employee_user.save(update_fields=["password"])
        employee_response = self.client.post(
            reverse("employee_login"),
            {"username": "legacy_employee", "password": "wrong-password"},
        )
        self.assertContains(
            employee_response, "Incorrect username/employee ID or password."
        )
        self.assertNotContains(
            employee_response,
            "Enter the username or employee ID linked to your account",
        )

        self.hr.set_password("hr-secret-123")
        self.hr.save(update_fields=["password"])
        hr_response = self.client.post(
            reverse("login"),
            {"username": "hr_role", "password": "wrong-password"},
        )
        self.assertContains(hr_response, "Incorrect username or password.")
        self.assertNotContains(
            hr_response, "Note that both fields may be case-sensitive."
        )

    def test_employee_login_succeeds_but_hr_cannot_use_employee_login(self):
        self.employee_user.set_password("employee-secret-123")
        self.employee_user.save(update_fields=["password"])

        employee_response = self.client.post(
            reverse("employee_login"),
            {
                "username": "legacy_employee",
                "password": "employee-secret-123",
            },
        )
        self.assertRedirects(employee_response, reverse("claim_create"))

        self.client.logout()
        self.hr.set_password("hr-secret-123")
        self.hr.save(update_fields=["password"])
        hr_response = self.client.post(
            reverse("employee_login"),
            {"username": "hr_role", "password": "hr-secret-123"},
        )
        self.assertContains(hr_response, "not linked to an employee profile")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_employee_can_sign_in_using_case_insensitive_employee_id(self):
        self.employee_user.set_password("employee-secret-123")
        self.employee_user.save(update_fields=["password"])

        response = self.client.post(
            reverse("employee_login"),
            {
                "username": "r001",
                "password": "employee-secret-123",
            },
        )

        self.assertRedirects(response, reverse("claim_create"))
        self.assertEqual(
            int(self.client.session["_auth_user_id"]),
            self.employee_user.pk,
        )

    def test_employee_logout_returns_to_employee_signin(self):
        self.as_user(self.employee_user)

        response = self.client.post(reverse("employee_logout"))

        self.assertRedirects(response, reverse("employee_login"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_hr_login_succeeds(self):
        self.hr.set_password("hr-secret-123")
        self.hr.save(update_fields=["password"])
        response = self.client.post(
            reverse("login"),
            {"username": "hr_role", "password": "hr-secret-123"},
        )
        self.assertRedirects(response, reverse("dashboard"))
        self.assertTrue(self.client.session.get_expire_at_browser_close())

    def test_root_clears_session_and_requires_hr_login(self):
        self.as_user(self.hr)

        response = self.client.get(reverse("home"))

        self.assertRedirects(response, reverse("login"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_role_setup_creates_only_hr_with_unusable_password(self):
        script = settings.BASE_DIR / "scripts" / "setup_roles.py"
        with open(script, encoding="utf-8") as handle:
            source = handle.read()
        exec(compile(source, str(script), "exec"), {})
        hr = User.objects.get(username="hr_demo")
        self.assertTrue(hr.is_staff)
        self.assertTrue(hr.is_superuser)
        self.assertFalse(hr.has_usable_password())
        self.assertEqual(Profile.objects.get(user=hr).role, Profile.Role.HR)
        self.assertFalse(User.objects.filter(username="rahul").exists())

    def test_public_routes_and_hr_only_routes_are_separated(self):
        self.assertRedirects(
            self.client.get(reverse("dashboard")),
            reverse("login"),
        )
        self.assertRedirects(
            self.client.get(reverse("claim_create")),
            f"{reverse('employee_login')}?next={reverse('claim_create')}",
        )
        for name, args in [
            ("claim_list", []),
            ("claim_detail", [self.claim.id]),
            ("bill_file", [self.bill.id]),
            ("claims_csv", []),
        ]:
            with self.subTest(view=name):
                response = self.client.get(reverse(name, args=args))
                self.assertRedirects(
                    response,
                    f"{reverse('login')}?next={reverse(name, args=args)}",
                )

    def test_hr_can_access_claims_and_review_them(self):
        self.as_user(self.hr)
        self.trip.status = Trip.Status.COMPLETED
        self.trip.save(update_fields=["status"])
        self.claim.status = Claim.Status.SUBMITTED
        self.claim.save(update_fields=["status"])
        page = self.client.get(reverse("claim_list"))
        self.assertContains(page, f"C-{self.claim.id}")
        self.assertContains(page, f"C-{self.other_claim.id}")
        detail = self.client.get(
            reverse("claim_detail", args=[self.claim.id])
        )
        self.assertContains(detail, "Claim decision")
        self.assertContains(detail, "Approve")
        response = self.client.post(
            reverse("review_claim", args=[self.claim.id]),
            {"status": "query", "hr_comment": "Please attach the hotel bill."},
        )
        self.assertRedirects(
            response, reverse("claim_detail", args=[self.claim.id])
        )
        self.claim.refresh_from_db()
        self.assertEqual(self.claim.status, Claim.Status.QUERY)

    def test_employee_login_shows_hr_query_on_owned_claim(self):
        self.as_user(self.hr)
        self.claim.status = Claim.Status.SUBMITTED
        self.claim.save(update_fields=["status"])
        response = self.client.post(
            reverse("review_claim", args=[self.claim.id]),
            {
                "status": Claim.Status.QUERY,
                "hr_comment": "Please attach the hotel bill.",
            },
        )
        self.assertRedirects(
            response, reverse("claim_detail", args=[self.claim.id])
        )

        self.as_user(self.employee_user)
        detail = self.client.get(
            reverse("employee_claim_detail", args=[self.claim.id])
        )

        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Please attach the hotel bill.")

    def test_hr_cannot_open_employee_claim_portal(self):
        self.as_user(self.hr)
        self.assertEqual(
            self.client.get(reverse("employee_claim_list")).status_code,
            403,
        )

    def test_hr_can_search_claims_by_employee_or_id(self):
        self.as_user(self.hr)
        by_employee = self.client.get(
            reverse("claim_list"), {"q": "R001"}
        )
        self.assertContains(by_employee, f"C-{self.claim.id}")
        self.assertNotContains(by_employee, f"C-{self.other_claim.id}")
        by_id = self.client.get(
            reverse("claim_list"), {"q": str(self.other_claim.id)}
        )
        self.assertContains(by_id, f"C-{self.other_claim.id}")
        self.assertNotContains(by_id, f"C-{self.claim.id}")

    def test_hr_csv_export_is_safe_for_spreadsheet_text(self):
        self.as_user(self.hr)
        self.employee.name = "=HYPERLINK(\"https://example.invalid\")"
        self.employee.save(update_fields=["name"])
        self.bill.vendor_name = "=cmd"
        self.bill.save(update_fields=["vendor_name"])

        response = self.client.get(reverse("claims_csv"))

        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response["Content-Type"])
        self.assertIn("attachment;", response["Content-Disposition"])
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8"))))
        self.assertEqual(rows[1][2], "'=HYPERLINK(\"https://example.invalid\")")
        self.assertEqual(rows[1][12], "'=cmd")

    def test_old_employee_sessions_cannot_open_hr_pages(self):
        self.as_user(self.employee_user)
        for name, args in [
            ("claim_list", []),
            ("claim_detail", [self.claim.id]),
            ("review_claim", [self.claim.id]),
            ("employee_accounts", []),
        ]:
            with self.subTest(view=name):
                self.assertEqual(
                    self.client.get(reverse(name, args=args)).status_code,
                    403,
                )
        self.assertRedirects(
            self.client.get(reverse("dashboard")),
            reverse("claim_create"),
        )

    def test_employee_claim_list_only_shows_owned_claims(self):
        self.as_user(self.employee_user)
        response = self.client.get(reverse("employee_claim_list"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        self.assertContains(response, f"C-{self.claim.id}")
        self.assertNotContains(response, f"C-{self.other_claim.id}")

    def test_employee_claim_detail_requires_login_and_ownership(self):
        anonymous = Client()
        response = anonymous.get(
            reverse("employee_claim_detail", args=[self.claim.id])
        )
        self.assertRedirects(
            response,
            f"{reverse('employee_login')}?next="
            f"{reverse('employee_claim_detail', args=[self.claim.id])}",
        )

        self.as_user(self.employee_user)
        self.assertEqual(
            self.client.get(
                reverse("employee_claim_detail", args=[self.claim.id])
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                reverse("employee_claim_detail", args=[self.other_claim.id])
            ).status_code,
            404,
        )

    def test_query_explains_that_employee_updates_return_to_hr_review(self):
        self.as_user(self.employee_user)
        self.claim.status = Claim.Status.QUERY
        self.claim.hr_comment = "Please attach the hotel bill."
        self.claim.save(update_fields=["status", "hr_comment"])
        response = self.client.get(
            reverse("employee_claim_detail", args=[self.claim.id])
        )
        self.assertContains(
            response,
            "Update the requested details or add a bill.",
        )

    def test_employee_bill_file_access_is_scoped_to_owned_claim(self):
        self.as_user(self.employee_user)
        url = reverse("employee_claim_bill_file", args=[self.claim.id, self.bill.id])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertEqual(
            self.client.get(
                reverse(
                    "employee_claim_bill_file",
                    args=[self.other_claim.id, self.bill.id],
                )
            ).status_code,
            404,
        )

    def test_employee_claim_is_read_only_after_final_decision(self):
        self.as_user(self.employee_user)
        self.claim.status = Claim.Status.APPROVED
        self.claim.save(update_fields=["status"])
        response = self.client.get(reverse(
            "employee_claim_add_bill",
            args=[self.claim.id],
        ))
        self.assertRedirects(
            response,
            reverse("employee_claim_detail", args=[self.claim.id]),
        )
        self.assertEqual(
            self.client.get(reverse(
                "employee_claim_bill_edit",
                args=[self.claim.id, self.bill.id],
            )).status_code,
            302,
        )

    def test_old_token_followup_urls_are_not_routed(self):
        response = self.client.get(
            f"/claims/{self.claim.id}/access/old-token/"
        )
        self.assertEqual(response.status_code, 404)


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class DataScriptTests(TestCase):
    """Demo/reset scripts must remain safe with protected review records."""

    def setUp(self):
        self.hr = make_login("script_test_hr", Profile.Role.HR)
        self.employee = Employee.objects.create(
            employee_code="SCRIPT-001",
            name="Script Test",
            phone="9000000999",
            email="script@example.com",
            department="Test",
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

    def test_reset_data_deletes_claim_reviews_first(self):
        ClaimReview.objects.create(
            claim=self.claim,
            reviewer=self.hr,
            previous_status=Claim.Status.SUBMITTED,
            new_status=Claim.Status.FLAGGED,
            comment="Script test",
        )

        script = settings.BASE_DIR / "scripts" / "reset_data.py"
        with open(script, encoding="utf-8") as handle:
            exec(compile(handle.read(), str(script), "exec"), {})

        self.assertEqual(Claim.objects.count(), 0)
        self.assertEqual(Trip.objects.count(), 0)
        self.assertEqual(Employee.objects.count(), 0)
        self.assertEqual(ClaimReview.objects.count(), 0)

    def test_reset_removes_uploaded_bill_files(self):
        bill = Bill.objects.create(
            claim=self.claim,
            file=SimpleUploadedFile(
                "uploaded.jpg", b"bill image", content_type="image/jpeg"
            ),
        )
        bill_path = bill.file.path
        ClaimReview.objects.create(
            claim=self.claim,
            reviewer=self.hr,
            previous_status=Claim.Status.SUBMITTED,
            new_status=Claim.Status.FLAGGED,
            comment="Script test",
        )
        Flag.objects.create(
            claim=self.claim,
            bill=bill,
            flag_type="duplicate",
            reason="Script test",
        )

        script = settings.BASE_DIR / "scripts" / "reset_data.py"
        with open(script, encoding="utf-8") as handle:
            exec(compile(handle.read(), str(script), "exec"), {})

        self.assertFalse(os.path.exists(bill_path))
        self.assertEqual(Bill.objects.count(), 0)
        self.assertEqual(Flag.objects.count(), 0)


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class OptionalLlmExtractionTests(TestCase):
    """The opt-in OCR-text -> JSON -> LLM path stays off unless configured."""

    def test_llm_is_off_by_default(self):
        from .llm_extract import extract_with_llm, is_enabled
        with patch.dict(os.environ, {"LLM_EXTRACTION": "0",
                                     "OPENROUTER_API_KEY": ""}):
            self.assertFalse(is_enabled())
            self.assertIsNone(extract_with_llm("HOTEL TAJ Total 4000"))

    @patch.dict(os.environ, {"LLM_EXTRACTION": "1",
                             "OPENROUTER_API_KEY": "test-key"})
    @patch("expense.llm_extract.requests.post")
    def test_valid_json_response_is_cleaned(self, mock_post):
        from .llm_extract import extract_with_llm
        mock_post.return_value.json.return_value = {
            "choices": [{"message": {"content": json.dumps({
                "date": "2026-11-02",
                "amount": "4,000.00",
                "vendor": "HOTEL TAJ",
                "gst": "27abcde1234f1z0",
            })}}]
        }
        result = extract_with_llm("HOTEL TAJ Bill Date 02/11/2026 Total 4000")
        self.assertEqual(result["date"], datetime.date(2026, 11, 2))
        self.assertEqual(result["amount"], Decimal("4000.00"))
        self.assertEqual(result["vendor"], "HOTEL TAJ")
        self.assertEqual(result["gst"], "27ABCDE1234F1Z0")
        # The OCR text goes as JSON; the image is never sent.
        payload = mock_post.call_args.kwargs["json"]
        sent = json.loads(payload["messages"][1]["content"])
        self.assertIn("ocr_text", sent)
        self.assertNotIn("file", sent)

    @patch.dict(os.environ, {"LLM_EXTRACTION": "1",
                             "OPENROUTER_API_KEY": "test-key"})
    @patch("expense.llm_extract.requests.post")
    def test_bad_json_returns_none_instead_of_raising(self, mock_post):
        from .llm_extract import extract_with_llm
        mock_post.return_value.json.return_value = {
            "choices": [{"message": {"content": "not json"}}]
        }
        self.assertIsNone(extract_with_llm("anything"))

    @patch.dict(os.environ, {"LLM_EXTRACTION": "1",
                             "OPENROUTER_API_KEY": "test-key"})
    @patch("expense.llm_extract.requests.post")
    def test_invalid_values_are_dropped(self, mock_post):
        from .llm_extract import extract_with_llm
        mock_post.return_value.json.return_value = {
            "choices": [{"message": {"content": json.dumps({
                "date": "not-a-date", "amount": "-5",
                "vendor": "", "gst": "bad",
            })}}]
        }
        self.assertEqual(extract_with_llm("text"), {})

    def test_bad_gstin_checksum_is_dropped(self):
        from .llm_extract import _clean

        self.assertEqual(_clean({"gst": "27ABCDE1234F1Z5"}), {})

    @patch("expense.views.extract_with_llm",
           return_value={"date": datetime.date(2026, 11, 2),
                         "gst": "27ABCDE1234F1Z0"})
    @patch("expense.views.llm_enabled", return_value=True)
    @patch("expense.views.read_bill", return_value="Total 2000")
    def test_llm_only_fills_fields_local_ocr_left_empty(
        self, mock_read, mock_enabled, mock_llm
    ):
        from .views import fill_from_ocr
        employee = Employee.objects.create(
            employee_code="L001", name="LLM Tester", phone="9000000201",
            email="llm@example.com", department="Sales", grade="M2",
        )
        trip = Trip.objects.create(
            employee=employee, source="Chennai", city="Mumbai",
            start_date=datetime.date(2026, 11, 1),
            end_date=datetime.date(2026, 11, 3),
        )
        claim = Claim.objects.create(trip=trip)
        bill = Bill.objects.create(
            claim=claim,
            file=SimpleUploadedFile("b.jpg", b"fake", content_type="image/jpeg"),
            category="hotel",
        )
        filled = fill_from_ocr(bill)
        bill.refresh_from_db()
        self.assertIn("date", filled)
        self.assertIn("amount", filled)
        self.assertIn("gst", filled)
        self.assertEqual(bill.amount, Decimal("2000"))
        self.assertEqual(bill.bill_date, datetime.date(2026, 11, 2))
        self.assertEqual(bill.gst_number, "27ABCDE1234F1Z0")
        self.assertEqual(bill.vendor_name, "Total 2000")  # local read wins
        mock_llm.assert_called_once()

    @patch("expense.views.extract_with_llm")
    @patch("expense.views.llm_enabled", return_value=True)
    @patch("expense.views.read_bill",
           return_value="HOTEL TAJ\nBill Date: 02/11/2026\nGrand Total 4000.00\nGSTIN: 27ABCDE1234F1Z0")
    def test_llm_is_not_called_when_local_ocr_fills_everything(
        self, mock_read, mock_enabled, mock_llm
    ):
        from .views import fill_from_ocr
        employee = Employee.objects.create(
            employee_code="L002", name="LLM Skip", phone="9000000202",
            email="llm2@example.com", department="Sales", grade="M2",
        )
        trip = Trip.objects.create(
            employee=employee, source="Chennai", city="Mumbai",
            start_date=datetime.date(2026, 11, 1),
            end_date=datetime.date(2026, 11, 3),
        )
        claim = Claim.objects.create(trip=trip)
        bill = Bill.objects.create(
            claim=claim,
            file=SimpleUploadedFile("b.jpg", b"fake", content_type="image/jpeg"),
            category="hotel",
        )
        fill_from_ocr(bill)
        mock_llm.assert_not_called()
