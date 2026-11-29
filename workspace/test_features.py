import io
import json
import os
import uuid
from datetime import timedelta
from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest.mock import patch, Mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import accounting, carriers, prediction
from .models import (Customer, Shipment, AccountingProfile, Invoice, InvoicePayment, SupplierBill, BankTransaction,
    JournalEntry, JournalLine, CreditNote, Document, CarrierConsignment, CarrierEvent, CarrierBookingAttempt, DelayModel, DelayTrainingRow)
from .ocr import process_document, extract_fields
from .management.commands.train_delays import demo_csv


class FeatureTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.operator = User.objects.create_user("feature-ops", password="test", is_staff=True)
        cls.customer_user = User.objects.create_user("feature-customer", password="test")
        cls.customer = Customer.objects.create(name="Atlas", user=cls.customer_user, gstin="27ABCDE1234F1Z5", address="Mumbai", state_code="27")
        cls.shipment = Shipment.objects.create(customer=cls.customer, mode="road", origin="Mumbai, IN", destination="Chennai, IN", cargo="Tools", weight=20,
            eta=timezone.localdate() + timedelta(days=3), currency="INR")
        cls.profile = AccountingProfile.objects.create(name="Test Logistics", gstin="27ABCDE1234F1Z5", address="Mumbai, India", state_code="27")

    def setUp(self):
        self.client.force_login(self.operator)

    def invoice(self, **kwargs):
        values = {"shipment": self.shipment, "number": "TEST-001", "amount": Decimal("1000"), "tax_rate": 18, "due": timezone.localdate(), "place_of_supply": "27", "tax_kind": "cgst_sgst", "sac": "996511"}
        values.update(kwargs)
        return Invoice.objects.create(**values)

    def assert_balanced(self):
        from django.db.models import Sum
        for entry in JournalEntry.objects.all():
            totals = entry.lines.aggregate(d=Sum("debit"), c=Sum("credit"))
            self.assertEqual(totals["d"], totals["c"])

    def test_new_operator_pages_render(self):
        invoice = self.invoice()
        for url in ["/accounting/", "/accounting/company/", "/accounting/journal/new/", "/accounting/bills/new/", "/accounting/bank/import/", "/intelligence/", "/dhl/rates/",
            reverse("workspace:receipt", args=[invoice.pk]), reverse("workspace:credit_note", args=[invoice.pk]),
            reverse("workspace:dhl_booking", args=[self.shipment.pk]), "/accounting/export/ledger.csv", "/accounting/export/gst.csv"]:
            with self.subTest(url=url): self.assertEqual(self.client.get(url).status_code, 200)

    def test_all_feature_actions_are_staff_scoped(self):
        self.client.force_login(self.customer_user)
        for url in ["/accounting/", "/accounting/company/", "/accounting/journal/new/", "/accounting/bills/new/", "/accounting/bank/import/", "/intelligence/", "/dhl/rates/",
            reverse("workspace:dhl_booking", args=[self.shipment.pk]), "/accounting/export/ledger.csv", "/accounting/export/gst.csv"]:
            with self.subTest(url=url): self.assertEqual(self.client.get(url).status_code, 403)
        invoice = self.invoice()
        for name in ["post_invoice", "receipt", "credit_note"]:
            self.assertEqual(self.client.post(reverse(f"workspace:{name}", args=[invoice.pk])).status_code, 403)

    def test_invoice_posts_net_revenue_and_split_gst_once(self):
        invoice = self.invoice()
        entry = accounting.post_invoice(invoice, self.operator)
        same = accounting.post_invoice(invoice, self.operator)
        self.assertEqual(entry.pk, same.pk)
        lines = {l.account.code: (l.debit, l.credit) for l in entry.lines.select_related("account")}
        self.assertEqual(lines["1100"], (Decimal("1180"), Decimal(0)))
        self.assertEqual(lines["4000"][1], Decimal("1000"))
        self.assertEqual(lines["2101"][1], Decimal("90"))
        self.assertEqual(lines["2102"][1], Decimal("90"))
        invoice.refresh_from_db()
        self.profile.name = "Changed later"
        self.profile.save()
        self.assertEqual(invoice.supplier_snapshot["name"], "Test Logistics")
        self.assert_balanced()

    def test_igst_requires_interstate_place(self):
        invoice = self.invoice(tax_kind="igst", place_of_supply="27")
        with self.assertRaisesMessage(ValueError, "CGST"):
            accounting.post_invoice(invoice, self.operator)
        self.assertEqual(JournalEntry.objects.count(), 0)
        invoice.place_of_supply = "29"
        invoice.save()
        entry = accounting.post_invoice(invoice, self.operator)
        self.assertEqual(entry.lines.get(account__code="2103").credit, Decimal("180"))

    def test_partial_payment_and_idempotency_conflict(self):
        invoice = self.invoice()
        key = uuid.uuid4()
        values = {"amount": "500", "date": timezone.localdate(), "reference": "BANK1", "key": key, "user": self.operator}
        first = accounting.receive_payment(invoice, **values)
        self.assertEqual(accounting.receive_payment(invoice, **values).pk, first.pk)
        invoice.refresh_from_db()
        self.assertEqual(invoice.balance, Decimal("680"))
        self.assertFalse(invoice.paid)
        with self.assertRaises(ValueError): accounting.receive_payment(invoice, **{**values, "amount": "600"})
        with self.assertRaises(ValueError): accounting.receive_payment(invoice, **{**values, "amount": "681", "key": uuid.uuid4()})
        accounting.receive_payment(invoice, **{**values, "amount": "680", "key": uuid.uuid4()})
        invoice.refresh_from_db()
        self.assertTrue(invoice.paid)
        self.assertEqual(invoice.balance, Decimal(0))
        self.assertEqual(InvoicePayment.objects.count(), 2)
        self.assert_balanced()

    def test_closed_period_and_unbalanced_entries_rejected(self):
        with self.assertRaises(ValueError): accounting.post_entry(key="bad", date=timezone.localdate(), description="Bad", lines=[("1000", 10, 0), ("3000", 0, 9)], user=self.operator)
        self.assertEqual(JournalEntry.objects.count(), 0)
        self.profile.closed_through = timezone.localdate()
        self.profile.save()
        with self.assertRaisesMessage(ValueError, "closed"):
            accounting.post_invoice(self.invoice(), self.operator)
        self.assertEqual(JournalEntry.objects.count(), 0)

    def test_journal_idempotency_cannot_hide_changed_amount(self):
        values = dict(key="manual:1", date=timezone.localdate(), description="Opening", lines=[("1000", 100, 0), ("3000", 0, 100)], user=self.operator)
        original = accounting.post_entry(**values)
        self.assertEqual(accounting.post_entry(**values).pk, original.pk)
        with self.assertRaisesMessage(ValueError, "different"):
            accounting.post_entry(**{**values, "lines": [("1000", 200, 0), ("3000", 0, 200)]})
        reversed_entry = accounting.reverse_entry(original, self.operator, timezone.localdate())
        self.assertEqual(reversed_entry.reversal_of_id, original.pk)
        self.assert_balanced()

    def test_credit_note_reverses_revenue_and_tax(self):
        invoice = self.invoice()
        note = accounting.credit_invoice(invoice, number="CN-001", amount=200, date=timezone.localdate(), reason="Rate correction", user=self.operator)
        self.assertEqual(note.total, Decimal("236"))
        invoice.refresh_from_db()
        self.assertEqual(invoice.balance, Decimal("944"))
        self.assertEqual(self.shipment.revenue, Decimal("800"))
        self.assert_balanced()
        with self.assertRaises(ValueError): accounting.credit_invoice(invoice, number="CN-002", amount=801, date=timezone.localdate(), reason="Too much", user=self.operator)

    def test_final_credit_clears_tax_rounding_remainder(self):
        invoice = self.invoice(amount=Decimal("0.03"), tax_rate=18)
        for i in range(3): accounting.credit_invoice(invoice, number=f"ROUND-{i}", amount="0.01", date=timezone.localdate(), reason="Rounding", user=self.operator)
        invoice.refresh_from_db()
        self.assertEqual(invoice.balance, Decimal(0))
        self.assertEqual(sum((n.tax_amount for n in invoice.credit_notes.all()), Decimal(0)), invoice.tax_amount)
        self.assert_balanced()

    def test_repeated_credits_do_not_overreverse_a_gst_component(self):
        invoice = self.invoice(amount=Decimal("0.09"), tax_rate=18)
        for i in range(3): accounting.credit_invoice(invoice, number=f"SPLIT-{i}", amount="0.03", date=timezone.localdate(), reason="Split", user=self.operator)
        for code in ["2101", "2102"]:
            from django.db.models import Sum
            totals = JournalLine.objects.filter(account__code=code).aggregate(d=Sum("debit"), c=Sum("credit"))
            self.assertEqual(totals["d"], totals["c"])
        invoice.refresh_from_db()
        self.assertEqual(invoice.balance, Decimal(0))
        self.assert_balanced()

    def test_tiny_supplier_gst_does_not_post_zero_lines(self):
        bill = SupplierBill.objects.create(shipment=self.shipment, supplier="Tiny", number="TINY-1", amount=Decimal("0.03"), tax_rate=18, tax_kind="cgst_sgst", input_tax_eligible=True, gstin="27ABCDE1234F1Z5", due=timezone.localdate())
        accounting.post_bill(bill, self.operator)
        self.assertFalse(JournalLine.objects.filter(debit=0, credit=0).exists())
        self.assert_balanced()

    def test_supplier_bill_itc_payment_and_bank_match(self):
        bill = SupplierBill.objects.create(shipment=self.shipment, supplier="Carrier", number="BILL-1", amount=100, tax_rate=18, tax_kind="igst", input_tax_eligible=True, gstin="29ABCDE1234F1Z5", due=timezone.localdate())
        entry = accounting.post_bill(bill, self.operator)
        self.assertEqual(entry.lines.get(account__code="1203").debit, Decimal("18"))
        self.assertEqual(self.shipment.actual_cost, Decimal("100"))
        accounting.pay_bill(bill, self.operator)
        accounting.pay_bill(bill, self.operator)
        payment_entry = JournalEntry.objects.get(key=f"bill-payment:{bill.pk}")
        bank = BankTransaction.objects.create(external_id="BANK-1", date=timezone.localdate(), description="Carrier", amount=-118)
        accounting.reconcile(bank.pk, payment_entry.pk)
        bank.refresh_from_db()
        self.assertEqual(bank.matched_entry_id, payment_entry.pk)
        with self.assertRaises(ValueError): accounting.reconcile(bank.pk, payment_entry.pk)
        self.assert_balanced()

    def test_gst_register_and_trial_balance(self):
        invoice = self.invoice()
        accounting.post_invoice(invoice, self.operator)
        accounting.credit_invoice(invoice, number="CN-REG", amount=100, date=timezone.localdate(), reason="Correction", user=self.operator)
        response = self.client.get("/accounting/export/gst.csv")
        self.assertContains(response, "Credit note")
        self.assertContains(response, "CN-REG")
        response = self.client.get("/accounting/")
        self.assertEqual(response.context["balance_check"], 0)
        self.assertEqual(response.context["profit"], Decimal("900"))

    def test_bank_import_is_atomic_and_repeatable(self):
        text = b"external_id,date,description,amount\nA,2026-01-01,Receipt,100.00\n"
        for _ in range(2):
            response = self.client.post("/accounting/bank/import/", {"file": SimpleUploadedFile("bank.csv", text)})
            self.assertEqual(response.status_code, 302)
        self.assertEqual(BankTransaction.objects.count(), 1)
        bad = b"external_id,date,description,amount\nB,2026-01-01,Receipt,200\nA,2026-01-01,Changed,999\n"
        response = self.client.post("/accounting/bank/import/", {"file": SimpleUploadedFile("bank.csv", bad)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(BankTransaction.objects.count(), 1)

    def test_ocr_real_image_and_scanned_pdf(self):
        from PIL import Image, ImageDraw, ImageFont
        image = Image.new("RGB", (1600, 500), "white")
        draw = ImageDraw.Draw(image)
        try: font = ImageFont.truetype("DejaVuSans.ttf", 40)
        except OSError:
            try: font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 40)
            except OSError: font = ImageFont.load_default(size=40)
        for y, line in [(60, "INVOICE NUMBER: INV-2026-009"), (150, "TOTAL: INR 1250.00"), (240, "WEIGHT: 25 KG")]: draw.text((60, y), line, font=font, fill="black")
        with TemporaryDirectory() as folder, override_settings(MEDIA_ROOT=folder):
            for suffix, format_name in [("png", "PNG"), ("pdf", "PDF")]:
                buffer = io.BytesIO()
                image.save(buffer, format=format_name)
                doc = Document.objects.create(shipment=self.shipment, kind="invoice", original_name=f"scan.{suffix}", file=SimpleUploadedFile(f"scan.{suffix}", buffer.getvalue()))
                process_document(doc)
                self.assertEqual(doc.extraction_status, "review", doc.extraction_error)
                self.assertEqual(doc.extraction_engine, "RapidOCR CPU")
                self.assertEqual(doc.extracted_fields["invoice_number"], "INV-2026-009")
                self.assertEqual(doc.extracted_fields["amount"], "1250.00")
                self.assertEqual(doc.extracted_fields["weight"], "25")
                self.assertEqual(doc.status, "pending")

    def test_malformed_document_does_not_create_financial_data(self):
        with TemporaryDirectory() as folder, override_settings(MEDIA_ROOT=folder):
            doc = Document.objects.create(shipment=self.shipment, kind="invoice", original_name="broken.pdf", file=SimpleUploadedFile("broken.pdf", b"not-a-pdf"))
            process_document(doc)
            self.assertEqual(doc.extraction_status, "failed")
            self.assertEqual(Invoice.objects.count(), 0)
            self.assertEqual(JournalEntry.objects.count(), 0)

    def test_ocr_field_patterns(self):
        fields = extract_fields("Invoice No: INV-99\nGSTIN: 27ABCDE1234F1Z5\nTotal: INR 1,250.00\nAWB: 1234567890\nWeight: 25 kg")
        self.assertEqual(fields["gstin"], "27ABCDE1234F1Z5")
        self.assertEqual(fields["amount"], "1250.00")
        self.assertEqual(fields["awb_number"], "1234567890")

    def test_model_trains_evaluates_and_separates_demo(self):
        prediction.import_history(demo_csv(), demo=True)
        demo_model = prediction.train(demo=True)
        self.assertTrue(demo_model.is_demo)
        self.assertFalse(prediction.predict(self.shipment)["available"])
        result = prediction.predict(self.shipment, include_demo=True)
        self.assertTrue(result["available"])
        self.assertTrue(0 <= result["probability"] <= 100)
        self.assertIn("baseline_brier", demo_model.evaluation)
        self.assertGreater(demo_model.evaluation["holdout_rows"], 0)
        self.assertEqual(len(demo_model.artifact["features"]), len(demo_model.artifact["coef"]))

    def test_real_model_and_import_validation(self):
        text = demo_csv().replace("synthetic-demo-", "test-real-")
        count = prediction.import_history(text)
        self.assertEqual(prediction.import_history(text), 0)
        self.assertEqual(count, 200)
        model = prediction.train()
        self.assertFalse(model.is_demo)
        self.assertTrue(prediction.predict(self.shipment)["available"])
        with self.assertRaises(ValueError): prediction.import_history(text.replace("test-real-0,", "test-real-1,"))
        self.assertEqual(DelayTrainingRow.objects.count(), 200)
        with self.assertRaises(ValueError): prediction.import_history(text.replace(",road,", ",unknown,"))

    def test_insufficient_training_does_not_fabricate_model(self):
        with self.assertRaises(ValueError): prediction.train()
        self.assertFalse(DelayModel.objects.exists())

    @patch.dict(os.environ, {"DHL_API_USERNAME": "test-user", "DHL_API_PASSWORD": "test-secret", "DHL_ACCOUNT_NUMBER": "123456789", "DHL_ENVIRONMENT": "test"})
    @patch("requests.Session.request")
    def test_dhl_request_auth_and_tracking_dedup(self, request):
        response = Mock(status_code=200, content=b"{}")
        response.json.return_value = {"shipments": [{"shipmentTrackingNumber": "1234567890", "events": [{"date": "2026-11-01", "time": "12:00:00", "typeCode": "PU", "description": "Picked up", "serviceArea": [{"description": "Mumbai"}]}]}]}
        request.return_value = response
        client = carriers.DHLExpress()
        self.assertEqual(client.session.auth, ("test-user", "test-secret"))
        consignment = carriers.attach(self.shipment, "1234567890", self.operator)
        self.assertEqual(carriers.sync_tracking(consignment, self.operator), 1)
        self.assertEqual(carriers.sync_tracking(consignment, self.operator), 0)
        self.assertEqual(CarrierEvent.objects.count(), 1)
        self.assertIn("/test/shipments/1234567890/tracking", request.call_args.args[1])
        self.shipment.refresh_from_db()
        self.assertEqual(self.shipment.status, "requested")

    @patch.dict(os.environ, {"DHL_API_USERNAME": "test-user", "DHL_API_PASSWORD": "test-secret", "DHL_ACCOUNT_NUMBER": "123456789", "DHL_ENVIRONMENT": "test"})
    @patch("requests.Session.request")
    def test_dhl_errors_are_redacted_and_wrong_tracking_rejected(self, request):
        response = Mock(status_code=401, content=b"test-secret")
        request.return_value = response
        with self.assertRaises(carriers.CarrierError) as error: carriers.DHLExpress().tracking("1234567890")
        self.assertNotIn("test-secret", str(error.exception))
        response.status_code = 200
        response.json.return_value = {"shipments": [{"shipmentTrackingNumber": "wrong"}]}
        consignment = carriers.attach(self.shipment, "1234567890", self.operator)
        with self.assertRaises(carriers.CarrierError): carriers.sync_tracking(consignment, self.operator)
        self.assertEqual(CarrierEvent.objects.count(), 0)

    @patch.dict(os.environ, {"DHL_API_USERNAME": "test-user", "DHL_API_PASSWORD": "test-secret", "DHL_ACCOUNT_NUMBER": "123456789", "DHL_ENVIRONMENT": "test"})
    @patch("workspace.carriers.DHLExpress.book")
    def test_dhl_booking_timeout_blocks_duplicate_submission(self, book):
        book.side_effect = carriers.CarrierError("Timed out")
        key = uuid.uuid4()
        with self.assertRaises(carriers.CarrierError): carriers.book_shipment(self.shipment, {"productCode": "P"}, key, self.operator)
        self.assertEqual(CarrierBookingAttempt.objects.get().state, "uncertain")
        with self.assertRaises(carriers.CarrierError): carriers.book_shipment(self.shipment, {"productCode": "P"}, uuid.uuid4(), self.operator)
        self.assertEqual(book.call_count, 1)

    @patch.dict(os.environ, {"DHL_API_USERNAME": "test-user", "DHL_API_PASSWORD": "test-secret", "DHL_ACCOUNT_NUMBER": "123456789", "DHL_ENVIRONMENT": "test"})
    @patch("workspace.carriers.DHLExpress.book")
    def test_dhl_successful_booking_is_idempotent(self, book):
        book.return_value = {"shipmentTrackingNumber": "1234567890", "documents": []}
        key = uuid.uuid4()
        first = carriers.book_shipment(self.shipment, {"productCode": "P"}, key, self.operator)
        again = carriers.book_shipment(self.shipment, {"productCode": "P"}, key, self.operator)
        self.assertEqual(first.pk, again.pk)
        self.assertEqual(book.call_count, 1)

    @patch.dict(os.environ, {"DHL_API_USERNAME": "", "DHL_API_PASSWORD": "", "DHL_ACCOUNT_NUMBER": ""})
    def test_dhl_without_credentials_fails_clearly(self):
        self.assertFalse(carriers.configured())
        with self.assertRaisesMessage(carriers.CarrierError, "Configure"):
            carriers.DHLExpress()

    def test_cost_form_respects_closed_period_without_500(self):
        self.profile.closed_through = timezone.localdate()
        self.profile.save()
        response = self.client.post(reverse("workspace:detail", args=[self.shipment.pk]), {"action": "cost", "description": "Closed expense", "amount": 100})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "accounting period is closed")
        self.assertFalse(self.shipment.costs.exists())

    @patch("workspace.carriers.DHLExpress")
    def test_dhl_pod_is_pending_and_duplicate_safe(self, client):
        import base64
        from pypdf import PdfWriter
        pdf = PdfWriter()
        pdf.add_blank_page(width=200, height=200)
        content = io.BytesIO()
        pdf.write(content)
        client.return_value.proof_of_delivery.return_value = {"documents": [{"content": base64.b64encode(content.getvalue()).decode()}]}
        CarrierConsignment.objects.create(shipment=self.shipment, tracking_number="1234567890")
        with TemporaryDirectory() as folder, override_settings(MEDIA_ROOT=folder):
            url = reverse("workspace:dhl_pod", args=[self.shipment.pk])
            self.assertEqual(self.client.post(url).status_code, 302)
            self.assertEqual(self.client.post(url).status_code, 302)
            self.assertEqual(Document.objects.count(), 1)
            self.assertEqual(Document.objects.get().status, "pending")

    @patch.dict(os.environ, {"DHL_ENVIRONMENT": "live"})
    def test_live_dhl_booking_requires_explicit_user_selection(self):
        from .feature_forms import DHLBookingForm
        form = DHLBookingForm({})
        self.assertFalse(form.is_valid())
        self.assertIn("confirm_live", form.errors)
