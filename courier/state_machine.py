"""Scan-based shipment state machine and strict role enforcement."""

from dataclasses import dataclass
from typing import Optional


STATUS_BOOKED = "BOOKED"
STATUS_PICKED_UP = "PICKED_UP"
STATUS_HUB_IN = "HUB_IN"
STATUS_HUB_OUT = "HUB_OUT"
STATUS_OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
STATUS_DELIVERED = "DELIVERED"
STATUS_FAILED_DELIVERY = "FAILED_DELIVERY"
STATUS_RTO_INITIATED = "RTO_INITIATED"

EVENT_TO_STATUS = {
    "BOOKED": STATUS_BOOKED,
    "PICKED_UP": STATUS_PICKED_UP,
    "HUB_IN": STATUS_HUB_IN,
    "HUB_OUT": STATUS_HUB_OUT,
    "OUT_FOR_DELIVERY": STATUS_OUT_FOR_DELIVERY,
    "DELIVERED": STATUS_DELIVERED,
    "DELIVERY_FAILED": STATUS_FAILED_DELIVERY,
    "RTO_INITIATED": STATUS_RTO_INITIATED,
}

VALID_TRANSITIONS: dict[str, set[str]] = {
    STATUS_BOOKED: {"PICKED_UP", "HUB_IN"},
    STATUS_PICKED_UP: {"HUB_IN", "OUT_FOR_DELIVERY"},
    STATUS_HUB_IN: {"HUB_OUT", "OUT_FOR_DELIVERY"},
    STATUS_HUB_OUT: {"HUB_IN", "OUT_FOR_DELIVERY"},
    STATUS_OUT_FOR_DELIVERY: {"DELIVERED", "DELIVERY_FAILED", "HUB_IN"},
    STATUS_FAILED_DELIVERY: {"OUT_FOR_DELIVERY", "HUB_IN", "RTO_INITIATED"},
    STATUS_RTO_INITIATED: {"HUB_IN", "OUT_FOR_DELIVERY", "DELIVERED"},
    STATUS_DELIVERED: set(),
}

EVENT_ALLOWED_ROLES: dict[str, set[str]] = {
    "PICKED_UP": {"driver"},
    "HUB_IN": {"hub_staff", "dispatcher", "admin"},
    "HUB_OUT": {"hub_staff", "dispatcher", "admin"},
    "OUT_FOR_DELIVERY": {"driver"},
    "DELIVERY_FAILED": {"driver"},
    "DELIVERED": {"driver", "receiver"},
    "RTO_INITIATED": {"hub_staff", "dispatcher", "admin"},
}

VERIFIED_DELIVERY_METHODS = {"OTP", "QR_HANDSHAKE", "RECEIVER_OTP", "EPOD_FALLBACK"}


@dataclass
class TransitionCheck:
    ok: bool
    reason_code: str = "OK"
    message: str = ""
    is_duplicate: bool = False
    is_out_of_order: bool = False


def validate_scan_transition(
    parcel,
    event_type: str,
    actor_role: str,
    verification_method: str = "NONE",
    hub_id: Optional[int] = None,
) -> TransitionCheck:
    if event_type not in EVENT_TO_STATUS:
        return TransitionCheck(False, "INVALID_EVENT", f"Unknown scan event type: {event_type}")

    allowed_roles = EVENT_ALLOWED_ROLES.get(event_type, set())
    if actor_role not in allowed_roles:
        return TransitionCheck(
            False,
            "ROLE_FORBIDDEN",
            f"Role '{actor_role}' is not permitted to record '{event_type}'.",
        )

    if event_type == "DELIVERED" and verification_method not in VERIFIED_DELIVERY_METHODS:
        return TransitionCheck(
            False,
            "VERIFICATION_REQUIRED",
            "Delivered requires verified receiver confirmation (OTP, QR Handshake, or ePOD fallback).",
        )

    target_status = EVENT_TO_STATUS[event_type]
    if parcel.current_status == target_status:
        if event_type != "HUB_IN" or parcel.current_hub_id == hub_id:
            return TransitionCheck(False, "DUPLICATE_SCAN", "Already scanned for this status.", is_duplicate=True)

    if parcel.current_status == STATUS_DELIVERED:
        return TransitionCheck(False, "ALREADY_DELIVERED", "Shipment is already delivered and closed.", is_duplicate=True)

    if event_type not in VALID_TRANSITIONS.get(parcel.current_status, set()):
        return TransitionCheck(
            False,
            "OUT_OF_ORDER",
            f"Invalid transition from {parcel.current_status} to {event_type}. Logged to exception queue.",
            is_out_of_order=True,
        )
    return TransitionCheck(True)


