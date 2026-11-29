import io
import os
from datetime import timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from pypdf import PdfReader
from . import carriers
from .models import Customer, Shipment, CarrierConsignment, Document


@patch.dict(os.environ, {"DHL_ENVIRONMENT": "demo", "DHL_API_USERNAME": "", "DHL_API_PASSWORD": "", "DHL_ACCOUNT_NUMBER": ""})
class DemoCarrierTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.operator = get_user_model().objects.create_user("demo-operator", password="test", is_staff=True)
        cls.customer_user = get_user_model().objects.create_user("demo-customer", password="test")
        customer = Customer.objects.create(name="Demo Customer", user=cls.customer_user)
        cls.shipment = Shipment.objects.create(customer=customer, mode="road", origin="Mumbai", destination="Pune", weight=10, cargo="Demonstration goods", eta=timezone.localdate() + timedelta(days=3))

    def setUp(self):
        self.client.force_login(self.operator)
        self.folder = TemporaryDirectory()
        self.media = override_settings(MEDIA_ROOT=self.folder.name)
        self.media.enable()
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(self.media.disable)

    def create_booking(self):
        response = self.client.post(reverse("workspace:demo_booking", args=[self.shipment.pk]))
        self.assertEqual(response.status_code, 302)
        return CarrierConsignment.objects.get(shipment=self.shipment)

    @patch("requests.Session.request", side_effect=AssertionError("Demo must not access the network"))
    def test_demo_rates_and_booking_need_no_credentials(self, request):
        response = self.client.get("/integrations/")
        self.assertContains(response, "No account or credentials needed")
        self.assertNotContains(response, "Credentials required")
        response = self.client.post("/dhl/rates/", {"origin_country": "IN", "origin_city": "Mumbai", "origin_postcode": "400001", "destination_country": "IN", "destination_city": "Pune", "destination_postcode": "411001", "weight": "10", "length": "20", "width": "10", "height": "10", "shipping_date": str(timezone.localdate() + timedelta(days=1))})
        self.assertContains(response, "SIMULATED Standard")
        self.assertContains(response, "not DHL quotes")
        booking = self.create_booking()
        self.assertTrue(booking.tracking_number.startswith("SIM-"))
        self.assertEqual(booking.environment, "demo")
        self.create_booking()
        self.assertEqual(CarrierConsignment.objects.count(), 1)
        self.assertFalse(request.called)

    @patch("requests.Session.request", side_effect=AssertionError("Demo must not access the network"))
    def test_demo_label_is_valid_pdf_and_obviously_simulated(self, request):
        booking = self.create_booking()
        with booking.label.open("rb") as stream:
            text = PdfReader(stream).pages[0].extract_text()
        self.assertIn("SIMULATED - NOT VALID FOR SHIPPING", text)
        self.assertIn("No parcel booked. No charges.", text)
        self.client.force_login(self.customer_user)
        response = self.client.get(reverse("workspace:dhl_label", args=[self.shipment.pk]))
        self.assertEqual(response.status_code, 200)
        response.close()

    @patch("requests.Session.request", side_effect=AssertionError("Demo must not access the network"))
    def test_manual_checkpoints_are_finite_and_do_not_change_operational_status(self, request):
        booking = self.create_booking()
        with self.assertRaisesMessage(carriers.CarrierError, "simulated delivery"):
            carriers.adapter("demo").proof_of_delivery(booking.tracking_number)
        for _ in range(4): self.assertEqual(carriers.sync_tracking(booking, self.operator), 1)
        self.assertEqual(carriers.sync_tracking(booking, self.operator), 0)
        self.assertEqual(booking.events.count(), 4)
        self.shipment.refresh_from_db()
        self.assertEqual(self.shipment.status, "requested")
        self.client.post(reverse("workspace:dhl_pod", args=[self.shipment.pk]))
        document = Document.objects.get(kind="pod")
        self.assertEqual(document.status, "pending")
        with document.file.open("rb") as stream:
            self.assertIn("NO ACTUAL SIGNATURE", PdfReader(stream).pages[0].extract_text())
        self.assertFalse(request.called)

    def test_background_jobs_do_not_fabricate_checkpoints(self):
        booking = self.create_booking()
        with patch("workspace.management.commands.run_worker.configured", return_value=True):
            call_command("run_worker", username=self.operator.username, once=True)
        call_command("sync_carriers", username=self.operator.username)
        self.assertEqual(booking.events.count(), 0)

    def test_demo_creation_is_staff_and_post_only(self):
        url = reverse("workspace:demo_booking", args=[self.shipment.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.force_login(self.customer_user)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.assertFalse(CarrierConsignment.objects.exists())

    def test_demo_endpoint_cannot_book_a_live_shipment(self):
        with patch.dict(os.environ, {"DHL_ENVIRONMENT": "live"}):
            self.client.post(reverse("workspace:demo_booking", args=[self.shipment.pk]))
        self.assertFalse(CarrierConsignment.objects.exists())

    def test_real_tracking_cannot_be_passed_off_as_a_demo(self):
        with self.assertRaisesMessage(carriers.CarrierError, "Real tracking numbers"):
            carriers.attach(self.shipment, "1234567890", self.operator)
        with patch.dict(os.environ, {"DHL_ENVIRONMENT": "test"}):
            with self.assertRaisesMessage(carriers.CarrierError, "Simulated references"):
                carriers.attach(self.shipment, "SIM-123456789", self.operator)

    def test_booking_page_avoids_business_and_contact_requirements(self):
        response = self.client.get(reverse("workspace:dhl_booking", args=[self.shipment.pk]))
        self.assertContains(response, "No account or API keys needed")
        self.assertNotContains(response, "sender_company")
