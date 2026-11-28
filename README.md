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
- [ ] Implement cargo label and pickup receipt printing (PDF/thermal printer & barcode/QR generation).
- [ ] Add Electronic Proof of Delivery (ePOD) with digital signature capture and photo upload on customer sign-for.
- [ ] Support exception and incident management (delayed, damaged, held at customs, or rerouted shipments).
- [ ] Add estimated vs. actual shipment cost tracking and per-waybill profitability reporting.
- [ ] Integrate live GPS/telematics tracking and route status updates for dispatched vehicles.

### Connectivity & Collaboration
- [ ] Implement real-time messaging and multi-channel notifications (in-app, email, SMS, WhatsApp/Telegram alerts).
- [ ] Build a REST API layer (Django REST Framework) with webhooks for syncing bookings, milestones, and invoices with external ERPs, carriers, and accounting systems.
- [ ] Add bulk data import/export and standard freight exchange formats (CSV, Excel, JSON, EDI 204/214).
- [ ] Create a dedicated customer & partner workspace for live shipment visibility, booking requests, document uploads, and invoice downloads.
- [ ] Add shipment-level collaboration threads and mobile-friendly approval workflows to replace off-platform calls and chats.

### Automation, AI & Compliance
- [ ] Add automated document OCR/AI extraction to pre-fill waybill, invoice, and Bill of Lading/AWB entries.
- [ ] Implement automated compliance checklists (missing customs documents, tax validation, and immutable audit logs).
- [ ] Add predictive delay alerts and an automated status-query assistant powered by live shipment records.

### Architecture, Testing & DevOps
- [ ] Decouple the frontend from Django templates (upgrade AdminLTE/Bootstrap 4 or migrate to a modern SPA frontend).
- [ ] Introduce Celery + Redis for background jobs (notifications, heavy financial reports, and external API syncs).
- [ ] Containerize the stack with Docker and `docker-compose` (Django, MySQL, Redis) for one-command local setup.
- [ ] Replace custom-built utilities with maintained third-party Django/Python packages.
- [ ] Add automated unit/integration tests (`pytest-django`) and a CI workflow (GitHub Actions).
- [ ] Write formal user documentation, local setup instructions, and OpenAPI/Swagger API docs.

## Dependencies

- **Python:** 3.9+ (tested on Python 3.13)
- **Database:** Local MySQL 8.0+ (no remote server required)
- **Required Python packages** (listed in `requirements.txt`):
  - `Django>=5.2,<6.0` (Django 5.2 LTS — required if running MySQL 8.0, since Django 6.x dropped MySQL 8.0 support)
  - `mysqlclient`
  - `openpyxl` (for Excel report export)
- **Optional packages:** `django-debug-toolbar`, `django-extensions`

## Local Setup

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

![](screenshots/P0.jpg)
![](screenshots/P1.jpg)
![](screenshots/P2.jpg)
![](screenshots/P3.jpg)
![](screenshots/P4.jpg)
![](screenshots/P5.jpg)
