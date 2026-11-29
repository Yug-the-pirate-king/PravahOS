# PravahOS
A Logistics Transportation Management System (TMS) built with Django.

A practice project written in my spare time a few years ago.

## Features

- Frontend built with Bootstrap 4 and AdminLTE.
- Uses MySQL as the database backend.
- Implements core workflows including waybill entry, dispatch out, arrival confirmation, and customer sign-for.
- Includes comprehensive reporting and financial management features.
- Supports user and permission management via the admin interface.

## Limitations

- Server-rendered templates rather than a decoupled frontend/backend architecture.
- Built iteratively as a learning project without preserving commit history.
- Reimplements some utilities instead of using external packages.
- No formal user documentation.

## TODO

### Core Operations & Fulfillment
- [x] Implement cargo label and pickup receipt printing (PDF/thermal printer & barcode/QR generation). *(4×6" PDF, ZPL II, TSPL, A4/A5 pickup receipt, pure-Python QR & Code128 via `courier` app, wired to `#button_wb_print`, `#wb_reprint`, and `#button_sign_for_submit_and_print`)*
- [x] Add Electronic Proof of Delivery (ePOD) with digital signature capture and photo upload on customer sign-for. *(OTP, single-use QR Handshake, Canvas signature + compressed photo fallback, and SHA-256 tamper-evident POD PDF)*
- [x] Support exception and incident management (delayed, damaged, held at customs, or rerouted shipments). *(`ExceptionTicket`, SLA tracking, internal/customer notes, insurance claims)*
- [x] Add estimated vs. actual shipment cost tracking and per-waybill profitability reporting. *(Rate cards, manifest cost allocation, P&L & variance flags, COD ledger, CSV/XLSX export)*
- [ ] Integrate live GPS/telematics tracking and route status updates for dispatched vehicles. *(Single-tap scan `lat/lng` captured; continuous GPS telematics out of scope)*

### Connectivity & Collaboration
- [x] Implement real-time messaging and multi-channel notifications (in-app, email, SMS, WhatsApp/Telegram alerts). *(Live SSE event stream + Local Demo SMS/WhatsApp/OTP Inbox at `/demo`)*
- [ ] Build a REST API layer (Django REST Framework) with webhooks for syncing bookings, milestones, and invoices with external ERPs, carriers, and accounting systems. *(REST `/api/v1/*` + OpenAPI `/api/v1/docs` implemented in `courier`; DRF + outbound webhooks pending)*
- [ ] Add bulk data import/export and standard freight exchange formats (CSV, Excel, JSON, EDI 204/214). *(CSV, `.xlsx`, and JSON exports implemented; bulk CSV import & EDI 204/214 pending)*
- [x] Create a dedicated customer & partner workspace for live shipment visibility, booking requests, document uploads, and invoice downloads. *(Mobile booking `/book`, role-aware public tracking `/s/{token}`, receipt/label/POD downloads)*
- [ ] Add shipment-level collaboration threads and mobile-friendly approval workflows to replace off-platform calls and chats. *(Mobile OTP/QR handshake approvals + exception notes implemented; full general chat threads pending)*

### Automation, AI & Compliance
- [ ] Add automated document OCR/AI extraction to pre-fill waybill, invoice, and Bill of Lading/AWB entries.
- [ ] Implement automated compliance checklists (missing customs documents, tax validation, and immutable audit logs). *(Immutable `AuditLog` + SHA-256 POD seal implemented; customs/tax checklists pending)*
- [ ] Add predictive delay alerts and an automated status-query assistant powered by live shipment records. *(Threshold-based scan-gap & overdue-at-hub alerts implemented; AI assistant pending)*

### Architecture, Testing & DevOps
- [ ] Decouple the frontend from Django templates (upgrade AdminLTE/Bootstrap 4 or migrate to a modern SPA frontend). *(Mobile-first offline PWA + JSON `/api/v1/*` added alongside AdminLTE)*
- [ ] Introduce Celery + Redis for background jobs (notifications, heavy financial reports, and external API syncs). *(Redis included in `docker-compose.yml`; Celery worker pending)*
- [x] Containerize the stack with Docker and `docker-compose` (Django, MySQL, Redis) for one-command local setup. *(`Dockerfile` + `docker-compose.yml` + `python run_demo.py` one-command SQLite Local Demo)*
- [ ] Replace custom-built utilities with maintained third-party Django/Python packages.
- [ ] Add automated unit/integration tests (`pytest-django`) and a CI workflow (GitHub Actions). *(Django `TestCase` suite in `courier/tests.py` passing; GitHub Actions CI pending)*
- [x] Write formal user documentation, local setup instructions, and OpenAPI/Swagger API docs. *(Local setup + `/api/v1/openapi.json` & `/api/v1/docs`)*

## Dependencies

- **Python:** 3.9+ (tested on Python 3.13)
- **Database:** Local MySQL 8.0+ (no remote server required)
- **Required Python packages** (listed in `requirements.txt`):
  - `Django>=5.2,<6.0` (Django 5.2 LTS — required if running MySQL 8.0, since Django 6.x dropped MySQL 8.0 support)
  - `mysqlclient`
  - `openpyxl` (for Excel report export)
- **Optional packages:** `django-debug-toolbar`, `django-extensions`

## Local Setup

### Option A: One-Command Unified Local Demo (SQLite + Mobile PWA + Desktop ERP)

```powershell
cd PravahOS
.\.venv\Scripts\python.exe run_demo.py
```

This binds `0.0.0.0:8000`, auto-detects your laptop LAN IP for phone QR scanning, migrates SQLite (`data/pravahos.db`), and seeds unified demo data:
- **Desktop ERP:** `http://<laptop-ip>:8000/tms/login` (`admin` / `demo123`)
- **Mobile Role Switcher:** `http://<laptop-ip>:8000/mobile-login` (`driver_raj`, `hub_bom`, `sender_meera`, `dispatcher`, `admin` — password `demo123`)
- **Laptop Demo Console (OTP Inbox & Live Events):** `http://<laptop-ip>:8000/demo`
- **Driver PWA / Hub Bulk Scan / Mobile Booking:** `/driver`, `/hub`, `/book`, `/exceptions`, `/finance`, `/dashboard`
- **OpenAPI Docs:** `/api/v1/docs`

### Option B: Classic MySQL Setup

1. **Clone the repository and enter the folder:**
   ```powershell
   git clone https://github.com/Yug-the-pirate-king/PravahOS.git
   cd PravahOS
   ```

2. **Download the `AdminLTE-3.0.5` UI theme assets** (required for CSS/icons):
   ```powershell
   git clone --depth=1 -b v3.0.5-tms https://github.com/Pzqqt/AdminLTE.git static/AdminLTE-3.0.5
   ```

3. **Create and activate a virtual environment, then install dependencies:**
   ```powershell
   python -m venv .venv
   # Windows PowerShell:
   .\.venv\Scripts\Activate.ps1
   # Linux / macOS:
   # source .venv/bin/activate

   pip install -r requirements.txt
   ```

4. **Create a `.env` file in the `PravahOS` root directory:**
   `pravahos/settings.py` automatically loads `.env` on startup (supports both `KEY=value` and PowerShell `$env:KEY = "value"` syntax):
   ```env
   DJANGO_TMS_SECRET_KEY=dev-secret-key-change-me
   DJANGO_TMS_MYSQL_DATABASE_NAME=pravahos
   DJANGO_TMS_MYSQL_USER=root
   DJANGO_TMS_MYSQL_PASSWORD=your_mysql_password
   DJANGO_TMS_MYSQL_HOST=127.0.0.1
   DJANGO_TMS_MYSQL_PORT=3306
   ```

5. **Create the local MySQL database:**
   ```powershell
   mysql -u root -p -e "CREATE DATABASE IF NOT EXISTS pravahos CHARACTER SET utf8mb4;"
   ```
   *(If `mysql` is not on your `PATH` on Windows, you can create it using Python + `mysqlclient` directly:)*
   ```powershell
   python -c "import MySQLdb, os, pravahos.settings; c=MySQLdb.connect(host=os.environ['DJANGO_TMS_MYSQL_HOST'], port=int(os.environ['DJANGO_TMS_MYSQL_PORT']), user=os.environ['DJANGO_TMS_MYSQL_USER'], passwd=os.environ['DJANGO_TMS_MYSQL_PASSWORD']); c.cursor().execute('CREATE DATABASE IF NOT EXISTS pravahos CHARACTER SET utf8mb4'); print('Database ready!')"
   ```

6. **Run migrations, load seed data, and start the local server:**
   ```powershell
   python manage.py migrate
   python manage.py loaddata init_data.json
   python manage.py runserver
   ```

7. **Open the application in your browser:**
   - **App Login:** `http://127.0.0.1:8000/tms/login` *(use `/tms/login`, not `/login` or `/admin/`)*

### Test Account Credentials

| Username | Password | Role |
|---|---|---|
| `pzqqt` | `88888888` | Administrator |
| `csshd` | `666666` | Receiving Point |
| `csfgs` | `666666` | Branch (Destination Point) |
| `kj_1` | `666666` | Accountant (Finance Dept) |
| `zxg_1` | `666666` | Cargo Handler 1 (Loading Bay) |
| `zxg_2` | `666666` | Cargo Handler 2 (Loading Bay) |

*(Django Admin at `/admin/` is separate from PravahOS users; run `python manage.py createsuperuser` if you need `/admin/` access.)*

## Preview

![](screenshots/P0.png)
![](screenshots/P1.png)
![](screenshots/P2.png)
![](screenshots/P3.png)
![](screenshots/P4.png)
