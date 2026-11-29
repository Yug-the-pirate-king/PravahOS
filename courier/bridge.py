"""Bidirectional bridge syncing logistics (PravahOS ERP) <-> courier (Mobile PWA & Scan Ops)."""

from decimal import Decimal
from django.utils import timezone

from courier.models import CodLedger, Hub, MobileActor, Parcel, RateCard, ScanEvent, ShipmentCost
from courier.security import generate_opaque_token, hash_password
from logistics.models import Department, User as ErpUser, Waybill as ErpWaybill


_ERP_TO_PARCEL_STATUS = {
    ErpWaybill.Statuses.Created: "BOOKED",
    ErpWaybill.Statuses.Loaded: "BOOKED",
    ErpWaybill.Statuses.Departed: "HUB_OUT",
    ErpWaybill.Statuses.GoodsYardArrived: "HUB_IN",
    ErpWaybill.Statuses.GoodsYardLoaded: "HUB_IN",
    ErpWaybill.Statuses.GoodsYardDeparted: "HUB_OUT",
    ErpWaybill.Statuses.Arrived: "HUB_IN",
    ErpWaybill.Statuses.SignedFor: "DELIVERED",
    ErpWaybill.Statuses.Returned: "RTO_INITIATED",
    ErpWaybill.Statuses.Dropped: "FAILED_DELIVERY",
}


def ensure_hub_for_department(dept: Department) -> Hub:
    existing = Hub.objects.filter(department=dept).first()
    if existing:
        return existing
    base_code = "".join(ch for ch in dept.name.upper() if ch.isalnum())[:6] or f"DEP{dept.id}"
    code = base_code
    idx = 1
    while Hub.objects.filter(code=code).exists():
        code = f"{base_code[:4]}{idx}"
        idx += 1
    return Hub.objects.create(
        code=code,
        name=dept.name,
        city=dept.name,
        zone="WEST",
        department=dept,
    )


def ensure_actor_for_erp_user(erp_user: ErpUser) -> MobileActor:
    existing = MobileActor.objects.filter(logistics_user=erp_user).first()
    if existing:
        return existing
    existing_by_uname = MobileActor.objects.filter(username=erp_user.name).first()
    if existing_by_uname:
        existing_by_uname.logistics_user = erp_user
        existing_by_uname.save(update_fields=["logistics_user"])
        return existing_by_uname

    role = "admin" if erp_user.administrator else ("hub_staff" if (erp_user.department.is_branch or erp_user.department.is_goods_yard) else "dispatcher")
    hub = ensure_hub_for_department(erp_user.department)
    return MobileActor.objects.create(
        username=erp_user.name,
        full_name=erp_user.name,
        phone="+919800000000",
        role=role,
        hub=hub,
        logistics_user=erp_user,
        password_hash=hash_password("demo123"),
    )


def ensure_parcel_for_waybill(wb: ErpWaybill) -> Parcel:
    existing = Parcel.objects.filter(waybill=wb).first()
    if existing:
        return existing
    wb_num = wb.get_full_id
    by_num = Parcel.objects.filter(waybill_number=wb_num).first()
    if by_num:
        by_num.waybill = wb
        by_num.save(update_fields=["waybill"])
        return by_num

    orig_hub = ensure_hub_for_department(wb.src_department)
    dest_hub = ensure_hub_for_department(wb.dst_department)
    status = _ERP_TO_PARCEL_STATUS.get(wb.status, "BOOKED")
    parcel = Parcel.objects.create(
        waybill=wb,
        waybill_number=wb_num,
        opaque_token=generate_opaque_token(16),
        sender_name=wb.src_customer_name,
        sender_phone=wb.src_customer_phone,
        sender_address=wb.src_customer_address or wb.src_department.name,
        receiver_name=wb.dst_customer_name,
        receiver_phone=wb.dst_customer_phone,
        receiver_address=wb.dst_customer_address or wb.dst_department.name,
        origin_hub=orig_hub,
        dest_hub=dest_hub,
        current_hub=dest_hub if status in {"HUB_IN", "DELIVERED"} else orig_hub,
        service_type="express",
        weight_kg=max(0.5, float(wb.cargo_weight)),
        chargeable_weight_kg=max(0.5, float(wb.cargo_weight)),
        pieces=wb.cargo_num,
        cargo_description=wb.cargo_name,
        is_cod=wb.cargo_price > 0,
        cod_amount=Decimal(str(wb.cargo_price)),
        quoted_price=Decimal(str(wb.fee)),
        estimated_cost=Decimal(str(round(float(wb.fee) * 0.68, 2))),
        current_status=status,
        delivered_at=wb.sign_for_time,
        last_scan_at=wb.sign_for_time or wb.arrival_time or wb.create_time or timezone.now(),
    )
    ScanEvent.objects.create(
        parcel=parcel,
        event_type="BOOKED",
        scanner_role="hub_staff",
        location_hub=orig_hub,
        scanned_at=wb.create_time or timezone.now(),
        received_at=wb.create_time or timezone.now(),
        note="Synced from PravahOS Waybill",
    )
    if wb.cargo_price > 0:
        CodLedger.objects.get_or_create(
            parcel=parcel,
            defaults={
                "expected_cod": Decimal(str(wb.cargo_price)),
                "cod_fee": Decimal(str(wb.cargo_handling_fee)),
                "net_merchant_payable": Decimal(str(max(0, wb.cargo_price - wb.cargo_handling_fee))),
                "collection_status": "REMITTED_TO_MERCHANT" if wb.cargo_price_status == ErpWaybill.CargoPriceStatuses.Paid else "PENDING",
            },
        )
    return parcel


