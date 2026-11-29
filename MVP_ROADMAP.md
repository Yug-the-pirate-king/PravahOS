# PravahOS — Codebase Audit & MVP Roadmap

> Generated from a full scan of `PravahOS` (`pravahos/`, `logistics/`, `utils/`, `templates/`, `static/`, `README.md`, and `requirements.txt`).

---

## 1. Current State Audit

### 1.1 Tech Stack & Architecture
- **Backend:** Django `>=5.2,<6.0` (Python 3.13 tested), MySQL 8.0 (`mysqlclient`), `openpyxl` for `.xlsx` export.
- **Frontend:** Server-rendered Django templates using Bootstrap 4 / AdminLTE 3.0.5 overlaid with a custom Shadcn-Admin-inspired Light/Dark theme ([custom.css](static/css/custom.css), [custom.js](static/js/custom.js)), DataTables, Chart.js v2, Select2, Toastr, SweetAlert2, Pace.js, and a `⌘K` Command Menu.
- **Caching & Auth:** Custom session-based user auth (`request.session["user"]` backed by `logistics.models.User`, separate from Django's `contrib.auth` admin) and an in-memory `ExpireLruCache` ([utils/common/expire_lru_cache.py](utils/common/expire_lru_cache.py)).

---

### 1.2 Implemented Features Inventory

| Domain | Implemented Capabilities | Key Files |
|---|---|---|
| **Auth & Access Control** | Custom login/logout, password change (`api_check_old_password`), role classification (`Administrator`, `Company`, `Branch`, `Goods Yard`), hierarchical `PermissionGroup` / `Permission` RBAC tree, user creation & batch permission assignment. | [logistics/common.py](logistics/common.py), [logistics/views.py](logistics/views.py), [logistics/forms.py](logistics/forms.py) |
| **Dashboard & Navigation** | KPI summary cards (today's created, dispatched, arrived, signed-for), Pending Action Queue, 7-day Volume & Revenue overview bar chart, 7-day WoW comparison line charts, Recent Waybills feed, Status Breakdown bar list, Light/Dark/System theme switcher, `⌘K` Command Menu + quick waybill search. | [logistics/views.py](logistics/views.py), [logistics/templates/logistics/welcome.html](logistics/templates/logistics/welcome.html), [logistics/templates/logistics/_layout.html](logistics/templates/logistics/_layout.html) |
| **Waybill Lifecycle** | Create/edit waybills (`WaybillForm`), auto-calculate standard freight (`api_gen_standard_fee`), 10-state machine (`Created` → `Loaded` → `Departed` → `GoodsYardArrived` → `GoodsYardLoaded` → `GoodsYardDeparted` → `Arrived` → `SignedFor` / `Returned` / `Dropped`), drop with reason (`DropWaybill`), detail view with `WaybillRouting` timeline & COD tab, return-waybill generation (`confirm_return_waybill`, prefix `YF`, 2× freight rule for non-prepaid), multi-criteria search & quick search. | [logistics/models.py](logistics/models.py), [logistics/views.py](logistics/views.py), [logistics/apis.py](logistics/apis.py) |
| **Dispatch & Arrivals** | Truck & driver assignment (`Truck`, `TransportOut`, prefix `SN`), session-backed waybill cart for creating/editing dispatches, depart confirmation (`StartTransportOut`), destination arrival confirmation (`ConfirmArrival`) with Goods Yard hub routing support. | [logistics/models.py](logistics/models.py), [logistics/apis.py](logistics/apis.py), [logistics/templates/logistics/transport_out/](logistics/templates/logistics/transport_out/), [logistics/templates/logistics/arrival/](logistics/templates/logistics/arrival/) |
| **Customer Sign-For** | Search arrived waybills ready for pickup, dynamic barcode/ID scan-to-add (`api_add_waybill_when_confirm_sign_for`), batch sign-for confirmation with signer name & ID number (`ConfirmSignFor`), cargo return workflow. | [logistics/views.py](logistics/views.py), [logistics/apis.py](logistics/apis.py), [logistics/templates/logistics/sign_for/](logistics/templates/logistics/sign_for/) |
| **Financial Settlements** | **Department Payments (`DepartmentPayment`):** auto-aggregate prepaid outbound & COD/collect inbound waybills by date, workflow `Created` → `Reviewed` → `Paid` → `Settled` with department remarks.<br>**COD Payments (`CargoPricePayment`):** payee payout batches (`Created` → `Submitted` → `Reviewed`/`Rejected` → `Paid`) with handling-fee & freight-deduction math.<br>**VIP Loyalty (`CustomerScoreLog`):** automated points accrual on settlement (`customer_score_ratio`) + manual points adjustment. | [logistics/models.py](logistics/models.py), [logistics/apis.py](logistics/apis.py), [logistics/common.py](logistics/common.py) |
| **Reports & Exports** | 5 operational reports (Dispatch Report, Outbound Stock, Arrival Report, Arrival Stock, Pickup Report) + DataTables column visibility + server-side Excel `.xlsx` export (`utils/export_excel.py`). | [logistics/views.py](logistics/views.py), [utils/export_excel.py](utils/export_excel.py), [utils/views.py](utils/views.py) |

---

### 1.3 Gaps, Incomplete Stubs & Technical Debt Found in Code

1. **Unbound Print Buttons (UI Stubs)**
   - `#button_wb_print` in [manage_waybill.html](logistics/templates/logistics/waybill/manage_waybill.html#L22) has no click handler in [manage_waybill.js.html](logistics/templates/logistics/_js/manage_waybill.js.html).
   - `#wb_reprint` in [manage_sign_for.html](logistics/templates/logistics/sign_for/manage_sign_for.html#L13) has no click handler.
   - `#button_sign_for_submit_and_print` in [confirm_sign_for.html](logistics/templates/logistics/sign_for/confirm_sign_for.html#L65) has no click handler in [confirm_sign_for.js.html](logistics/templates/logistics/_js/confirm_sign_for.js.html).
2. **`confirm_dialog()` Callback & HTML Prompt Mismatch**
   - [static/js/custom.js](static/js/custom.js) wraps SweetAlert2 using `callbacks.ok()`, whereas 19+ existing templates/JS files (e.g., `manage_waybill.js.html`, `confirm_arrival.html`, `manage_department_payment.js.html`, `manage_cargo_price_payment.js.html`) pass `okClick: function() { this.hide(); ... }` and embed raw `<form><input></form>` HTML inside the `text` string (legacy `duDialog` API).
3. **Hardcoded / Stubbed Logic**
   - `dic["wait"]["waybill"] = 0` is hardcoded in [logistics/views.py](logistics/views.py#L234) (`Pending Confirmation` queue has no backing draft/booking status).
   - Root path `/` is commented out in [pravahos/urls.py](pravahos/urls.py#L24), returning 404 unless visiting `/tms/`.
   - Unused code fragments: `easy_path` ([logistics/urls.py](logistics/urls.py#L6)), `get_waybills_info` ([logistics/apis.py](logistics/apis.py#L172)), `csrfmiddlewaretoken_js` ([utils/templatetags/utils_extras.py](utils/templatetags/utils_extras.py#L8)).
4. **Disabled Async / API Infrastructure**
   - `'channels'`, `'rest_framework'`, and `'django_filters'` are commented out in [pravahos/settings.py](pravahos/settings.py#L71-L79), along with `ASGI_APPLICATION` / Redis `CHANNEL_LAYERS` ([settings.py](pravahos/settings.py#L275-L284)).
   - Commented-out WebSocket notification client exists in `_layout.html` git history (removed during UI refresh, ready to re-enable when Channels is wired).
5. **Security, Testing & Ops Debt**
   - `PBKDF2_ITERATIONS = 3` in [pravahos/settings.py](pravahos/settings.py#L60) (far below production standards), `DEBUG = True`, `ALLOWED_HOSTS = []`.
   - `@csrf_exempt` applied to `ActionApi` and multiple POST APIs (`utils/views.py`, `logistics/apis.py`).
   - [logistics/tests.py](logistics/tests.py) is empty (0 automated tests).
   - Error handling bug in [logistics/apis.py](logistics/apis.py#L204) (`get_truck_info`, `get_user_info`, `get_user_permission` catch `Department.DoesNotExist` instead of `Truck.DoesNotExist` / `User.DoesNotExist`).

---

## 2. Phased MVP Roadmap

Based on the current feature set, code stubs, and the TODOs in [README.md](README.md), the product can be delivered in four incremental MVPs.

---

### MVP 1 — Production-Ready Core TMS & Print Fulfillment
**Goal:** Ship a rock-solid, bug-free internal dispatch & settlement system by completing stubbed core workflows, fixing technical debt, and adding tests + containerized setup.

**Scope (Features + TODOs):**
1. **Waybill Label & Pickup Receipt Printing** *(closes README TODO + 3 UI stubs)*
   - Build printable HTML/PDF templates and barcode/QR generation for waybill labels (`#button_wb_print`) and sign-for receipts (`#wb_reprint`, `#button_sign_for_submit_and_print`).
   - Support thermal (80mm/100×150mm) and A4 print stylesheets.
2. **Electronic Proof of Delivery (ePOD)** *(README TODO)*
   - Extend `Waybill` / `ConfirmSignFor` with optional signature pad capture (canvas → image/file) and delivery photo upload alongside signer name & ID.
3. **Exception & Incident Tracking** *(README TODO)*
   - Add an `Incident` / `ExceptionLog` model linked to `Waybill` / `TransportOut` for `Delayed`, `Damaged`, `Held`, or `Rerouted` events, surfacing alerts on the Dashboard and `WaybillRouting` timeline.
4. **Pending Confirmation / Booking Intake** *(closes `dic["wait"]["waybill"] = 0`)*
   - Introduce a `Draft` / `PendingConfirmation` pre-waybill state so branch/yard intake queues show real counts instead of `0`.
5. **Codebase Hardening & Bug Fixes**
   - Update `confirm_dialog()` in [static/js/custom.js](static/js/custom.js) to support `okClick` + SweetAlert2 `html`/input prompts (or migrate all 19 call sites cleanly).
   - Fix `DoesNotExist` exception types in `apis.py` (`Truck`, `User`).
   - Restore default `PBKDF2_ITERATIONS`, enforce CSRF tokens on `ActionApi` and `export_excel`, externalize `DEBUG`/`ALLOWED_HOSTS` via `.env`, and add root `/` redirect to `/tms/`.
   - Remove dead helpers (`easy_path`, `get_waybills_info`, `csrfmiddlewaretoken_js`) and add `pytest-django` unit/integration tests for waybill state transitions, dispatch, arrival, sign-for, and financial settlement math.
   - Add `Dockerfile` + `docker-compose.yml` (Django + MySQL) and GitHub Actions CI.

**Exit Criteria:** All existing buttons work end-to-end; automated tests cover all 4 core workflows (`waybill`, `transport_out`, `sign_for`, `finance`); zero `@csrf_exempt` on mutating endpoints; one-command Docker boot.

---

### MVP 2 — Real-Time Operations, Notifications & Customer Portal
**Goal:** Eliminate off-platform phone/chat coordination with live updates, external notifications, and customer self-service.

**Scope (Features + TODOs):**
1. **Real-Time In-App Notifications** *(activates commented-out Channels + Redis config in `settings.py`)*
   - Enable `channels` + Redis `CHANNEL_LAYERS` + `asgi.py` WebSocket consumers.
   - Push live Toastr notifications to destination branches when a `TransportOut` departs (`StartTransportOut`) or arrives (`ConfirmArrival`), and to finance users when a COD payment is submitted/approved.
2. **Background Jobs & Multi-Channel Alerts** *(README TODO)*
   - Introduce Celery + Redis for asynchronous email/SMS/WhatsApp notifications to shippers & consignees on `Created`, `Departed`, `Arrived`, and `SignedFor`.
3. **Customer & Partner Self-Service Portal** *(README TODO)*
   - Public/authenticated tracking page by Waybill ID + phone verification (showing sanitized `WaybillRouting` timeline & ePOD).
   - Authenticated VIP `Customer` portal: submit pickup/booking requests (feeding MVP 1's `Pending Confirmation` queue), view COD payout status (`CargoPricePayment`), view loyalty points (`CustomerScoreLog`), and download receipts/invoices.
4. **Live Driver / GPS Milestone Updates & Shipment Threads** *(README TODO)*
   - Mobile-friendly driver check-in view to update `TransportOut` location/ETA milestones and shipment-level internal comment threads on `detail_waybill` / `detail_transport_out`.

**Exit Criteria:** Customers can self-track shipments and download receipts without calling staff; branches receive real-time dispatch/arrival alerts; heavy notifications run asynchronously via Celery.

---

### MVP 3 — REST API Ecosystem, Profitability & Bulk Data Exchange
**Goal:** Open PravahOS to external ERPs/accounting platforms and provide unit-economics visibility.

**Scope (Features + TODOs):**
1. **REST API & Webhooks** *(activates commented-out `rest_framework` + `django_filters` in `settings.py`)*
   - Expose versioned `/api/v1/` endpoints (Waybills, Dispatches, Tracking, Payments, Customers, Departments) using Django REST Framework with token/JWT authentication and OpenAPI/Swagger documentation (`drf-spectacular`).
   - Add outbound webhooks for key lifecycle events (`waybill.created`, `dispatch.started`, `waybill.arrived`, `waybill.signed_for`, `payment.settled`).
2. **Estimated vs. Actual Cost & Profitability Reporting** *(README TODO)*
   - Add trip-level expense tracking (fuel, driver allowance, tolls, third-party linehaul) on `TransportOut` and allocate cost per waybill to compute gross margin alongside the existing `ReportTable*` views.
3. **Bulk Import/Export & Freight Standards** *(README TODO)*
   - Bulk CSV/Excel waybill import with validation preview; standardized JSON/EDI 204 (Load Tender) & EDI 214 (Shipment Status) adapters.
4. **Platform Modernization**
   - Replace custom `ExpireLruCache` ([utils/common/expire_lru_cache.py](utils/common/expire_lru_cache.py)) with Django's Redis cache backend so multi-worker deployments share cache invalidation safely.

**Exit Criteria:** External systems can create bookings and subscribe to status webhooks via documented OpenAPI endpoints; finance reports show margin per dispatch and per waybill.

---

### MVP 4 — Intelligent Automation, AI & Compliance
**Goal:** Reduce manual entry errors, automate compliance checks, and surface predictive operational insights.

**Scope (Features + TODOs):**
1. **OCR / AI Document Pre-Fill** *(README TODO)*
   - Upload supplier invoices, packing lists, or AWBs on `add_waybill` to auto-extract shipper, consignee, cargo name, pieces, weight, and volume into `WaybillForm`.
2. **Immutable Audit Trail & Compliance Checklists** *(README TODO)*
   - Append-only audit log for sensitive edits (freight overrides, COD settlements, permission changes) plus configurable pre-dispatch compliance gates (ID verification, tax/e-waybill doc check).
3. **Predictive Delay Alerts & AI Status Assistant** *(README TODO)*
   - Historical transit-time benchmarking by `(src_department, dst_department)` to flag overdue `In Transit` dispatches before SLA breach.
   - Natural-language status & analytics assistant integrated into the `⌘K` Command Menu (e.g., *"Show unpaid COD waybills for Mumbai branch"*).

**Exit Criteria:** Operators can create waybills from uploaded documents in one click; overdue dispatches trigger proactive alerts; every financial and permission change has an immutable audit record.

---

## 3. Summary Matrix

| Phase | Focus | Key Unlocks | Primary Modules Affected |
|---|---|---|---|
| **MVP 1** | Core Fulfillment, Printing & Hardening | Printable receipts/labels, ePOD, exceptions, real `Pending Confirmation` queue, security & tests | `logistics/views.py`, `apis.py`, `models.py`, `custom.js`, `settings.py`, `tests.py` |
| **MVP 2** | Real-Time Ops & Customer Portal | Live WebSockets, SMS/Email/WhatsApp alerts, customer tracking & booking portal | `pravahos/asgi.py`, `settings.py` (Channels/Celery), new `portal/` views & templates |
| **MVP 3** | APIs, Webhooks & Cost Analytics | DRF OpenAPI, ERP webhooks, trip cost vs. revenue margins, bulk import/EDI | `settings.py` (DRF), new `api_v1/`, `TransportOut` cost models, `report_table/` |
| **MVP 4** | AI Automation & Compliance | OCR waybill intake, immutable audit log, delay prediction, `⌘K` AI assistant | `add_waybill`, `WaybillRouting`/audit models, `⌘K` command menu |

