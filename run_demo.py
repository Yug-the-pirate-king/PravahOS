"""One-command Unified PravahOS Launcher (Desktop ERP + Mobile Courier PWA + Local Demo Mode)."""

import os
from pathlib import Path
import socket
import sys


def detect_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as connection:
            connection.settimeout(0.5)
            connection.connect(('8.8.8.8', 80))
            return connection.getsockname()[0]
    except OSError:
        # Local hostname resolution also works when the external route probe is blocked.
        try:
            for address in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET, socket.SOCK_DGRAM):
                candidate = address[4][0]
                if not candidate.startswith(('127.', '169.254.')):
                    return candidate
        except OSError:
            pass
        return '127.0.0.1'


def main() -> None:
    base_dir = Path(__file__).resolve().parent
    (base_dir / "data" / "media").mkdir(parents=True, exist_ok=True)

    port = os.environ.get("PORT", "8000")
    host = os.environ.get("HOST", "127.0.0.1")
    lan_ip = detect_lan_ip()

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "pravahos.settings")
    os.environ.setdefault("DJANGO_TMS_DB_ENGINE", "sqlite")
    os.environ.setdefault("DEMO_MODE", "true")
    os.environ.setdefault("DJANGO_SQLITE_PATH", str(base_dir / "data" / "courier-demo.sqlite3"))
    if not os.environ.get('BASE_URL'):
        qr_host = lan_ip if host == '0.0.0.0' else host
        os.environ['BASE_URL'] = f'http://{qr_host}:{port}'
    os.environ.setdefault("DJANGO_ALLOWED_HOSTS", f"localhost,127.0.0.1,{lan_ip}")
    base_url = os.environ["BASE_URL"]

    import django
    django.setup()
    from django.core.management import call_command
    call_command("migrate", verbosity=0)

    from courier.seed import seed_unified_demo
    call_command("seed_workspace", verbosity=0)
    seed_info = seed_unified_demo()
    call_command("integrate_courier", verbosity=0)
    call_command("refresh_courier_pdfs", verbosity=0)

    print("=" * 72)
    print("  PravahOS Unified TMS (Desktop ERP + Mobile Scan PWA)")
    print("=" * 72)
    print(f"  Listening on      : http://{host}:{port}")
    print(f"  Tracking / QR URL : {base_url}")
    if host in {'127.0.0.1', 'localhost'}:
        print('  Phone Wi-Fi mode  : .\\start_phone.ps1 -Demo')
    print(f"  Desktop ERP       : {base_url}/tms/login  (admin / demo123)")
    print(f"  Mobile Demo       : {base_url}/demo")
    print(f"  Driver PWA        : {base_url}/driver")
    print(f"  Hub Bulk Scan     : {base_url}/hub")
    print(f"  API OpenAPI Docs  : {base_url}/api/v1/docs")
    print("-" * 72)
    print(f"  Seed status       : {seed_info}")
    print("=" * 72)

    call_command("runserver", f"{host}:{port}", "--noreload")


if __name__ == "__main__":
    main()