def sync_erp_waybill_event(wb: ErpWaybill, event_type: str, erp_user: ErpUser | None = None, note: str = "") -> None:
    parcel = ensure_parcel_for_waybill(wb)
    actor = ensure_actor_for_erp_user(erp_user) if erp_user else None
    hub = ensure_hub_for_department(erp_user.department) if erp_user else parcel.current_hub
    now = timezone.now()
    status_map = {
        "PICKED_UP": "PICKED_UP",
        "HUB_IN": "HUB_IN",
        "HUB_OUT": "HUB_OUT",
        "DELIVERED": "DELIVERED",
        "RTO_INITIATED": "RTO_INITIATED",
    }
    ScanEvent.objects.create(
        parcel=parcel,
        event_type=event_type,
        scanned_by=actor,
        scanner_role=actor.role if actor else "hub_staff",
        location_hub=hub,
        verification="ERP_SIGN_FOR" if event_type == "DELIVERED" else "NONE",
        scanned_at=now,
        received_at=now,
        note=note,
    )
    if event_type in status_map:
        parcel.current_status = status_map[event_type]
    parcel.current_hub = hub
    parcel.last_scan_at = now
    if event_type == "DELIVERED":
        parcel.delivered_at = now
    parcel.save()


def calculate_quote(origin_zone: str, dest_zone: str, service_type: str, weight_kg: float, length_cm: float, width_cm: float, height_cm: float, is_cod: bool, cod_amount: float) -> dict:
    rc = RateCard.objects.filter(origin_zone=origin_zone, dest_zone=dest_zone, service_type=service_type, is_active=True).first()
    if rc:
        divisor = rc.volumetric_divisor
        base_rate = float(rc.base_rate)
        per_kg = float(rc.per_kg_rate)
        fuel_pct = float(rc.fuel_surcharge_pct)
        cod_pct = float(rc.cod_fee_pct)
        cod_min = float(rc.cod_min_fee)
        eta_hours = rc.eta_hours
    else:
        divisor, base_rate, per_kg, fuel_pct, cod_pct, cod_min, eta_hours = 5000, 70.0, 40.0, 10.0, 2.0, 25.0, 48
    vol_wt = (length_cm * width_cm * height_cm) / max(divisor, 1)
    chargeable = round(max(weight_kg, vol_wt, 0.5), 2)
    freight = base_rate + max(0.0, chargeable - 0.5) * per_kg
    fuel = freight * (fuel_pct / 100.0)
    cod_fee = max(cod_min, cod_amount * (cod_pct / 100.0)) if (is_cod and cod_amount > 0) else 0.0
    quoted = round(freight + fuel + cod_fee, 2)
    return {
        "chargeable_weight_kg": chargeable,
        "volumetric_weight_kg": round(vol_wt, 2),
        "estimated_cost": round(quoted * 0.68, 2),
        "quoted_price": quoted,
        "cod_fee": round(cod_fee, 2),
        "eta_hours": eta_hours,
    }
