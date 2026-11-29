"""Unified idempotent demo seeder & Reset Demo Data for PravahOS (ERP + Mobile Courier)."""

from datetime import timedelta
from decimal import Decimal
from django.db import transaction
from django.utils import timezone

from courier.bridge import calculate_quote, ensure_parcel_for_waybill
from courier.models import (
    AuditLog,
    Claim,
    CodLedger,
    ConsolidationBag,
    DeliveryAttempt,
    DeliveryVerification,
    DemoMessage,
    EPOD,
    ExceptionNote,
    ExceptionTicket,
    Hub,
    IdempotencyRecord,
    LabelReprintLog,
    Manifest,
    ManifestItem,
    MobileActor,
    Parcel,
    RateCard,
    ScanEvent,
    ShipmentCost,
)
from courier.notifications import build_tracking_url, send_demo_notification
from courier.pdf_engine import compute_pod_hash
from courier.security import generate_opaque_token, hash_otp, hash_password
from logistics.models import Customer, Department, Permission, PermissionGroup, Truck, User as ErpUser, Waybill as ErpWaybill


def _dt_ago(hours: float = 0) -> timezone.datetime:
    return timezone.now() - timedelta(hours=hours)


def ensure_logistics_permissions(admin_user: ErpUser) -> None:
    root_pg, _ = PermissionGroup.objects.get_or_create(name="root", defaults={"print_name": "Root", "father": None})
    perm_specs = [
        ("manage_waybill__search", "Search Waybills"),
        ("manage_waybill__add", "Add Waybill"),
        ("manage_waybill__edit_delete_print", "Edit/Drop/Print Waybill"),
        ("manage_transport_out__search", "Search Dispatches"),
        ("manage_transport_out__add_edit_delete_start", "Manage Dispatches"),
        ("manage_arrival", "Manage Arrivals"),
        ("manage_sign_for", "Manage Sign-For"),
        ("report_table_src_waybill", "Reports"),
        ("manage_department_payment", "Department Payments"),
        ("manage_cargo_price_payment", "COD Payments"),
        ("manage_customer_score", "Customer Score"),
        ("manage_users", "Manage Users"),
    ]
    perms = []
    for pname, plabel in perm_specs:
        p, _ = Permission.objects.get_or_create(name=pname, defaults={"print_name": plabel, "father": root_pg})
        perms.append(p)
    admin_user.permission.add(*perms)


def reset_and_seed_all(request=None) -> dict:
    with transaction.atomic():
        for model in [
            IdempotencyRecord, DemoMessage, AuditLog, CodLedger, ShipmentCost, Claim,
            ExceptionNote, ExceptionTicket, ManifestItem, ConsolidationBag, Manifest,
            LabelReprintLog, EPOD, DeliveryAttempt, DeliveryVerification, ScanEvent,
            Parcel, RateCard, MobileActor, Hub,
        ]:
            model.objects.all().delete()
    return seed_unified_demo(request=request, force=True)