def available_actions_for_role(parcel, role: str) -> list[dict]:
    status = parcel.current_status
    actions: list[dict] = []
    if role == "driver":
        if status == STATUS_BOOKED:
            actions.append({"event_type": "PICKED_UP", "label_en": "Confirm Pickup", "label_hi": "पिकअप की पुष्टि करें", "style": "primary"})
        if status in {STATUS_PICKED_UP, STATUS_HUB_IN, STATUS_HUB_OUT, STATUS_FAILED_DELIVERY, STATUS_RTO_INITIATED}:
            actions.append({"event_type": "OUT_FOR_DELIVERY", "label_en": "Out for Delivery", "label_hi": "डिलीवरी के लिए निकलें", "style": "primary"})
        if status == STATUS_OUT_FOR_DELIVERY:
            actions.append({"event_type": "DELIVERED", "label_en": "Deliver (Verify)", "label_hi": "डिलीवर करें (सत्यापित)", "style": "success"})
            actions.append({"event_type": "DELIVERY_FAILED", "label_en": "Delivery Failed", "label_hi": "डिलीवरी असफल", "style": "danger"})
    elif role in {"hub_staff", "dispatcher", "admin"}:
        if status in {STATUS_BOOKED, STATUS_PICKED_UP, STATUS_HUB_OUT, STATUS_OUT_FOR_DELIVERY, STATUS_FAILED_DELIVERY, STATUS_RTO_INITIATED}:
            actions.append({"event_type": "HUB_IN", "label_en": "Hub In", "label_hi": "हब इन स्कैन", "style": "primary"})
        if status == STATUS_HUB_IN:
            actions.append({"event_type": "HUB_OUT", "label_en": "Hub Out", "label_hi": "हब आउट स्कैन", "style": "secondary"})
        if status == STATUS_FAILED_DELIVERY and not parcel.is_rto:
            actions.append({"event_type": "RTO_INITIATED", "label_en": "Initiate RTO", "label_hi": "वापसी (RTO) शुरू करें", "style": "danger"})
    return actions


def format_customer_message(event_type: str, hub_name: str = "", receiver_name: str = "", time_str: str = "", lang: str = "en") -> str:
    if lang == "hi":
        mapping = {
            "BOOKED": "शिपमेंट बनाया गया",
            "PICKED_UP": "कूरियर को सौंपा गया, रास्ते में है",
            "HUB_IN": f"{hub_name or 'हब'} पर पहुंचा",
            "HUB_OUT": f"{hub_name or 'हब'} से रवाना",
            "OUT_FOR_DELIVERY": "डिलीवरी के लिए निकल चुका है",
            "DELIVERED": f"{receiver_name or 'प्राप्तकर्ता'} द्वारा {time_str} पर प्राप्त किया गया",
            "DELIVERY_FAILED": "डिलीवरी प्रयास असफल",
            "RTO_INITIATED": "मूल स्थान पर वापसी शुरू की गई",
        }
        return mapping.get(event_type, event_type)
    mapping = {
        "BOOKED": "Shipment created",
        "PICKED_UP": "Handed to courier, on the way",
        "HUB_IN": f"Arrived at {hub_name or 'hub'}",
        "HUB_OUT": f"Departed from {hub_name or 'hub'}",
        "OUT_FOR_DELIVERY": "Out for delivery",
        "DELIVERED": f"Received by {receiver_name or 'receiver'} at {time_str}",
        "DELIVERY_FAILED": "Delivery attempt unsuccessful",
        "RTO_INITIATED": "Return to origin initiated",
    }
    return mapping.get(event_type, event_type)
