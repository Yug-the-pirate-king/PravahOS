import uuid
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone


def reference():
    return "PV-" + uuid.uuid4().hex[:10].upper()


class Customer(models.Model):
    name = models.CharField(max_length=120)
    email = models.EmailField(blank=True)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    credit_limit = models.DecimalField(max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    gstin = models.CharField(max_length=15, blank=True)
    address = models.TextField(blank=True)
    state_code = models.CharField(max_length=2, blank=True)

    def __str__(self):
        return self.name


class Shipment(models.Model):
    class Status(models.TextChoices):
        REQUESTED = "requested", "Booking requested"
        BOOKED = "booked", "Booked"
        TRANSIT = "transit", "In transit"
        CUSTOMS = "customs", "At customs"
        DELIVERED = "delivered", "Delivered"
        CANCELLED = "cancelled", "Cancelled"

    reference = models.CharField(max_length=32, unique=True, default=reference, editable=False)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="shipments")
    # Existing road waybills can be linked without duplicating their entries.
    waybill = models.OneToOneField("logistics.Waybill", on_delete=models.SET_NULL, null=True, blank=True)
    mode = models.CharField(max_length=8, choices=[("sea", "Ocean"), ("air", "Air"), ("road", "Road")])
    origin = models.CharField(max_length=120)
    destination = models.CharField(max_length=120)
    country = models.CharField(max_length=2, default="IN")
    cargo = models.CharField(max_length=200)
    weight = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.REQUESTED)
    eta = models.DateField()
    currency = models.CharField(max_length=3, choices=[("INR", "INR"), ("USD", "USD"), ("EUR", "EUR")], default="INR")
    estimated_cost = models.DecimalField(max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def delayed(self):
        return self.eta < timezone.localdate() and self.status not in (self.Status.DELIVERED, self.Status.CANCELLED)

    @property
    def actual_cost(self):
        return sum((c.amount for c in self.costs.all()), Decimal("0")) + sum((b.amount if b.input_tax_eligible else b.total for b in self.supplier_bills.all()), Decimal("0"))

    @property
    def revenue(self):
        return sum((i.amount - sum((n.amount for n in i.credit_notes.all()), Decimal(0)) for i in self.invoices.all()), Decimal("0"))

    @property
    def billed_total(self):
        return sum((i.total - sum((n.total for n in i.credit_notes.all()), Decimal(0)) for i in self.invoices.all()), Decimal(0))

    @property
    def profit(self):
        return self.revenue - self.actual_cost

    def __str__(self):
        return self.reference


class Milestone(models.Model):
    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="milestones")
    status = models.CharField(max_length=16, choices=Shipment.Status.choices)
    location = models.CharField(max_length=120)
    note = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class Document(models.Model):
    class Kind(models.TextChoices):
        INVOICE = "invoice", "Commercial invoice"
        PACKING = "packing", "Packing list"
        AWB = "awb", "Air waybill"
        BL = "bl", "Bill of lading"
        CUSTOMS = "customs", "Customs declaration"
        POD = "pod", "Proof of delivery"

    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="documents")
    kind = models.CharField(max_length=16, choices=Kind.choices)
    file = models.FileField(upload_to="documents/%Y/%m/")
    original_name = models.CharField(max_length=255)
    status = models.CharField(max_length=12, choices=[("pending", "Pending review"), ("approved", "Approved"), ("rejected", "Rejected")], default="pending")
    extracted_text = models.TextField(blank=True)
    extraction_status = models.CharField(max_length=16, default="pending")
    extraction_engine = models.CharField(max_length=40, blank=True)
    extraction_confidence = models.FloatField(null=True, blank=True)
    extracted_fields = models.JSONField(default=dict, blank=True)
    extraction_error = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class Invoice(models.Model):
    shipment = models.ForeignKey(Shipment, on_delete=models.PROTECT, related_name="invoices")
    number = models.CharField(max_length=40, unique=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    due = models.DateField()
    paid = models.BooleanField(default=False)
    issued_on = models.DateField(default=timezone.localdate)
    place_of_supply = models.CharField(max_length=2, blank=True)
    sac = models.CharField(max_length=8, blank=True)
    tax_kind = models.CharField(max_length=12, choices=[("igst", "IGST"), ("cgst_sgst", "CGST + SGST"), ("exempt", "Exempt")], default="igst")
    supplier_snapshot = models.JSONField(default=dict, blank=True)
    customer_snapshot = models.JSONField(default=dict, blank=True)

    @property
    def is_posted(self):
        return JournalEntry.objects.filter(key=f"invoice:{self.pk}").exists()

    @property
    def tax_amount(self):
        return (Decimal(str(self.amount)) * Decimal(str(self.tax_rate)) / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    @property
    def total(self):
        return Decimal(str(self.amount)) + self.tax_amount

    @property
    def balance(self):
        if self.paid and not self.payments.exists():
            return Decimal("0")
        return self.total - sum((p.amount for p in self.payments.all()), Decimal("0")) - sum((n.total for n in self.credit_notes.all()), Decimal(0))

    @property
    def tax_components(self):
        if self.tax_kind == "cgst_sgst":
            cgst = (self.tax_amount / 2).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            return {"CGST": cgst, "SGST": self.tax_amount - cgst}
        return {"IGST": self.tax_amount} if self.tax_amount else {}


class Cost(models.Model):
    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="costs")
    description = models.CharField(max_length=120)
    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])


