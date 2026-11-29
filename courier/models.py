from django.db import models
from django.conf import settings
from django.utils import timezone


class Hub(models.Model):
    code = models.CharField(max_length=16, unique=True, db_index=True)
    name = models.CharField(max_length=120)
    city = models.CharField(max_length=80)
    zone = models.CharField(max_length=32, default="WEST")
    address = models.TextField(default="")
    phone = models.CharField(max_length=32, default="")
    brand_name = models.CharField(max_length=120, default="PravahOS Express")
    label_footer = models.CharField(max_length=180, default="Scan QR with phone camera to track or update")
    department = models.OneToOneField(
        "logistics.Department", on_delete=models.SET_NULL, null=True, blank=True, related_name="courier_hub"
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"{self.code} - {self.name}"


class MobileActor(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="courier_actor")
    ROLES = [
        ("admin", "Admin"),
        ("hub_staff", "Hub Staff"),
        ("dispatcher", "Dispatcher"),
        ("driver", "Driver"),
        ("sender", "Sender"),
    ]
    username = models.CharField(max_length=64, unique=True, db_index=True)
    full_name = models.CharField(max_length=120)
    phone = models.CharField(max_length=32, db_index=True)
    email = models.CharField(max_length=120, blank=True, default="")
    role = models.CharField(max_length=32, choices=ROLES, db_index=True)
    hub = models.ForeignKey(Hub, on_delete=models.SET_NULL, null=True, blank=True)
    logistics_user = models.OneToOneField(
        "logistics.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="mobile_actor"
    )
    password_hash = models.CharField(max_length=255)
    preferred_lang = models.CharField(max_length=8, default="en")
    vehicle_number = models.CharField(max_length=32, blank=True, default="")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"{self.username} ({self.role})"


class RateCard(models.Model):
    origin_zone = models.CharField(max_length=32)
    dest_zone = models.CharField(max_length=32)
    service_type = models.CharField(max_length=32)
    base_rate = models.DecimalField(max_digits=10, decimal_places=2, default=60)
    per_kg_rate = models.DecimalField(max_digits=10, decimal_places=2, default=35)
    fuel_surcharge_pct = models.DecimalField(max_digits=5, decimal_places=2, default=10)
    cod_fee_pct = models.DecimalField(max_digits=5, decimal_places=2, default=2)
    cod_min_fee = models.DecimalField(max_digits=10, decimal_places=2, default=25)
    volumetric_divisor = models.IntegerField(default=5000)
    eta_hours = models.IntegerField(default=48)
    is_active = models.BooleanField(default=True)

    class Meta:
        unique_together = [("origin_zone", "dest_zone", "service_type")]
        indexes = [models.Index(fields=["origin_zone", "dest_zone", "service_type"])]


class Parcel(models.Model):
    """Unified parcel record bridged 1:1 with logistics.Waybill when linked to classic PravahOS ERP."""

    shipment = models.OneToOneField("workspace.Shipment", on_delete=models.PROTECT, null=True, blank=True, related_name="courier_parcel")
    workspace_origin = models.BooleanField(default=False)
    waybill = models.OneToOneField(
        "logistics.Waybill", on_delete=models.SET_NULL, null=True, blank=True, related_name="courier_parcel"
    )
    waybill_number = models.CharField(max_length=32, unique=True, db_index=True)
    opaque_token = models.CharField(max_length=64, unique=True, db_index=True)
    sender_actor = models.ForeignKey(MobileActor, on_delete=models.SET_NULL, null=True, blank=True, related_name="sent_parcels")
    assigned_driver = models.ForeignKey(MobileActor, on_delete=models.SET_NULL, null=True, blank=True, related_name="assigned_parcels")

    sender_name = models.CharField(max_length=120)
    sender_phone = models.CharField(max_length=32, db_index=True)
    sender_address = models.TextField()
    receiver_name = models.CharField(max_length=120)
    receiver_phone = models.CharField(max_length=32, db_index=True)
    receiver_address = models.TextField()

    origin_hub = models.ForeignKey(Hub, on_delete=models.PROTECT, related_name="origin_parcels")
    dest_hub = models.ForeignKey(Hub, on_delete=models.PROTECT, related_name="dest_parcels")
    current_hub = models.ForeignKey(Hub, on_delete=models.SET_NULL, null=True, blank=True, related_name="current_parcels")

    service_type = models.CharField(max_length=32, default="express")
    weight_kg = models.FloatField(default=1.0)
    length_cm = models.FloatField(default=20.0)
    width_cm = models.FloatField(default=15.0)
    height_cm = models.FloatField(default=10.0)
    chargeable_weight_kg = models.FloatField(default=1.0)
    pieces = models.IntegerField(default=1)
    cargo_description = models.CharField(max_length=200, default="Parcel")

    is_cod = models.BooleanField(default=False)
    cod_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    declared_value = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    estimated_cost = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    quoted_price = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    current_status = models.CharField(max_length=32, default="BOOKED", db_index=True)
    delivery_attempts = models.IntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    is_rto = models.BooleanField(default=False)

    last_scan_at = models.DateTimeField(default=timezone.now, db_index=True)
    expected_hub_at = models.DateTimeField(null=True, blank=True)
    promised_delivery_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["current_status", "last_scan_at"]),
            models.Index(fields=["assigned_driver", "current_status"]),
        ]


