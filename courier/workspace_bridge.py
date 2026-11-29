"""Identity and shipment bridge between courier operations and the workspace."""
from datetime import timedelta
from decimal import Decimal
from django.contrib.auth.hashers import make_password
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from courier.models import MobileActor, Parcel
from courier.security import generate_opaque_token
from workspace.models import Customer, Shipment, Milestone, AuditEvent, ExchangeEvent, Cost, Incident, Document


def actor_for_user(user):
    """Link by immutable FK only. A matching username is never evidence of ownership."""
    actor, _ = MobileActor.objects.get_or_create(user=user, defaults={
        'username': f'workspace_{user.pk}', 'full_name': user.get_full_name() or user.get_username(),
        'email': user.email, 'phone': '', 'role': 'admin' if user.is_staff else 'sender',
        'password_hash': make_password(None),
    })
    if actor.role == 'admin' and not user.is_staff:
        actor.role = 'sender'
        actor.save(update_fields=['role'])
    return actor if actor.is_active and user.is_active else None



def provision_actor_user(actor):
    from django.contrib.auth import get_user_model
    if actor.user_id:
        return actor.user
    username = f'courier_{actor.pk}_{actor.username}'[:150]
    if get_user_model().objects.filter(username=username).exists():
        raise ValueError(f'Cannot link existing username {username}; assign the account explicitly.')
    user = get_user_model().objects.create(username=username, first_name=actor.full_name[:150],
        email=actor.email, password=actor.password_hash, is_active=actor.is_active,
        is_staff=actor.role in {'admin','dispatcher','hub_staff'})
    MobileActor.objects.filter(pk=actor.pk).update(user=user)
    actor.user = user
    # Existing sender parcels now belong to the same customer workspace.
    for parcel in actor.sent_parcels.all():
        sync_parcel(parcel)
    return user


def can_access(actor, parcel, *, claim=False):
    if not actor:
        return False
    if actor.role in {'admin', 'dispatcher', 'hub_staff'}:
        return True
    if actor.role == 'driver':
        return parcel.assigned_driver_id == actor.pk or (claim and parcel.assigned_driver_id is None and parcel.current_status == 'BOOKED')
    return parcel.sender_actor_id == actor.pk or bool(actor.user_id and parcel.shipment_id and parcel.shipment.customer.user_id == actor.user_id)


def workspace_customer(parcel):
    actor = parcel.sender_actor
    if actor and actor.user_id and actor.role == 'sender':
        customer, _ = Customer.objects.get_or_create(user=actor.user, defaults={
            'name': parcel.sender_name, 'email': actor.user.email, 'address': parcel.sender_address})
        return customer
    # Reuse the customer on an already-linked legacy workspace shipment.
    if parcel.shipment_id:
        return parcel.shipment.customer
    return Customer.objects.create(name=parcel.sender_name, address=parcel.sender_address)


