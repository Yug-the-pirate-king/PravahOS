from django.contrib import admin
from .models import (Customer, Shipment, Document, Invoice, Cost, Incident, Milestone, AuditEvent, ExchangeEvent, DocumentRule,
    CarrierConsignment, CarrierEvent, CarrierBookingAttempt, DelayModel, DelayTrainingRow, AccountingProfile, Account,
    JournalEntry, JournalLine, InvoicePayment, SupplierBill, BankTransaction, CreditNote)


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ["name", "email", "user", "credit_limit"]
    search_fields = ["name", "email"]


@admin.register(Shipment)
class ShipmentAdmin(admin.ModelAdmin):
    list_display = ["reference", "customer", "mode", "status", "origin", "destination", "eta"]
    list_filter = ["mode", "status", "currency", "country"]
    search_fields = ["reference", "customer__name"]
    readonly_fields = ["reference", "status", "created_at", "updated_at"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(DocumentRule)
class DocumentRuleAdmin(admin.ModelAdmin):
    list_display = ["country", "kind", "description", "enabled"]
    list_filter = ["country", "enabled"]

    def save_model(self, request, obj, form, change):
        obj.country = obj.country.upper()
        super().save_model(request, obj, form, change)


@admin.register(AuditEvent, ExchangeEvent, Milestone)
class ReadOnlyEventAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# Operational changes go through the workspace so they always produce audit events.
@admin.register(Document, Invoice, Cost, Incident)
class OperationalReadOnlyAdmin(ReadOnlyEventAdmin):
    pass


for model in (CarrierConsignment, CarrierEvent, CarrierBookingAttempt, DelayModel, DelayTrainingRow,
              AccountingProfile, Account, JournalEntry, JournalLine, InvoicePayment, SupplierBill, BankTransaction, CreditNote):
    admin.site.register(model, ReadOnlyEventAdmin)