class ScanEvent(models.Model):
    parcel = models.ForeignKey(Parcel, on_delete=models.CASCADE, related_name="scan_events")
    event_type = models.CharField(max_length=32, db_index=True)
    scanned_by = models.ForeignKey(MobileActor, on_delete=models.SET_NULL, null=True, blank=True)
    scanner_role = models.CharField(max_length=32)
    location_hub = models.ForeignKey(Hub, on_delete=models.SET_NULL, null=True, blank=True)
    lat = models.FloatField(null=True, blank=True)
    lng = models.FloatField(null=True, blank=True)
    verification = models.CharField(max_length=32, default="NONE")
    scanned_at = models.DateTimeField(default=timezone.now)
    received_at = models.DateTimeField(default=timezone.now)
    is_offline_sync = models.BooleanField(default=False)
    is_valid = models.BooleanField(default=True)
    note = models.TextField(blank=True, default="")
    device_info = models.CharField(max_length=180, blank=True, default="")
    client_event_id = models.CharField(max_length=80, unique=True, null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["parcel", "received_at"])]


class DeliveryVerification(models.Model):
    provider_message_id = models.CharField(max_length=64, blank=True, default='')
    delivery_status = models.CharField(max_length=24, default='legacy')
    delivery_error = models.CharField(max_length=200, blank=True, default='')
    status_checked_at = models.DateTimeField(null=True, blank=True)
    parcel = models.ForeignKey(Parcel, on_delete=models.CASCADE)
    method = models.CharField(max_length=32)
    code_hash = models.CharField(max_length=128, blank=True, default="")
    handshake_token = models.CharField(max_length=96, unique=True, null=True, blank=True)
    issued_by = models.ForeignKey(MobileActor, on_delete=models.SET_NULL, null=True, blank=True)
    target_phone = models.CharField(max_length=32, blank=True, default="")
    attempts = models.IntegerField(default=0)
    max_attempts = models.IntegerField(default=5)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)


