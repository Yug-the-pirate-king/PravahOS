# PravahOS

**One workspace for freight, customers, documents and finance.**

PravahOS is a Django logistics management application for air, ocean and road shipments. It brings operational milestones, document approvals, customer conversations and INR accounting together, with local OCR and trainable delay intelligence.

**Try it without a business account or API keys.** The default carrier simulator runs locally and clearly labels every simulated booking, rate and tracking event.

[Quick start](#quick-start) · [Screenshots](#screenshots) · [Features](#features) · [Documentation](#documentation)

![PravahOS operations dashboard showing shipment counts, delivery alerts and the shipment overview](screenshots/pravahos-overview.jpg)

*An actual capture of the running PravahOS app with demonstration data. All screenshots below are captured from this project.*

## Features

| Area | What you can do |
|---|---|
| Freight operations | Create bookings, search air/ocean/road shipments, record milestones and manage delays, damage, customs holds and reroutes. |
| Customer workspace | Give customers access to their own bookings, documents, invoices and shipment conversations. Internal costs and gross profit remain staff-only. |
| Documents and OCR | Upload PDFs or images, extract text locally, review invoice/AWB/GSTIN/amount/weight suggestions and approve required documents. |
| Carrier workflows | Try sample rates, simulated bookings, PDF labels, manual tracking steps and sample POD without credentials. An optional DHL Express adapter supports real account integration. |
| Delay intelligence | Import completed delivery history, train logistic regression and inspect model versions, chronological holdout metrics and route warnings. |
| India / INR accounting | Post balanced journals, configure CGST/SGST/IGST, record partial receipts, credit notes, supplier bills and payments, and reconcile bank CSVs. |
| Reporting and controls | View trial balance, ledger, profit and loss, balance sheet and current receivables aging; export CSVs and lock accounting periods. |
| Live admin updates | See driver pickup and verified delivery confirmations without refreshing; receive persistent notifications and optional desktop alerts. |
| Mobile courier | Book parcels into the workspace; scan pickup and hub events; print QR/barcode labels; capture verified delivery proof; track COD and manifest costs. |
| Integration foundation | Consume authenticated shipment JSON and an incremental event outbox with stable event keys. |

## Quick start

Recommended: Python 3.13 or newer, Git and PowerShell. SQLite is used by default; MySQL and DHL credentials are optional.

```powershell
git clone https://github.com/Yug-the-pirate-king/PravahOS.git
cd PravahOS
.\start.ps1 -DemoFeatures
```

Or launch the workspace and courier module with local demo data:

```powershell
.\start_pravahos.bat
```

The regular launcher keeps courier demo tools disabled. The unified demo launcher explicitly enables them on localhost.

Open **[http://127.0.0.1:8000](http://127.0.0.1:8000/)** (Workspace), **[http://127.0.0.1:8000/tms/login](http://127.0.0.1:8000/tms/login)** (Classic Road ERP), or **[http://127.0.0.1:8000/demo](http://127.0.0.1:8000/demo)** (Mobile Scan PWA & OTP Inbox).

The `start.ps1` script creates a virtual environment, installs dependencies, applies migrations and loads demo shipments. `-DemoFeatures` additionally initializes the demonstration accounting books and synthetic delay model. To start without those optional extras, run `.\start.ps1`.

### Mobile Courier & Native-Camera Scan PWA (`courier` app)

- **Role-Aware `/s/{opaque_token}`:** Built-in phone camera scans open public tracking (`<100KB`, live SSE) for receivers/customers, or 1-tap confirmation buttons (`Confirm Pickup`, `Out for Delivery`, `Deliver`, `Hub In/Out`) for logged-in Drivers and Hub Staff. Opening the link alone never mutates status.
- **Labels & ePOD:** 4×6" thermal PDF, ZPL II, TSPL, A4/A5 pickup receipts, QR + Code128 SVGs, OTP verification, single-use QR Handshake, Canvas signature + compressed photo fallback, and SHA-256 tamper-evident POD PDFs.
- **Demo Accounts (`run_demo.py` / `start_pravahos.bat`, password `demo123`):** `admin`, `hub_bom`, `hub_del`, `dispatcher`, `driver_raj`, `driver_amit`, `sender_meera`.

### Demo accounts (`start.ps1` Workspace)

| Account | Password | Workspace |
|---|---|---|
| `operator` | `Pravah-Demo-2026!` | Operations and Django administration |
| `customer` | `Pravah-Customer-2026!` | Atlas Exports customer workspace |

These are local demonstration credentials. Seeding preserves existing passwords and shipments. Use your own users and company details for real data; the accounting demo refuses to post into an existing real company profile.

### A five-minute tour

1. Sign in as `operator` and open **Shipments** to inspect routes, statuses and expected arrivals.
2. Open an active shipment and choose **Create simulated booking**. Download its marked demo label, then use **Advance demo checkpoint** to step through the simulated journey.
3. Upload a document and review its extracted text and candidate fields. Approval stays a separate staff action.
4. Open **Accounting** to inspect the demonstration books, or configure a company and post your own invoice, receipt or supplier bill.
5. Open **Delay intelligence > Explore synthetic demo** to inspect the sample model. Import real delivery history before training an operational model.

### Use a phone to scan parcels

Run the app on your laptop and connect both devices to the same Wi-Fi:

```powershell
.\start_phone.ps1 -Demo
```

The launcher prints the phone driver URL and laptop admin URL. The phone only needs a browser. Newly printed QR labels point to the laptop address; pickup and delivery confirmations appear live in the admin workspace. See the [phone and live-update guide](docs/PHONE_AND_LIVE_UPDATES.md) for existing data, hosted access and notification settings.

## Screenshots

These images show the app running locally on **29 November 2026**. Shipment and accounting figures are demonstration data. Carrier events are simulated, and the prediction screen explicitly uses a synthetic demo model.

<details open>
<summary><strong>Shipment management</strong> - searchable routes, modes, statuses and arrival dates</summary>

![PravahOS shipment management with eight demonstration air, ocean and road shipments](screenshots/pravahos-shipments.jpg)

</details>

<details>
<summary><strong>Accounting</strong> - posted revenue, expenses, profit and balance checks</summary>

![PravahOS India INR accounting overview with date filters and financial summaries](screenshots/pravahos-accounting.jpg)

</details>

<details>
<summary><strong>Carrier demo</strong> - account-free simulation and the event outbox</summary>

![PravahOS carrier integrations showing local demo mode, a SIM consignment and exchange events](screenshots/pravahos-carrier-demo.jpg)

</details>

<details>
<summary><strong>Delay intelligence</strong> - synthetic demonstration, holdout metrics and model registry</summary>

![PravahOS delay intelligence showing a clearly labelled synthetic model and sample predictions](screenshots/pravahos-delay-intelligence.jpg)

</details>

[Screenshot capture notes](screenshots/README.md)

### Connected courier booking

Courier and freight booking use the same workspace layout, with grouped fields, live summaries and layouts that adapt to phones.

![PravahOS courier booking with grouped contact details and a live freight summary](screenshots/pravahos-courier-booking.png)

[Freight booking preview](screenshots/pravahos-freight-booking.png) · [Phone booking preview](screenshots/pravahos-courier-mobile.png)

## How the workflows connect

```text
Booking -> Shipment record -> Documents and approvals -> Milestones -> Delivery
                  |
                  +-> Customer conversation and invoice visibility
                  +-> Invoice / costs -> INR ledger -> Reports and reconciliation
                  +-> Carrier demo or optional DHL adapter -> Checkpoints and POD
                  +-> Historical outcomes -> Evaluated delay model
```

Dispatch and delivery check the required approved documents. Delivery additionally requires approved proof of delivery. Carrier checkpoints do not automatically bypass internal milestones or approvals.

OCR suggestions are reviewed before creating an invoice draft. Posting to the ledger and recording receipts are separate actions. GST is kept separate from net freight revenue.

## Manual setup

Use this if you prefer to run each step yourself:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-local.txt
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py seed_workspace
.\.venv\Scripts\python.exe manage.py seed_feature_demo
.\.venv\Scripts\python.exe manage.py train_delays --demo
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

The last two seed/training commands are optional demonstration setup. On Linux or macOS, use `python3` to create the environment and `.venv/bin/python` for subsequent commands.

## Configuration

Copy `.env.example` to `.env` when you need to override the defaults.

| Setting | Default / purpose |
|---|---|
| `DHL_ENVIRONMENT` | `demo`: local simulation with no credentials. `test` and `live` select the optional real DHL adapter. |
| `DJANGO_TIME_ZONE` | `Asia/Kolkata` |
| `DJANGO_ALLOWED_HOSTS` | Localhost addresses for development |
| `DJANGO_SQLITE_PATH` | Local `db.sqlite3`, unless a path is provided |
| `DJANGO_TMS_MYSQL_*` | Optional MySQL connection settings; install `requirements.txt` for its driver |
| `DJANGO_TMS_SECRET_KEY` / `DJANGO_DEBUG` | Set explicitly before configuring a nonlocal deployment |

Real DHL mode requires provider-issued credentials and account onboarding. It is not needed for the local demo. No live DHL connection has been verified for this checkout.

### Background work

```powershell
.\.venv\Scripts\python.exe manage.py run_worker --username operator --interval 300
```

The worker processes pending OCR batches and polls configured real DHL consignments. It never advances simulated tracking. Add `--once` for one bounded batch.

### Docker

```powershell
docker compose up --build -d
docker compose exec pravah python manage.py seed_workspace
docker compose exec pravah python manage.py seed_feature_demo
docker compose exec pravah python manage.py train_delays --demo
```

Database and document volumes persist across restarts. Stop with `docker compose down`. The supplied container runs the development server; Docker deployment has not been verified in the local Windows environment used for these captures.

## Checks

```powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run --noinput
.\.venv\Scripts\python.exe manage.py test
```

The current suite contains **57 tests**, covering customer isolation, document gates, real OCR on generated scans, model training, balanced accounting, GST rounding, receipts, credit notes, bank matching, carrier error handling and network-free simulation. GitHub Actions is configured to run the checks on pushes and pull requests.

## Scope and status

- **Carrier simulation:** fully local and explicitly labelled. Its rates, labels, scans and POD are not valid for actual shipping.
- **Optional DHL adapter:** implemented and tested with representative mocked responses. Live verification and provider certification remain pending credentials.
- **OCR:** runs locally for text PDFs, scanned PDFs and images. Uploads are limited to 5 MB, OCR PDFs to 10 pages, and rendered images to 20 megapixels. Human review remains required.
- **Delay prediction:** the included demonstration uses synthetic data. Production models require actual completed delivery history and stay separate from demo models.
- **Accounting:** INR bookkeeping with configurable GST. Statutory filing, IRN/e-way bills, payroll, FX conversion and refunds of already-paid invoices are outside the current implementation.
- **Customer updates:** shared shipment conversations and periodically refreshed counts are available; external SMS/email/push delivery is not configured.

## Documentation

| Guide | Contents |
|---|---|
| [Phone scans & live updates](docs/PHONE_AND_LIVE_UPDATES.md) | Laptop hosting, phone URLs, QR printing, instant admin updates and notification settings |
| [SMS & courier PDFs](docs/SMS_AND_DOCUMENTS.md) | Real SMS setup, honest demo codes, parcel labels, booking receipts and delivery proof |
| [Courier integration](docs/COURIER_INTEGRATION.md) | Shared accounts, shipment links, phone workflows, safe database upgrade and notification limitations |
| [Operations guide](docs/OPERATIONS.md) | Carrier demo, optional DHL setup, OCR, model training, accounting and worker commands |
| [Requirements and coverage](docs/REQUIREMENTS.md) | How the reference documents map to implemented features and boundaries |
| [Screenshot notes](screenshots/README.md) | Capture provenance, screens and reproduction steps |

## Original road transport module

The original Django road TMS remains available at `/tms/login`, with its own legacy accounts. It supports waybills, truck dispatch, arrivals, sign-for and branch stock reports. Its authentication is separate from the workspace accounts above.

To initialize the legacy screens:

```powershell
git submodule update --init --depth 1
.\.venv\Scripts\python.exe manage.py loaddata init_data.json
```

The fixture includes the legacy administrator `pzqqt` / `88888888`. The new workspace and the road TMS share the database, but automatic synchronization between their shipment records is not implemented.

## License

MIT. See [LICENSE](LICENSE). The original copyright notice for Pzqqt is preserved.
