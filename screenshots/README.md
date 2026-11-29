# PravahOS screenshots

These are unedited browser captures of the running PravahOS application, taken on 29 November 2026. They show the local demonstration dataset, not another product or generated interface mockups.

| File | Screen | Data shown |
|---|---|---|
| `pravahos-overview.jpg` | Operations overview | Seeded shipments, exceptions and financial totals |
| `pravahos-shipments.jpg` | Shipment management | Seeded air, ocean and road shipments |
| `pravahos-accounting.jpg` | Accounting overview | Demonstration INR books; illustrative company identity |
| `pravahos-carrier-demo.jpg` | Carrier integrations | Local simulator with a `SIM-` reference; no live DHL connection |
| `pravahos-delay-intelligence.jpg` | Delay intelligence | Explicit synthetic demonstration model and evaluation |

To recreate the demonstration, start a fresh checkout with `./start.ps1 -DemoFeatures`. Sign in as the documented operator account. Open `/`, `/shipments/`, `/accounting/`, `/integrations/` and `/intelligence/?demo=1` to capture the corresponding screens. Create a simulated carrier booking from an active shipment to populate the integrations table.

Overview and accounting captures use the browser viewport. The remaining images show the full page. The obsolete `P0.png` through `P4.png` previews have been replaced.

The courier integration update adds unedited captures of `/book` and `/bookings/new/`: `pravahos-courier-booking.png` and `pravahos-freight-booking.png` at 1440 px, and `pravahos-courier-mobile.png` at 390 px. They use the shared workspace shell and the same local demo dataset. Browser layout checks also cover 320 px, 768 px and larger text on phones.

`pravahos-live-notifications.png` captures the admin notification inbox after a separate phone browser confirmed pickup and signed delivery against another server process sharing the same database. The browser test also verified live counters, timeline, delivery-proof visibility, reconnect replay and per-admin read state.