class DeliveryAttempt(models.Model):
    parcel = models.ForeignKey(Parcel, on_delete=models.CASCADE)
    driver = models.ForeignKey(MobileActor, on_delete=models.SET_NULL, null=True, blank=True)
    attempt_number = models.IntegerField()
    outcome = models.CharField(max_length=32)
    reason_code = models.CharField(max_length=40, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    reattempt_date = models.DateTimeField(null=True, blank=True)
    photo_key = models.CharField(max_length=255, blank=True, default="")
    lat = models.FloatField(null=True, blank=True)
    lng = models.FloatField(null=True, blank=True)
    attempted_at = models.DateTimeField(default=timezone.now)


class EPOD(models.Model):
    workspace_document = models.OneToOneField("workspace.Document", on_delete=models.SET_NULL, null=True, blank=True)
    parcel = models.OneToOneField(Parcel, on_delete=models.CASCADE, related_name="epod")
    scan_event = models.ForeignKey(ScanEvent, on_delete=models.PROTECT)
    verification_method = models.CharField(max_length=32)
    receiver_name = models.CharField(max_length=120)
    receiver_phone = models.CharField(max_length=32, blank=True, default="")
    signature_key = models.CharField(max_length=255, blank=True, default="")
    photo_key = models.CharField(max_length=255, blank=True, default="")
    cod_collected = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    pod_hash = models.CharField(max_length=64)
    delivered_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(default=timezone.now)


class LabelReprintLog(models.Model):
    parcel = models.ForeignKey(Parcel, on_delete=models.CASCADE)
    actor = models.ForeignKey(MobileActor, on_delete=models.SET_NULL, null=True, blank=True)
    format = models.CharField(max_length=16)
    reason = models.CharField(max_length=180, default="Standard print")
    printed_at = models.DateTimeField(default=timezone.now)


class Manifest(models.Model):
    manifest_code = models.CharField(max_length=32, unique=True, db_index=True)
    manifest_type = models.CharField(max_length=24, default="LINEHAUL")
    origin_hub = models.ForeignKey(Hub, on_delete=models.PROTECT, related_name="manifests_out")
    dest_hub = models.ForeignKey(Hub, on_delete=models.PROTECT, related_name="manifests_in")
    driver = models.ForeignKey(MobileActor, on_delete=models.SET_NULL, null=True, blank=True)
    transport_out = models.OneToOneField("logistics.TransportOut", on_delete=models.SET_NULL, null=True, blank=True)
    vehicle_number = models.CharField(max_length=32, blank=True, default="")
    status = models.CharField(max_length=24, default="OPEN", db_index=True)
    dispatched_at = models.DateTimeField(null=True, blank=True)
    arrived_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(MobileActor, on_delete=models.SET_NULL, null=True, blank=True, related_name="created_manifests")
    created_at = models.DateTimeField(default=timezone.now)


class ConsolidationBag(models.Model):
    bag_code = models.CharField(max_length=32, unique=True, db_index=True)
    bag_type = models.CharField(max_length=16, default="BAG")
    manifest = models.ForeignKey(Manifest, on_delete=models.SET_NULL, null=True, blank=True)
    origin_hub = models.ForeignKey(Hub, on_delete=models.PROTECT, related_name="bags_out")
    dest_hub = models.ForeignKey(Hub, on_delete=models.PROTECT, related_name="bags_in")
    seal_number = models.CharField(max_length=32, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)


class ManifestItem(models.Model):
    manifest = models.ForeignKey(Manifest, on_delete=models.CASCADE, related_name="items")
    parcel = models.ForeignKey(Parcel, on_delete=models.CASCADE)
    bag = models.ForeignKey(ConsolidationBag, on_delete=models.SET_NULL, null=True, blank=True)
    expected_in = models.BooleanField(default=True)
    scanned_out_at = models.DateTimeField(null=True, blank=True)
    scanned_in_at = models.DateTimeField(null=True, blank=True)
    mismatch_status = models.CharField(max_length=24, default="OK")

    class Meta:
        unique_together = [("manifest", "parcel")]


class ExceptionTicket(models.Model):
    workspace_incident = models.OneToOneField("workspace.Incident", on_delete=models.SET_NULL, null=True, blank=True)
    ticket_code = models.CharField(max_length=32, unique=True, db_index=True)
    parcel = models.ForeignKey(Parcel, on_delete=models.CASCADE)
    hub = models.ForeignKey(Hub, on_delete=models.SET_NULL, null=True, blank=True)
    exception_type = models.CharField(max_length=32, db_index=True)
    severity = models.CharField(max_length=16, default="MEDIUM")
    status = models.CharField(max_length=24, default="OPEN", db_index=True)
    owner = models.ForeignKey(MobileActor, on_delete=models.SET_NULL, null=True, blank=True, related_name="owned_exceptions")
    reported_by = models.ForeignKey(MobileActor, on_delete=models.SET_NULL, null=True, blank=True, related_name="reported_exceptions")
    title = models.CharField(max_length=180)
    description = models.TextField(blank=True, default="")
    sla_due_at = models.DateTimeField()
    escalated = models.BooleanField(default=False)
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)


