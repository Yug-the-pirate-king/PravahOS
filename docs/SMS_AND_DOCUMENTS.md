# Delivery SMS and courier documents

Scanning a parcel QR opens its tracking or driver action page. It does **not** automatically send an OTP. Pickup uses **Confirm Pickup**; the receiver OTP is only used when the parcel is **out for delivery**.

## No SMS account configured

The app cannot send a real text message without an SMS provider. Demo mode now says **Show demo OTP (no SMS)** and states that nothing is sent to a phone. Outside demo mode, SMS buttons are disabled until an administrator configures a provider. Receiver QR confirmation and signed delivery proof remain available without SMS credentials.

The admin **Integrations** page shows whether SMS is configured. Credentials are never shown in the browser.

## Connect Twilio Verify (OTP trials)

Twilio Verify generates the code, sends it, and checks the receiver's answer. Configure your ignored local `.env` file:

```dotenv
SMS_PROVIDER=twilio_verify
TWILIO_ACCOUNT_SID=AC...
TWILIO_AUTH_TOKEN=your_private_auth_token
TWILIO_VERIFY_SERVICE_SID=VA...
SMS_DEFAULT_COUNTRY_CODE=+91
```

Use a six-digit Verify service. No sender number is required for this adapter. Restart the server after changing `.env`. On trial accounts, verify the receiver's phone in **Identity > Verify > Overview > Try out Verify** first. Current trials use a standard template and have limited free units; see [Twilio's trial guide](https://www.twilio.com/docs/usage/trials/try-out-verify).

Book with that verified receiver number, move the parcel to **Out for delivery**, then select **Send receiver SMS OTP** on the driver's scan page. Enter the SMS code and select **Verify OTP & Mark Delivered**. Scanning alone does not send a message. Verify's `pending` status means the code awaits confirmation; it is not a handset delivery receipt. Successful confirmation updates the existing admin notification stream.

The app stores the provider verification reference and checks that exact reference with Twilio. It never stores or exposes Twilio's code. A rejected code or unavailable provider cannot mark a parcel delivered. Automated tests mock Twilio; an actual handset test needs your verified phone.

If a token was shared, rotate it in Twilio, replace `TWILIO_AUTH_TOKEN` locally, and restart. Never commit `.env`.

## Connect Twilio custom SMS

Create and configure an SMS-capable account and sender with your chosen provider. The included adapter uses Twilio's documented [Messages API](https://www.twilio.com/docs/messaging/api/message-resource).

Set these values locally in `.env`; do not commit the file or paste credentials into chat:

```dotenv
SMS_PROVIDER=twilio
TWILIO_ACCOUNT_SID=your_account_sid
TWILIO_AUTH_TOKEN=your_auth_token
TWILIO_FROM_NUMBER=your_sms_sender_number
SMS_DEFAULT_COUNTRY_CODE=+91
```

If you use a Messaging Service, set `TWILIO_MESSAGING_SERVICE_SID` instead of `TWILIO_FROM_NUMBER`. Restart the server after changing configuration. Provider sender approval, account restrictions, destination permissions and message charges are managed by the SMS provider. The app does not create a provider account or purchase credits.

Enter the receiver's actual phone number when booking. Local ten-digit Indian numbers are normalized to `+91`; international numbers should include their country code.

At delivery, the assigned driver selects **Send receiver SMS OTP**. The app submits the code to the provider and displays its delivery status. It never shows a real receiver code to the driver or admin. Codes are stored as hashes, expire, and have attempt limits. Resends are limited to avoid accidental duplicate messages. If provider acceptance is uncertain, the app reports that uncertainty and waits before allowing a resend; it does not claim success.

No live SMS has been verified without real credentials. Automated tests cover the provider request, rejection, timeout, cooldown, status checking and OTP confirmation with mocked provider responses.

## Which PDF should I print?

- **Booking receipt (A4/A5):** a readable handover record with sender/receiver details, full wrapped addresses, freight estimate, separate merchant COD, signatures and a tracking QR. This is not a tax invoice; use workspace accounting to issue the final invoice.
- **Parcel label (4 x 6 inches):** a compact sticker for the outside of a parcel. Print at actual size on matching label paper; do not stretch it to fill an A4 sheet.
- **Proof of delivery:** available after verified delivery, with receiver details, verification method, recorded signature/photo when available, and complete shipment history. Download requires an authorized account.

The documents now use embedded Noto fonts, proper line wrapping, reliable vector QR codes, local timezone labels and paginated history. Noto fonts are bundled under the SIL Open Font License; see `courier/fonts/LICENSE.txt`.

Existing app-generated delivery-proof documents can be refreshed without changing document IDs or approvals:

```powershell
.\.venv\Scripts\python.exe manage.py migrate --noinput
.\.venv\Scripts\python.exe manage.py refresh_courier_pdfs
```

The normal launchers also perform this refresh. Old files remain in storage so the pre-upgrade database backup can still reference them. Uploaded customer documents are not rewritten.
