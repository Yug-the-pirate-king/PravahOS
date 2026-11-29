"""Thread-safe event bus for live tracking SSE and Demo Live Events."""

from collections import deque
from datetime import datetime, timezone
import json
import queue
import threading
from typing import Any


class EventBus:
    def __init__(self, history_size: int = 100) -> None:
        self._lock = threading.Lock()
        self._global_subs: set[queue.Queue] = set()
        self._token_subs: dict[str, set[queue.Queue]] = {}
        self._recent: deque[dict[str, Any]] = deque(maxlen=history_size)

    def publish(self, event_name: str, payload: dict[str, Any], opaque_token: str | None = None) -> None:
        envelope = {
            "event": event_name,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "payload": payload,
        }
        with self._lock:
            self._recent.appendleft(envelope)
            g_subs = list(self._global_subs)
            t_subs = list(self._token_subs.get(opaque_token, set())) if opaque_token else []
        for q in g_subs + t_subs:
            try:
                q.put_nowait(envelope)
            except queue.Full:
                pass

    def recent_events(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._recent)

    def stream_global(self):
        q: queue.Queue = queue.Queue(maxsize=100)
        with self._lock:
            self._global_subs.add(q)
        try:
            yield f"event: connected\ndata: {json.dumps({'ok': True})}\n\n"
            while True:
                try:
                    item = q.get(timeout=15.0)
                    yield f"event: {item['event']}\ndata: {json.dumps(item)}\n\n"
                except queue.Empty:
                    yield ": keepalive\n\n"
        finally:
            with self._lock:
                self._global_subs.discard(q)

    def stream_token(self, opaque_token: str):
        q: queue.Queue = queue.Queue(maxsize=50)
        with self._lock:
            self._token_subs.setdefault(opaque_token, set()).add(q)
        try:
            yield f"event: connected\ndata: {json.dumps({'token': opaque_token})}\n\n"
            while True:
                try:
                    item = q.get(timeout=15.0)
                    yield f"event: {item['event']}\ndata: {json.dumps(item)}\n\n"
                except queue.Empty:
                    yield ": keepalive\n\n"
        finally:
            with self._lock:
                subs = self._token_subs.get(opaque_token)
                if subs:
                    subs.discard(q)
                    if not subs:
                        self._token_subs.pop(opaque_token, None)


event_bus = EventBus()
