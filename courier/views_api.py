"""Unified REST API endpoints (/api/v1/*) for PravahOS Mobile Courier & ERP integration."""

import base64
import hashlib
from functools import wraps
from django.contrib.auth import authenticate, login, logout
from courier.workspace_bridge import actor_for_user, can_access
import csv
from datetime import datetime, timedelta
from decimal import Decimal
from io import BytesIO, StringIO
import json
import mimetypes
import math
import os
import secrets
import socket

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse, StreamingHttpResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST
import openpyxl

from courier.sms import configuration as sms_configuration, send_delivery_otp, check_message, verify_delivery_code, SMSDeliveryError
from workspace.notifications import notify_scan
from courier.barcodes import code128_to_svg, qr_to_svg
from courier.bridge import calculate_quote, ensure_parcel_for_waybill
from courier.events import event_bus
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
from courier.notifications import build_tracking_url, resolve_base_url, send_demo_notification
from courier.pdf_engine import (
    compute_pod_hash,
    generate_bulk_labels_pdf,
    generate_pickup_receipt_pdf,
    generate_pod_pdf,
    generate_thermal_label_pdf,
    generate_tspl_label,
    generate_zpl_label,
)
from courier.security import (
    SESSION_COOKIE_NAME,
    create_access_token,
    generate_opaque_token,
    get_optional_actor,
    hash_otp,
    rate_limiter,
    record_audit,
    verify_media_sig,
    verify_password,
)
from courier.seed import reset_and_seed_all
from courier.state_machine import EVENT_TO_STATUS, available_actions_for_role, format_customer_message, validate_scan_transition
from courier.storage import storage
from logistics.models import Waybill as ErpWaybill


def _json_body(request) -> dict:
    if not request.body:
        return {}
    try:
        body = json.loads(request.body.decode("utf-8"))
        return body if isinstance(body, dict) else {}
    except Exception:
        return {}



def _booking_numbers_error(body):
    try:
        for field, default in [('weight_kg',1),('length_cm',20),('width_cm',15),('height_cm',10)]:
            value = float(body.get(field, default))
            if not math.isfinite(value) or value <= 0 or value > 100000:
                return 'Weight and dimensions must be positive finite values within shipment limits.'
        for field in ['cod_amount','declared_value']:
            value = float(body.get(field, 0))
            if not math.isfinite(value) or value < 0 or value > 99999999:
                return 'COD and declared value must be valid nonnegative INR amounts.'
        if not 1 <= int(body.get('pieces',1)) <= 10000:
            return 'Enter between 1 and 10000 pieces.'
    except (TypeError, ValueError, OverflowError):
        return 'Enter valid numeric shipment details.'
    return None


def _err(detail: str, status: int = 400) -> JsonResponse:
    return JsonResponse({"detail": detail}, status=status)


def _require_actor(request, allowed_roles: tuple[str, ...] | None = None):
    actor = get_optional_actor(request)
    if not actor:
        return None, _err("Authentication required", 401)
    if allowed_roles and actor.role not in allowed_roles and actor.role != "admin":
        return None, _err(f"Role '{actor.role}' forbidden. Required: {', '.join(allowed_roles)}", 403)
    return actor, None


def _resolve_parcel(key: str) -> Parcel | None:
    clean = (key or "").strip()
    if "/s/" in clean:
        clean = clean.rsplit("/s/", 1)[-1].split("?")[0].strip("/")
    p = Parcel.objects.filter(Q(opaque_token=clean) | Q(waybill_number=clean)).select_related("origin_hub", "dest_hub", "current_hub", "assigned_driver").first()
    if p:
        return p
    if clean.isdigit():
        return Parcel.objects.filter(waybill_id=int(clean)).first()
    return None



def _resolve_public_parcel(request, key):
    # Public links must contain the opaque capability, never an enumerable waybill/ID.
    parcel = Parcel.objects.filter(opaque_token=key).first()
    if parcel:
        return parcel
    actor = get_optional_actor(request)
    if actor:
        parcel = _resolve_parcel(key)
        if parcel and can_access(actor, parcel):
            return parcel
    return None


def parcel_access(view):
    @wraps(view)
    def wrapped(request, key, *args, **kwargs):
        actor, err = _require_actor(request)
        if err is not None:
            return err
        parcel = _resolve_parcel(key)
        if not parcel or not can_access(actor, parcel):
            return _err('Parcel not found', 404)
        response=view(request,key,*args,**kwargs)
        if response.get('Content-Type','').startswith('application/pdf'):
            response['Cache-Control']='private, no-store'
        return response
    return wrapped


def _demo_admin(request):
    if not settings.DEMO_MODE:
        return _err('Demo tools disabled', 403)
    _, err = _require_actor(request, ('admin',))
    return err


def _serialize_parcel(p: Parcel, request=None) -> dict:
    return {
        "id": p.id,
        "erp_waybill_id": p.waybill_id,
        "workspace_shipment_id": p.shipment_id,
        "workspace_url": f"/shipments/{p.shipment_id}/" if p.shipment_id else None,
        "waybill_number": p.waybill_number,
        "opaque_token": p.opaque_token,
        "scan_url": build_tracking_url(p.opaque_token, request=request),
        "current_status": p.current_status,
        "service_type": p.service_type,
        "sender_name": p.sender_name,
        "sender_phone": p.sender_phone,
        "sender_address": p.sender_address,
        "receiver_name": p.receiver_name,
        "receiver_phone": p.receiver_phone,
        "receiver_address": p.receiver_address,
        "origin_hub_id": p.origin_hub_id,
        "origin_hub_code": p.origin_hub.code if p.origin_hub else None,
        "dest_hub_id": p.dest_hub_id,
        "dest_hub_code": p.dest_hub.code if p.dest_hub else None,
        "current_hub_id": p.current_hub_id,
        "assigned_driver_id": p.assigned_driver_id,
        "weight_kg": p.weight_kg,
        "chargeable_weight_kg": p.chargeable_weight_kg,
        "pieces": p.pieces,
        "cargo_description": p.cargo_description,
        "is_cod": p.is_cod,
        "cod_amount": float(p.cod_amount),
        "declared_value": float(p.declared_value),
        "estimated_cost": float(p.estimated_cost),
        "quoted_price": float(p.quoted_price),
        "delivery_attempts": p.delivery_attempts,
        "is_rto": p.is_rto,
        "created_at": p.created_at.isoformat(),
        "last_scan_at": p.last_scan_at.isoformat(),
    }


def _actor_dict(a: MobileActor) -> dict:
    return {
        "id": a.id,
        "username": a.username,
        "full_name": a.full_name,
        "phone": a.phone,
        "role": a.role,
        "hub_id": a.hub_id,
        "hub_code": a.hub.code if a.hub else None,
        "hub_name": a.hub.name if a.hub else None,
        "preferred_lang": a.preferred_lang,
        "vehicle_number": a.vehicle_number,
    }


@require_GET
def healthz(request):
    return JsonResponse({"ok": True, "app": "PravahOS Unified TMS", "demo_mode": getattr(settings, "DEMO_MODE", True)})


# =============================================================================
# Auth Endpoints
# =============================================================================

@csrf_exempt
@require_POST
def auth_login(request):
    body = _json_body(request)
    uname = (body.get("username") or "").strip()
    pw = body.get("password") or ""
    ip = request.META.get('REMOTE_ADDR', 'unknown')
    if not rate_limiter.check(f'login:{ip}', 20, 60):
        return _err('Too many login attempts', 429)
    user = authenticate(request, username=uname, password=pw)
    if user:
        actor = actor_for_user(user)
        if actor:
            login(request, user)
    else:
        actor = MobileActor.objects.filter(username=uname, is_active=True).select_related('hub', 'user').first()
        if not actor or (actor.user_id and (not actor.user.is_active or not actor.user.check_password(pw))) or (not actor.user_id and not verify_password(pw, actor.password_hash)):
            return _err('Invalid username or password', 401)
        # Clear a previous workspace identity when deliberately logging into a legacy actor.
        logout(request)
        from courier.workspace_bridge import provision_actor_user
        linked_user = provision_actor_user(actor)
        login(request, linked_user, backend='django.contrib.auth.backends.ModelBackend')
    if not actor:
        return _err('Account disabled', 401)
    token = create_access_token(actor)
    record_audit(actor=actor, action="LOGIN", entity_type="actor", entity_id=str(actor.id))
    resp = JsonResponse({"access_token": token, "token_type": "bearer", "user": _actor_dict(actor)})
    resp.set_cookie(SESSION_COOKIE_NAME, token, httponly=True, secure=request.is_secure(), samesite="Lax", max_age=168 * 3600, path="/")
    return resp


@csrf_exempt
@require_POST
def auth_demo_switch(request):
    if not getattr(settings, "DEMO_MODE", True):
        return _err("Demo switcher disabled", 403)
    logout(request)
    body = _json_body(request)
    actor = MobileActor.objects.filter(username=(body.get("username") or "").strip(),
        username__in=['admin','hub_bom','hub_del','dispatcher','driver_raj','driver_amit','sender_meera'],
        is_active=True).select_related('hub').first()
    if not actor or not verify_password('demo123', actor.password_hash):
        return _err('Demo user not found', 404)
    from courier.workspace_bridge import provision_actor_user
    demo_user = provision_actor_user(actor)
    if not demo_user.is_active:
        return _err('Demo account disabled', 403)
    login(request, demo_user, backend='django.contrib.auth.backends.ModelBackend')
    token = create_access_token(actor)
    resp = JsonResponse({"access_token": token, "token_type": "bearer", "user": _actor_dict(actor)})
    resp.set_cookie(SESSION_COOKIE_NAME, token, httponly=True, secure=request.is_secure(), samesite="Lax", max_age=168 * 3600, path="/")
    return resp


@csrf_exempt
@require_POST
def auth_logout(request):
    logout(request)
    resp = JsonResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE_NAME, path="/")
    return resp


@require_GET
def auth_me(request):
    actor = get_optional_actor(request)
    if not actor:
        return JsonResponse({"authenticated": False, "user": None})
    return JsonResponse({"authenticated": True, "user": _actor_dict(actor)})


@csrf_exempt
@require_POST
def auth_language(request):
    actor, err = _require_actor(request)
    if err:
        return err
    lang = (_json_body(request).get("lang") or "").strip()
    if lang not in {"en", "hi"}:
        return _err("Supported languages: en, hi", 400)
    actor.preferred_lang = lang
    actor.save(update_fields=["preferred_lang"])
    return JsonResponse({"ok": True, "preferred_lang": lang})