@transaction.atomic
def sync_parcel(parcel):
    """Copy physical tracking facts without inventing documents or tax postings."""
    if not parcel.shipment_id:
        existing = Shipment.objects.filter(waybill_id=parcel.waybill_id).first() if parcel.waybill_id else None
        shipment = existing or Shipment.objects.create(
            customer=workspace_customer(parcel), waybill_id=parcel.waybill_id, mode='road',
            origin=parcel.origin_hub.city, destination=parcel.dest_hub.city, cargo=parcel.cargo_description,
            weight=Decimal(str(parcel.weight_kg)), status='booked',
            eta=(parcel.promised_delivery_at or timezone.now()+timedelta(days=2)).date(),
            currency='INR', estimated_cost=parcel.estimated_cost)
        Parcel.objects.filter(pk=parcel.pk).update(shipment=shipment)
        parcel.shipment = shipment
    shipment = Shipment.objects.select_for_update().get(pk=parcel.shipment_id)
    # Never overwrite a workspace-origin customer's booking details or currency.
    if not parcel.workspace_origin:
        shipment.customer = workspace_customer(parcel)
        shipment.origin = parcel.origin_hub.city
        shipment.destination = parcel.dest_hub.city
        shipment.cargo = parcel.cargo_description
        shipment.weight = Decimal(str(parcel.weight_kg))
        shipment.estimated_cost = parcel.estimated_cost
        if parcel.promised_delivery_at:
            shipment.eta = parcel.promised_delivery_at.date()
    mapped = {'BOOKED':'booked', 'PICKED_UP':'transit', 'HUB_IN':'transit', 'HUB_OUT':'transit',
              'OUT_FOR_DELIVERY':'transit', 'FAILED_DELIVERY':'transit', 'RTO_INITIATED':'transit',
              'DELIVERED':'delivered'}.get(parcel.current_status, shipment.status)
    # Preserve the workspace document gates. Physical courier delivery remains visible separately.
    from workspace.services import compliance
    if parcel.workspace_origin and mapped in {'transit','delivered'}:
        if compliance(shipment) or (mapped == 'delivered' and not shipment.documents.filter(kind='pod', status='approved').exists()):
            mapped = shipment.status
    changed = mapped != shipment.status
    if shipment.status not in {'cancelled','delivered'}:
        shipment.status = mapped
    shipment.save()
    note = f'Courier {parcel.waybill_number}: {parcel.current_status}'
    last = shipment.milestones.first()
    if not last or last.note != note:
        location = (parcel.current_hub or parcel.origin_hub).city
        Milestone.objects.create(shipment=shipment, status=shipment.status, location=location[:120], note=note)
        AuditEvent.objects.create(shipment=shipment, actor='Courier operations', action=note)
        ExchangeEvent.objects.create(shipment=shipment, topic='courier.updated', payload={
            'reference':shipment.reference, 'waybill':parcel.waybill_number, 'status':parcel.current_status})
    if changed and shipment.status == 'delivered':
        from workspace.models import DelayTrainingRow
        DelayTrainingRow.objects.get_or_create(external_id=f'shipment:{shipment.reference}', defaults={
            'booked_on':timezone.localdate(shipment.created_at), 'promised_on':shipment.eta,
            'delivered_on':timezone.localdate(parcel.delivered_at or timezone.now()), 'mode':shipment.mode,
            'origin':shipment.origin.lower(), 'destination':shipment.destination.lower(), 'weight':float(shipment.weight)})
    return shipment


@transaction.atomic
def sync_cost(cost):
    if cost.cost_stage != 'ACTUAL' or cost.amount <= 0:
        return
    from workspace.models import AccountingProfile
    profile = AccountingProfile.objects.first()
    if profile and profile.closed_through and timezone.localdate(cost.created_at) <= profile.closed_through:
        raise ValueError('The accounting period is closed. Courier costs cannot be changed.')
    shipment = sync_parcel(cost.parcel)
    description = f'Courier {cost.category}: {cost.vendor_invoice_ref or cost.pk}'[:120]
    if cost.workspace_cost_id:
        from workspace.models import JournalEntry
        posted = JournalEntry.objects.filter(key=f'cost:{cost.workspace_cost_id}').exists()
        if posted and cost.workspace_cost.amount != cost.amount:
            raise ValueError('Posted courier costs are immutable. Reverse the journal before correcting costs.')
        Cost.objects.filter(pk=cost.workspace_cost_id).update(description=description, amount=cost.amount)
    else:
        obj = Cost.objects.create(shipment=shipment, description=description, amount=cost.amount)
        type(cost).objects.filter(pk=cost.pk).update(workspace_cost=obj)
        cost.workspace_cost = obj


@transaction.atomic
def sync_exception(ticket):
    shipment = sync_parcel(ticket.parcel)
    fields = {'category':'damage' if ticket.exception_type == 'DAMAGED' else 'delay',
              'description':f'{ticket.ticket_code}: {ticket.title}. {ticket.description}'[:500],
              'resolved':ticket.status in {'RESOLVED','CLOSED'}}
    if ticket.workspace_incident_id:
        Incident.objects.filter(pk=ticket.workspace_incident_id).update(**fields)
    else:
        incident = Incident.objects.create(shipment=shipment, **fields)
        type(ticket).objects.filter(pk=ticket.pk).update(workspace_incident=incident)


@transaction.atomic
def sync_pod(epod):
    if epod.pod_hash == 'pending':
        return
    parcel = epod.parcel
    shipment = sync_parcel(parcel)
    if not epod.workspace_document_id:
        from courier.pdf_engine import generate_pod_pdf
        pdf = generate_pod_pdf(parcel, epod, list(parcel.scan_events.filter(is_valid=True).order_by('received_at')))
        doc = Document(shipment=shipment, kind='pod', status='approved',
                       original_name=f'{parcel.waybill_number}-POD.pdf', extraction_status='not_required')
        doc.file.save(doc.original_name, ContentFile(pdf), save=True)
        type(epod).objects.filter(pk=epod.pk).update(workspace_document=doc)
    sync_parcel(parcel)