def seed_unified_demo(request=None, force: bool = False) -> dict:
    if not force and Hub.objects.exists() and Parcel.objects.exists():
        first_p = Parcel.objects.order_by("id").first()
        return {"seeded": False, "first_waybill": first_p.waybill_number if first_p else None}

    # 1. Seed classic PravahOS Departments, Users, Trucks if empty
    branch_group, _ = Department.objects.get_or_create(
        name="Regional Hubs",
        defaults={"unit_price": 0, "is_branch_group": True},
    )
    company_dept, _ = Department.objects.get_or_create(
        name="Headquarters",
        defaults={"unit_price": 0, "is_branch_group": False},
    )
    goods_yard, _ = Department.objects.get_or_create(
        name="Goods Yard",
        defaults={"unit_price": 0, "is_branch_group": False},
    )

    dept_specs = [
        ("BOM", "Mumbai Central Hub", "Mumbai", "WEST", 25.0),
        ("PNQ", "Pune Express Hub", "Pune", "WEST", 20.0),
        ("DEL", "Delhi NCR Gateway", "New Delhi", "NORTH", 30.0),
        ("BLR", "Bengaluru South Hub", "Bengaluru", "SOUTH", 28.0),
    ]
    hub_map = {}
    dept_map = {}
    for code, name, city, zone, uprice in dept_specs:
        dept, _ = Department.objects.get_or_create(
            name=name,
            defaults={
                "father_department": branch_group,
                "unit_price": uprice,
                "enable_src": True,
                "enable_dst": True,
                "enable_cargo_price": True,
            },
        )
        dept_map[code] = dept
        hub, _ = Hub.objects.get_or_create(
            code=code,
            defaults={
                "name": name,
                "city": city,
                "zone": zone,
                "department": dept,
                "address": f"{city} Logistics Park",
                "phone": "+91-22-40011000",
            },
        )
        hub_map[code] = hub

    pw_hash = hash_password("demo123")
    erp_admin, _ = ErpUser.objects.get_or_create(
        name="admin",
        defaults={
            "password": pw_hash,
            "department": company_dept,
            "administrator": True,
            "enabled": True,
        },
    )
    ensure_logistics_permissions(erp_admin)

    erp_bom, _ = ErpUser.objects.get_or_create(
        name="hub_bom",
        defaults={"password": pw_hash, "department": dept_map["BOM"], "enabled": True},
    )
    erp_del, _ = ErpUser.objects.get_or_create(
        name="hub_del",
        defaults={"password": pw_hash, "department": dept_map["DEL"], "enabled": True},
    )
    ensure_logistics_permissions(erp_bom)
    ensure_logistics_permissions(erp_del)

    Truck.objects.get_or_create(number_plate="MH014421", defaults={"driver_name": "Raj Kumar", "driver_phone": "+919800000011"})
    Truck.objects.get_or_create(number_plate="DL018812", defaults={"driver_name": "Amit Singh", "driver_phone": "+919800000012"})

    Customer.objects.get_or_create(
        phone="+919800000021",
        defaults={"name": "Meera Retail", "bank_name": "HDFC", "bank_number": "5020001122", "credential_num": "27AABCM1234F1Z5", "is_vip": True},
    )

    # 2. Seed MobileActors
    actor_specs = [
        ("admin", "Aarav Mehta (Admin)", "+919800000001", "admin", hub_map["BOM"], erp_admin, ""),
        ("hub_bom", "Priya Nair (BOM Hub)", "+919800000002", "hub_staff", hub_map["BOM"], erp_bom, ""),
        ("hub_del", "Vikram Joshi (DEL Hub)", "+919800000003", "hub_staff", hub_map["DEL"], erp_del, ""),
        ("dispatcher", "Karan Verma (Dispatcher)", "+919800000004", "dispatcher", hub_map["BOM"], None, ""),
        ("driver_raj", "Raj Kumar (Driver)", "+919800000011", "driver", hub_map["BOM"], None, "MH-01-TR-4421"),
        ("driver_amit", "Amit Singh (Driver)", "+919800000012", "driver", hub_map["DEL"], None, "DL-01-EX-8812"),
        ("sender_meera", "Meera Retail Pvt Ltd", "+919800000021", "sender", hub_map["BOM"], None, ""),
    ]
    actors = {}
    for uname, fname, ph, role, hub_obj, erp_u, veh in actor_specs:
        act, _ = MobileActor.objects.get_or_create(
            username=uname,
            defaults={
                "full_name": fname,
                "phone": ph,
                "role": role,
                "hub": hub_obj,
                "logistics_user": erp_u,
                "password_hash": pw_hash,
                "vehicle_number": veh,
            },
        )
        actors[uname] = act

    # 3. Seed RateCards
    zones = ["WEST", "NORTH", "SOUTH"]
    services = [
        ("standard", 55, 28, 8, 2.0, 25, 72),
        ("express", 85, 42, 10, 2.0, 30, 36),
        ("same_day", 150, 65, 12, 2.5, 40, 12),
        ("freight", 350, 18, 12, 1.5, 50, 96),
    ]
    for oz in zones:
        for dz in zones:
            mult = 1.0 if oz == dz else 1.35
            for svc, base, pkg, fuel, codp, codm, eta in services:
                RateCard.objects.get_or_create(
                    origin_zone=oz,
                    dest_zone=dz,
                    service_type=svc,
                    defaults={
                        "base_rate": Decimal(str(round(base * mult, 2))),
                        "per_kg_rate": Decimal(str(round(pkg * mult, 2))),
                        "fuel_surcharge_pct": Decimal(str(fuel)),
                        "cod_fee_pct": Decimal(str(codp)),
                        "cod_min_fee": Decimal(str(codm)),
                        "eta_hours": eta,
                    },
                )

    def make_parcel(wb_no, orig, dest, cur_hub, drv, rec_name, rec_ph, rec_addr, status, is_cod=False, cod_amt=0.0, weight=2.0, svc="express", hours_ago=1.0):
        q = calculate_quote(orig.zone, dest.zone, svc, weight, 25, 20, 15, is_cod, cod_amt)
        erp_wb = None
        if orig.department and dest.department and orig.department != dest.department:
            erp_wb = ErpWaybill.objects.create(
                src_department=orig.department,
                dst_department=dest.department,
                src_customer_name="Meera Retail",
                src_customer_phone="+919800000021",
                src_customer_address="Lower Parel, Mumbai",
                dst_customer_name=rec_name[:32],
                dst_customer_phone=rec_ph,
                dst_customer_address=rec_addr[:64],
                cargo_name="Electronics",
                cargo_num=1,
                cargo_volume=0.1,
                cargo_weight=weight,
                cargo_price=int(cod_amt) if is_cod else 0,
                cargo_handling_fee=int(q["cod_fee"]),
                fee=max(1, int(q["quoted_price"])),
                fee_type=ErpWaybill.FeeTypes.SignFor if is_cod else ErpWaybill.FeeTypes.Now,
                cargo_price_status=ErpWaybill.CargoPriceStatuses.NotPaid if is_cod else ErpWaybill.CargoPriceStatuses.No,
            )

        if erp_wb:
            p = ensure_parcel_for_waybill(erp_wb)
            p.waybill_number = wb_no
            p.sender_actor = actors["sender_meera"]
            p.assigned_driver = drv
            p.sender_name = "Meera Retail Pvt Ltd"
            p.sender_phone = "+919800000021"
            p.sender_address = "Unit 14, Lower Parel, Mumbai 400013"
            p.receiver_name = rec_name
            p.receiver_phone = rec_ph
            p.receiver_address = rec_addr
            p.current_hub = cur_hub
            p.service_type = svc
            p.weight_kg = weight
            p.chargeable_weight_kg = q["chargeable_weight_kg"]
            p.cargo_description = "Electronics & Apparel"
            p.is_cod = is_cod
            p.cod_amount = Decimal(str(cod_amt))
            p.declared_value = Decimal("4500.00")
            p.estimated_cost = Decimal(str(q["estimated_cost"]))
            p.quoted_price = Decimal(str(q["quoted_price"]))
            p.current_status = status
            p.last_scan_at = _dt_ago(hours_ago)
            p.promised_delivery_at = _dt_ago(-24)
            p.created_at = _dt_ago(hours_ago + 3)
            p.save()
        else:
            p = Parcel.objects.create(
                waybill=None,
                waybill_number=wb_no,
                opaque_token=generate_opaque_token(16),
                sender_actor=actors["sender_meera"],
                assigned_driver=drv,
                sender_name="Meera Retail Pvt Ltd",
                sender_phone="+919800000021",
                sender_address="Unit 14, Lower Parel, Mumbai 400013",
                receiver_name=rec_name,
                receiver_phone=rec_ph,
                receiver_address=rec_addr,
                origin_hub=orig,
                dest_hub=dest,
                current_hub=cur_hub,
                service_type=svc,
                weight_kg=weight,
                chargeable_weight_kg=q["chargeable_weight_kg"],
                cargo_description="Electronics & Apparel",
                is_cod=is_cod,
                cod_amount=Decimal(str(cod_amt)),
                declared_value=Decimal("4500.00"),
                estimated_cost=Decimal(str(q["estimated_cost"])),
                quoted_price=Decimal(str(q["quoted_price"])),
                current_status=status,
                last_scan_at=_dt_ago(hours_ago),
                promised_delivery_at=_dt_ago(-24),
                created_at=_dt_ago(hours_ago + 3),
            )
        ShipmentCost.objects.create(parcel=p, cost_stage="ESTIMATED", category="LINEHAUL", amount=Decimal(str(round(q["estimated_cost"] * 0.65, 2))), created_by=actors["admin"])
        ShipmentCost.objects.create(parcel=p, cost_stage="ESTIMATED", category="LAST_MILE", amount=Decimal(str(round(q["estimated_cost"] * 0.35, 2))), created_by=actors["admin"])
        if is_cod:
            CodLedger.objects.update_or_create(parcel=p, defaults={"driver": drv, "expected_cod": Decimal(str(cod_amt)), "cod_fee": Decimal(str(q["cod_fee"])), "net_merchant_payable": Decimal(str(max(0.0, cod_amt - q["cod_fee"])))})
        return p

    # 1. BOOKED parcel (bridged to ERP Waybill)
    p1 = make_parcel("SW261129-1001", hub_map["BOM"], hub_map["DEL"], hub_map["BOM"], actors["driver_raj"], "Rohan Sharma", "+919811112201", "Flat 402, Saket Enclave, New Delhi", "BOOKED", True, 1450.0, 2.2, "express", 0.5)
    ScanEvent.objects.create(parcel=p1, event_type="BOOKED", scanned_by=actors["sender_meera"], scanner_role="sender", location_hub=hub_map["BOM"], scanned_at=_dt_ago(0.5), received_at=_dt_ago(0.5), note="Booked & synced to PravahOS ERP")
    send_demo_notification(parcel=p1, template_key="BOOKED", recipient_phone=p1.receiver_phone, recipient_name=p1.receiver_name, request=request)

    # 2. OUT_FOR_DELIVERY parcel with live Demo OTP 482910
    p2 = make_parcel("SW261129-1002", hub_map["BOM"], hub_map["BOM"], hub_map["BOM"], actors["driver_raj"], "Ananya Iyer", "+919811112202", "22 Bandra Reclamation, Mumbai", "OUT_FOR_DELIVERY", True, 890.0, 1.2, "express", 1.0)
    for ev_t, h_ago, role, act in [("BOOKED", 8, "sender", actors["sender_meera"]), ("PICKED_UP", 6, "driver", actors["driver_raj"]), ("HUB_IN", 4, "hub_staff", actors["hub_bom"]), ("HUB_OUT", 2, "hub_staff", actors["hub_bom"]), ("OUT_FOR_DELIVERY", 1, "driver", actors["driver_raj"])]:
        ScanEvent.objects.create(parcel=p2, event_type=ev_t, scanned_by=act, scanner_role=role, location_hub=hub_map["BOM"], scanned_at=_dt_ago(h_ago), received_at=_dt_ago(h_ago))
    demo_otp = "482910"
    DeliveryVerification.objects.create(parcel=p2, method="OTP", code_hash=hash_otp(demo_otp, p2.opaque_token), issued_by=actors["driver_raj"], target_phone=p2.receiver_phone, expires_at=_dt_ago(-2))
    send_demo_notification(parcel=p2, template_key="DELIVERY_OTP", recipient_phone=p2.receiver_phone, recipient_name=p2.receiver_name, otp_code=demo_otp, request=request)

    # 3. PICKED_UP parcel ready for Hub In
    p3 = make_parcel("SW261129-1003", hub_map["BOM"], hub_map["BLR"], hub_map["BOM"], actors["driver_raj"], "Siddharth Rao", "+919811112203", "18 Indiranagar, Bengaluru", "PICKED_UP", False, 0.0, 3.5, "express", 1.5)
    ScanEvent.objects.create(parcel=p3, event_type="BOOKED", scanned_by=actors["sender_meera"], scanner_role="sender", location_hub=hub_map["BOM"], scanned_at=_dt_ago(3), received_at=_dt_ago(3))
    ScanEvent.objects.create(parcel=p3, event_type="PICKED_UP", scanned_by=actors["driver_raj"], scanner_role="driver", location_hub=hub_map["BOM"], scanned_at=_dt_ago(1.5), received_at=_dt_ago(1.5))

    # 4. DELIVERED parcel with ePOD + actual costs + COD
    p4 = make_parcel("SW261129-1004", hub_map["BOM"], hub_map["PNQ"], hub_map["PNQ"], actors["driver_raj"], "Kavita Kulkarni", "+919811112204", "9 Koregaon Park, Pune", "DELIVERED", True, 1200.0, 1.8, "express", 5.0)
    p4.delivered_at = _dt_ago(5)
    p4.delivery_attempts = 1
    p4.save()
    evs4 = []
    for ev_t, h_ago, role, act, ver in [("BOOKED", 20, "sender", actors["sender_meera"], "NONE"), ("PICKED_UP", 18, "driver", actors["driver_raj"], "NONE"), ("HUB_IN", 14, "hub_staff", actors["hub_bom"], "NONE"), ("HUB_OUT", 12, "hub_staff", actors["hub_bom"], "NONE"), ("OUT_FOR_DELIVERY", 7, "driver", actors["driver_raj"], "NONE"), ("DELIVERED", 5, "driver", actors["driver_raj"], "OTP")]:
        evs4.append(ScanEvent.objects.create(parcel=p4, event_type=ev_t, scanned_by=act, scanner_role=role, location_hub=hub_map["PNQ"], verification=ver, scanned_at=_dt_ago(h_ago), received_at=_dt_ago(h_ago)))
    epod4 = EPOD.objects.create(parcel=p4, scan_event=evs4[-1], verification_method="OTP", receiver_name="Kavita Kulkarni", receiver_phone=p4.receiver_phone, cod_collected=Decimal("1200.00"), pod_hash="pending", delivered_at=p4.delivered_at)
    epod4.pod_hash = compute_pod_hash(p4, epod4, evs4)
    epod4.save()
    DeliveryAttempt.objects.create(parcel=p4, driver=actors["driver_raj"], attempt_number=1, outcome="DELIVERED", attempted_at=p4.delivered_at)
    ShipmentCost.objects.create(parcel=p4, cost_stage="ACTUAL", category="LINEHAUL", amount=Decimal("95.00"), vendor_invoice_ref="INV-LH-2026-01", created_by=actors["admin"])
    ShipmentCost.objects.create(parcel=p4, cost_stage="ACTUAL", category="LAST_MILE", amount=Decimal("45.00"), created_by=actors["admin"])
    CodLedger.objects.filter(parcel=p4).update(collected_cod=Decimal("1200.00"), collection_status="COLLECTED_BY_DRIVER", collected_at=p4.delivered_at)

    # 5. FAILED_DELIVERY parcel
    p5 = make_parcel("SW261129-1005", hub_map["BOM"], hub_map["DEL"], hub_map["DEL"], actors["driver_amit"], "Nikhil Kapoor", "+919811112205", "55 Connaught Place, New Delhi", "FAILED_DELIVERY", False, 0.0, 1.0, "express", 3.0)
    p5.delivery_attempts = 1
    p5.next_attempt_at = _dt_ago(-20)
    p5.save()
    ScanEvent.objects.create(parcel=p5, event_type="BOOKED", scanned_by=actors["sender_meera"], scanner_role="sender", location_hub=hub_map["BOM"], scanned_at=_dt_ago(24), received_at=_dt_ago(24))
    ScanEvent.objects.create(parcel=p5, event_type="OUT_FOR_DELIVERY", scanned_by=actors["driver_amit"], scanner_role="driver", location_hub=hub_map["DEL"], scanned_at=_dt_ago(5), received_at=_dt_ago(5))
    ScanEvent.objects.create(parcel=p5, event_type="DELIVERY_FAILED", scanned_by=actors["driver_amit"], scanner_role="driver", location_hub=hub_map["DEL"], scanned_at=_dt_ago(3), received_at=_dt_ago(3), note="NOT_HOME: Gate locked")
    DeliveryAttempt.objects.create(parcel=p5, driver=actors["driver_amit"], attempt_number=1, outcome="FAILED", reason_code="NOT_HOME", notes="Customer did not answer", reattempt_date=p5.next_attempt_at)

    # 6. HUB_OUT scan-gap parcel
    p6 = make_parcel("SW261129-1006", hub_map["BOM"], hub_map["BLR"], hub_map["BOM"], None, "Deepak Nair", "+919811112206", "71 MG Road, Bengaluru", "HUB_OUT", False, 0.0, 4.0, "standard", 6.0)
    p6.expected_hub_at = _dt_ago(1.5)
    p6.save()
    ScanEvent.objects.create(parcel=p6, event_type="BOOKED", scanned_by=actors["sender_meera"], scanner_role="sender", location_hub=hub_map["BOM"], scanned_at=_dt_ago(12), received_at=_dt_ago(12))
    ScanEvent.objects.create(parcel=p6, event_type="HUB_IN", scanned_by=actors["hub_bom"], scanner_role="hub_staff", location_hub=hub_map["BOM"], scanned_at=_dt_ago(8), received_at=_dt_ago(8))
    ScanEvent.objects.create(parcel=p6, event_type="HUB_OUT", scanned_by=actors["hub_bom"], scanner_role="hub_staff", location_hub=hub_map["BOM"], scanned_at=_dt_ago(6), received_at=_dt_ago(6))

    # Sync any pre-existing ERP waybills
    for wb in ErpWaybill.objects.all():
        ensure_parcel_for_waybill(wb)

    mf = Manifest.objects.create(manifest_code="MF-BOM-DEL-01", manifest_type="LINEHAUL", origin_hub=hub_map["BOM"], dest_hub=hub_map["DEL"], driver=actors["driver_raj"], vehicle_number="MH-01-TR-4421", status="DISPATCHED", dispatched_at=_dt_ago(2), created_by=actors["dispatcher"])
    bag = ConsolidationBag.objects.create(bag_code="BAG-BOM-001", bag_type="BAG", manifest=mf, origin_hub=hub_map["BOM"], dest_hub=hub_map["DEL"], seal_number="SEAL-9910")
    ManifestItem.objects.create(manifest=mf, parcel=p1, bag=bag, expected_in=True, scanned_out_at=_dt_ago(2))
    ManifestItem.objects.create(manifest=mf, parcel=p6, bag=bag, expected_in=True, scanned_out_at=_dt_ago(6), mismatch_status="MISSING_AT_HUB")

    ex = ExceptionTicket.objects.create(ticket_code="EXC-261129-01", parcel=p5, hub=hub_map["DEL"], exception_type="ADDRESS_ISSUE", severity="HIGH", status="INVESTIGATING", owner=actors["dispatcher"], reported_by=actors["driver_amit"], title="Consignee unavailable at Connaught Place", description="Gate locked; needs reschedule.", sla_due_at=_dt_ago(-4))
    ExceptionNote.objects.create(exception=ex, author=actors["driver_amit"], is_customer_visible=True, body="Reattempt scheduled for tomorrow morning.")
    ExceptionNote.objects.create(exception=ex, author=actors["dispatcher"], is_customer_visible=False, body="Internal: verified address pin with sender.")

    return {
        "seeded": True,
        "hubs": Hub.objects.count(),
        "actors": MobileActor.objects.count(),
        "parcels": Parcel.objects.count(),
        "first_waybill": p1.waybill_number,
        "sample_scan_url": build_tracking_url(p1.opaque_token, request=request),
        "demo_otp_wb": p2.waybill_number,
        "demo_otp": demo_otp,
    }
