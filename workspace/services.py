from decimal import Decimal
from django.db import transaction
from django.utils import timezone
from .models import Shipment, Milestone, AuditEvent, ExchangeEvent, DocumentRule


TRANSITIONS = {
    "requested": ["booked", "cancelled"],
    "booked": ["transit", "cancelled"],
    "transit": ["customs", "delivered"],
    "customs": ["transit", "delivered"],
    "delivered": [], "cancelled": [],
}


def visible_shipments(user):
    qs = Shipment.objects.select_related("customer").prefetch_related("costs", "invoices__payments", "invoices__credit_notes", "supplier_bills", "documents", "incidents")
    return qs if user.is_staff else qs.filter(customer__user=user)


def record(shipment, user, action):
    AuditEvent.objects.create(shipment=shipment, actor=user.get_username(), action=action)
    ExchangeEvent.objects.create(shipment=shipment, topic="shipment.updated", payload={
        "reference": shipment.reference, "status": shipment.status, "action": action,
    })


def compliance(shipment):
    approved = set(shipment.documents.filter(status="approved").values_list("kind", flat=True))
    required = {"invoice", "packing"}
    required.update(DocumentRule.objects.filter(country=shipment.country, enabled=True).values_list("kind", flat=True))
    if shipment.mode == "air":
        required.add("awb")
    if shipment.mode == "sea":
        required.add("bl")
    if shipment.status == "customs":
        required.add("customs")
    return sorted(required - approved)


@transaction.atomic
def advance(shipment, user, status, location, note):
    shipment = Shipment.objects.select_for_update().get(pk=shipment.pk)
    if status not in TRANSITIONS[shipment.status]:
        raise ValueError("This status transition is not allowed.")
    if status in {"transit", "delivered"} and compliance(shipment):
        raise ValueError("Approve all required shipment documents before dispatch or delivery.")
    if status == "delivered" and not shipment.documents.filter(kind="pod", status="approved").exists():
        raise ValueError("Delivery requires an approved proof of delivery.")
    if not location.strip():
        raise ValueError("Enter the milestone location.")
    shipment.status = status
    shipment.save(update_fields=["status", "updated_at"])
    Milestone.objects.create(shipment=shipment, status=status, location=location[:120], note=note[:500])
    record(shipment, user, f"Status changed to {shipment.get_status_display()}: {location[:120]}")
    if status == "delivered":
        from .models import DelayTrainingRow
        DelayTrainingRow.objects.get_or_create(external_id=f"shipment:{shipment.reference}", defaults={
            "booked_on": timezone.localdate(shipment.created_at), "promised_on": shipment.eta,
            "delivered_on": timezone.localdate(), "mode": shipment.mode, "origin": shipment.origin.lower(),
            "destination": shipment.destination.lower(), "weight": float(shipment.weight)})
    return shipment


def metrics(shipments):
    shipments = list(shipments)
    totals = {}
    for s in shipments:
        bucket = totals.setdefault(s.currency, {"revenue": Decimal(0), "billed": Decimal(0), "cost": Decimal(0), "outstanding": Decimal(0), "paid": Decimal(0), "estimated": Decimal(0)})
        bucket["revenue"] += s.revenue
        bucket["billed"] += s.billed_total
        bucket["cost"] += s.actual_cost
        bucket["estimated"] += s.estimated_cost
        for inv in s.invoices.all():
            bucket["outstanding"] += inv.balance
            credited = sum((n.total for n in inv.credit_notes.all()), Decimal(0))
            bucket["paid"] += inv.total - credited - inv.balance
    for bucket in totals.values():
        bucket["profit"] = bucket["revenue"] - bucket["cost"]
        bucket["variance"] = bucket["cost"] - bucket["estimated"]
    return {"total": len(shipments), "active": sum(s.status not in {"delivered", "cancelled"} for s in shipments),
            "delayed": sum(s.delayed for s in shipments), "delivered": sum(s.status == "delivered" for s in shipments),
            "exceptions": sum(sum(not i.resolved for i in s.incidents.all()) for s in shipments), "currencies": totals}


def assistant_answer(user, query):
    """Deterministic operational lookup. No model or external data transmission."""
    qs = visible_shipments(user)
    q = query.lower()
    for s in qs:
        if s.reference.lower() in q:
            return f"{s.reference}: {s.get_status_display()}. {s.origin} to {s.destination}. ETA {s.eta}. Missing approved documents: {', '.join(compliance(s)) or 'none'}."
    if "invoice" in q or "unpaid" in q:
        invoices = [(s.reference, i) for s in qs for i in s.invoices.all() if not i.paid]
        return "Unpaid invoices: " + ("; ".join(f"{i.number} ({ref}): {i.total} due {i.due}" for ref, i in invoices[:20]) or "none")
    if "delay" in q or "late" in q:
        from .prediction import predict
        risks = [(s.reference, predict(s)) for s in qs if s.status not in {"delivered", "cancelled"}]
        predictions = [f"{ref}: {result['probability']}% ({result['level']})" for ref, result in risks if result["available"]]
        delayed = [s.reference for s in qs if s.delayed]
        return "Past-ETA shipments: " + (", ".join(delayed) or "none") + ". " + ("Model delay risk: " + "; ".join(predictions[:20]) if predictions else "No production prediction model trained yet. Overdue alerts use ETA and status.")
    if "exception" in q:
        return f"There are {metrics(qs)['exceptions']} unresolved incidents in your workspace."
    m = metrics(qs)
    return f"Your workspace has {m['active']} active shipments, {m['delayed']} past ETA and {m['delivered']} delivered. Ask about a shipment reference, unpaid invoices, delays or exceptions."
