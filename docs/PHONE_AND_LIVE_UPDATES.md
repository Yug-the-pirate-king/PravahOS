# Phone scans and live admin updates

Run the app on **one laptop or a hosted server**. The driver uses a browser on their phone; no Python, local server or app installation is needed on the phone.

```text
Driver phone → app server → shared database → live admin feed → laptop browser
```

## Same Wi-Fi: laptop hosts the app

From the project folder on your laptop:

```powershell
.\start_phone.ps1 -Demo
```

This uses the separate courier demo database and prints two addresses:

- **Laptop admin:** `http://localhost:8000/` — sign in as `operator` with the documented demo password.
- **Phone driver:** `http://<laptop-Wi-Fi-IP>:8000/mobile-login` — sign in as the assigned driver, e.g. `driver_raj / demo123` in the demo.

For your existing workspace data, omit `-Demo`. If automatic network detection selects a VPN or the wrong adapter, provide your laptop's Wi-Fi IPv4 address explicitly:

```powershell
.\start_phone.ps1 -LaptopIP 192.168.1.20
```

Use the same Wi-Fi network on both devices and keep the laptop's server terminal running. If Windows asks about network access, allow Python on your private network. Guest Wi-Fi with client isolation may prevent devices reaching one another.

**Print or reprint the bill/label after starting phone mode.** Its QR must use the laptop IP or a hosted domain. A QR containing `localhost` or `127.0.0.1` points back to whichever device scans it, so it cannot connect a phone to your laptop. The launcher sets `BASE_URL` and the explicit allowed hosts for newly generated labels.

The phone's native camera can open the printed QR link. The optional camera embedded in a webpage requires HTTPS or localhost; normal LAN HTTP can use the phone's native camera instead.

## Pickup and delivery

1. Keep the admin dashboard, shipment list or shipment detail open on the laptop. The header shows **Live** when connected.
2. The signed-in driver scans the shipment's QR and taps **Confirm Pickup**. Opening a QR alone does not change a shipment.
3. The admin sees the updated status, timeline, activity and a pickup notification automatically.
4. Out-for-delivery and verified delivery also create notifications. Signature/photo ePOD supports delivery without a live SMS provider; real SMS OTP sending requires an SMS provider account. See [SMS setup](SMS_AND_DOCUMENTS.md).
5. The notification bell keeps recent notifications and an unread count. **Mark all read** is stored per admin account. The server records events only as part of successful shipment transactions; duplicate/offline replays do not create duplicate notifications.

Unsaved notes and selected upload files are preserved during live updates. If an edited form cannot safely be replaced, an inline message explains that the shipment changed while the draft was kept.

## Notifications and reconnects

Live updates normally arrive in roughly a second on a responsive local network. The live feed reads committed database events, so a phone request and an admin connection can be handled by separate server processes. Reconnecting resumes from the last event ID. A three-second fallback checks persisted state when streaming is unavailable.

In-app toasts and the inbox work while the admin page is open. Select **Enable desktop alerts** in the bell panel to allow browser/system alerts when the admin tab is in the background. Desktop alerts require browser permission and a secure context (HTTPS or `localhost`). They are not push notifications to a closed browser; unread notifications remain in the database for the next visit.

Only active staff accounts can access the operations stream, notification inbox or read-state API. Public tracking and customer accounts cannot subscribe to the admin feed. OTPs and private QR tokens are excluded from notification payloads.

## Different networks

If the driver uses mobile data or another Wi-Fi network, a private laptop IP will not be reachable. Deploy the app to a public **HTTPS** address and set `BASE_URL` to that address. Both devices then sign into the hosted app; QR labels use the same stable domain.

For deployment, use an ASGI server or a server with enough concurrent threads/workers for long-lived streams. Disable reverse-proxy buffering on `/api/v1/operations/stream/` and allow connections lasting at least 60 seconds. The endpoint supports WSGI and ASGI, sends keepalives, and reconnects automatically. No in-memory event bus or Redis is needed for this admin feed.

![Admin receives pickup and verified delivery notifications without reloading](../screenshots/pravahos-live-notifications.png)
