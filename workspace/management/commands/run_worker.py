import time
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from workspace.carriers import configured, sync_tracking, CarrierError
from workspace.models import Document, CarrierConsignment
from workspace.ocr import process_document


class Command(BaseCommand):
    help = "Run bounded OCR batches and DHL tracking polls. Ctrl+C stops cleanly."

    def add_arguments(self, parser):
        parser.add_argument("--username", default="operator")
        parser.add_argument("--interval", type=int, default=300)
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        try:
            while True:
                for doc in Document.objects.filter(extraction_status="pending")[:10]:
                    result = process_document(doc)
                    self.stdout.write(f"OCR {doc.pk}: {result.extraction_status}")
                user = get_user_model().objects.filter(username=options["username"], is_active=True, is_staff=True).first()
                if configured() and user:
                    for consignment in CarrierConsignment.objects.exclude(environment="demo").exclude(shipment__status__in=["delivered", "cancelled"])[:100]:
                        try: sync_tracking(consignment, user)
                        except CarrierError as error: self.stderr.write(str(error))
                if options["once"]: return
                time.sleep(max(30, options["interval"]))
        except KeyboardInterrupt:
            self.stdout.write("Worker stopped.")
