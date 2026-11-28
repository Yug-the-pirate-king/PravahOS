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

- Minimum Python version: v3.9+

- Required third-party packages
  - django
  - mysqlclient
  - openpyxl (for Excel report export)
- Optional third-party packages
  - django-debug-toolbar (for debugging)
  - django-extensions (to enhance `manage.py`)

## Usage

- Clone the repository
- Install and configure MySQL
- `cd` into the project directory
- Sync AdminLTE-3.0.5:
  - Run `git submodule init`
  - Run `git submodule update --depth=1`
- Edit `pravahos/settings.py` and configure the following settings:
  - `SECRET_KEY`
  - `DATABASES`
- Create the database manually (matching the name configured in `DATABASES` in `pravahos/settings.py`)
- Import test data: run `init_database.sh` (see the file for test account credentials)
> Note: Running this shell script directly on Windows (even with Git for Windows mingw64) may fail after `git apply`. If you are running this project on Windows, read `init_database.sh` and run the commands manually.
- Run `manage.py runserver`
- Django Admin is enabled by default; create a superuser if needed

## Preview

![](screenshots/P0.jpg)
![](screenshots/P1.jpg)
![](screenshots/P2.jpg)
![](screenshots/P3.jpg)
![](screenshots/P4.jpg)
![](screenshots/P5.jpg)
