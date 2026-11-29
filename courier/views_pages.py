"""Mobile-first PWA pages & role-aware /s/{opaque_token} handler inside PravahOS."""

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import render
from pathlib import Path

from courier.models import DeliveryVerification, EPOD, Hub, Parcel, ScanEvent
from courier.notifications import build_tracking_url, resolve_base_url
from courier.security import get_optional_actor
from courier.state_machine import available_actions_for_role, format_customer_message
from courier.views_api import _resolve_parcel, _resolve_public_parcel
from courier.workspace_bridge import can_access
from courier.sms import configuration as sms_configuration


def _ctx(request, actor):
    return {
        "app_name": "PravahOS",
        "sms_mode": sms_configuration()["mode"],
        "page": {'/book':'Courier booking', '/driver':'Driver tasks', '/hub':'Hub operations', '/finance':'Courier COD', '/exceptions':'Delivery exceptions', '/dashboard':'Courier overview', '/mobile-login':'Courier sign in', '/demo':'Demo console'}.get(request.path, 'Courier operations'),
        "courier_path": request.path,
        "demo_mode": getattr(settings, "DEMO_MODE", True),
        "user": actor,
        "lang": actor.preferred_lang if actor else request.GET.get("lang", "en"),
        "hubs": Hub.objects.filter(is_active=True).order_by("code"),
        "base_url": resolve_base_url(request),
    }


def mobile_login_page(request):
    actor = get_optional_actor(request)
    ctx = _ctx(request, actor)
    ctx["recent_waybills"] = Parcel.objects.none()
    if actor:
        qs = Parcel.objects.order_by("-created_at")
        ctx["recent_waybills"] = [p for p in qs[:100] if can_access(actor, p)][:6]
    return render(request, "courier/login.html", ctx)


def book_page(request):
    ctx = _ctx(request, get_optional_actor(request))
    ctx['dimensions'] = [('b-length', 'Length', 20), ('b-width', 'Width', 15), ('b-height', 'Height', 10)]
    return render(request, 'courier/book.html', ctx)


def driver_page(request):
    return render(request, "courier/driver.html", _ctx(request, get_optional_actor(request)))


def hub_page(request):
    return render(request, "courier/hub.html", _ctx(request, get_optional_actor(request)))


def exceptions_page(request):
    return render(request, "courier/exceptions.html", _ctx(request, get_optional_actor(request)))


def finance_page(request):
    return render(request, "courier/finance.html", _ctx(request, get_optional_actor(request)))


def dashboard_page(request):
    return render(request, "courier/dashboard.html", _ctx(request, get_optional_actor(request)))


def demo_console_page(request):
    actor = get_optional_actor(request)
    if not settings.DEMO_MODE or not actor or actor.role != 'admin':
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden('Demo console requires a demo administrator.')
    return render(request, "courier/demo_console.html", _ctx(request, get_optional_actor(request)))


def api_docs_page(request):
    html = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>PravahOS API Docs</title>
    <style>body{font-family:system-ui,sans-serif;max-width:760px;margin:24px auto;padding:0 16px}code{background:#f1f5f9;padding:2px 6px;border-radius:4px}</style></head>
    <body><h1>PravahOS Unified REST API (OpenAPI 3.0)</h1><p>Raw OpenAPI schema: <a href="/api/v1/openapi.json">/api/v1/openapi.json</a></p>
    <pre id="out">Loading...</pre><script>fetch('/api/v1/openapi.json').then(r=>r.json()).then(d=>{document.getElementById('out').textContent=JSON.stringify(d,null,2)})</script></body></html>"""
    return HttpResponse(html)


def service_worker(request):
    sw_path = Path(settings.BASE_DIR) / "courier" / "static" / "courier" / "sw.js"
    resp = FileResponse(open(sw_path, "rb"), content_type="application/javascript")
    resp["Service-Worker-Allowed"] = "/"
    return resp


def webmanifest(request):
    mf_path = Path(settings.BASE_DIR) / "courier" / "static" / "courier" / "manifest.webmanifest"
    return FileResponse(open(mf_path, "rb"), content_type="application/manifest+json")


def role_aware_scan_landing(request, opaque_token: str):
    """Opening /s/{token} is strictly read-only; never mutates status."""
    p = _resolve_public_parcel(request, opaque_token)
    if not p:
        raise Http404("Parcel not found")
    actor = get_optional_actor(request)
    epod = EPOD.objects.filter(parcel=p).first()
    lang = request.GET.get("lang") or (actor.preferred_lang if actor else "en")
    evs = ScanEvent.objects.filter(parcel=p, is_valid=True).select_related("location_hub").order_by("-received_at")
    timeline = [
        {
            "event_type": e.event_type,
            "message": format_customer_message(e.event_type, hub_name=e.location_hub.name if e.location_hub else "", receiver_name=epod.receiver_name if epod else p.receiver_name, time_str=e.received_at.strftime("%H:%M"), lang=lang),
            "hub_code": e.location_hub.code if e.location_hub else "",
            "scanner_role": e.scanner_role,
            "verification": e.verification,
            "timestamp": e.received_at.strftime("%Y-%m-%d %H:%M UTC"),
        }
        for e in evs
    ]
    scan_url = build_tracking_url(p.opaque_token, request=request)

    if actor and actor.role in {"driver", "hub_staff", "dispatcher", "admin"} and can_access(actor, p, claim=True):
        ctx = _ctx(request, actor)
        ctx.update({
            "waybill": p,
            "timeline": timeline,
            "actions": available_actions_for_role(p, actor.role),
            "epod": epod,
            "scan_url": scan_url,
            "wrong_driver_warning": bool(actor.role == "driver" and p.assigned_driver_id and p.assigned_driver_id != actor.id),
        })
        return render(request, "courier/scan_action.html", ctx)

    is_own_sender = bool(actor and actor.role == "sender" and p.sender_actor_id == actor.id)
    return render(
        request,
        "courier/tracking.html",
        {
            "app_name": "PravahOS",
            "sms_mode": sms_configuration()["mode"],
            "waybill": p,
            "timeline": timeline,
            "epod": epod,
            "scan_url": scan_url,
            "is_own_sender": is_own_sender,
            "can_download_pod": bool(actor and can_access(actor,p)),
            "user": actor,
            "lang": lang,
        },
    )


def receiver_handshake_page(request, handshake_token: str):
    dv = DeliveryVerification.objects.filter(handshake_token=handshake_token).select_related("parcel").first()
    if not dv:
        raise Http404("Invalid handshake token")
    return render(
        request,
        "courier/handshake.html",
        {
            "app_name": "PravahOS",
            "sms_mode": sms_configuration()["mode"],
            "handshake_token": handshake_token,
            "waybill": dv.parcel,
            "used": dv.used_at is not None,
        },
    )
