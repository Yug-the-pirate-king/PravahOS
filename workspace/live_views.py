"""Database-backed live feed supporting WSGI, ASGI, replay and separate worker processes."""
import asyncio
import json
import time
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django.core.handlers.asgi import ASGIRequest
from django.db.models import Exists, OuterRef, Max
from django.http import JsonResponse, StreamingHttpResponse
from django.views.decorators.http import require_GET, require_POST
from workspace.models import ExchangeEvent, OperationsNotification, NotificationRead

POLL_SECONDS = 0.5
STREAM_SECONDS = 55


def _permission(request):
    if not request.user.is_authenticated:
        return JsonResponse({'detail':'Authentication required'}, status=401)
    if not request.user.is_active or not request.user.is_staff:
        return JsonResponse({'detail':'Operations access required'}, status=403)
    return None


def _notices(user_id):
    return OperationsNotification.objects.select_related('event__shipment', 'scan__scanned_by').annotate(
        is_read=Exists(NotificationRead.objects.filter(notification_id=OuterRef('pk'), user_id=user_id)))


def _serialize(notice):
    return {'id':notice.pk, 'event_id':notice.event_id, 'shipment_id':notice.event.shipment_id,
        'reference':notice.event.shipment.reference, 'kind':notice.scan.event_type,
        'title':notice.title, 'body':notice.body, 'created_at':notice.created_at.isoformat(),
        'url':f'/shipments/{notice.event.shipment_id}/', 'read':notice.is_read}


def _cursor():
    return ExchangeEvent.objects.aggregate(value=Max('pk'))['value'] or 0


@require_GET
def live_state(request):
    denied = _permission(request)
    if denied is not None:
        return denied
    cursor = _cursor()
    notices = _notices(request.user.pk).filter(event_id__lte=cursor)
    response = JsonResponse({'cursor':cursor, 'unread':notices.filter(is_read=False).count(),
        'notifications':[_serialize(notice) for notice in notices[:20]]})
    response['Cache-Control'] = 'no-store'
    return response


@require_POST
def mark_read(request):
    denied = _permission(request)
    if denied is not None:
        return denied
    try:
        body = json.loads(request.body or '{}')
        through = int(body['through'])
        if through < 0:
            raise ValueError()
    except (ValueError, TypeError, KeyError):
        return JsonResponse({'detail':'Provide a nonnegative event cursor.'}, status=400)
    through = min(through, _cursor())
    ids = _notices(request.user.pk).filter(event_id__lte=through, is_read=False).values_list('pk', flat=True)
    NotificationRead.objects.bulk_create([NotificationRead(notification_id=pk, user_id=request.user.pk) for pk in ids],
        ignore_conflicts=True, batch_size=500)
    return JsonResponse({'ok':True, 'unread':_notices(request.user.pk).filter(is_read=False).count()})


def _batch(user_id, cursor):
    if not get_user_model().objects.filter(pk=user_id, is_active=True, is_staff=True).exists():
        return None
    events = list(ExchangeEvent.objects.filter(pk__gt=cursor).order_by('pk').values('pk','shipment_id','topic')[:100])
    notices = {notice.event_id:_serialize(notice) for notice in _notices(user_id).filter(event_id__in=[event['pk'] for event in events])}
    return [{**event, 'notification':notices.get(event['pk'])} for event in events]


def _frame(event):
    return f"id: {event['pk']}\nevent: operations\ndata: {json.dumps(event)}\n\n"


def _stream(user_id, cursor):
    yield 'retry: 1500\nevent: connected\ndata: {}\n\n'
    started = heartbeat = time.monotonic()
    while time.monotonic()-started < STREAM_SECONDS:
        batch = _batch(user_id, cursor)
        if batch is None:
            yield 'event: access-revoked\ndata: {}\n\n'
            return
        for event in batch:
            cursor = event['pk']
            yield _frame(event)
        if time.monotonic()-heartbeat > 10:
            yield ': keepalive\n\n'
            heartbeat = time.monotonic()
        time.sleep(POLL_SECONDS)


async def _async_stream(user_id, cursor):
    yield 'retry: 1500\nevent: connected\ndata: {}\n\n'
    started = heartbeat = time.monotonic()
    while time.monotonic()-started < STREAM_SECONDS:
        batch = await sync_to_async(_batch, thread_sensitive=True)(user_id, cursor)
        if batch is None:
            yield 'event: access-revoked\ndata: {}\n\n'
            return
        for event in batch:
            cursor = event['pk']
            yield _frame(event)
        if time.monotonic()-heartbeat > 10:
            yield ': keepalive\n\n'
            heartbeat = time.monotonic()
        await asyncio.sleep(POLL_SECONDS)


@require_GET
def live_stream(request):
    denied = _permission(request)
    if denied is not None:
        return denied
    try:
        cursor = int(request.headers.get('Last-Event-ID') or request.GET.get('cursor') or _cursor())
        if cursor < 0:
            raise ValueError()
    except (ValueError, TypeError):
        return JsonResponse({'detail':'Invalid event cursor'}, status=400)
    cursor = min(cursor, _cursor())
    generator = _async_stream if isinstance(request, ASGIRequest) else _stream
    response = StreamingHttpResponse(generator(request.user.pk, cursor), content_type='text/event-stream')
    response['Cache-Control'] = 'no-cache, no-store'
    response['X-Accel-Buffering'] = 'no'
    return response
