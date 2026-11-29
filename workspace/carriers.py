"""DHL Express MyDHL REST adapter. Credentials stay in environment variables."""
import base64
import hashlib
import json
import os
import re
import io
import uuid
from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime
from urllib.parse import quote
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from .models import CarrierConsignment, CarrierEvent, CarrierBookingAttempt, Shipment
from .services import record


class CarrierError(ValueError):
    pass


def configured():
    return bool(os.getenv("DHL_API_USERNAME") and os.getenv("DHL_API_PASSWORD") and os.getenv("DHL_ACCOUNT_NUMBER"))


def environment():
    value = os.getenv("DHL_ENVIRONMENT", "demo")
    if value not in {"demo", "test", "live"}:
        raise CarrierError("DHL_ENVIRONMENT must be demo, test or live.")
    return value


def adapter(env=None):
    selected = env or environment()
    return DemoCarrier() if selected == "demo" else DHLExpress(selected)


def demo_pdf(title, number):
    """A simple local PDF, with no carrier branding or valid postage/barcode."""
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
    writer = PdfWriter()
    page = writer.add_blank_page(width=595, height=420)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
    lines = ["SIMULATED - NOT VALID FOR SHIPPING", title, "Reference: " + number,
             "PravahOS local carrier demonstration", "No parcel booked. No charges. No real carrier scan or signature."]
    def escape(value): return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    content = "BT /F1 14 Tf 42 365 Td " + " ".join(f"({escape(line)}) Tj 0 -45 Td" for line in lines) + " ET"
    stream = DecodedStreamObject()
    stream.set_data(content.encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


class DemoCarrier:
    """Local simulator. It never constructs a requests Session or sends network traffic."""
    environment = "demo"
    STEPS = [("DEMO-BOOK", "Simulated booking created"), ("DEMO-PICK", "Simulated pickup"),
             ("DEMO-TRANSIT", "Simulated transit"), ("DEMO-DELIVERY", "Simulated delivery")]

    def rates(self, data):
        volumetric = Decimal(str(data["length"])) * Decimal(str(data["width"])) * Decimal(str(data["height"])) / 5000
        weight = max(Decimal(str(data["weight"])), volumetric)
        base = Decimal(450 if data["origin_country"] == data["destination_country"] else 1800)
        return {"simulated": True, "products": [{"productName": "SIMULATED " + name, "productCode": code,
            "totalPrice": [{"price": str(((base + weight * 120) * multiplier).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)), "priceCurrency": "INR", "currencyType": "SAMPLE ONLY"}]} for name, code, multiplier in
            [("Standard", "DEMO-S", Decimal(1)), ("Priority", "DEMO-P", Decimal("1.35"))]]}

    def book(self, payload):
        if payload.get("productCode") not in {"DEMO-S", "DEMO-P"}:
            raise CarrierError("Choose DEMO-S or DEMO-P from the simulated rate results.")
        number = "SIM-" + uuid.uuid4().hex[:12].upper()
        return {"simulated": True, "shipmentTrackingNumber": number, "documents": [{"typeCode": "label", "imageFormat": "PDF", "content": base64.b64encode(demo_pdf("DEMONSTRATION LABEL", number)).decode("ascii")} ]}

    def tracking(self, number):
        consignment = CarrierConsignment.objects.filter(tracking_number=number, environment="demo").select_related("shipment").first()
        if not consignment:
            raise CarrierError("No local simulated booking exists for this SIM reference.")
        # The first refresh adds booking; each explicit refresh adds one next checkpoint.
        index = min(consignment.events.count(), len(self.STEPS) - 1)
        code, description = self.STEPS[index]
        known = consignment.events.filter(code=code).first()
        occurred = known.occurred_at if known else timezone.now()
        location = consignment.shipment.destination if index == len(self.STEPS) - 1 else consignment.shipment.origin
        return {"simulated": True, "shipments": [{"shipmentTrackingNumber": number, "events": [{"date": occurred.date().isoformat(),
            "time": occurred.timetz().isoformat(), "typeCode": code, "description": description, "serviceArea": [{"description": location}]}]}]}

    def proof_of_delivery(self, number):
        consignment = CarrierConsignment.objects.filter(tracking_number=number, environment="demo").first()
        if not consignment or not consignment.events.filter(code="DEMO-DELIVERY").exists():
            raise CarrierError("Advance the demo to its simulated delivery checkpoint first.")
        return {"simulated": True, "documents": [{"content": base64.b64encode(demo_pdf("SIMULATED PROOF OF DELIVERY - NO ACTUAL SIGNATURE", number)).decode("ascii")} ]}


