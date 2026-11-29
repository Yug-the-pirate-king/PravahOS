from datetime import timedelta
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from workspace.models import Customer, Shipment, Milestone, Document, Invoice, Cost, Incident
from workspace.services import record


class Command(BaseCommand):
    help = "Create a repeatable local demonstration. Existing users and passwords are never changed."

    @transaction.atomic
    def handle(self, *args, **options):
        User = get_user_model()
        admin, created = User.objects.get_or_create(username="operator", defaults={"is_staff": True, "is_superuser": True, "first_name": "Alex", "last_name": "Morgan"})
        if created:
            admin.set_password("Pravah-Demo-2026!")
            admin.save()
        user, created = User.objects.get_or_create(username="customer", defaults={"first_name": "Riya", "last_name": "Shah"})
        if created:
            user.set_password("Pravah-Customer-2026!")
            user.save()
        atlas, _ = Customer.objects.get_or_create(name="Atlas Exports", defaults={"email": "riya@example.com", "user": user, "credit_limit": 500000})
        north, _ = Customer.objects.get_or_create(name="Northstar Industries", defaults={"email": "ops@example.com", "credit_limit": 800000})
        zenith, _ = Customer.objects.get_or_create(name="Zenith Retail", defaults={"email": "supply@example.com", "credit_limit": 250000})
        today = timezone.localdate()
        examples = [
            ("PV-2026-0841", atlas, "sea", "Mumbai, IN", "Rotterdam, NL", "NL", "transit", 7, "Industrial components", 24000, 285000, 232000),
            ("PV-2026-0842", north, "air", "Delhi, IN", "Frankfurt, DE", "DE", "customs", -1, "Precision electronics", 850, 178000, 142000),
            ("PV-2026-0843", zenith, "road", "Bengaluru, IN", "Chennai, IN", "IN", "booked", 2, "Retail inventory", 4200, 48000, 36500),
            ("PV-2026-0844", atlas, "air", "Mumbai, IN", "Dubai, AE", "AE", "delivered", -2, "Textile samples", 320, 92000, 71000),
            ("PV-2026-0845", north, "sea", "Chennai, IN", "Singapore, SG", "SG", "transit", 5, "Automotive spares", 18000, 216000, 172000),
            ("PV-2026-0846", atlas, "road", "Pune, IN", "Ahmedabad, IN", "IN", "requested", 3, "Machine tooling", 6500, 64000, 51000),
            ("PV-2026-0847", zenith, "road", "Delhi, IN", "Jaipur, IN", "IN", "transit", -1, "Consumer goods", 2200, 29000, 23000),
            ("PV-2026-0848", atlas, "sea", "Kochi, IN", "Colombo, LK", "LK", "delivered", -4, "Packaged spices", 12000, 135000, 102000),
        ]
        count = 0
        for ref, customer, mode, origin, destination, country, status, offset, cargo, weight, price, cost in examples:
            s, created = Shipment.objects.get_or_create(reference=ref, defaults={"customer": customer, "mode": mode, "origin": origin, "destination": destination,
                "country": country, "status": status, "eta": today + timedelta(days=offset), "cargo": cargo, "weight": weight, "estimated_cost": cost + 3500})
            if not created:
                continue
            count += 1
            Milestone.objects.create(shipment=s, status="requested", location=origin, note="Booking request received")
            if status != "requested":
                Milestone.objects.create(shipment=s, status="booked", location=origin, note="Booking confirmed by operations")
            if status not in {"requested", "booked"}:
                Milestone.objects.create(shipment=s, status=status, location=destination if status == "delivered" else origin, note="Demo shipment milestone")
            Invoice.objects.create(shipment=s, number="INV-" + ref[3:], amount=price, tax_rate=0, due=today + timedelta(days=10), paid=status == "delivered")
            Cost.objects.create(shipment=s, description="Carrier freight", amount=Decimal(cost) * Decimal("0.85"))
            Cost.objects.create(shipment=s, description="Handling & clearance", amount=Decimal(cost) * Decimal("0.15"))
            kinds = ["invoice", "packing"]
            if mode == "air": kinds.append("awb")
            if mode == "sea": kinds.append("bl")
            if status == "delivered": kinds.append("pod")
            for kind in kinds:
                d = Document(shipment=s, kind=kind, original_name=f"{ref}-{kind}.txt", status="approved", extracted_text=f"DEMONSTRATION DOCUMENT\nShipment: {ref}\nCargo: {cargo}\nWeight: {weight} kg")
                d.file.save(d.original_name, ContentFile(d.extracted_text.encode()), save=True)
            if status == "customs":
                Incident.objects.create(shipment=s, category="customs", description="Customs declaration awaiting review. Request clearance document from the customer.")
            if ref.endswith("0847"):
                Incident.objects.create(shipment=s, category="delay", description="Carrier reported a road closure. Confirm revised arrival with the receiving team.")
            record(s, admin, "Demo shipment initialized")
        self.stdout.write(self.style.SUCCESS(f"Created {count} demo shipments. Existing records preserved."))
        self.stdout.write("Local demo accounts: operator / Pravah-Demo-2026! and customer / Pravah-Customer-2026!")
