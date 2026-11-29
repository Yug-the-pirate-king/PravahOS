# Reference requirements and implementation

The two supplied PDFs are Softlink Global industry reports, not a formal problem statement with acceptance criteria, schemas or screen designs. Their prose is source material. Marketing calls to action in them do not authorize contacting anyone, buying software or connecting external services.

Sources: **The Decision Maker's Guide: Comparing Logistics Management Software** (16 pages) and **The Freight Tech Stack of 2026** (13 pages). The implementation below translates their functional themes into a local Django application. It does not reproduce Logi-Sys or claim parity with a commercial ERP.

| Reference theme | Working implementation | Boundary |
|---|---|---|
| Unified freight operations | Air, ocean and road booking; customer, cargo, route, weight, ETA and currency; milestones; guarded state transitions | Existing road TMS remains at `/tms/`, with its own legacy accounts. A workspace shipment can link to a legacy waybill in the database; automatic synchronization is not implemented. |
| Shared operations, finance and documentation | INR double-entry ledger, GST-split sales posting, partial receipts, credit notes, supplier bills/payments, ITC configuration, trial balance, P&L, balance sheet, bank reconciliation and period locks | Tax rates/classification are operator-configured. Statutory GST filing, FX conversion, payroll and refunds of paid invoices are not implemented. |
| Customer workspace | Customer-scoped shipment list, booking requests, document upload/download, invoice printing and shipment conversation | Customers must first be created in Django admin and linked to a normal Django user. |
| Data exchange | DHL Express rate/booking/label/tracking/POD adapter, repeatable tracking worker, role-scoped JSON API, event outbox and CSV export | A local simulator supports account-free demonstrations with marked rates, labels and checkpoints. Real DHL credentials are optional; live verification remains pending. DHL booking supports one parcel and one commodity on DAP terms. Other carriers, customs/GPS adapters and outbound webhook delivery are outside the selected scope. |
| Intelligence | Local neural OCR for images/scanned PDFs, structured field suggestions and reviewed invoice drafts; logistic delay-model training, chronological holdout metrics, safe model registry, route warnings and query integration | A synthetic demo model is available. Production predictions require actual historical outcomes; synthetic models are excluded. OCR suggestions require confirmation. No generative-language-model provider is connected. |
| Real-time insights | Role-aware counts refreshed every 30 seconds, ledger/financial reports, current receivables aging and DHL checkpoints | A background worker can poll DHL periodically after credentials are configured. External GPS telemetry does not stream. Operational currencies stay separate; accounting is INR only. |
| Mobile access | Responsive navigation, booking, uploads, approvals, timeline and conversation | Browser-based; no native application, offline synchronization or push notifications. |
| Built-in compliance | Default document completeness rules by mode, customs-stage declaration requirement, configurable country document rules, staff approval gate before dispatch/delivery, approved POD before delivery | This is a document-readiness workflow, not certified legal/customs validation. Country rules must be configured by an operator. |
| Auditability | Every workspace booking, document, payment, incident, message and status change creates an audit row and exchange event in a transaction; event administration is read-only | Application-level audit trail, not cryptographically immutable storage. Direct database access can change records. |
| Transport and warehouse operations | Retained upstream road waybills, truck dispatch, arrivals, sign-for, branch stock reports and financial settlements | Legacy AdminLTE assets and `init_data.json` are required for the original screens. No new warehouse bin/pick/pack system or route optimization engine. |

## Operational rules

Status changes: requested → booked/cancelled; booked → transit/cancelled; transit → customs/delivered; customs → transit/delivered. Delivered and cancelled are terminal. Every transition records a milestone with its location.

Approved commercial invoice and packing list are required for dispatch/delivery. Air also requires AWB, ocean BL. Customs-stage shipments require a customs declaration. Enabled destination-country rules add document requirements. An approved proof of delivery is additionally required to mark delivered. Uploading a document never auto-approves it.

Staff can operate all workspace shipments. Normal users can access only shipments belonging to the customer linked to their user account. Internal costs and gross profit are hidden from customers in pages, CSV and JSON. Files are stored under `media/` and downloaded through an authenticated, ownership-checked view, not a public media route.

Use of the demo seeder is explicitly local: demo documents are marked as demonstrations, and fixed credentials are documented in the README. It never changes an existing user's password. Demo data should not be loaded into production.

## API contract

All endpoints require a normal Django authenticated session. Anonymous requests redirect to login. These endpoints are read-only; do not expose the development server as an external integration endpoint.

- `GET /api/v1/shipments/`: accessible shipment records and dashboard metrics. Customer responses omit internal financial totals.
- `GET /api/v1/events/?after=0`: staff-only outbox, up to 100 rows in ascending ID order, including `id`, stable UUID `key`, `topic`, `payload`, timestamp and `next_cursor`. Store the cursor after processing and deduplicate by key. Rows are not removed on read.
- `GET /export/shipments.csv`: role-scoped operational/financial export; spreadsheet formula prefixes are escaped.

Browser mutation forms require CSRF tokens and enforce staff/ownership checks. External writes, retries and webhook signing are not part of this API version.

## Verification

See [feature operations and setup](OPERATIONS.md) for DHL credentials, OCR, prediction history and accounting workflows. Run `python manage.py test workspace`, `python manage.py check` and `python manage.py makemigrations --check --dry-run --noinput`. Tests exercise customer isolation, forged ownership, private downloads, financial visibility, guarded dispatch/delivery, country document rules, atomic audit/outbox records, decimal rounding, currency separation, idempotent payment recording, document extraction/review, query scope, validation and CSRF.

Docker files and CI configuration are supplied; a local Docker build requires Docker Desktop. Development uses SQLite by default. MySQL remains opt-in through the existing environment variables and `requirements.txt`.