# =============================================================================
# Shipments, Quotes, QR/Code128, Thermal Labels & Receipts
# =============================================================================

@require_GET
def list_hubs(request):
    hubs = Hub.objects.filter(is_active=True).order_by("code")
    return JsonResponse([{"id": h.id, "code": h.code, "name": h.name, "city": h.city, "zone": h.zone} for h in hubs], safe=False)


@csrf_exempt
@require_POST
def quote_shipment(request):
    body = _json_body(request)
    error = _booking_numbers_error(body)
    if error:
        return _err(error, 400)
    orig = Hub.objects.filter(id=body.get("origin_hub_id")).first()
    dest = Hub.objects.filter(id=body.get("dest_hub_id")).first()
    if not orig or not dest:
        return _err("Origin or destination hub not found", 404)
    q = calculate_quote(
        orig.zone,
        dest.zone,
        body.get("service_type", "express"),
        float(body.get("weight_kg", 1.0)),
        float(body.get("length_cm", 20.0)),
        float(body.get("width_cm", 15.0)),
        float(body.get("height_cm", 10.0)),
        bool(body.get("is_cod", False)),
        float(body.get("cod_amount", 0.0)),
    )
    return JsonResponse(q)


@csrf_exempt
@require_http_methods(["GET", "POST"])
@transaction.atomic
def shipments_collection(request):
    if request.method == "GET":
        actor, err = _require_actor(request)
        if err:
            return err
        qs = Parcel.objects.select_related("origin_hub", "dest_hub", "assigned_driver").order_by("-created_at")
        if actor.role == "sender":
            qs = qs.filter(Q(sender_actor=actor) | Q(shipment__customer__user_id=actor.user_id)) if actor.user_id else qs.filter(sender_actor=actor)
        elif actor.role == "driver":
            qs = qs.filter(Q(assigned_driver=actor) | Q(assigned_driver__isnull=True, current_status="BOOKED"))
        status_f = request.GET.get("status")
        if status_f:
            qs = qs.filter(current_status=status_f)
        q = (request.GET.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(waybill_number__icontains=q) | Q(receiver_name__icontains=q) | Q(receiver_phone__icontains=q))
        return JsonResponse([_serialize_parcel(p, request) for p in qs[:100]], safe=False)

    # POST: Create booking + bridged logistics.Waybill
    actor, err = _require_actor(request, ("sender", "dispatcher", "hub_staff"))
    if err is not None:
        return err
    body = _json_body(request)
    error = _booking_numbers_error(body)
    if error:
        return _err(error, 400)
    idem = body.get("idempotency_key")
    if idem:
        idem = hashlib.sha256(f"booking:{actor.pk}:{idem}".encode()).hexdigest()
    payload_hash = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    if idem:
        rec = IdempotencyRecord.objects.filter(idem_key=idem).first()
        if rec:
            if rec.endpoint != 'booking:' + payload_hash:
                return _err('This booking key was already used with different details.', 409)
            return HttpResponse(rec.response_json, content_type="application/json", status=rec.status_code)

    orig = Hub.objects.filter(id=body.get("origin_hub_id")).first()
    dest = Hub.objects.filter(id=body.get("dest_hub_id")).first()
    if not orig or not dest:
        return _err("Origin or destination hub not found", 404)

    wt = float(body.get("weight_kg", 1.0))
    l_cm = float(body.get("length_cm", 20.0))
    w_cm = float(body.get("width_cm", 15.0))
    h_cm = float(body.get("height_cm", 10.0))
    is_cod = bool(body.get("is_cod", False))
    cod_amt = float(body.get("cod_amount", 0.0)) if is_cod else 0.0
    svc = body.get("service_type", "express")
    q = calculate_quote(orig.zone, dest.zone, svc, wt, l_cm, w_cm, h_cm, is_cod, cod_amt)

    now = timezone.now()
    seq = Parcel.objects.count() + 1001
    wb_num = f"SW{now.strftime('%y%m%d')}-{seq:04d}"
    while Parcel.objects.filter(waybill_number=wb_num).exists():
        seq += 1
        wb_num = f"SW{now.strftime('%y%m%d')}-{seq:04d}"

    drv = None
    if body.get("assigned_driver_id"):
        drv = MobileActor.objects.filter(id=body["assigned_driver_id"], role="driver").first()
    if not drv:
        drv = MobileActor.objects.filter(role="driver", hub=orig, is_active=True).first()

    sname = (body.get("sender_name") or "").strip()
    sphone = (body.get("sender_phone") or "").strip()
    saddr = (body.get("sender_address") or "").strip()
    rname = (body.get("receiver_name") or "").strip()
    rphone = (body.get("receiver_phone") or "").strip()
    raddr = (body.get("receiver_address") or "").strip()
    if not all([sname, sphone, saddr, rname, rphone, raddr]):
        return _err("Sender and receiver name, phone, and address are required", 400)

    erp_wb = None
    if orig.department and dest.department and orig.department != dest.department and orig.department.enable_src and dest.department.enable_dst:
        erp_wb = ErpWaybill.objects.create(
            src_department=orig.department,
            dst_department=dest.department,
            src_customer_name=sname[:32],
            src_customer_phone=sphone[:16],
            src_customer_address=saddr[:64],
            dst_customer_name=rname[:32],
            dst_customer_phone=rphone[:16],
            dst_customer_address=raddr[:64],
            cargo_name=(body.get("cargo_description") or "Parcel")[:16],
            cargo_num=max(1, int(body.get("pieces", 1))),
            cargo_volume=max(0.01, round((l_cm * w_cm * h_cm) / 1_000_000, 3)),
            cargo_weight=max(0.1, wt),
            cargo_price=int(cod_amt) if is_cod else 0,
            cargo_handling_fee=int(q["cod_fee"]),
            fee=max(1, int(q["quoted_price"])),
            fee_type=ErpWaybill.FeeTypes.SignFor if is_cod else ErpWaybill.FeeTypes.Now,
            cargo_price_status=ErpWaybill.CargoPriceStatuses.NotPaid if is_cod else ErpWaybill.CargoPriceStatuses.No,
        )

    if erp_wb:
        p = ensure_parcel_for_waybill(erp_wb)
        p.waybill_number = wb_num
        p.sender_actor = actor if (actor and actor.role == "sender") else actor
        p.assigned_driver = drv
        p.sender_name = sname
        p.sender_phone = sphone
        p.sender_address = saddr
        p.receiver_name = rname
        p.receiver_phone = rphone
        p.receiver_address = raddr
        p.service_type = svc
        p.weight_kg = wt
        p.length_cm = l_cm
        p.width_cm = w_cm
        p.height_cm = h_cm
        p.chargeable_weight_kg = q["chargeable_weight_kg"]
        p.pieces = max(1, int(body.get("pieces", 1)))
        p.cargo_description = (body.get("cargo_description") or "Parcel").strip()
        p.is_cod = is_cod
        p.cod_amount = Decimal(str(cod_amt))
        p.declared_value = Decimal(str(float(body.get("declared_value", 0.0))))
        p.estimated_cost = Decimal(str(q["estimated_cost"]))
        p.quoted_price = Decimal(str(q["quoted_price"]))
        p.promised_delivery_at = now + timedelta(hours=q["eta_hours"])
        p.last_scan_at = now
        p.save()
    else:
        p = Parcel.objects.create(
            waybill=None,
            waybill_number=wb_num,
            opaque_token=generate_opaque_token(16),
            sender_actor=actor if (actor and actor.role == "sender") else actor,
            assigned_driver=drv,
            sender_name=sname,
            sender_phone=sphone,
            sender_address=saddr,
            receiver_name=rname,
            receiver_phone=rphone,
            receiver_address=raddr,
            origin_hub=orig,
            dest_hub=dest,
            current_hub=orig,
            service_type=svc,
            weight_kg=wt,
            length_cm=l_cm,
            width_cm=w_cm,
            height_cm=h_cm,
            chargeable_weight_kg=q["chargeable_weight_kg"],
            pieces=max(1, int(body.get("pieces", 1))),
            cargo_description=(body.get("cargo_description") or "Parcel").strip(),
            is_cod=is_cod,
            cod_amount=Decimal(str(cod_amt)),
            declared_value=Decimal(str(float(body.get("declared_value", 0.0)))),
            estimated_cost=Decimal(str(q["estimated_cost"])),
            quoted_price=Decimal(str(q["quoted_price"])),
            current_status="BOOKED",
            promised_delivery_at=now + timedelta(hours=q["eta_hours"]),
            last_scan_at=now,
        )
        ScanEvent.objects.create(
            parcel=p,
            event_type="BOOKED",
            scanned_by=actor,
            scanner_role=actor.role if actor else "sender",
            location_hub=orig,
            scanned_at=now,
            received_at=now,
            note="Shipment booked",
        )
    ShipmentCost.objects.create(parcel=p, cost_stage="ESTIMATED", category="LINEHAUL", amount=Decimal(str(round(q["estimated_cost"] * 0.65, 2))))
    ShipmentCost.objects.create(parcel=p, cost_stage="ESTIMATED", category="LAST_MILE", amount=Decimal(str(round(q["estimated_cost"] * 0.35, 2))))
    if p.is_cod:
        CodLedger.objects.update_or_create(parcel=p, defaults={"driver": drv, "expected_cod": p.cod_amount, "cod_fee": Decimal(str(q["cod_fee"])), "net_merchant_payable": max(Decimal("0"), p.cod_amount - Decimal(str(q["cod_fee"])))})

    send_demo_notification(parcel=p, template_key="BOOKED", recipient_phone=p.receiver_phone, recipient_name=p.receiver_name, request=request)
    record_audit(actor=actor, action="BOOK_SHIPMENT", entity_type="parcel", entity_id=p.waybill_number)
    from courier.workspace_bridge import sync_parcel
    sync_parcel(p)
    res_body = _serialize_parcel(p, request)
    if idem:
        IdempotencyRecord.objects.create(idem_key=idem, endpoint="booking:" + payload_hash, status_code=201, response_json=json.dumps(res_body))
    event_bus.publish("shipment_booked", res_body, opaque_token=p.opaque_token)
    return JsonResponse(res_body, status=201)