class DHLExpress:
    def __init__(self, env=None):
        self.environment = env or environment()
        if not configured():
            raise CarrierError("Configure DHL_API_USERNAME, DHL_API_PASSWORD and DHL_ACCOUNT_NUMBER in .env.")
        if self.environment not in {"test", "live"}:
            raise CarrierError("Unsupported DHL environment.")
        self.base = "https://express.api.dhl.com/mydhlapi" + ("/test" if self.environment == "test" else "")
        self.session = requests.Session()
        self.session.auth = (os.environ["DHL_API_USERNAME"], os.environ["DHL_API_PASSWORD"])
        self.session.headers.update({"Accept": "application/json", "Content-Type": "application/json"})
        # GETs are retryable; booking POSTs are deliberately never retried.
        retry = Retry(total=2, backoff_factor=.5, status_forcelist=[429, 502, 503, 504], allowed_methods=["GET"], respect_retry_after_header=False)
        self.session.mount("https://", HTTPAdapter(max_retries=retry))

    def request(self, method, path, **kwargs):
        if method != "GET":
            # urllib3 may retry connection failures even when allowed_methods excludes POST.
            self.session.mount("https://", HTTPAdapter(max_retries=0))
        try:
            response = self.session.request(method, self.base + path, timeout=(5, 25), allow_redirects=False, **kwargs)
        except requests.RequestException:
            raise CarrierError("DHL request failed or timed out. For a booking, check your DHL account before retrying; the request may have been accepted.")
        if response.status_code >= 300:
            # Avoid persisting raw carrier error payloads containing addresses or credentials.
            raise CarrierError(f"DHL returned HTTP {response.status_code}. Check credentials, account permissions and shipment details.")
        if len(response.content) > 15 * 1024 * 1024:
            raise CarrierError("DHL response exceeded the size limit.")
        try:
            data = response.json()
        except ValueError:
            raise CarrierError("DHL returned an invalid JSON response.")
        if not isinstance(data, dict):
            raise CarrierError("DHL returned an unexpected response structure.")
        return data

    def rates(self, data):
        return self.request("GET", "/rates", params={"accountNumber": os.environ["DHL_ACCOUNT_NUMBER"],
            "originCountryCode": data["origin_country"], "originPostalCode": data["origin_postcode"], "originCityName": data["origin_city"],
            "destinationCountryCode": data["destination_country"], "destinationPostalCode": data["destination_postcode"], "destinationCityName": data["destination_city"],
            "weight": str(data["weight"]), "length": str(data["length"]), "width": str(data["width"]), "height": str(data["height"]),
            "plannedShippingDate": str(data["shipping_date"]), "isCustomsDeclarable": str(data["origin_country"] != data["destination_country"]).lower(), "unitOfMeasurement": "metric"})

    def tracking(self, number):
        if not re.fullmatch(r"[A-Za-z0-9-]{5,40}", number):
            raise CarrierError("Enter a valid DHL tracking number.")
        return self.request("GET", f"/shipments/{quote(number, safe='')}/tracking", params={"trackingView": "all-checkpoints", "levelOfDetail": "shipment"})

    def book(self, payload):
        payload = dict(payload)
        payload["accounts"] = [{"typeCode": "shipper", "number": os.environ["DHL_ACCOUNT_NUMBER"]}]
        return self.request("POST", "/shipments", json=payload)

    def proof_of_delivery(self, number):
        return self.request("GET", f"/shipments/{quote(number, safe='')}/proof-of-delivery", params={"content": "summary", "contentFormat": "pdf"})


@transaction.atomic
def attach(shipment, tracking_number, user):
    shipment = type(shipment).objects.select_for_update().get(pk=shipment.pk)
    if hasattr(shipment, "carrier"):
        raise CarrierError("This shipment already has a DHL consignment.")
    if not re.fullmatch(r"[A-Za-z0-9-]{5,40}", tracking_number):
        raise CarrierError("Enter a valid DHL tracking number.")
    if environment() == "demo":
        raise CarrierError("Create a simulated booking instead. Real tracking numbers cannot be attached to the local simulator.")
    if tracking_number.startswith("SIM-"):
        raise CarrierError("Simulated references cannot be attached to real DHL accounts.")
    consignment = CarrierConsignment.objects.create(shipment=shipment, tracking_number=tracking_number, environment=environment())
    shipment.carrier_attempts.filter(state__in=["pending", "uncertain"]).update(state="resolved", tracking_number=tracking_number)
    record(shipment, user, f"DHL {consignment.environment} tracking attached: {tracking_number}")
    return consignment


def sync_tracking(consignment, user):
    try:
        if consignment.environment == "demo":
            # Serialize simulator advancement; worker polling never advances fictional events.
            with transaction.atomic():
                consignment = CarrierConsignment.objects.select_for_update().get(pk=consignment.pk)
                return _sync_tracking(consignment, user)
        return _sync_tracking(consignment, user)
    except CarrierError as error:
        CarrierConsignment.objects.filter(pk=consignment.pk).update(last_error=str(error)[:300])
        raise


