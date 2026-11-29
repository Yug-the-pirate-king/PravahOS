from datetime import timedelta
from decimal import Decimal
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from django.utils import timezone

from .forms import DocumentForm, InvoiceForm
from .models import Customer, Shipment, Document, Invoice, Cost, AuditEvent, ExchangeEvent, DocumentRule
from .services import advance, compliance, metrics


class WorkspaceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.operator = User.objects.create_user("ops", password="test-password", is_staff=True)
        cls.customer_user = User.objects.create_user("client", password="test-password")
        cls.other_user = User.objects.create_user("other", password="test-password")
        cls.customer = Customer.objects.create(name="Atlas", user=cls.customer_user)
        cls.other_customer = Customer.objects.create(name="Other Company", user=cls.other_user)
        common = {"mode": "road", "origin": "Mumbai", "destination": "Pune", "cargo": "Tools", "weight": 100, "eta": timezone.localdate() + timedelta(days=3), "estimated_cost": 80}
        cls.shipment = Shipment.objects.create(customer=cls.customer, **common)
        cls.other = Shipment.objects.create(customer=cls.other_customer, **common)

    def setUp(self):
        self.client.force_login(self.operator)

    def detail_url(self, shipment=None):
        return reverse("workspace:detail", args=[(shipment or self.shipment).pk])

    def approve_documents(self, shipment=None):
        for kind in ["invoice", "packing"]:
            Document.objects.create(shipment=shipment or self.shipment, kind=kind, file="test.txt", original_name="test.txt", status="approved")

    def test_authentication_required(self):
        self.client.logout()
        for url in ["/", "/shipments/", "/api/v1/shipments/", "/documents/", self.detail_url()]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 302)

    def test_operator_pages_render(self):
        Invoice.objects.create(shipment=self.shipment, number="INV-1", amount=100, due=timezone.localdate())
        pages = ["/", "/shipments/", "/documents/", "/finance/", "/compliance/", "/integrations/", "/assistant/", "/bookings/new/", "/export/shipments.csv", "/api/v1/shipments/", "/api/v1/events/", "/invoices/1/print/", self.detail_url()]
        for url in pages:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_customer_cannot_access_other_shipment(self):
        self.client.force_login(self.customer_user)
        self.assertEqual(self.client.get(self.detail_url(self.other)).status_code, 404)
        self.assertContains(self.client.get("/shipments/"), self.shipment.reference)
        self.assertNotContains(self.client.get("/shipments/"), self.other.reference)

    def test_customer_cannot_download_other_document(self):
        doc = Document.objects.create(shipment=self.other, kind="invoice", file="test.txt", original_name="test.txt")
        self.client.force_login(self.customer_user)
        self.assertEqual(self.client.get(reverse("workspace:download", args=[doc.pk])).status_code, 404)

    def test_customer_cannot_view_other_invoice(self):
        invoice = Invoice.objects.create(shipment=self.other, number="OTHER", amount=100, due=timezone.localdate())
        self.client.force_login(self.customer_user)
        self.assertEqual(self.client.get(reverse("workspace:invoice_print", args=[invoice.pk])).status_code, 404)

    def test_customer_cannot_write_finance_or_status(self):
        self.client.force_login(self.customer_user)
        self.assertEqual(self.client.post(self.detail_url(), {"action": "cost", "amount": 200, "description": "Unauthorized"}).status_code, 403)
        self.assertEqual(self.client.post(reverse("workspace:milestone", args=[self.shipment.pk]), {"status": "booked", "location": "Mumbai"}).status_code, 403)
        self.assertEqual(self.client.get("/integrations/").status_code, 403)
        self.assertEqual(self.client.get("/api/v1/events/").status_code, 403)

    def test_customer_api_hides_internal_costs(self):
        self.client.force_login(self.customer_user)
        data = self.client.get("/api/v1/shipments/").json()
        self.assertEqual(len(data["shipments"]), 1)
        self.assertNotIn("profit", data["stats"]["currencies"]["INR"])
        self.assertNotIn("cost", data["stats"]["currencies"]["INR"])
        self.assertNotContains(self.client.get(self.detail_url()), "Estimated cost")
        self.assertNotContains(self.client.get("/finance/"), "Gross profit")

    def test_customer_booking_ownership_cannot_be_forged(self):
        self.client.force_login(self.customer_user)
        data = {"customer": self.other_customer.pk, "mode": "road", "origin": "Mumbai", "destination": "Pune", "country": "IN", "cargo": "Test", "weight": "10", "eta": str(timezone.localdate()), "currency": "INR"}
        count = Shipment.objects.count()
        response = self.client.post("/bookings/new/", data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Shipment.objects.count(), count)
        data["customer"] = self.customer.pk
        self.assertEqual(self.client.post("/bookings/new/", data).status_code, 302)
        self.assertEqual(Shipment.objects.count(), count + 1)
        self.assertEqual(AuditEvent.objects.count(), 1)
        self.assertEqual(ExchangeEvent.objects.count(), 1)

    def test_document_gate_and_status_transition(self):
        advance(self.shipment, self.operator, "booked", "Mumbai", "Confirmed")
        self.shipment.refresh_from_db()
        with self.assertRaisesMessage(ValueError, "Approve all required"):
            advance(self.shipment, self.operator, "transit", "Mumbai", "")
        self.approve_documents()
        advance(self.shipment, self.operator, "transit", "Mumbai", "Dispatched")
        self.shipment.refresh_from_db()
        self.assertEqual(self.shipment.status, "transit")
        self.assertEqual(self.shipment.milestones.count(), 2)
        self.assertEqual(AuditEvent.objects.count(), 2)
        self.assertEqual(ExchangeEvent.objects.count(), 2)

    def test_illegal_transition_is_atomic(self):
        with self.assertRaises(ValueError):
            advance(self.shipment, self.operator, "delivered", "Pune", "")
        self.shipment.refresh_from_db()
        self.assertEqual(self.shipment.status, "requested")
        self.assertEqual(AuditEvent.objects.count(), 0)

    def test_delivery_requires_approved_pod(self):
        self.shipment.status = "transit"
        self.shipment.save()
        self.approve_documents()
        with self.assertRaisesMessage(ValueError, "proof of delivery"):
            advance(self.shipment, self.operator, "delivered", "Pune", "")
        Document.objects.create(shipment=self.shipment, kind="pod", file="pod.txt", original_name="pod.txt", status="approved")
        advance(self.shipment, self.operator, "delivered", "Pune", "Received")
        self.shipment.refresh_from_db()
        self.assertEqual(self.shipment.status, "delivered")

    def test_country_rules_are_enforced(self):
        self.approve_documents()
        self.assertEqual(compliance(self.shipment), [])
        DocumentRule.objects.create(country="IN", kind="customs", description="Configured test rule")
        self.assertEqual(compliance(self.shipment), ["customs"])

    def test_invoice_rounding_and_currency_separation(self):
        Invoice.objects.create(shipment=self.shipment, number="ONE", amount=Decimal("100.15"), tax_rate=Decimal("18"), due=timezone.localdate())
        Cost.objects.create(shipment=self.shipment, description="Freight", amount=Decimal("50.22"))
        self.other.currency = "USD"
        self.other.save()
        Invoice.objects.create(shipment=self.other, number="TWO", amount=20, due=timezone.localdate())
        values = metrics(Shipment.objects.all())["currencies"]
        self.assertEqual(values["INR"]["revenue"], Decimal("100.15"))
        self.assertEqual(values["INR"]["billed"], Decimal("118.18"))
        self.assertEqual(values["INR"]["profit"], Decimal("49.93"))
        self.assertEqual(values["USD"]["revenue"], Decimal("20"))

    def test_payment_is_idempotent(self):
        from .models import AccountingProfile
        AccountingProfile.objects.create(name="Test Co", gstin="27ABCDE1234F1Z5", address="Mumbai", state_code="27")
        invoice = Invoice.objects.create(shipment=self.shipment, number="PAID", amount=100, due=timezone.localdate())
        url = reverse("workspace:paid", args=[invoice.pk])
        self.client.post(url)
        self.client.post(url)
        invoice.refresh_from_db()
        self.assertTrue(invoice.paid)
        self.assertEqual(AuditEvent.objects.count(), 1)

    def test_document_upload_extracts_text_and_remains_pending(self):
        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            self.client.force_login(self.customer_user)
            upload = SimpleUploadedFile("invoice.txt", b"Shipment PV-123\nTotal: 100.00", content_type="text/plain")
            self.assertEqual(self.client.post(self.detail_url(), {"action": "document", "kind": "invoice", "file": upload}).status_code, 302)
            doc = Document.objects.get()
            self.assertIn("100.00", doc.extracted_text)
            self.assertEqual(doc.status, "pending")
            response = self.client.get(reverse("workspace:download", args=[doc.pk]))
            self.assertEqual(response.status_code, 200)
            response.close()
            self.assertEqual(self.client.post(reverse("workspace:review", args=[doc.pk]), {"status": "approved"}).status_code, 403)
            self.client.force_login(self.operator)
            self.assertEqual(self.client.post(reverse("workspace:review", args=[doc.pk]), {"status": "approved"}).status_code, 302)
            doc.refresh_from_db()
            self.assertEqual(doc.status, "approved")

    def test_upload_and_invoice_validation(self):
        self.assertFalse(DocumentForm({"kind": "invoice"}, {"file": SimpleUploadedFile("bad.html", b"<script>")}).is_valid())
        self.assertFalse(InvoiceForm({"number": "NEG", "amount": -1, "tax_rate": 0, "due": "2026-12-01"}).is_valid())
        self.assertFalse(InvoiceForm({"number": "TAX", "amount": 100, "tax_rate": 101, "due": "2026-12-01"}).is_valid())

    def test_assistant_respects_customer_scope(self):
        self.client.force_login(self.customer_user)
        response = self.client.post("/assistant/", {"query": self.other.reference})
        self.assertNotContains(response, f"{self.other.reference}: Booking requested")
        response = self.client.post("/assistant/", {"query": self.shipment.reference})
        self.assertContains(response, f"{self.shipment.reference}: Booking requested")

    def test_invalid_outbox_cursor_returns_400(self):
        self.assertEqual(self.client.get("/api/v1/events/?after=oops").status_code, 400)

    def test_search_filters_results(self):
        response = self.client.get("/shipments/", {"q": self.shipment.reference})
        self.assertContains(response, self.shipment.reference)
        self.assertNotContains(response, self.other.reference)

    def test_csrf_and_post_only_payment(self):
        invoice = Invoice.objects.create(shipment=self.shipment, number="CSRF", amount=100, due=timezone.localdate())
        url = reverse("workspace:paid", args=[invoice.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.operator)
        self.assertEqual(csrf_client.post(url).status_code, 403)

    def test_seed_is_repeatable_and_preserves_passwords(self):
        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            call_command("seed_workspace", verbosity=0)
            operator = get_user_model().objects.get(username="operator")
            operator.set_password("changed-password")
            operator.save()
            count = Shipment.objects.count()
            call_command("seed_workspace", verbosity=0)
            operator.refresh_from_db()
            self.assertTrue(operator.check_password("changed-password"))
            self.assertEqual(Shipment.objects.count(), count)
