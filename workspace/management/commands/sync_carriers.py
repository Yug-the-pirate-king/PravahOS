from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from workspace.carriers import sync_tracking, CarrierError
from workspace.models import CarrierConsignment


class Command(BaseCommand):
    help = "Synchronize DHL tracking once for active consignments. Can be run by an external job scheduler."

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True)

    def handle(self, *args, **options):
        user = get_user_model().objects.filter(username=options["username"], is_staff=True, is_active=True).first()
        if not user: raise CommandError("Choose an active staff username for the audit trail.")
        failed = 0
        for consignment in CarrierConsignment.objects.exclude(environment="demo").exclude(shipment__status__in=["delivered", "cancelled"]).iterator():
            try: self.stdout.write(f"{consignment.shipment.reference}: {sync_tracking(consignment, user)} new events")
            except CarrierError as error:
                failed += 1
                self.stderr.write(f"{consignment.shipment.reference}: {error}")
        if failed: raise CommandError(f"{failed} carrier synchronizations failed; errors were persisted for review.")
