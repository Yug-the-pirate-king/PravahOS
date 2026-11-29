from django.core.management.base import BaseCommand
from django.db import transaction
from courier.models import Parcel, MobileActor, ShipmentCost, ExceptionTicket, EPOD
from courier.workspace_bridge import sync_parcel, sync_cost, sync_exception, sync_pod, provision_actor_user

class Command(BaseCommand):
    help = 'Idempotently link courier accounts, shipments, actual costs, exceptions and PODs to the workspace.'

    @transaction.atomic
    def handle(self, *args, **options):
        from logistics.models import Waybill
        from courier.bridge import ensure_parcel_for_waybill
        for waybill in Waybill.objects.all():
            ensure_parcel_for_waybill(waybill)
        for actor in MobileActor.objects.all():
            provision_actor_user(actor)
        for parcel in Parcel.objects.all():
            sync_parcel(parcel)
        for cost in ShipmentCost.objects.filter(cost_stage='ACTUAL', workspace_cost__isnull=True):
            sync_cost(cost)
        for ticket in ExceptionTicket.objects.all():
            sync_exception(ticket)
        for pod in EPOD.objects.all():
            sync_pod(pod)
        self.stdout.write(self.style.SUCCESS('Courier records linked to the workspace. Existing links preserved.'))