def _sync_tracking(consignment, user):
    try:
        data = adapter(consignment.environment).tracking(consignment.tracking_number)
        rows = data.get("shipments", [])
        matching = next((r for r in rows if str(r.get("shipmentTrackingNumber")) == consignment.tracking_number), None)
        if not matching:
            raise CarrierError("DHL did not return the requested consignment.")
        normalized = []
        raw_events = list(matching.get("events", []))
        for piece in matching.get("pieces", []): raw_events.extend(piece.get("events", []))
        for event in raw_events:
            raw_date = event.get("date", "")
            raw_time = event.get("time", "00:00:00")
            try:
                occurred = datetime.fromisoformat(f"{raw_date}T{raw_time}".replace("Z", "+00:00"))
                if timezone.is_naive(occurred):
                    # DHL events without an offset are local checkpoint times; retain local display
                    # in description and use UTC for deterministic ordering until an offset is supplied.
                    from datetime import timezone as dt_timezone
                    occurred = occurred.replace(tzinfo=dt_timezone.utc)
            except ValueError:
                raise CarrierError("DHL tracking event has an invalid timestamp.")
            areas = event.get("serviceArea", [])
            if isinstance(areas, dict): areas = [areas]
            location = ", ".join(a.get("description", "") for a in areas)[:150]
            code = str(event.get("typeCode", ""))[:20]
            description = str(event.get("description", ""))[:300]
            digest = hashlib.sha256(json.dumps([raw_date, raw_time, code, location, description]).encode()).hexdigest()
            normalized.append(dict(fingerprint=digest, occurred_at=occurred, code=code, description=description, location=location))
        with transaction.atomic():
            consignment = CarrierConsignment.objects.select_for_update().get(pk=consignment.pk)
            count = 0
            for event in normalized:
                _, created = CarrierEvent.objects.get_or_create(consignment=consignment, fingerprint=event["fingerprint"], defaults=event)
                count += int(created)
            latest = consignment.events.first()
            consignment.carrier_status = latest.description if latest else str(matching.get("status", "No checkpoints"))[:100]
            consignment.carrier_status = consignment.carrier_status[:100]
            consignment.last_synced_at = timezone.now()
            consignment.last_error = ""
            consignment.save(update_fields=["carrier_status", "last_synced_at", "last_error"])
            if count: record(consignment.shipment, user, f"{'SIMULATED carrier advanced' if consignment.environment == 'demo' else 'DHL tracking synchronized'}: {count} new checkpoints")
        return count
    except CarrierError as error:
        CarrierConsignment.objects.filter(pk=consignment.pk).update(last_error=str(error)[:300])
        raise


def save_label(consignment, response):
    for document in response.get("documents", []):
        if document.get("typeCode") == "label" and document.get("imageFormat", "PDF").upper() == "PDF":
            try: content = base64.b64decode(document["content"], validate=True)
            except (ValueError, KeyError): raise CarrierError("DHL returned an invalid label.")
            if not content.startswith(b"%PDF") or len(content) > 10 * 1024 * 1024:
                raise CarrierError("DHL returned an unsupported label format.")
            consignment.label.save(f"dhl-{consignment.tracking_number}.pdf", ContentFile(content), save=True)
            return


def book_shipment(shipment, payload, key, user):
    payload = dict(payload)
    payload["customerReferences"] = [{"value": shipment.reference, "typeCode": "CU"}]
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    # Commit an attempt before network I/O. Never retry a possibly accepted booking automatically.
    with transaction.atomic():
        shipment = Shipment.objects.select_for_update().get(pk=shipment.pk)
        existing = CarrierBookingAttempt.objects.filter(key=key).first()
        if existing:
            if existing.shipment_id != shipment.pk or existing.payload_hash != digest:
                raise CarrierError("Booking key already used for a different request.")
            if existing.state == "success": return CarrierConsignment.objects.get(shipment=shipment)
            raise CarrierError("This booking was already submitted. Check DHL and attach its tracking number; do not resubmit.")
        if CarrierConsignment.objects.filter(shipment=shipment).exists():
            raise CarrierError("This shipment already has a DHL consignment.")
        if shipment.carrier_attempts.filter(state__in=["pending", "uncertain"]).exists():
            raise CarrierError("A previous booking may have been accepted. Verify it in DHL before retrying.")
        client = adapter()
        attempt = CarrierBookingAttempt.objects.create(key=key, shipment=shipment, payload_hash=digest)
    try:
        response = client.book(payload)
        number = str(response.get("shipmentTrackingNumber", ""))
        if not re.fullmatch(r"[A-Za-z0-9-]{5,40}", number):
            raise CarrierError("DHL booking response has no valid tracking number. Check the DHL account before retrying.")
        with transaction.atomic():
            consignment = CarrierConsignment.objects.create(shipment=shipment, tracking_number=number, environment=client.environment, booking_key=key)
            attempt.state = "success"
            attempt.tracking_number = number
            attempt.save(update_fields=["state", "tracking_number"])
            record(shipment, user, f"{'SIMULATED carrier' if client.environment == 'demo' else 'DHL ' + client.environment} booking created: {number}")
        # A label error cannot erase a successful external booking.
        try: save_label(consignment, response)
        except (CarrierError, OSError):
            consignment.last_error = "DHL booking succeeded, but its label could not be stored. Retrieve the label from DHL; do not create another booking."
            consignment.save(update_fields=["last_error"])
        return consignment
    except Exception:
        CarrierBookingAttempt.objects.filter(pk=attempt.pk).exclude(state="success").update(state="uncertain")
        raise
