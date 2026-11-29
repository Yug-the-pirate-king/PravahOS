# Courier and workspace integration

The courier module shares Django accounts, workspace navigation and shipment records. Courier and freight booking use grouped forms and a shipment summary; courier pricing updates when route, weight or payment details change. Existing workspace users can open **Courier booking**, **Courier hub & scans**, and **Courier COD** from the navigation. Existing mobile usernames remain valid at `/mobile-login`; the first password login links the actor to a dedicated Django account. Accounts are never linked by matching names or phone numbers. Staff-created workspace users get an operations role; ordinary workspace users get a sender role. Drivers retain their assigned courier role.

## Upgrade an existing database

Back up the database and uploaded media first. Keep `DJANGO_SQLITE_PATH` set to your existing database when switching branches. The default remains `db.sqlite3`, matching the original workspace. The earlier `yug` default was `data/pravahos.db`; select that path explicitly if it contains your records.

```powershell
.\.venv\Scripts\python.exe manage.py migrate --noinput
.\.venv\Scripts\python.exe manage.py integrate_courier
```

The integration command preserves existing links and can be repeated. It imports legacy waybills, links mobile accounts, and copies existing actual costs, exceptions and proof of delivery. It does not delete records or overwrite passwords of existing Django accounts. A username collision stops the command for manual account assignment instead of adopting the account.

## Booking and delivery

- A courier booking creates one linked INR road shipment. The sender sees it in their customer workspace. Labels and receipts require an authorized account; knowing a waybill number grants no access.
- To connect an existing workspace booking, open its shipment detail and select **Connect courier**. Choose hubs, a driver and receiver details. Repeating the action reuses the existing consignment. This requires an INR road booking before transit.
- Pickup and hub scans update the workspace timeline and audit events. An assigned driver cannot scan another driver's parcel. Workspace-origin shipments keep their document approval gates; approve their required documents before dispatch.
- Verified ePOD creates an approved PDF in workspace Documents. Physical delivery remains visible in courier tracking. Completion of a workspace-origin shipment also requires its approved shipment documents.
- Public tracking accepts only opaque tracking links, not sequential IDs or waybill numbers. Operational labels and POD downloads require an authorized account. Public event streams never receive demo OTP messages.

## Accounting

Estimated courier costs stay estimates. Actual costs appear once under the same shipment, including manifest allocations. Repeating an unchanged allocation does not duplicate expenses; amounts sum to the requested allocation after rounding.

The courier quote pre-fills the workspace invoice amount. Review invoice details and configurable GST before posting with the existing workspace accounting controls. Actual courier expenses have a **Post expense** action on shipment detail, which creates the existing balanced INR journal. Posted costs cannot be silently changed; closed periods reject new allocations. Merchant COD remains a separate operational ledger and is not booked as freight revenue. No GST treatment is guessed from a courier scan.

## Demo and notifications

`DEMO_MODE=false` is the normal default. Demo inbox, console, global events and checklist require both demo mode and an administrator. Passwordless demo switching is available only when you explicitly enable demo mode. Destructive reset is disabled because parcels now link to accounting and workspace records.

`run_demo.py` / `start_pravahos.bat` explicitly enable local demo mode and bind to `127.0.0.1` by default. They use a separate `data/courier-demo.sqlite3` database unless you explicitly set `DJANGO_SQLITE_PATH`, seed the workspace and courier module, and run the backfill. For phone access on your own network, set `HOST=0.0.0.0`, `BASE_URL` to the computer's LAN address, and `DJANGO_ALLOWED_HOSTS` to the specific host/IP. In-browser camera APIs require HTTPS or localhost; a phone's native camera can open printed tracking links over a local network.

General SMS/WhatsApp notifications remain a local simulator. Delivery OTPs have an opt-in Twilio SMS adapter; without credentials, the app clearly distinguishes demo codes from real SMS and does not claim to send a text. See [SMS and documents](SMS_AND_DOCUMENTS.md). Signature/photo ePOD remains available. Live DHL still needs DHL credentials; the existing local carrier simulator works without them.

The staff operations feed uses committed database events and supports replay across separate server processes. Public tracking SSE remains process-local, with persisted-state polling as a fallback. Real SMS/WhatsApp delivery still needs a provider. See [phone scans and live updates](PHONE_AND_LIVE_UPDATES.md).

## Verification

CI runs the full Django suite, including courier and integration regressions, and checks migration drift. Browser checks cover narrow phone, tablet and desktop layouts; the offline queue is isolated by actor and preserves rejected/conflicting actions for review. Service workers cache only courier static assets, never customer pages.
