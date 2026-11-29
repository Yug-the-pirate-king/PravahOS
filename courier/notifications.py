"""Notification templates and Demo Message Inbox (SMS / WhatsApp / Email)."""

import os
from typing import Optional
from django.conf import settings

from courier.events import event_bus
from courier.models import DemoMessage, Parcel


def resolve_base_url(request=None) -> str:
    env_base = os.getenv("BASE_URL", getattr(settings, "BASE_URL", "")).strip()
    if env_base and "127.0.0.1" not in env_base and "localhost" not in env_base:
        return env_base.rstrip("/")
    if request is not None:
        return request.build_absolute_uri("/").rstrip("/")
    return (env_base or "http://127.0.0.1:8000").rstrip("/")


def build_tracking_url(opaque_token: str, request=None) -> str:
    return f"{resolve_base_url(request)}/s/{opaque_token}"


def send_demo_notification(
    *,
    parcel: Parcel,
    template_key: str,
    recipient_phone: str,
    recipient_name: str,
    channel: str = "WHATSAPP",
    otp_code: str = "",
    extra_text: str = "",
    request=None,
) -> DemoMessage:
    if not settings.DEMO_MODE:
        return None
    track_url = build_tracking_url(parcel.opaque_token, request=request)
    templates = {
        "BOOKED": f"Shipment {parcel.waybill_number} created. Track & view QR: {track_url}",
        "PICKED_UP": f"Parcel {parcel.waybill_number} handed to courier, on the way. Track: {track_url}",
        "HUB_IN": f"Parcel {parcel.waybill_number} arrived at hub. {extra_text} Track: {track_url}",
        "HUB_OUT": f"Parcel {parcel.waybill_number} departed hub. {extra_text} Track: {track_url}",
        "OUT_FOR_DELIVERY": f"Out for delivery! Parcel {parcel.waybill_number} is arriving today. Track: {track_url}",
        "DELIVERY_OTP": f"Your delivery OTP for {parcel.waybill_number} is {otp_code}. Share with driver or verify at {track_url}",
        "DELIVERED": f"Delivered! {parcel.waybill_number} received by {extra_text or parcel.receiver_name}. Download POD: {track_url}",
        "DELIVERY_FAILED": f"Delivery attempt unsuccessful for {parcel.waybill_number} ({extra_text}). View/reschedule: {track_url}",
        "EXCEPTION": f"Alert on {parcel.waybill_number}: {extra_text}. Details: {track_url}",
    }
    body = templates.get(template_key, f"Update for {parcel.waybill_number}: {extra_text} {track_url}").strip()
    msg = DemoMessage.objects.create(
        channel=channel,
        recipient_phone=recipient_phone,
        recipient_name=recipient_name,
        waybill_number=parcel.waybill_number,
        template_key=template_key,
        otp_code=otp_code,
        tracking_url=track_url,
        body=body,
    )
    event_bus.publish(
        "demo_message",
        {
            "id": msg.id,
            "channel": channel,
            "recipient_phone": recipient_phone,
            "waybill_number": parcel.waybill_number,
            "template_key": template_key,
            "otp_code": otp_code,
            "tracking_url": track_url,
            "body": body,
        },
        # OTP messages must never enter the public tracking stream.
        opaque_token=None,
    )
    return msg
