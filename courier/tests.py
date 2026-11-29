import base64
import json
from django.test import Client, TestCase, override_settings

from courier.barcodes import code128_to_svg, qr_to_png_bytes, qr_to_svg
from courier.models import LabelReprintLog, Parcel
from courier.security import sign_media_key
from courier.seed import seed_unified_demo
from courier.storage import storage
from logistics.models import Department, Waybill as ErpWaybill


@override_settings(
    BASE_URL="http://192.168.1.50:8000",
    DEMO_MODE=True,
    SMS_PROVIDER='disabled',
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class UnifiedPravahOSTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        seed_unified_demo()

    def _auth_client(self, username: str) -> Client:
        c = Client()
        r = c.post("/api/v1/auth/login", data=json.dumps({"username": username, "password": "demo123"}), content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        return c

    def _book_fresh(self) -> dict:
        c = self._auth_client("sender_meera")
        r = c.post(
            "/api/v1/shipments",
            data=json.dumps({
                "sender_name": "Meera Retail",
                "sender_phone": "+919800000021",
                "sender_address": "Mumbai",
                "receiver_name": "Neha Gupta",
                "receiver_phone": "+919833334444",
                "receiver_address": "Delhi",
                "origin_hub_id": 1,
                "dest_hub_id": 3,
                "service_type": "express",
                "weight_kg": 1.8,
                "is_cod": True,
                "cod_amount": 750,
                "declared_value": 2500,
            }),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 201, r.content)
        return r.json()

    def test_booking_creates_qr_and_bridges_erp_waybill(self):
        wb = self._book_fresh()
        self.assertIsNotNone(wb["erp_waybill_id"])
        self.assertTrue(ErpWaybill.objects.filter(id=wb["erp_waybill_id"]).exists())
        self.assertGreaterEqual(len(wb["opaque_token"]), 20)
        self.assertNotIn(wb["waybill_number"], wb["opaque_token"])

        png = qr_to_png_bytes(wb["scan_url"])
        self.assertTrue(png.startswith(b"\x89PNG"))
        self.assertIn("<svg", qr_to_svg(wb["scan_url"]))
        self.assertIn("<svg", code128_to_svg(wb["waybill_number"]))

    def test_erp_waybill_signal_auto_creates_parcel_and_qr(self):
        bom = Department.objects.get(name="Mumbai Central Hub")
        del_dept = Department.objects.get(name="Delhi NCR Gateway")
        erp_wb = ErpWaybill.objects.create(
            src_department=bom,
            dst_department=del_dept,
            src_customer_name="ERP Shipper",
            src_customer_phone="9800000099",
            dst_customer_name="ERP Consignee",
            dst_customer_phone="9800000088",
            cargo_name="Machinery",
            cargo_num=2,
            cargo_volume=0.5,
            cargo_weight=10.0,
            fee=500,
            fee_type=ErpWaybill.FeeTypes.Now,
            cargo_price_status=ErpWaybill.CargoPriceStatuses.No,
        )
        parcel = Parcel.objects.filter(waybill=erp_wb).first()
        self.assertIsNotNone(parcel)
        # Can download 4x6 label directly by ERP Waybill numeric ID
        c = self._auth_client("admin")
        pdf = c.get(f"/api/v1/shipments/{erp_wb.id}/label?fmt=pdf")
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.content.startswith(b"%PDF"))

    def test_labels_zpl_tspl_receipt_and_reprint_log(self):
        c = self._auth_client("hub_bom")
        wb = "SW261129-1001"
        self.assertTrue(c.get(f"/api/v1/shipments/{wb}/label?fmt=pdf").content.startswith(b"%PDF"))
        zpl = c.get(f"/api/v1/shipments/{wb}/label?fmt=zpl").content.decode()
        self.assertIn("^XA", zpl)
        self.assertIn("^BQN", zpl)
        tspl = c.get(f"/api/v1/shipments/{wb}/label?fmt=tspl").content.decode()
        self.assertIn("SIZE 101.6 mm", tspl)
        self.assertTrue(c.get(f"/api/v1/shipments/{wb}/receipt?paper=A5").content.startswith(b"%PDF"))
        self.assertGreaterEqual(LabelReprintLog.objects.count(), 4)

    def test_opening_scan_link_never_mutates_and_public_payload_under_100kb(self):
        wb = self._book_fresh()
        pub = Client()
        res_pub = pub.get(f"/s/{wb['opaque_token']}")
        self.assertEqual(res_pub.status_code, 200)
        self.assertLess(len(res_pub.content), 100 * 1024)
        self.assertIn(b"width=device-width, initial-scale=1", res_pub.content)

        drv = self._auth_client("driver_raj")
        res_drv = drv.get(f"/s/{wb['opaque_token']}")
        self.assertEqual(res_drv.status_code, 200)
        self.assertIn(b"Confirm Pickup", res_drv.content)
        self.assertEqual(Parcel.objects.get(waybill_number=wb["waybill_number"]).current_status, "BOOKED")

    def test_scan_state_machine_roles_duplicates_and_offline_idempotency(self):
        wb = self._book_fresh()
        drv = self._auth_client("driver_raj")
        hub = self._auth_client("hub_bom")

        # Role enforcement
        self.assertEqual(hub.post("/api/v1/scans/record", data=json.dumps({"waybill_or_token": wb["opaque_token"], "event_type": "PICKED_UP"}), content_type="application/json").status_code, 403)
        self.assertEqual(drv.post("/api/v1/scans/record", data=json.dumps({"waybill_or_token": wb["opaque_token"], "event_type": "HUB_IN"}), content_type="application/json").status_code, 403)

        # Out-of-order creates exception
        ooo = hub.post("/api/v1/scans/record", data=json.dumps({"waybill_or_token": wb["opaque_token"], "event_type": "HUB_OUT"}), content_type="application/json").json()
        self.assertTrue(ooo["exception_created"])

        # Offline idempotent pickup
        cid = f"off_{wb['waybill_number']}"
        p1 = drv.post("/api/v1/scans/record", data=json.dumps({"waybill_or_token": wb["opaque_token"], "event_type": "PICKED_UP", "is_offline_sync": True, "client_event_id": cid}), content_type="application/json").json()
        self.assertEqual(p1["current_status"], "PICKED_UP")
        p2 = drv.post("/api/v1/scans/record", data=json.dumps({"waybill_or_token": wb["opaque_token"], "event_type": "PICKED_UP", "is_offline_sync": True, "client_event_id": cid}), content_type="application/json").json()
        self.assertTrue(p2["idempotent_replay"])

        # Duplicate scan
        dup = drv.post("/api/v1/scans/record", data=json.dumps({"waybill_or_token": wb["opaque_token"], "event_type": "PICKED_UP"}), content_type="application/json").json()
        self.assertTrue(dup["duplicate"])
        self.assertIn("Already scanned at", dup["message"])

    def test_receiver_otp_handshake_epod_failed_rto_and_pod_pdf(self):
        wb = self._book_fresh()
        drv = self._auth_client("driver_raj")
        drv.post("/api/v1/scans/record", data=json.dumps({"waybill_or_token": wb["opaque_token"], "event_type": "PICKED_UP"}), content_type="application/json")
        drv.post("/api/v1/scans/record", data=json.dumps({"waybill_or_token": wb["opaque_token"], "event_type": "OUT_FOR_DELIVERY"}), content_type="application/json")

        # Anti-fraud: direct DELIVERED blocked
        self.assertEqual(drv.post("/api/v1/scans/record", data=json.dumps({"waybill_or_token": wb["opaque_token"], "event_type": "DELIVERED"}), content_type="application/json").status_code, 400)

        # OTP confirmation + POD PDF
        otp = drv.post("/api/v1/delivery/otp/request", data=json.dumps({"waybill_or_token": wb["opaque_token"]}), content_type="application/json").json()["demo_otp_hint"]
        ok = drv.post("/api/v1/delivery/driver/confirm-otp", data=json.dumps({"waybill_or_token": wb["opaque_token"], "otp_code": otp}), content_type="application/json")
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["current_status"], "DELIVERED")
        pod = drv.get(f"/api/v1/delivery/{wb['opaque_token']}/pod.pdf")
        self.assertTrue(pod.content.startswith(b"%PDF"))

        # QR Handshake single-use on another parcel
        wb2 = self._book_fresh()
        drv.post("/api/v1/scans/record", data=json.dumps({"waybill_or_token": wb2["opaque_token"], "event_type": "PICKED_UP"}), content_type="application/json")
        drv.post("/api/v1/scans/record", data=json.dumps({"waybill_or_token": wb2["opaque_token"], "event_type": "OUT_FOR_DELIVERY"}), content_type="application/json")
        hs = drv.post(f"/api/v1/delivery/handshake/issue/{wb2['opaque_token']}").json()["handshake_token"]
        pub = Client()
        self.assertEqual(pub.post(f"/api/v1/delivery/handshake/{hs}/confirm").status_code, 200)
        self.assertEqual(pub.post(f"/api/v1/delivery/handshake/{hs}/confirm").status_code, 409)

        # Failed delivery -> 3rd attempt auto-RTO
        wb3 = self._book_fresh()
        drv.post("/api/v1/scans/record", data=json.dumps({"waybill_or_token": wb3["opaque_token"], "event_type": "PICKED_UP"}), content_type="application/json")
        for _ in range(2):
            drv.post("/api/v1/scans/record", data=json.dumps({"waybill_or_token": wb3["opaque_token"], "event_type": "OUT_FOR_DELIVERY"}), content_type="application/json")
            r = drv.post("/api/v1/delivery/driver/failed", data=json.dumps({"waybill_or_token": wb3["opaque_token"], "reason_code": "NOT_HOME"}), content_type="application/json").json()
            self.assertFalse(r["rto_triggered"])
        drv.post("/api/v1/scans/record", data=json.dumps({"waybill_or_token": wb3["opaque_token"], "event_type": "OUT_FOR_DELIVERY"}), content_type="application/json")
        r3 = drv.post("/api/v1/delivery/driver/failed", data=json.dumps({"waybill_or_token": wb3["opaque_token"], "reason_code": "REFUSED"}), content_type="application/json").json()
        self.assertTrue(r3["rto_triggered"])
        self.assertEqual(r3["current_status"], "RTO_INITIATED")

    def test_hub_exceptions_finance_kpis_media_and_erp_pages(self):
        adm = self._auth_client("admin")
        hub = self._auth_client("hub_bom")

        bulk = hub.post("/api/v1/scans/bulk", data=json.dumps({"codes": ["SW261129-1003"], "event_type": "HUB_IN", "manifest_code": "MF-BOM-DEL-01"}), content_type="application/json").json()
        self.assertEqual(bulk["succeeded"], 1)
        self.assertGreaterEqual(hub.get("/api/v1/hub/alerts/scan-gaps?threshold_minutes=120").json()["count"], 1)

        ex = adm.post("/api/v1/exceptions", data=json.dumps({"waybill_number": "SW261129-1001", "exception_type": "DAMAGED", "title": "Box dented"}), content_type="application/json").json()
        self.assertTrue(adm.post("/api/v1/exceptions/claims", data=json.dumps({"exception_id": ex["id"], "claimed_amount": 500}), content_type="application/json").json()["ok"])

        self.assertGreater(adm.get("/api/v1/finance/pnl").json()["summary"]["total_revenue"], 0)
        self.assertEqual(adm.get("/api/v1/finance/export?fmt=xlsx").status_code, 200)
        self.assertIn("on_time_pct", adm.get("/api/v1/kpis/summary").json())
        self.assertEqual(adm.get("/api/v1/openapi.json").status_code, 200)

        # Signed media URL check
        key = storage.save_bytes("sig_test", "png", base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="))
        sig, exp = sign_media_key(key)
        self.assertEqual(adm.get(f"/api/v1/media/{key}?sig={sig}&exp={exp}").status_code, 200)
        self.assertEqual(adm.get(f"/api/v1/media/{key}?sig=bad&exp={exp}").status_code, 403)

        # Classic PravahOS ERP login page + all Mobile PWA pages render cleanly
        pub = Client()
        for path in ["/tms/login", "/mobile-login", "/book", "/driver", "/hub", "/exceptions", "/finance", "/dashboard", "/api/v1/docs"]:
            self.assertEqual(pub.get(path).status_code, 200, f"Failed rendering {path}")
        self.assertEqual(pub.get("/demo").status_code, 403)
        self.assertEqual(adm.get("/demo").status_code, 200)