class Incident(models.Model):
    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="incidents")
    category = models.CharField(max_length=16, choices=[("delay", "Delay"), ("damage", "Damage"), ("customs", "Customs hold"), ("reroute", "Reroute")])
    description = models.CharField(max_length=500)
    resolved = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)


class Message(models.Model):
    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="messages")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    body = models.CharField(max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]


class AuditEvent(models.Model):
    shipment = models.ForeignKey(Shipment, on_delete=models.PROTECT, related_name="audit_events")
    actor = models.CharField(max_length=150)
    action = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class ExchangeEvent(models.Model):
    key = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    shipment = models.ForeignKey(Shipment, on_delete=models.PROTECT)
    topic = models.CharField(max_length=60)
    payload = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)


class DocumentRule(models.Model):
    """Operator-maintained document requirements, not a legal rules database."""
    country = models.CharField(max_length=2)
    kind = models.CharField(max_length=16, choices=Document.Kind.choices)
    description = models.CharField(max_length=200)
    enabled = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["country", "kind"], name="unique_country_document_rule")]

    def __str__(self):
        return f"{self.country}: {self.get_kind_display()}"


class CarrierConsignment(models.Model):
    shipment = models.OneToOneField(Shipment, on_delete=models.PROTECT, related_name="carrier")
    tracking_number = models.CharField(max_length=40)
    environment = models.CharField(max_length=8, choices=[("demo", "Local simulator"), ("test", "DHL test"), ("live", "DHL live")], default="test")
    carrier_status = models.CharField(max_length=100, blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)
    label = models.FileField(upload_to="labels/%Y/%m", blank=True)
    booking_key = models.UUIDField(default=uuid.uuid4, unique=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["environment", "tracking_number"], name="unique_dhl_tracking")]


class CarrierEvent(models.Model):
    consignment = models.ForeignKey(CarrierConsignment, on_delete=models.PROTECT, related_name="events")
    fingerprint = models.CharField(max_length=64)
    occurred_at = models.DateTimeField()
    code = models.CharField(max_length=20)
    description = models.CharField(max_length=300)
    location = models.CharField(max_length=150, blank=True)

    class Meta:
        ordering = ["-occurred_at"]
        constraints = [models.UniqueConstraint(fields=["consignment", "fingerprint"], name="unique_dhl_event")]


class CarrierBookingAttempt(models.Model):
    key = models.UUIDField(unique=True)
    shipment = models.ForeignKey(Shipment, on_delete=models.PROTECT, related_name="carrier_attempts")
    state = models.CharField(max_length=12, default="pending")
    payload_hash = models.CharField(max_length=64)
    tracking_number = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class DelayTrainingRow(models.Model):
    external_id = models.CharField(max_length=100, unique=True)
    booked_on = models.DateField()
    promised_on = models.DateField()
    delivered_on = models.DateField()
    mode = models.CharField(max_length=8)
    origin = models.CharField(max_length=120)
    destination = models.CharField(max_length=120)
    weight = models.FloatField()
    is_demo = models.BooleanField(default=False)


