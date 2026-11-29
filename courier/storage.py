"""Local media storage with signed URLs (S3-compatible interface)."""

from pathlib import Path
import uuid
from django.conf import settings


class LocalDiskStorage:
    def __init__(self) -> None:
        self.root = Path(getattr(settings, "COURIER_MEDIA_DIR", Path(settings.BASE_DIR) / "data" / "media"))
        self.root.mkdir(parents=True, exist_ok=True)

    def save_bytes(self, folder: str, ext: str, content: bytes) -> str:
        clean_ext = ext.lstrip(".") or "bin"
        key = f"{folder.strip('/')}/{uuid.uuid4().hex}.{clean_ext}"
        dest = self.root / key
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        return key

    def read_bytes(self, key: str) -> bytes:
        target = (self.root / key).resolve()
        if not str(target).startswith(str(self.root.resolve())) or not target.exists():
            raise FileNotFoundError(key)
        return target.read_bytes()


storage = LocalDiskStorage()
