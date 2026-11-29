"""Durable, admin-only scan notifications. Never include OTPs or tracking secrets."""
from django.db import transaction
from workspace.models import ExchangeEvent, OperationsNotification

LABELS = {'PICKED_UP':'Parcel picked up', 'HUB_IN':'Parcel arrived at hub', 'HUB_OUT':'Parcel departed hub',
          'OUT_FOR_DELIVERY':'Parcel out for delivery', 'DELIVERED':'Parcel delivered',
          'DELIVERY_FAILED':'Delivery attempt failed', 'RTO_INITIATED':'Return to origin started'}

@transaction.atomic
def notify_scan(scan):
    if not scan.is_valid or scan.event_type not in LABELS:
        return None
    existing = OperationsNotification.objects.filter(scan=scan).first()
    if existing:
        return existing
    parcel = scan.parcel
    if not parcel.shipment_id:
        return None
    actor = scan.scanned_by.full_name if scan.scanned_by_id else 'Courier operations'
    title = LABELS[scan.event_type]
    body = f'{parcel.waybill_number} · {actor} confirmed {title.lower()}.'
    event = ExchangeEvent.objects.create(shipment_id=parcel.shipment_id, topic='courier.notification',
        payload={'scan_id':scan.pk, 'kind':scan.event_type})
    return OperationsNotification.objects.create(scan=scan, event=event, title=title, body=body[:500])