class DelayModel(models.Model):
    version = models.UUIDField(default=uuid.uuid4, unique=True)
    artifact = models.JSONField()
    evaluation = models.JSONField()
    trained_rows = models.PositiveIntegerField()
    is_demo = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class AccountingProfile(models.Model):
    singleton = models.PositiveSmallIntegerField(default=1, unique=True, editable=False)
    name = models.CharField(max_length=120)
    gstin = models.CharField(max_length=15)
    address = models.TextField()
    state_code = models.CharField(max_length=2)
    closed_through = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(singleton=1), name="one_accounting_company")]


class Account(models.Model):
    code = models.CharField(max_length=12, unique=True)
    name = models.CharField(max_length=100)
    kind = models.CharField(max_length=12, choices=[("asset", "Asset"), ("liability", "Liability"), ("equity", "Equity"), ("income", "Income"), ("expense", "Expense")])

    def __str__(self):
        return f"{self.code} · {self.name}"


class JournalEntry(models.Model):
    key = models.CharField(max_length=100, unique=True)
    date = models.DateField()
    description = models.CharField(max_length=250)
    shipment = models.ForeignKey(Shipment, on_delete=models.PROTECT, null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    reversal_of = models.OneToOneField("self", on_delete=models.PROTECT, null=True, blank=True, related_name="reversal")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-pk"]


class JournalLine(models.Model):
    entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="lines")
    account = models.ForeignKey(Account, on_delete=models.PROTECT)
    debit = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    credit = models.DecimalField(max_digits=16, decimal_places=2, default=0)

    class Meta:
        constraints = [models.CheckConstraint(condition=(models.Q(debit__gt=0, credit=0) | models.Q(credit__gt=0, debit=0)), name="journal_line_one_side")]


class InvoicePayment(models.Model):
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="payments")
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    date = models.DateField()
    reference = models.CharField(max_length=80)
    key = models.UUIDField(default=uuid.uuid4, unique=True)
    entry = models.OneToOneField(JournalEntry, on_delete=models.PROTECT)


class SupplierBill(models.Model):
    shipment = models.ForeignKey(Shipment, on_delete=models.PROTECT, related_name="supplier_bills")
    supplier = models.CharField(max_length=120)
    number = models.CharField(max_length=40)
    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    due = models.DateField()
    posted_on = models.DateField(default=timezone.localdate)
    paid = models.BooleanField(default=False)
    gstin = models.CharField(max_length=15, blank=True)
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    tax_kind = models.CharField(max_length=12, choices=[("igst", "IGST"), ("cgst_sgst", "CGST + SGST")], default="igst")
    input_tax_eligible = models.BooleanField(default=False)

    @property
    def tax_amount(self):
        return (Decimal(str(self.amount)) * Decimal(str(self.tax_rate)) / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    @property
    def total(self):
        return Decimal(str(self.amount)) + self.tax_amount

    class Meta:
        constraints = [models.UniqueConstraint(fields=["supplier", "number"], name="unique_supplier_bill")]


class BankTransaction(models.Model):
    external_id = models.CharField(max_length=100, unique=True)
    date = models.DateField()
    description = models.CharField(max_length=250)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    matched_entry = models.OneToOneField(JournalEntry, on_delete=models.PROTECT, null=True, blank=True)


class CreditNote(models.Model):
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="credit_notes")
    number = models.CharField(max_length=16, unique=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2)
    date = models.DateField()
    reason = models.CharField(max_length=200)
    entry = models.OneToOneField(JournalEntry, on_delete=models.PROTECT)

    @property
    def total(self):
        return self.amount + self.tax_amount

class OperationsNotification(models.Model):
    scan = models.OneToOneField('courier.ScanEvent', on_delete=models.PROTECT, related_name='operations_notification')
    event = models.OneToOneField(ExchangeEvent, on_delete=models.PROTECT, related_name='notification')
    title = models.CharField(max_length=160)
    body = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-pk']


class NotificationRead(models.Model):
    notification = models.ForeignKey(OperationsNotification, on_delete=models.CASCADE, related_name='reads')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    read_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['notification', 'user'], name='unique_notification_read')]