@require_GET
def shipment_qr_svg(request, key: str):
    p = _resolve_public_parcel(request, key)
    if not p:
        return _err("Waybill not found", 404)
    return HttpResponse(qr_to_svg(build_tracking_url(p.opaque_token, request=request)), content_type="image/svg+xml")


@require_GET
@parcel_access
def shipment_barcode_svg(request, key: str):
    p = _resolve_parcel(key)
    if not p:
        return _err("Waybill not found", 404)
    return HttpResponse(code128_to_svg(p.waybill_number), content_type="image/svg+xml")


@require_GET
@parcel_access
def shipment_label(request, key: str):
    p = _resolve_parcel(key)
    if not p:
        return _err("Waybill not found", 404)
    fmt = request.GET.get("fmt", "pdf").lower()
    reason = request.GET.get("reason", "Standard print")
    actor = get_optional_actor(request)
    scan_url = build_tracking_url(p.opaque_token, request=request)
    fmt_map = {"pdf": "PDF_4X6", "zpl": "ZPL", "tspl": "TSPL"}
    if fmt not in fmt_map:
        return _err("Invalid fmt; use pdf, zpl, or tspl", 400)

    LabelReprintLog.objects.create(parcel=p, actor=actor, format=fmt_map[fmt], reason=reason)
    record_audit(actor=actor, action="PRINT_LABEL", entity_type="parcel", entity_id=p.waybill_number, after_json=json.dumps({"format": fmt_map[fmt], "reason": reason}))

    if fmt == "zpl":
        resp = HttpResponse(generate_zpl_label(p, scan_url), content_type="text/plain")
        resp["Content-Disposition"] = f'attachment; filename="{p.waybill_number}.zpl"'
        return resp
    if fmt == "tspl":
        resp = HttpResponse(generate_tspl_label(p, scan_url), content_type="text/plain")
        resp["Content-Disposition"] = f'attachment; filename="{p.waybill_number}.tspl"'
        return resp
    resp = HttpResponse(generate_thermal_label_pdf(p, scan_url), content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="{p.waybill_number}-4x6.pdf"'
    return resp


@require_GET
@parcel_access
def shipment_receipt(request, key: str):
    p = _resolve_parcel(key)
    if not p:
        return _err("Waybill not found", 404)
    paper = request.GET.get("paper", "A4").upper()
    if paper not in {"A4", "A5"}:
        paper = "A4"
    actor = get_optional_actor(request)
    LabelReprintLog.objects.create(parcel=p, actor=actor, format=f"{paper}_RECEIPT", reason="Pickup receipt")
    pdf_bytes = generate_pickup_receipt_pdf(p, build_tracking_url(p.opaque_token, request=request), paper=paper)
    resp = HttpResponse(pdf_bytes, content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="{p.waybill_number}-receipt-{paper}.pdf"'
    return resp


@require_GET
def bulk_manifest_labels(request, manifest_code: str):
    actor, err = _require_actor(request, ("hub_staff", "dispatcher", "admin"))
    if err:
        return err
    mf = Manifest.objects.filter(manifest_code=manifest_code).first()
    if not mf:
        return _err("Manifest not found", 404)
    items = list(mf.items.select_related("parcel__origin_hub", "parcel__dest_hub"))
    if not items:
        return _err("Manifest has no parcels", 400)
    pdf_bytes = generate_bulk_labels_pdf([(it.parcel, build_tracking_url(it.parcel.opaque_token, request=request)) for it in items])
    record_audit(actor=actor, action="BULK_PRINT_LABELS", entity_type="manifest", entity_id=manifest_code)
    resp = HttpResponse(pdf_bytes, content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="{manifest_code}-labels.pdf"'
    return resp


# =============================================================================
# Scan Flow (/api/v1/scans/*)
# =============================================================================

def _execute_scan(parcel: Parcel, actor: MobileActor, body: dict, request) -> tuple[dict, int]:
    if not can_access(actor, parcel, claim=body.get("event_type") == "PICKED_UP"):
        return {"detail": "Parcel access denied"}, 403
    if parcel.workspace_origin and body.get('event_type') in {'PICKED_UP','HUB_OUT','OUT_FOR_DELIVERY'}:
        from workspace.services import compliance
        if compliance(parcel.shipment):
            return {'detail':'Approve required workspace documents before dispatch.'}, 400
        if parcel.shipment.status == 'cancelled':
            return {'detail':'The workspace shipment is cancelled.'}, 409
    client_event_id = body.get("client_event_id")
    if client_event_id:
        dup = ScanEvent.objects.filter(client_event_id=client_event_id).first()
        if dup and (dup.parcel_id != parcel.pk or dup.scanned_by_id != (actor.pk if actor else None) or not dup.is_valid):
            return {"detail": "Event ID conflicts with a different or rejected action"}, 409
        if dup:
            return {"ok": True, "idempotent_replay": True, "waybill_number": parcel.waybill_number, "current_status": parcel.current_status, "scan_event_id": dup.id}, 200

    event_type = (body.get("event_type") or "").strip()
    now = timezone.now()
    raw_dt = body.get("scanned_at")
    device_ts = parse_datetime(raw_dt) if isinstance(raw_dt, str) else None
    device_ts = device_ts or now
    hub_id = body.get("hub_id") or actor.hub_id or parcel.current_hub_id
    hub_obj = Hub.objects.filter(id=hub_id).first() if hub_id else None

    chk = validate_scan_transition(parcel, event_type, actor.role, verification_method="NONE", hub_id=hub_id)
    if not chk.ok:
        ScanEvent.objects.create(
            parcel=parcel,
            event_type=event_type if event_type in EVENT_TO_STATUS else "UNKNOWN",
            scanned_by=actor,
            scanner_role=actor.role,
            location_hub=hub_obj,
            lat=body.get("lat"),
            lng=body.get("lng"),
            scanned_at=device_ts,
            received_at=now,
            is_offline_sync=bool(body.get("is_offline_sync", False)),
            is_valid=False,
            note=chk.message,
            device_info=(body.get("device_info") or "")[:180],
            client_event_id=client_event_id,
        )
        if chk.is_duplicate:
            last_valid = ScanEvent.objects.filter(parcel=parcel, is_valid=True).order_by("-received_at").first()
            at_hhmm = last_valid.received_at.strftime("%H:%M") if last_valid else "--:--"
            return {"ok": False, "duplicate": True, "reason_code": chk.reason_code, "message": f"Already scanned at {at_hhmm} ({parcel.current_status})", "waybill_number": parcel.waybill_number, "current_status": parcel.current_status}, 200
        if chk.is_out_of_order:
            cnt = ExceptionTicket.objects.count() + 1
            ex = ExceptionTicket.objects.create(
                ticket_code=f"EXC-{now.strftime('%y%m%d')}-{cnt:03d}",
                parcel=parcel,
                hub=hub_obj,
                exception_type="SCAN_MISMATCH",
                severity="MEDIUM",
                status="OPEN",
                reported_by=actor,
                title=f"Out-of-order scan {event_type} on {parcel.waybill_number}",
                description=chk.message,
                sla_due_at=now + timedelta(hours=4),
            )
            return {"ok": False, "exception_created": True, "ticket_code": ex.ticket_code, "reason_code": chk.reason_code, "message": chk.message, "waybill_number": parcel.waybill_number, "current_status": parcel.current_status}, 200
        return {"detail": chk.message}, (403 if chk.reason_code == "ROLE_FORBIDDEN" else 400)

    warnings = []
    mf_code = body.get("manifest_code")
    if mf_code:
        mf = Manifest.objects.filter(manifest_code=mf_code).first()
        if mf:
            mi = ManifestItem.objects.filter(manifest=mf, parcel=parcel).first()
            if not mi:
                warnings.append(f"WRONG_MANIFEST: {parcel.waybill_number} not on {mf.manifest_code}")
                cnt = ExceptionTicket.objects.count() + 1
                ExceptionTicket.objects.create(ticket_code=f"EXC-{now.strftime('%y%m%d')}-{cnt:03d}", parcel=parcel, hub=hub_obj, exception_type="SCAN_MISMATCH", severity="MEDIUM", status="OPEN", reported_by=actor, title=f"Unmanifested scan on {mf.manifest_code}", description=warnings[-1], sla_due_at=now + timedelta(hours=4))
            else:
                if event_type == "HUB_OUT":
                    mi.scanned_out_at = now
                    mi.save(update_fields=["scanned_out_at"])
                elif event_type == "HUB_IN":
                    mi.scanned_in_at = now
                    mi.mismatch_status = "OK"
                    mi.save(update_fields=["scanned_in_at", "mismatch_status"])

    if actor.role == "driver" and parcel.assigned_driver_id and parcel.assigned_driver_id != actor.id:
        warnings.append(f"WRONG_PARCEL_DRIVER: Assigned to driver #{parcel.assigned_driver_id}")

    prev_status = parcel.current_status
    new_status = EVENT_TO_STATUS[event_type]
    ev = ScanEvent.objects.create(
        parcel=parcel,
        event_type=event_type,
        scanned_by=actor,
        scanner_role=actor.role,
        location_hub=hub_obj,
        lat=body.get("lat"),
        lng=body.get("lng"),
        scanned_at=device_ts,
        received_at=now,
        is_offline_sync=bool(body.get("is_offline_sync", False)),
        is_valid=True,
        note=body.get("note", ""),
        device_info=(body.get("device_info") or "")[:180],
        client_event_id=client_event_id,
    )
    parcel.current_status = new_status
    parcel.last_scan_at = now
    if hub_obj:
        parcel.current_hub = hub_obj
    if event_type == "PICKED_UP" and actor.role == "driver":
        parcel.assigned_driver = actor
    if event_type == "HUB_OUT":
        parcel.expected_hub_at = now + timedelta(minutes=getattr(settings, "SCAN_GAP_ALERT_MINUTES", 180))
    if event_type == "HUB_IN":
        parcel.expected_hub_at = None
    parcel.save()

    # Propagate status back to classic PravahOS Waybill if linked
    if parcel.waybill:
        erp_map = {"PICKED_UP": ErpWaybill.Statuses.Departed, "HUB_IN": ErpWaybill.Statuses.Arrived, "HUB_OUT": ErpWaybill.Statuses.GoodsYardDeparted}
        if event_type in erp_map:
            ErpWaybill.objects.filter(id=parcel.waybill_id).update(status=erp_map[event_type])

    hub_name = hub_obj.name if hub_obj else ""
    record_audit(actor=actor, action=f"SCAN_{event_type}", entity_type="parcel", entity_id=parcel.waybill_number, before_json=json.dumps({"status": prev_status}), after_json=json.dumps({"status": new_status, "warnings": warnings}))
    if event_type in {"PICKED_UP", "HUB_IN", "HUB_OUT", "OUT_FOR_DELIVERY"}:
        send_demo_notification(parcel=parcel, template_key=event_type, recipient_phone=parcel.receiver_phone, recipient_name=parcel.receiver_name, extra_text=hub_name, request=request)

    ev_payload = {
        "waybill_number": parcel.waybill_number,
        "opaque_token": parcel.opaque_token,
        "event_type": event_type,
        "previous_status": prev_status,
        "current_status": new_status,
        "scanned_by": actor.username,
        "scanner_role": actor.role,
        "hub_code": hub_obj.code if hub_obj else None,
        "scanned_at": device_ts.isoformat(),
        "received_at": now.isoformat(),
        "is_offline_sync": bool(body.get("is_offline_sync", False)),
        "warnings": warnings,
        "customer_message": format_customer_message(event_type, hub_name=hub_name),
    }
    notify_scan(ev)
    event_bus.publish("scan_recorded", ev_payload, opaque_token=parcel.opaque_token)
    return {"ok": True, "scan_event_id": ev.id, **ev_payload}, 200


@require_GET
def scan_context(request, token: str):
    actor = get_optional_actor(request)
    p = _resolve_parcel(token)
    if not p or not can_access(actor, p, claim=True):
        return _err("Parcel not found", 404)
    actor = get_optional_actor(request)
    role = actor.role if actor else "public"
    return JsonResponse({
        "waybill_number": p.waybill_number,
        "opaque_token": p.opaque_token,
        "current_status": p.current_status,
        "viewer_role": role,
        "actions": available_actions_for_role(p, role) if actor else [],
        "scan_url": build_tracking_url(p.opaque_token, request=request),
    })


@csrf_exempt
@require_POST
@transaction.atomic
def record_scan(request):
    actor, err = _require_actor(request)
    if err:
        return err
    body = _json_body(request)
    p = _resolve_parcel(body.get("waybill_or_token", ""))
    if not p:
        return _err("Parcel not found", 404)
    res, code = _execute_scan(p, actor, body, request)
    return JsonResponse(res, status=code)


@csrf_exempt
@require_POST
@transaction.atomic
def bulk_scan(request):
    actor, err = _require_actor(request, ("hub_staff", "dispatcher", "admin"))
    if err:
        return err
    body = _json_body(request)
    ev_type = body.get("event_type")
    if ev_type not in {"HUB_IN", "HUB_OUT"}:
        return _err("Bulk scan supports HUB_IN or HUB_OUT", 400)
    results = []
    for raw in body.get("codes", []):
        code = str(raw).strip()
        if not code:
            continue
        p = _resolve_parcel(code)
        if not p:
            results.append({"code": code, "ok": False, "message": "Not found"})
            continue
        res, status_code = _execute_scan(p, actor, {"event_type": ev_type, "hub_id": body.get("hub_id"), "manifest_code": body.get("manifest_code"), "note": "Bulk scan"}, request)
        results.append({"code": code, **res})
    return JsonResponse({"total": len(results), "succeeded": sum(1 for r in results if r.get("ok")), "results": results})


# =============================================================================
# Delivery Confirmation, QR Handshake, ePOD Fallback, Failed Delivery & POD PDF
# =============================================================================

def _decode_b64(b64_str: str | None) -> bytes | None:
    if not b64_str:
        return None
    try:
        return base64.b64decode(b64_str.split(",", 1)[-1].strip())
    except Exception:
        return None


@transaction.atomic
def _finalize_delivery(parcel: Parcel, *, actor: MobileActor | None, actor_role: str, verification_method: str, receiver_name: str, cod_collected: float, sig_bytes: bytes | None, photo_bytes: bytes | None, lat=None, lng=None, scanned_at=None, is_offline_sync=False, client_event_id=None, request=None) -> tuple[dict, int]:
    if client_event_id:
        dup = ScanEvent.objects.filter(client_event_id=client_event_id).first()
        if dup and (dup.parcel_id != parcel.pk or dup.scanned_by_id != (actor.pk if actor else None) or not dup.is_valid):
            return {"detail": "Event ID conflicts with a different or rejected action"}, 409
        if dup:
            return {"ok": True, "idempotent_replay": True, "waybill_number": parcel.waybill_number, "current_status": parcel.current_status}, 200

    chk = validate_scan_transition(parcel, "DELIVERED", actor_role, verification_method=verification_method)
    if not chk.ok:
        return {"detail": chk.message}, (409 if chk.is_duplicate else 400)

    now = timezone.now()
    sig_key = storage.save_bytes("signatures", "png", sig_bytes) if sig_bytes else ""
    photo_key = storage.save_bytes("photos", "jpg", photo_bytes) if photo_bytes else ""

    ev = ScanEvent.objects.create(
        parcel=parcel,
        event_type="DELIVERED",
        scanned_by=actor,
        scanner_role=actor_role,
        location_hub=parcel.dest_hub,
        lat=lat,
        lng=lng,
        verification=verification_method,
        scanned_at=scanned_at or now,
        received_at=now,
        is_offline_sync=is_offline_sync,
        is_valid=True,
        note=f"Received by {receiver_name}",
        client_event_id=client_event_id,
    )
    parcel.current_status = "DELIVERED"
    parcel.current_hub = parcel.dest_hub
    parcel.last_scan_at = now
    parcel.delivered_at = now
    parcel.delivery_attempts += 1
    parcel.save()

    if parcel.waybill:
        ErpWaybill.objects.filter(id=parcel.waybill_id).update(
            status=ErpWaybill.Statuses.SignedFor,
            sign_for_time=now,
            sign_for_customer_name=(receiver_name or parcel.receiver_name)[:32],
        )

    valid_evs = list(ScanEvent.objects.filter(parcel=parcel, is_valid=True).order_by("received_at"))
    epod = EPOD.objects.create(
        parcel=parcel,
        scan_event=ev,
        verification_method=verification_method,
        receiver_name=(receiver_name or parcel.receiver_name).strip(),
        receiver_phone=parcel.receiver_phone,
        signature_key=sig_key,
        photo_key=photo_key,
        cod_collected=Decimal(str(cod_collected)),
        pod_hash="pending",
        delivered_at=now,
    )
    epod.pod_hash = compute_pod_hash(parcel, epod, valid_evs)
    epod.save(update_fields=["pod_hash"])

    DeliveryAttempt.objects.create(parcel=parcel, driver=actor if (actor and actor.role == "driver") else parcel.assigned_driver, attempt_number=parcel.delivery_attempts, outcome="DELIVERED", photo_key=photo_key, lat=lat, lng=lng, attempted_at=now)
    if parcel.is_cod:
        CodLedger.objects.filter(parcel=parcel).update(collected_cod=Decimal(str(cod_collected or float(parcel.cod_amount))), collection_status="COLLECTED_BY_DRIVER", collected_at=now)

    send_demo_notification(parcel=parcel, template_key="DELIVERED", recipient_phone=parcel.sender_phone, recipient_name=parcel.sender_name, extra_text=epod.receiver_name, request=request)
    record_audit(actor=actor, action="DELIVERED_VERIFIED", entity_type="parcel", entity_id=parcel.waybill_number, after_json=json.dumps({"verification": verification_method, "pod_hash": epod.pod_hash}))

    payload = {
        "waybill_number": parcel.waybill_number,
        "opaque_token": parcel.opaque_token,
        "current_status": "DELIVERED",
        "verification": verification_method,
        "receiver_name": epod.receiver_name,
        "pod_hash": epod.pod_hash,
        "customer_message": format_customer_message("DELIVERED", receiver_name=epod.receiver_name, time_str=now.strftime("%H:%M")),
    }
    notify_scan(ev)
    event_bus.publish("delivered", payload, opaque_token=parcel.opaque_token)
    return {"ok": True, **payload}, 200


@csrf_exempt
@require_POST
def request_otp(request):
    mode = sms_configuration()['mode']
    if mode == 'unconfigured':
        return JsonResponse({'detail':'SMS is not configured. No text message can be sent until the administrator connects an SMS provider. Use receiver QR confirmation or signature delivery proof.', 'sms_configured':False}, status=503)
    ip = request.META.get('REMOTE_ADDR', 'unknown')
    if not rate_limiter.check(f'otp_req:{ip}',10,60):
        return _err('Too many OTP requests. Please wait a minute.',429)
    body = _json_body(request)
    parcel = _resolve_public_parcel(request,body.get('waybill_or_token',''))
    if not parcel:
        return _err('Waybill not found',404)
    if parcel.current_status != 'OUT_FOR_DELIVERY':
        return _err('A delivery OTP is available only when the parcel is out for delivery. Scanning a booking does not send an OTP.',400)
    actor = get_optional_actor(request)
    now = timezone.now()
    with transaction.atomic():
        Parcel.objects.select_for_update().get(pk=parcel.pk)
        recent = DeliveryVerification.objects.filter(parcel=parcel,method='OTP',used_at__isnull=True,expires_at__gt=now).exclude(delivery_status='failed').order_by('-created_at').first()
        if mode == 'sms' and recent and (now-recent.created_at).total_seconds()<60:
            return JsonResponse({'detail':'An OTP was requested recently. Wait before resending.', 'retry_after':max(1,60-int((now-recent.created_at).total_seconds()))},status=429)
        otp = f'{secrets.randbelow(900000)+100000}'
        ttl = getattr(settings,'OTP_TTL_SECONDS',600)
        verification = DeliveryVerification.objects.create(parcel=parcel,method='OTP',code_hash='' if sms_configuration()['provider']=='twilio_verify' else hash_otp(otp,parcel.opaque_token),issued_by=actor,target_phone=parcel.receiver_phone,expires_at=now+timedelta(seconds=ttl),delivery_status='demo' if mode=='demo' else 'sending')
    if mode == 'demo':
        send_demo_notification(parcel=parcel,template_key='DELIVERY_OTP',recipient_phone=parcel.receiver_phone,recipient_name=parcel.receiver_name,channel='SMS',otp_code=otp,request=request)
        result={'ok':True,'mode':'demo','delivery_status':'demo','detail':'Demo code generated. No SMS was sent to any phone.','waybill_number':parcel.waybill_number,'expires_in_seconds':ttl}
        if actor and can_access(actor,parcel):
            result['demo_otp_hint']=otp
        return JsonResponse(result)
    try:
        sent=send_delivery_otp(parcel,otp,ttl)
    except SMSDeliveryError as exc:
        verification.delivery_status='unknown' if exc.uncertain else 'failed'
        verification.delivery_error=str(exc)[:200]
        if not exc.uncertain:
            verification.expires_at=timezone.now()
        verification.save(update_fields=['delivery_status','delivery_error','expires_at'])
        return JsonResponse({'detail':str(exc),'delivery_status':verification.delivery_status,'retry_after':60},status=502)
    verification.provider_message_id=sent['sid']
    verification.delivery_status=sent['status']
    verification.target_phone=sent['phone']
    verification.save(update_fields=['provider_message_id','delivery_status','target_phone'])
    masked='••••'+sent['phone'][-4:]
    return JsonResponse({'ok':True,'mode':'sms','delivery_status':sent['status'],'receiver_phone':masked,'detail':f'OTP submitted to the SMS service for {masked}. Delivery status: {sent["status"]}.','waybill_number':parcel.waybill_number,'expires_in_seconds':ttl})


@require_GET
def otp_delivery_status(request, key):
    parcel=_resolve_public_parcel(request,key)
    if not parcel:
        return _err('Parcel not found',404)
    verification=DeliveryVerification.objects.filter(parcel=parcel,method='OTP').order_by('-created_at').first()
    if not verification:
        return _err('No OTP has been requested.',404)
    now=timezone.now()
    if verification.provider_message_id.startswith('SM') and verification.delivery_status not in {'delivered','failed','undelivered','canceled'} and (not verification.status_checked_at or (now-verification.status_checked_at).total_seconds()>=10):
        try:
            verification.delivery_status=check_message(verification.provider_message_id)
        except SMSDeliveryError as exc:
            verification.delivery_error=str(exc)[:200]
            if not exc.uncertain:
                verification.delivery_status='failed'
                verification.expires_at=now
        verification.status_checked_at=now
        verification.save(update_fields=['delivery_status','delivery_error','status_checked_at','expires_at'])
    response=JsonResponse({'mode':'demo' if verification.delivery_status=='demo' else 'sms','delivery_status':verification.delivery_status,'detail':verification.delivery_error,'expired':verification.expires_at<=now})
    response['Cache-Control']='no-store'
    return response


@csrf_exempt
@require_POST
@transaction.atomic
def driver_confirm_otp(request):
    actor, err = _require_actor(request, ("driver",))
    if err:
        return err
    if not rate_limiter.check(f"otp_verify:{actor.id}", 15, 60):
        return _err("Too many attempts", 429)
    body = _json_body(request)
    p = _resolve_parcel(body.get("waybill_or_token", ""))
    if not p:
        return _err("Waybill not found", 404)
    if not can_access(actor, p):
        return _err("Parcel is not assigned to this driver", 403)
    Parcel.objects.select_for_update().get(pk=p.pk)
    dv = DeliveryVerification.objects.select_for_update().filter(parcel=p, method="OTP", used_at__isnull=True).order_by("-created_at").first()
    if not dv or dv.expires_at < timezone.now():
        return _err("No active OTP found or OTP expired", 400)
    if dv.attempts >= dv.max_attempts:
        return _err("Maximum OTP attempts exceeded", 429)
    dv.attempts += 1
    try:
        valid = verify_delivery_code(dv, str(body.get("otp_code") or "").strip(), p.opaque_token)
    except SMSDeliveryError as exc:
        dv.save(update_fields=["attempts"])
        return _err(str(exc), 502)
    if not valid:
        dv.save(update_fields=["attempts"])
        return _err("Invalid OTP code", 400)
    dv.used_at = timezone.now()
    dv.save(update_fields=["attempts", "used_at"])

    res, code = _finalize_delivery(
        p,
        actor=actor,
        actor_role="driver",
        verification_method="OTP",
        receiver_name=body.get("receiver_name") or p.receiver_name,
        cod_collected=float(body.get("cod_collected") if body.get("cod_collected") is not None else p.cod_amount),
        sig_bytes=_decode_b64(body.get("signature_base64")),
        photo_bytes=_decode_b64(body.get("photo_base64")),
        lat=body.get("lat"),
        lng=body.get("lng"),
        is_offline_sync=bool(body.get("is_offline_sync", False)),
        client_event_id=body.get("client_event_id"),
        request=request,
    )
    return JsonResponse(res, status=code)


@csrf_exempt
@require_POST
@transaction.atomic
def receiver_confirm_otp(request, opaque_token: str):
    ip = request.META.get("REMOTE_ADDR", "unknown")
    if not rate_limiter.check(f"rec_otp:{ip}:{opaque_token}", 8, 120):
        return _err("Too many OTP attempts", 429)
    p = _resolve_public_parcel(request, opaque_token)
    if not p:
        return _err("Waybill not found", 404)
    body = _json_body(request)
    Parcel.objects.select_for_update().get(pk=p.pk)
    dv = DeliveryVerification.objects.select_for_update().filter(parcel=p, method="OTP", used_at__isnull=True).order_by("-created_at").first()
    if not dv or dv.expires_at < timezone.now():
        return _err("OTP expired or not issued yet", 400)
    if dv.attempts >= dv.max_attempts:
        return _err("Maximum OTP attempts exceeded", 429)
    dv.attempts += 1
    try:
        valid = verify_delivery_code(dv, str(body.get("otp_code") or "").strip(), p.opaque_token)
    except SMSDeliveryError as exc:
        dv.save(update_fields=["attempts"])
        return _err(str(exc), 502)
    if not valid:
        dv.save(update_fields=["attempts"])
        return _err("Incorrect OTP", 400)
    dv.used_at = timezone.now()
    dv.save(update_fields=["attempts", "used_at"])

    res, code = _finalize_delivery(p, actor=None, actor_role="receiver", verification_method="RECEIVER_OTP", receiver_name=body.get("receiver_name") or p.receiver_name, cod_collected=float(p.cod_amount), sig_bytes=None, photo_bytes=None, request=request)
    return JsonResponse(res, status=code)


@csrf_exempt
@require_POST
def issue_handshake_qr(request, key: str):
    actor, err = _require_actor(request, ("driver",))
    if err:
        return err
    p = _resolve_parcel(key)
    if not p:
        return _err("Waybill not found", 404)
    if not can_access(actor, p):
        return _err("Parcel is not assigned to this driver", 403)
    if p.current_status != "OUT_FOR_DELIVERY":
        return _err("Parcel must be OUT_FOR_DELIVERY to issue Handshake QR", 400)
    hs_tok = generate_opaque_token(24)
    ttl = getattr(settings, "HANDSHAKE_TTL_SECONDS", 300)
    DeliveryVerification.objects.create(parcel=p, method="QR_HANDSHAKE", handshake_token=hs_tok, issued_by=actor, target_phone=p.receiver_phone, expires_at=timezone.now() + timedelta(seconds=ttl))
    return JsonResponse({"ok": True, "handshake_token": hs_tok, "handshake_url": f"{resolve_base_url(request)}/handshake/{hs_tok}", "expires_in_seconds": ttl, "waybill_number": p.waybill_number})


@require_GET
def handshake_qr_svg(request, handshake_token: str):
    dv = DeliveryVerification.objects.filter(handshake_token=handshake_token).first()
    if not dv:
        return _err("Handshake token not found", 404)
    return HttpResponse(qr_to_svg(f"{resolve_base_url(request)}/handshake/{handshake_token}"), content_type="image/svg+xml")


@csrf_exempt
@require_POST
@transaction.atomic
def confirm_handshake(request, handshake_token: str):
    dv = DeliveryVerification.objects.filter(handshake_token=handshake_token, method="QR_HANDSHAKE").select_related("parcel").first()
    if not dv:
        return _err("Invalid handshake QR", 404)
    if dv.used_at is not None:
        return _err("Handshake QR already used", 409)
    if dv.expires_at < timezone.now():
        return _err("Handshake QR expired", 410)
    dv.used_at = timezone.now()
    dv.save(update_fields=["used_at"])
    rec_name = request.GET.get("receiver_name") or dv.parcel.receiver_name
    res, code = _finalize_delivery(dv.parcel, actor=None, actor_role="receiver", verification_method="QR_HANDSHAKE", receiver_name=rec_name, cod_collected=float(dv.parcel.cod_amount), sig_bytes=None, photo_bytes=None, request=request)
    return JsonResponse(res, status=code)


@csrf_exempt
@require_POST
@transaction.atomic
def driver_fallback_epod(request):
    actor, err = _require_actor(request, ("driver",))
    if err:
        return err
    body = _json_body(request)
    p = _resolve_parcel(body.get("waybill_or_token", ""))
    if not p:
        return _err("Waybill not found", 404)
    if not can_access(actor, p):
        return _err("Parcel is not assigned to this driver", 403)
    sig_bytes = _decode_b64(body.get("signature_base64"))
    if not sig_bytes:
        return _err("Signature image is required for fallback ePOD", 400)
    res, code = _finalize_delivery(
        p,
        actor=actor,
        actor_role="driver",
        verification_method="EPOD_FALLBACK",
        receiver_name=body.get("receiver_name") or p.receiver_name,
        cod_collected=float(body.get("cod_collected") if body.get("cod_collected") is not None else p.cod_amount),
        sig_bytes=sig_bytes,
        photo_bytes=_decode_b64(body.get("photo_base64")),
        lat=body.get("lat"),
        lng=body.get("lng"),
        is_offline_sync=bool(body.get("is_offline_sync", False)),
        client_event_id=body.get("client_event_id"),
        request=request,
    )
    return JsonResponse(res, status=code)


@csrf_exempt
@require_POST
@transaction.atomic
def driver_failed_delivery(request):
    actor, err = _require_actor(request, ("driver",))
    if err:
        return err
    body = _json_body(request)
    p = _resolve_parcel(body.get("waybill_or_token", ""))
    if not p:
        return _err("Waybill not found", 404)
    if not can_access(actor, p):
        return _err("Parcel is not assigned to this driver", 403)
    cid = body.get("client_event_id")
    if cid:
        previous = ScanEvent.objects.filter(client_event_id=cid).first()
        if previous and (previous.parcel_id != p.pk or previous.scanned_by_id != actor.pk or not previous.is_valid or previous.event_type != 'DELIVERY_FAILED'):
            return _err('Event ID conflicts with a different action', 409)
        if previous:
            return JsonResponse({'ok': True, 'idempotent_replay': True, 'current_status': p.current_status})

    chk = validate_scan_transition(p, "DELIVERY_FAILED", "driver")
    if not chk.ok:
        return _err(chk.message, 400)

    now = timezone.now()
    photo_bytes = _decode_b64(body.get("photo_base64"))
    photo_key = storage.save_bytes("failed_attempts", "jpg", photo_bytes) if photo_bytes else ""
    p.delivery_attempts += 1
    rto = p.delivery_attempts >= getattr(settings, "MAX_DELIVERY_ATTEMPTS", 3)
    reattempt_dt = now + timedelta(hours=max(1, int(body.get("reattempt_hours", 24))))

    reason = body.get("reason_code", "OTHER")
    notes = body.get("notes", "")
    failed_event = ScanEvent.objects.create(parcel=p, event_type="DELIVERY_FAILED", scanned_by=actor, scanner_role="driver", location_hub=p.dest_hub, lat=body.get("lat"), lng=body.get("lng"), received_at=now, is_offline_sync=bool(body.get("is_offline_sync", False)), is_valid=True, note=f"{reason}: {notes}", client_event_id=cid)
    DeliveryAttempt.objects.create(parcel=p, driver=actor, attempt_number=p.delivery_attempts, outcome="FAILED", reason_code=reason, notes=notes, reattempt_date=None if rto else reattempt_dt, photo_key=photo_key, lat=body.get("lat"), lng=body.get("lng"), attempted_at=now)
    if rto:
        p.current_status = "RTO_INITIATED"
        p.is_rto = True
        p.next_attempt_at = None
        ScanEvent.objects.create(parcel=p, event_type="RTO_INITIATED", scanned_by=actor, scanner_role="system", location_hub=p.dest_hub, received_at=now, is_valid=True, note=f"Auto-RTO after {p.delivery_attempts} attempts")
    else:
        p.current_status = "FAILED_DELIVERY"
        p.next_attempt_at = reattempt_dt
    p.last_scan_at = now
    p.save()

    send_demo_notification(parcel=p, template_key="DELIVERY_FAILED", recipient_phone=p.receiver_phone, recipient_name=p.receiver_name, extra_text=reason, request=request)
    record_audit(actor=actor, action="DELIVERY_FAILED", entity_type="parcel", entity_id=p.waybill_number, after_json=json.dumps({"attempts": p.delivery_attempts, "rto": rto}))
    notify_scan(failed_event)
    event_bus.publish("delivery_failed", {"waybill_number": p.waybill_number, "attempts": p.delivery_attempts, "rto_triggered": rto, "current_status": p.current_status}, opaque_token=p.opaque_token)
    return JsonResponse({"ok": True, "waybill_number": p.waybill_number, "current_status": p.current_status, "attempts": p.delivery_attempts, "rto_triggered": rto})


@require_GET
@parcel_access
def download_pod_pdf(request, key: str):
    p = _resolve_parcel(key)
    if not p:
        return _err("Waybill not found", 404)
    epod = EPOD.objects.filter(parcel=p).first()
    if not epod:
        return _err("POD not available until delivered", 404)
    evs = list(ScanEvent.objects.filter(parcel=p, is_valid=True).order_by("received_at"))
    resp = HttpResponse(generate_pod_pdf(p, epod, evs), content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="{p.waybill_number}-POD.pdf"'
    return resp


# =============================================================================
# Public Tracking, SSE Stream & Customer Problem Reporting
# =============================================================================

@require_GET
def public_tracking_json(request, key: str):
    ip = request.META.get("REMOTE_ADDR", "unknown")
    if not rate_limiter.check(f"track:{ip}", 120, 60):
        return _err("Too many requests", 429)
    p = _resolve_public_parcel(request, key)
    if not p:
        return _err("Tracking code not found", 404)
    lang = request.GET.get("lang", "en")
    epod = EPOD.objects.filter(parcel=p).first()
    evs = ScanEvent.objects.filter(parcel=p, is_valid=True).select_related("location_hub").order_by("-received_at")
    timeline = [
        {
            "id": e.id,
            "event_type": e.event_type,
            "message": format_customer_message(e.event_type, hub_name=e.location_hub.name if e.location_hub else "", receiver_name=epod.receiver_name if epod else p.receiver_name, time_str=e.received_at.strftime("%H:%M"), lang=lang),
            "hub_code": e.location_hub.code if e.location_hub else None,
            "scanner_role": e.scanner_role,
            "verification": e.verification,
            "timestamp": e.received_at.isoformat(),
            "is_offline_sync": e.is_offline_sync,
        }
        for e in evs
    ]
    return JsonResponse({
        "waybill_number": p.waybill_number,
        "opaque_token": p.opaque_token,
        "current_status": p.current_status,
        "origin": f"{p.origin_hub.city} ({p.origin_hub.code})",
        "destination": f"{p.dest_hub.city} ({p.dest_hub.code})",
        "is_cod": p.is_cod,
        "cod_amount": float(p.cod_amount),
        "can_confirm_received": p.current_status == "OUT_FOR_DELIVERY",
        "pod_available": epod is not None,
        "pod_hash": epod.pod_hash if epod else None,
        "scan_url": build_tracking_url(p.opaque_token, request=request),
        "timeline": timeline,
    })


@require_GET
def tracking_sse(request, opaque_token: str):
    if not Parcel.objects.filter(opaque_token=opaque_token).exists():
        return _err("Tracking code not found", 404)
    return StreamingHttpResponse(event_bus.stream_token(opaque_token), content_type="text/event-stream")


@csrf_exempt
@require_POST
def report_problem(request, key: str):
    ip = request.META.get("REMOTE_ADDR", "unknown")
    if not rate_limiter.check(f"report:{ip}", 10, 300):
        return _err("Too many reports", 429)
    p = _resolve_public_parcel(request, key)
    if not p:
        return _err("Waybill not found", 404)
    body = _json_body(request)
    desc = (body.get("description") or "").strip()
    if len(desc) < 4:
        return _err("Description must be at least 4 characters", 400)
    cnt = ExceptionTicket.objects.count() + 1
    now = timezone.now()
    ticket = ExceptionTicket.objects.create(
        ticket_code=f"EXC-{now.strftime('%y%m%d')}-{cnt:03d}",
        parcel=p,
        hub=p.current_hub or p.dest_hub,
        exception_type=body.get("issue_type", "DELAYED"),
        severity="MEDIUM",
        status="OPEN",
        title=f"Customer reported {body.get('issue_type', 'DELAYED')} on {p.waybill_number}",
        description=desc,
        sla_due_at=now + timedelta(hours=6),
    )
    send_demo_notification(parcel=p, template_key="EXCEPTION", recipient_phone=p.sender_phone, recipient_name=p.sender_name, extra_text=f"Ticket {ticket.ticket_code}", request=request)
    return JsonResponse({"ok": True, "ticket_code": ticket.ticket_code, "status": ticket.status}, status=201)


# =============================================================================
# Hub Ops, Exceptions, Finance/COD, KPIs & Demo Console
# =============================================================================

@csrf_exempt
@require_http_methods(["GET", "POST"])
def manifests_collection(request):
    if request.method == "GET":
        actor, err = _require_actor(request, ("admin", "dispatcher", "hub_staff", "driver"))
        if err:
            return err
        qs = Manifest.objects.select_related("origin_hub", "dest_hub", "driver").order_by("-created_at")
        if actor.role == "driver":
            qs = qs.filter(driver=actor)
        out = []
        for mf in qs[:50]:
            items = list(mf.items.select_related("parcel"))
            out.append({
                "id": mf.id,
                "manifest_code": mf.manifest_code,
                "manifest_type": mf.manifest_type,
                "origin_hub": mf.origin_hub.code,
                "dest_hub": mf.dest_hub.code,
                "driver_name": mf.driver.full_name if mf.driver else "Unassigned",
                "status": mf.status,
                "parcel_count": len(items),
                "mismatches": sum(1 for i in items if i.mismatch_status != "OK"),
            })
        return JsonResponse(out, safe=False)

    actor, err = _require_actor(request, ("hub_staff", "dispatcher", "admin"))
    if err:
        return err
    body = _json_body(request)
    orig = Hub.objects.filter(id=body.get("origin_hub_id")).first()
    dest = Hub.objects.filter(id=body.get("dest_hub_id")).first()
    if not orig or not dest:
        return _err("Hub not found", 404)
    seq = Manifest.objects.count() + 1
    code = f"MF-{orig.code}-{dest.code}-{seq:02d}"
    mf = Manifest.objects.create(manifest_code=code, manifest_type=body.get("manifest_type", "LINEHAUL"), origin_hub=orig, dest_hub=dest, driver_id=body.get("driver_id"), vehicle_number=body.get("vehicle_number", ""), created_by=actor)
    for wb_no in body.get("waybill_numbers", []):
        p = _resolve_parcel(str(wb_no))
        if p:
            ManifestItem.objects.get_or_create(manifest=mf, parcel=p)
    record_audit(actor=actor, action="CREATE_MANIFEST", entity_type="manifest", entity_id=code)
    return JsonResponse({"ok": True, "id": mf.id, "manifest_code": code}, status=201)


@csrf_exempt
@require_POST
def reconcile_manifest_arrival(request, manifest_code: str):
    actor, err = _require_actor(request, ("hub_staff", "dispatcher", "admin"))
    if err:
        return err
    mf = Manifest.objects.filter(manifest_code=manifest_code).first()
    if not mf:
        return _err("Manifest not found", 404)
    missing = []
    for it in mf.items.select_related("parcel"):
        if not it.scanned_in_at and it.parcel.current_status != "DELIVERED":
            it.mismatch_status = "MISSING_AT_HUB"
            it.save(update_fields=["mismatch_status"])
            missing.append(it.parcel.waybill_number)
    mf.status = "ARRIVED"
    mf.arrived_at = timezone.now()
    mf.save(update_fields=["status", "arrived_at"])
    return JsonResponse({"ok": True, "manifest_code": mf.manifest_code, "missing_waybills": missing, "mismatch_count": len(missing)})


@require_GET
def scan_gap_alerts(request):
    actor, err = _require_actor(request, ("hub_staff", "dispatcher", "admin"))
    if err:
        return err
    mins = int(request.GET.get("threshold_minutes") or getattr(settings, "SCAN_GAP_ALERT_MINUTES", 180))
    now = timezone.now()
    cutoff = now - timedelta(minutes=mins)
    stale = Parcel.objects.exclude(current_status="DELIVERED").filter(last_scan_at__lt=cutoff).select_related("origin_hub", "dest_hub").order_by("last_scan_at")
    alerts = [
        {
            "waybill_number": p.waybill_number,
            "current_status": p.current_status,
            "minutes_since_scan": int((now - p.last_scan_at).total_seconds() // 60),
            "overdue_at_hub": bool(p.expected_hub_at and p.expected_hub_at < now),
            "origin": p.origin_hub.code,
            "dest": p.dest_hub.code,
        }
        for p in stale
    ]
    return JsonResponse({"threshold_minutes": mins, "count": len(alerts), "alerts": alerts})


@csrf_exempt
@require_http_methods(["GET", "POST"])
def exceptions_collection(request):
    actor, err = _require_actor(request, ("admin", "dispatcher", "hub_staff"))
    if err:
        return err
    if request.method == "GET":
        qs = ExceptionTicket.objects.select_related("parcel", "hub").prefetch_related("notes").order_by("-created_at")[:100]
        now = timezone.now()
        items, by_type, by_hub = [], {}, {}
        for ex in qs:
            esc = ex.escalated or (ex.status in {"OPEN", "INVESTIGATING"} and ex.sla_due_at < now)
            h_code = ex.hub.code if ex.hub else "UNASSIGNED"
            if ex.status in {"OPEN", "INVESTIGATING"}:
                by_type[ex.exception_type] = by_type.get(ex.exception_type, 0) + 1
                by_hub[h_code] = by_hub.get(h_code, 0) + 1
            items.append({
                "id": ex.id,
                "ticket_code": ex.ticket_code,
                "waybill_number": ex.parcel.waybill_number,
                "declared_value": float(ex.parcel.declared_value),
                "hub_code": h_code,
                "exception_type": ex.exception_type,
                "severity": ex.severity,
                "status": ex.status,
                "escalated": esc,
                "title": ex.title,
                "notes": [{"body": n.body, "is_customer_visible": n.is_customer_visible} for n in ex.notes.all()],
            })
        return JsonResponse({"items": items, "open_by_type": by_type, "open_by_hub": by_hub})

    body = _json_body(request)
    p = _resolve_parcel(body.get("waybill_number", ""))
    if not p:
        return _err("Waybill not found", 404)
    now = timezone.now()
    code = f"EXC-{now.strftime('%y%m%d')}-{ExceptionTicket.objects.count() + 1:03d}"
    ex = ExceptionTicket.objects.create(ticket_code=code, parcel=p, hub=p.current_hub or p.origin_hub, exception_type=body.get("exception_type", "DELAYED"), severity=body.get("severity", "MEDIUM"), reported_by=actor, title=body.get("title", "Operational exception"), description=body.get("description", ""), sla_due_at=now + timedelta(hours=int(body.get("sla_hours", 8))))
    send_demo_notification(parcel=p, template_key="EXCEPTION", recipient_phone=p.sender_phone, recipient_name=p.sender_name, extra_text=f"{code}: {ex.title}", request=request)
    return JsonResponse({"ok": True, "id": ex.id, "ticket_code": code}, status=201)


@csrf_exempt
@require_http_methods(["PATCH", "POST"])
def exception_update(request, ticket_code: str):
    actor, err = _require_actor(request, ("dispatcher", "hub_staff", "admin"))
    if err:
        return err
    ex = ExceptionTicket.objects.filter(ticket_code=ticket_code).first()
    if not ex:
        return _err("Exception not found", 404)
    body = _json_body(request)
    st = body.get("status")
    if st not in {"OPEN", "INVESTIGATING", "RESOLVED", "CLOSED"}:
        return _err("Invalid status", 400)
    ex.status = st
    if st in {"RESOLVED", "CLOSED"}:
        ex.resolved_at = timezone.now()
    ex.save()
    return JsonResponse({"ok": True, "ticket_code": ticket_code, "status": ex.status})


@csrf_exempt
@require_POST
def create_claim(request):
    actor, err = _require_actor(request)
    if err:
        return err
    body = _json_body(request)
    ex = ExceptionTicket.objects.filter(id=body.get("exception_id")).select_related("parcel").first()
    if not ex or not can_access(actor, ex.parcel):
        return _err("Exception not found", 404)
    code = f"CLM-{timezone.now().strftime('%y%m%d')}-{Claim.objects.count() + 1:03d}"
    clm = Claim.objects.create(claim_code=code, exception=ex, parcel=ex.parcel, declared_value=ex.parcel.declared_value, claimed_amount=Decimal(str(body.get("claimed_amount", 0))), insurance_policy_ref=body.get("insurance_policy_ref", "INS-CARGO-2026"))
    return JsonResponse({"ok": True, "claim_code": code, "declared_value": float(clm.declared_value)}, status=201)


def _pnl_rows() -> list[dict]:
    rows = []
    for p in Parcel.objects.select_related("origin_hub", "dest_hub", "assigned_driver").order_by("-created_at")[:200]:
        costs = list(ShipmentCost.objects.filter(parcel=p))
        est = sum(float(c.amount) for c in costs if c.cost_stage == "ESTIMATED") or float(p.estimated_cost)
        act = sum(float(c.amount) for c in costs if c.cost_stage == "ACTUAL")
        eff = act if act > 0 else est
        rev = float(p.quoted_price)
        margin = round(rev - eff, 2)
        rows.append({
            "waybill_number": p.waybill_number,
            "lane": f"{p.origin_hub.code}->{p.dest_hub.code}",
            "service_type": p.service_type,
            "status": p.current_status,
            "driver": p.assigned_driver.username if p.assigned_driver else "unassigned",
            "revenue": round(rev, 2),
            "estimated_cost": round(est, 2),
            "actual_cost": round(act, 2),
            "margin": margin,
            "margin_pct": round((margin / rev * 100.0), 1) if rev > 0 else 0.0,
            "variance_flag": bool(act > 0 and est > 0 and ((act - est) / est) > 0.15),
        })
    return rows


@require_GET
def finance_pnl(request):
    _, err = _require_actor(request, ("admin", "dispatcher", "hub_staff"))
    if err:
        return err
    rows = _pnl_rows()
    rev = round(sum(r["revenue"] for r in rows), 2)
    cost = round(sum((r["actual_cost"] or r["estimated_cost"]) for r in rows), 2)
    return JsonResponse({"summary": {"total_revenue": rev, "total_cost": cost, "net_margin": round(rev - cost, 2), "variance_alerts": sum(1 for r in rows if r["variance_flag"])}, "waybills": rows})


@csrf_exempt
@require_POST
@transaction.atomic
def allocate_manifest_cost(request):
    actor, err = _require_actor(request, ("admin", "dispatcher"))
    if err:
        return err
    body = _json_body(request)
    mf = Manifest.objects.filter(manifest_code=body.get("manifest_code")).first()
    if not mf:
        return _err("Manifest not found", 404)
    parcels = [i.parcel for i in mf.items.select_related("parcel")]
    if not parcels:
        return _err("Manifest has no parcels", 400)
    from workspace.models import AccountingProfile
    profile = AccountingProfile.objects.first()
    if profile and profile.closed_through and profile.closed_through >= timezone.localdate():
        return _err('The accounting period is closed.', 400)
    try:
        total_cost = Decimal(str(body.get('total_linehaul_cost', 0))).quantize(Decimal('0.01'))
        if not total_cost.is_finite() or total_cost <= 0:
            raise ValueError()
    except (ValueError, ArithmeticError):
        return _err('Enter a positive linehaul cost.', 400)
    existing = list(ShipmentCost.objects.filter(manifest=mf, cost_stage='ACTUAL', category='LINEHAUL'))
    if existing:
        if sum((cost.amount for cost in existing), Decimal(0)) != total_cost:
            return _err('This manifest already has an allocation. Review existing expenses before changing it.', 409)
        return JsonResponse({'ok':True, 'idempotent_replay':True, 'manifest_code':mf.manifest_code,
            'allocations':[{'waybill_number':cost.parcel.waybill_number,'allocated_cost':float(cost.amount)} for cost in existing]})
    total_wt = sum((Decimal(str(max(p.chargeable_weight_kg, 0.5))) for p in parcels), Decimal(0))
    allocs, remaining = [], total_cost
    for index, p in enumerate(parcels):
        share = remaining if index == len(parcels)-1 else (total_cost * Decimal(str(max(p.chargeable_weight_kg, 0.5))) / total_wt).quantize(Decimal('0.01'))
        remaining -= share
        ShipmentCost.objects.create(parcel=p, manifest=mf, cost_stage='ACTUAL', category='LINEHAUL', amount=share,
            notes=f'Allocated from {mf.manifest_code}', created_by=actor)
        allocs.append({'waybill_number':p.waybill_number, 'allocated_cost':float(share)})
    return JsonResponse({'ok':True, 'manifest_code':mf.manifest_code, 'allocations':allocs})


@require_GET
def finance_cod(request):
    actor, err = _require_actor(request, ("admin", "dispatcher", "hub_staff", "driver"))
    if err:
        return err
    qs = CodLedger.objects.select_related("parcel", "driver")
    if actor.role == "driver":
        qs = qs.filter(driver=actor)
    return JsonResponse({
        "items": [
            {
                "waybill_number": c.parcel.waybill_number,
                "driver": c.driver.full_name if c.driver else "Unassigned",
                "expected_cod": float(c.expected_cod),
                "collected_cod": float(c.collected_cod),
                "net_merchant_payable": float(c.net_merchant_payable),
                "collection_status": c.collection_status,
                "remittance_ref": c.remittance_ref,
            }
            for c in qs
        ]
    })


@csrf_exempt
@require_POST
def reconcile_cod(request):
    actor, err = _require_actor(request, ("admin", "hub_staff", "dispatcher"))
    if err:
        return err
    body = _json_body(request)
    p = _resolve_parcel(body.get("waybill_number", ""))
    if not p:
        return _err("Waybill not found", 404)
    cod = CodLedger.objects.filter(parcel=p).first()
    if not cod:
        return _err("No COD ledger entry", 404)
    now = timezone.now()
    action = body.get("action")
    if action == "RECONCILE_HUB":
        cod.collection_status = "RECONCILED_AT_HUB"
        cod.reconciled_at = now
    elif action == "REMIT_MERCHANT":
        cod.collection_status = "REMITTED_TO_MERCHANT"
        cod.remitted_at = now
        cod.remittance_ref = body.get("remittance_ref") or f"UTR-{now.strftime('%y%m%d%H%M')}"
    else:
        return _err("Invalid action", 400)
    cod.save()
    record_audit(actor=actor, action=f"COD_{action}", entity_type="parcel", entity_id=p.waybill_number)
    return JsonResponse({"ok": True, "collection_status": cod.collection_status, "remittance_ref": cod.remittance_ref})


@require_GET
def finance_export(request):
    _, err = _require_actor(request, ("admin", "dispatcher", "hub_staff"))
    if err:
        return err
    rows = _pnl_rows()
    headers = ["waybill_number", "lane", "service_type", "status", "driver", "revenue", "estimated_cost", "actual_cost", "margin", "margin_pct", "variance_flag"]
    if request.GET.get("fmt", "csv") == "xlsx":
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Waybill P&L"
        ws.append(headers)
        for r in rows:
            ws.append([r[h] for h in headers])
        buf = BytesIO()
        wb.save(buf)
        resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        resp["Content-Disposition"] = 'attachment; filename="pravahos-pnl.xlsx"'
        return resp
    sio = StringIO()
    w = csv.DictWriter(sio, fieldnames=headers)
    w.writeheader()
    w.writerows(rows)
    resp = HttpResponse(sio.getvalue(), content_type="text/csv")
    resp["Content-Disposition"] = 'attachment; filename="pravahos-pnl.csv"'
    return resp


@require_GET
def kpi_summary(request):
    _, err = _require_actor(request, ("admin", "dispatcher", "hub_staff"))
    if err:
        return err
    parcels = list(Parcel.objects.all())
    delivered = [p for p in parcels if p.current_status == "DELIVERED"]
    on_time = sum(1 for p in delivered if (not p.promised_delivery_at or not p.delivered_at or p.delivered_at <= p.promised_delivery_at))
    first_ok = sum(1 for p in delivered if p.delivery_attempts <= 1)
    exc_cnt = ExceptionTicket.objects.count()
    act_cost = sum(float(c.amount) for c in ShipmentCost.objects.filter(cost_stage="ACTUAL"))

    scorecard = []
    for drv in MobileActor.objects.filter(role="driver"):
        d_ps = [p for p in parcels if p.assigned_driver_id == drv.id]
        d_del = [p for p in d_ps if p.current_status == "DELIVERED"]
        d_first = sum(1 for p in d_del if p.delivery_attempts <= 1)
        all_s = ScanEvent.objects.filter(scanned_by=drv).count()
        ok_s = ScanEvent.objects.filter(scanned_by=drv, is_valid=True).count()
        scorecard.append({
            "driver_id": drv.id,
            "driver_name": drv.full_name,
            "vehicle": drv.vehicle_number,
            "assigned_count": len(d_ps),
            "delivered_count": len(d_del),
            "first_attempt_pct": round((d_first / len(d_del) * 100.0), 1) if d_del else 100.0,
            "avg_hours_to_deliver": round(sum((p.delivered_at - p.created_at).total_seconds() / 3600.0 for p in d_del if p.delivered_at) / len(d_del), 1) if d_del else 0.0,
            "scan_compliance_pct": round((ok_s / all_s * 100.0), 1) if all_s else 100.0,
        })

    return JsonResponse({
        "total_shipments": len(parcels),
        "delivered_count": len(delivered),
        "on_time_pct": round((on_time / len(delivered) * 100.0), 1) if delivered else 100.0,
        "first_attempt_delivery_pct": round((first_ok / len(delivered) * 100.0), 1) if delivered else 100.0,
        "exception_rate_pct": round((exc_cnt / len(parcels) * 100.0), 1) if parcels else 0.0,
        "cost_per_drop": round(act_cost / len(delivered), 2) if delivered else 0.0,
        "driver_scorecard": scorecard,
    })


@require_GET
def demo_route_plan(request):
    _, err = _require_actor(request, ("admin", "dispatcher", "hub_staff"))
    if err:
        return err
    prio = {"OUT_FOR_DELIVERY": 1, "FAILED_DELIVERY": 2, "BOOKED": 3, "PICKED_UP": 4}
    stops = sorted(Parcel.objects.exclude(current_status="DELIVERED"), key=lambda p: (prio.get(p.current_status, 9), 0 if p.is_cod else 1, p.dest_hub_id))
    return JsonResponse({
        "mode": "DEMO_HEURISTIC",
        "stop_count": len(stops),
        "stops": [{"seq": i, "waybill_number": p.waybill_number, "action": "DELIVER" if p.current_status == "OUT_FOR_DELIVERY" else p.current_status, "receiver_name": p.receiver_name, "address": p.receiver_address} for i, p in enumerate(stops, 1)],
    })


@require_GET
def signed_media(request, file_key: str):
    sig = request.GET.get("sig", "")
    try:
        exp = int(request.GET.get("exp", "0"))
    except ValueError:
        return _err("Invalid expiry", 403)
    if not verify_media_sig(file_key, sig, exp):
        return _err("Invalid or expired signed media URL", 403)
    try:
        data = storage.read_bytes(file_key)
    except FileNotFoundError:
        return _err("Media not found", 404)
    mime, _ = mimetypes.guess_type(file_key)
    return HttpResponse(data, content_type=mime or "application/octet-stream")


@require_GET
def demo_inbox(request):
    err = _demo_admin(request)
    if err is not None:
        return err
    if not getattr(settings, "DEMO_MODE", True):
        return _err("Demo inbox disabled", 403)
    msgs = DemoMessage.objects.order_by("-created_at")[:50]
    return JsonResponse([
        {"id": m.id, "channel": m.channel, "recipient_phone": m.recipient_phone, "waybill_number": m.waybill_number, "template_key": m.template_key, "otp_code": m.otp_code, "tracking_url": m.tracking_url, "body": m.body, "created_at": m.created_at.isoformat()}
        for m in msgs
    ], safe=False)


@require_GET
def demo_live_events(request):
    err = _demo_admin(request)
    if err is not None:
        return err
    return JsonResponse({"events": event_bus.recent_events()})


@require_GET
def demo_events_stream(request):
    err = _demo_admin(request)
    if err is not None:
        return err
    return StreamingHttpResponse(event_bus.stream_global(), content_type="text/event-stream")


@csrf_exempt
@require_POST
def demo_reset(request):
    err = _demo_admin(request)
    if err is not None:
        return err
    return _err('Reset is disabled for integrated workspace data. Use a separate disposable demo database.', 409)


@require_GET
def demo_checklist(request):
    err = _demo_admin(request)
    if err is not None:
        return err
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.3)
        s.connect(("8.8.8.8", 80))
        lan_ip = s.getsockname()[0]
        s.close()
    except Exception:
        lan_ip = "127.0.0.1"
    cfg_base = os.getenv("BASE_URL", getattr(settings, "BASE_URL", "http://127.0.0.1:8000"))
    ps = Parcel.objects.order_by("id")[:6]
    return JsonResponse({
        "demo_mode": getattr(settings, "DEMO_MODE", True),
        "configured_base_url": cfg_base,
        "detected_lan_ip": lan_ip,
        "recommended_phone_url": f"http://{lan_ip}:8000",
        "qr_uses_localhost_warning": ("127.0.0.1" in cfg_base or "localhost" in cfg_base),
        "sample_waybills": [
            {"waybill_number": p.waybill_number, "status": p.current_status, "scan_url": build_tracking_url(p.opaque_token, request=request), "is_cod": p.is_cod, "cod_amount": float(p.cod_amount)}
            for p in ps
        ],
    })


@require_GET
def openapi_spec(request):
    """Lightweight OpenAPI 3.0 spec for PravahOS Unified REST API."""
    spec = {
        "openapi": "3.0.3",
        "info": {"title": "PravahOS Unified TMS API", "version": "1.0.0"},
        "paths": {
            "/api/v1/healthz": {"get": {"summary": "Health check"}},
            "/api/v1/auth/login": {"post": {"summary": "Sign in & get bearer/cookie token"}},
            "/api/v1/shipments": {"get": {"summary": "List parcels"}, "post": {"summary": "Book shipment + ERP Waybill"}},
            "/api/v1/shipments/{key}/label": {"get": {"summary": "4x6 PDF / ZPL / TSPL label"}},
            "/api/v1/shipments/{key}/receipt": {"get": {"summary": "A4/A5 pickup receipt PDF"}},
            "/api/v1/scans/record": {"post": {"summary": "Record scan event (idempotent, offline-sync)"}},
            "/api/v1/scans/bulk": {"post": {"summary": "Bulk Hub In/Out scan"}},
            "/api/v1/delivery/otp/request": {"post": {"summary": "Issue receiver OTP"}},
            "/api/v1/delivery/driver/confirm-otp": {"post": {"summary": "Verify OTP & mark Delivered"}},
            "/api/v1/delivery/handshake/issue/{key}": {"post": {"summary": "Issue single-use QR handshake"}},
            "/api/v1/delivery/{key}/pod.pdf": {"get": {"summary": "Download tamper-evident POD PDF"}},
            "/api/v1/tracking/{key}": {"get": {"summary": "Public tracking timeline JSON"}},
            "/api/v1/hub/manifests": {"get": {"summary": "List manifests"}, "post": {"summary": "Create manifest"}},
            "/api/v1/hub/alerts/scan-gaps": {"get": {"summary": "Scan-gap & overdue hub alerts"}},
            "/api/v1/exceptions": {"get": {"summary": "List exceptions"}, "post": {"summary": "Create exception"}},
            "/api/v1/finance/pnl": {"get": {"summary": "Per-waybill P&L"}},
            "/api/v1/finance/cod": {"get": {"summary": "COD ledger"}},
            "/api/v1/finance/export": {"get": {"summary": "Export CSV/XLSX"}},
            "/api/v1/kpis/summary": {"get": {"summary": "KPIs & Driver Scorecard"}},
        },
    }
    return JsonResponse(spec)