class ExceptionNote(models.Model):
    exception = models.ForeignKey(ExceptionTicket, on_delete=models.CASCADE, related_name="notes")
    author = models.ForeignKey(MobileActor, on_delete=models.SET_NULL, null=True, blank=True)
    is_customer_visible = models.BooleanField(default=False)
    body = models.TextField()
    created_at = models.DateTimeField(default=timezone.now)


class Claim(models.Model):
    claim_code = models.CharField(max_length=32, unique=True, db_index=True)
    exception = models.ForeignKey(ExceptionTicket, on_delete=models.CASCADE)
    parcel = models.ForeignKey(Parcel, on_delete=models.CASCADE)
    declared_value = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    claimed_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    approved_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    insurance_policy_ref = models.CharField(max_length=64, blank=True, default="")
    status = models.CharField(max_length=24, default="SUBMITTED")
    created_at = models.DateTimeField(default=timezone.now)


class ShipmentCost(models.Model):
    def save(self, *args, **kwargs):
        from django.db import transaction
        with transaction.atomic():
            return super().save(*args, **kwargs)

    workspace_cost = models.OneToOneField("workspace.Cost", on_delete=models.SET_NULL, null=True, blank=True)
    parcel = models.ForeignKey(Parcel, on_delete=models.CASCADE)
    manifest = models.ForeignKey(Manifest, on_delete=models.SET_NULL, null=True, blank=True)
    cost_stage = models.CharField(max_length=16)  # ESTIMATED | ACTUAL
    category = models.CharField(max_length=32)
    amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    vendor_invoice_ref = models.CharField(max_length=64, blank=True, default="")
    notes = models.CharField(max_length=200, blank=True, default="")
    created_by = models.ForeignKey(MobileActor, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)


class CodLedger(models.Model):
    parcel = models.OneToOneField(Parcel, on_delete=models.CASCADE, related_name="cod_ledger")
    driver = models.ForeignKey(MobileActor, on_delete=models.SET_NULL, null=True, blank=True)
    expected_cod = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    collected_cod = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    cod_fee = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    net_merchant_payable = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    collection_status = models.CharField(max_length=24, default="PENDING", db_index=True)
    collected_at = models.DateTimeField(null=True, blank=True)
    reconciled_at = models.DateTimeField(null=True, blank=True)
    remitted_at = models.DateTimeField(null=True, blank=True)
    remittance_ref = models.CharField(max_length=64, blank=True, default="")


class AuditLog(models.Model):
    actor = models.ForeignKey(MobileActor, on_delete=models.SET_NULL, null=True, blank=True)
    actor_role = models.CharField(max_length=32, default="public")
    action = models.CharField(max_length=64, db_index=True)
    entity_type = models.CharField(max_length=32, db_index=True)
    entity_id = models.CharField(max_length=64, db_index=True)
    before_json = models.TextField(blank=True, default="")
    after_json = models.TextField(blank=True, default="")
    ip_address = models.CharField(max_length=64, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now, db_index=True)


class DemoMessage(models.Model):
    channel = models.CharField(max_length=16, default="WHATSAPP")
    recipient_phone = models.CharField(max_length=64, db_index=True)
    recipient_name = models.CharField(max_length=120, blank=True, default="")
    waybill_number = models.CharField(max_length=32, blank=True, default="", db_index=True)
    template_key = models.CharField(max_length=48)
    otp_code = models.CharField(max_length=12, blank=True, default="")
    tracking_url = models.CharField(max_length=255, blank=True, default="")
    body = models.TextField()
    created_at = models.DateTimeField(default=timezone.now, db_index=True)


class IdempotencyRecord(models.Model):
    idem_key = models.CharField(max_length=128, unique=True, db_index=True)
    endpoint = models.CharField(max_length=120)
    status_code = models.IntegerField(default=200)
    response_json = models.TextField()
    created_at = models.DateTimeField(default=timezone.now)
