"""Regenerate only app-managed delivery-proof PDFs created by the old renderer."""
from io import BytesIO
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from courier.models import EPOD
from courier.pdf_engine import generate_pod_pdf

class Command(BaseCommand):
    help='Refresh old linked courier delivery-proof PDFs. Document IDs and approvals are preserved.'

    def handle(self,*args,**options):
        count=0
        for proof in EPOD.objects.filter(workspace_document__isnull=False).select_related('parcel','workspace_document'):
            doc=proof.workspace_document
            try:
                with doc.file.open('rb') as current:
                    metadata=PdfReader(BytesIO(current.read())).metadata
                    if metadata and metadata.get('/Keywords')=='PravahOS Courier PDF v2':
                        continue
            except (OSError,ValueError,PdfReadError):
                pass
            data=generate_pod_pdf(proof.parcel,proof,list(proof.parcel.scan_events.filter(is_valid=True).order_by('received_at')))
            doc.file.save(doc.original_name,ContentFile(data),save=False)
            doc.save(update_fields=['file'])
            count+=1
        self.stdout.write(self.style.SUCCESS(f'Refreshed {count} delivery-proof PDF(s). Existing document IDs and approvals preserved.'))
