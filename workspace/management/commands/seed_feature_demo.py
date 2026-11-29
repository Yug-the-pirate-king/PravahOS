import uuid
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from workspace.models import AccountingProfile, Shipment, Invoice, Cost, JournalEntry, BankTransaction
from workspace.accounting import post_invoice, post_cost, receive_payment, chart


class Command(BaseCommand):
    help = "Post only the known local demo shipments into INR books. Existing company profiles are preserved."

    @transaction.atomic
    def handle(self, *args, **options):
        user = get_user_model().objects.filter(username="operator", is_staff=True).first()
        if not user: raise CommandError("Run seed_workspace first.")
        profile = AccountingProfile.objects.first()
        if not profile:
            AccountingProfile.objects.create(name="PravahOS DEMONSTRATION Logistics", gstin="27ABCDE1234F1Z5", address="DEMO ADDRESS · Mumbai, Maharashtra", state_code="27")
        elif not profile.name.startswith("PravahOS DEMONSTRATION"):
            raise CommandError("A real company profile exists. Demo accounting was not posted into your books.")
        chart()
        refs = [f"PV-2026-{i:04}" for i in range(841, 849)]
        for shipment in Shipment.objects.filter(reference__in=refs, currency="INR"):
            for invoice in shipment.invoices.all():
                was_paid = invoice.paid
                if was_paid and not invoice.payments.exists():
                    invoice.paid = False
                    invoice.save(update_fields=["paid"])
                post_invoice(invoice, user)
                if was_paid and not invoice.payments.exists():
                    receive_payment(invoice, amount=invoice.total, date=timezone.localdate(), reference=f"DEMO receipt {invoice.number}", key=uuid.uuid5(uuid.NAMESPACE_URL, f"pravah/demo-receipt/{invoice.pk}"), user=user)
            for cost in shipment.costs.all():
                post_cost(cost, user)
        self.stdout.write(self.style.SUCCESS("Known demo invoices, expenses and receipts posted. No live money movement occurred."))
