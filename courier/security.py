"""Security helpers: persistent signed session tokens, RBAC, HMAC media URLs, rate limiter, and ERP session bridge."""

import base64
from collections import defaultdict, deque
import hashlib
import hmac
import json
import secrets
import time
from typing import Optional

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password

from courier.models import AuditLog, MobileActor


SESSION_COOKIE_NAME = "pravah_mobile_token"


def generate_opaque_token(nbytes: int = 16) -> str:
    return secrets.token_urlsafe(nbytes)


def hash_password(password: str) -> str:
    return make_password(password)


def verify_password(password: str, password_hash: str) -> bool:
    return check_password(password, password_hash)


def hash_otp(otp: str, salt: str) -> str:
    secret = settings.SECRET_KEY or "pravahos-dev-secret"
    return hashlib.sha256(f"{salt}:{otp}:{secret}".encode("utf-8")).hexdigest()


def _b64u_enc(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64u_dec(s: str) -> bytes:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)


def create_access_token(actor: MobileActor, ttl_hours: int = 168) -> str:
    now = int(time.time())
    header = _b64u_enc(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
    payload = _b64u_enc(
        json.dumps({
            "sub": str(actor.id),
            "username": actor.username,
            "role": actor.role,
            "iat": now,
            "exp": now + ttl_hours * 3600,
        }).encode("utf-8")
    )
    msg = f"{header}.{payload}".encode("utf-8")
    secret = (settings.SECRET_KEY or "pravahos-dev-secret").encode("utf-8")
    sig = _b64u_enc(hmac.new(secret, msg, hashlib.sha256).digest())
    return f"{header}.{payload}.{sig}"


def decode_access_token(token: str) -> Optional[dict]:
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        header, payload, sig = parts
        msg = f"{header}.{payload}".encode("utf-8")
        secret = (settings.SECRET_KEY or "pravahos-dev-secret").encode("utf-8")
        expected = _b64u_enc(hmac.new(secret, msg, hashlib.sha256).digest())
        if not hmac.compare_digest(expected, sig):
            return None
        data = json.loads(_b64u_dec(payload).decode("utf-8"))
        if int(data.get("exp", 0)) < int(time.time()):
            return None
        return data
    except Exception:
        return None


def get_optional_actor(request) -> Optional[MobileActor]:
    # A workspace session takes priority over any stale mobile cookie.
    user = getattr(request, 'user', None)
    if user is not None and user.is_authenticated:
        from courier.workspace_bridge import actor_for_user
        return actor_for_user(user)
    raw_token = None
    auth_hdr = request.META.get("HTTP_AUTHORIZATION", "")
    if auth_hdr.lower().startswith("bearer "):
        raw_token = auth_hdr.split(" ", 1)[1].strip()
    elif SESSION_COOKIE_NAME in request.COOKIES:
        raw_token = request.COOKIES.get(SESSION_COOKIE_NAME)

    if raw_token:
        payload = decode_access_token(raw_token)
        if payload and payload.get("sub"):
            actor = MobileActor.objects.filter(id=int(payload["sub"]), is_active=True).select_related("hub").first()
            if actor and (not actor.user_id or actor.user.is_active):
                if actor.user_id and actor.role == "admin" and not actor.user.is_staff:
                    return None
                return actor

    # Bridge: if user is signed into classic PravahOS ERP (/tms/login), resolve/provision MobileActor
    erp_sess = request.session.get("user") if hasattr(request, "session") else None
    if erp_sess and erp_sess.get("id"):
        from courier.bridge import ensure_actor_for_erp_user
        from logistics.models import User as ErpUser
        erp_user = ErpUser.objects.filter(id=erp_sess["id"], enabled=True).select_related("department").first()
        if erp_user:
            return ensure_actor_for_erp_user(erp_user)
    return None


def sign_media_key(key: str, ttl_seconds: int = 900) -> tuple[str, int]:
    exp = int(time.time()) + ttl_seconds
    secret = (settings.SECRET_KEY or "pravahos-dev-secret").encode("utf-8")
    sig = hmac.new(secret, f"{key}:{exp}".encode("utf-8"), hashlib.sha256).hexdigest()
    return sig, exp


def verify_media_sig(key: str, sig: str, exp: int) -> bool:
    if exp < int(time.time()):
        return False
    secret = (settings.SECRET_KEY or "pravahos-dev-secret").encode("utf-8")
    expected = hmac.new(secret, f"{key}:{exp}".encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)


class SlidingWindowRateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, limit: int, window_seconds: int) -> bool:
        now = time.time()
        bucket = self._hits[key]
        cutoff = now - window_seconds
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            return False
        bucket.append(now)
        return True

    def clear(self) -> None:
        self._hits.clear()


rate_limiter = SlidingWindowRateLimiter()


def record_audit(
    *,
    actor: Optional[MobileActor],
    action: str,
    entity_type: str,
    entity_id: str,
    before_json: str = "",
    after_json: str = "",
    ip_address: str = "",
) -> AuditLog:
    return AuditLog.objects.create(
        actor=actor,
        actor_role=actor.role if actor else "public",
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id),
        before_json=before_json,
        after_json=after_json,
        ip_address=ip_address,
    )
