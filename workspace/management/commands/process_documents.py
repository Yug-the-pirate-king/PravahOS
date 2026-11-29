from django.core.management.base import BaseCommand
from workspace.models import Document
from workspace.ocr import process_document


class Command(BaseCommand):
    help = "Process pending document extractions locally; safe to run repeatedly."

    def handle(self, *args, **options):
        for document in Document.objects.filter(extraction_status="pending").iterator():
            result = process_document(document)
            self.stdout.write(f"Document {result.pk}: {result.extraction_status}")
