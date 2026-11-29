# Carrier, OCR, prediction and accounting operations

## Local start

From the checkout, run `./start.ps1`. This updates local dependencies, migrates the database and preserves existing demo accounts. `./start.ps1 -DemoFeatures` also posts only the known demo shipments to demo books and trains a clearly labeled synthetic model. A real company profile prevents the accounting demo seeder from posting into your books.

The demo books/model are already populated in the local workspace used during implementation. They are runtime data, ignored by Git. A new checkout must run the seed commands to recreate them.

## Use without a DHL account

The default carrier mode is now `demo`. No business registration, DHL account, API key or verification is needed for the local project demonstration. If an existing `.env` contains `DHL_ENVIRONMENT=test`, change that line to `DHL_ENVIRONMENT=demo` and restart Django.

1. Open Integrations to calculate clearly labelled sample rates. These are illustrative local prices, not DHL quotations.
2. Open an active shipment and choose Create simulated booking. No company/contact details are needed for this local simulation.
3. Download the PDF demo label. It states SIMULATED - NOT VALID FOR SHIPPING and contains no valid postage or carrier barcode.
4. Use Advance demo checkpoint to step through booking, pickup, transit and delivery. Refreshing the page and background jobs never advance the simulator by themselves. Internal operational milestones remain unchanged.
5. After the simulated delivery checkpoint, Generate simulated POD creates a PDF stating that there is no actual signature or real delivery. Document review remains manual.

Simulated references start with `SIM-`, and each consignment retains its `demo` environment. The simulator makes no HTTP requests or real bookings. Real tracking numbers cannot be attached to the simulator, and `SIM-` references cannot be attached to real DHL accounts. Existing real/test consignments keep their original environment.

## Optional real DHL Express

Implemented MyDHL REST operations: one-piece rates, one-parcel shipment creation with a PDF label, tracking refresh and proof-of-delivery retrieval. International goods include one declared commodity, HS code, country of manufacture and a commercial invoice reference. Terms are DAP; pickup is not requested. This is not a generic adapter for sea carriers, airlines or customs agencies.

1. Obtain MyDHL API credentials and a DHL Express account from the [DHL developer portal](https://developer.dhl.com/api-reference/mydhl-api-dhl-express). DHL's [MyDHL overview](https://www.dhl.de/en/geschaeftskunden/express/business-loesungen/mydhlapi.html) describes the provider onboarding and supported services.
2. Add `DHL_API_USERNAME`, `DHL_API_PASSWORD`, `DHL_ACCOUNT_NUMBER` and `DHL_ENVIRONMENT=test` to the project's ignored `.env`. Restart Django after changing environment configuration. Do not put credentials into code or the database.
3. Open Integrations → Get DHL rates. Confirm account/service eligibility with DHL in its test environment.
4. On a shipment, approve its required documents, then choose Create DHL booking. Enter contact addresses, parcel dimensions and the product code returned by DHL. Alternatively attach an existing tracking number without making a new booking.
5. Sync checkpoints from the shipment or use `python manage.py sync_carriers --username operator`. Retrieved POD documents remain pending until staff approval. External checkpoints do not bypass internal document/delivery gates.
6. Only after your account is ready, set `DHL_ENVIRONMENT=live`. The booking form requires an explicit live-booking selection. Live creation can incur DHL charges. No live shipments were created during implementation.

The adapter uses fixed DHL HTTPS hosts, Basic authentication, bounded connection/read timeouts and GET-only retries. It never follows redirects with credentials. An uncertain booking result is persisted and blocks another submission, including submissions with a different form key. Check the DHL account and attach its tracking number to resolve an uncertain result. A successful booking is retained if label persistence fails.

No DHL credentials were supplied for this task. Tests use representative mocked responses and verify request construction, authentication setup, duplicate handling and error paths; they do not establish provider certification or live compatibility. Provider-specific validation and onboarding remain necessary.

## OCR

PDF text is extracted locally with PDFium. Pages with little embedded text are rasterized and passed to the bundled RapidOCR/ONNX CPU models. PNG/JPEG uploads use the same recognizer. No uploaded document is sent to an OCR vendor.

Uploads are limited to 5 MB; OCR supports at most 10 PDF pages and 20 megapixels per rendered image. Large documents must be split. Extracted text, mean recognition confidence, processing status and candidate invoice/AWB/GSTIN/amount/weight fields are stored with the document. Failed parsing is visible and retryable. Recognition confidence is not a guarantee of field correctness.

Staff can choose Review as invoice draft to confirm candidate values using the normal validated invoice form. An extracted total may include GST, so the taxable amount is explicitly reviewed. OCR never approves documents, posts an invoice, changes a waybill, or marks a shipment delivered automatically.

`python manage.py process_documents` processes pending extractions. Tests run real OCR on a generated image and an image-only PDF, as well as checking malformed input and approval isolation. The pinned `rapidocr_onnxruntime` distribution includes the recognition models, so runtime inference needs no model download. See the [RapidOCR project](https://github.com/RapidAI/RapidOCR).

## Predictive delay model

Open Delay intelligence and download the CSV template. Required columns:

```text
external_id,booked_on,promised_on,delivered_on,mode,origin,destination,weight
```

Dates use `YYYY-MM-DD`; modes are `road`, `air`, or `sea`; weight is kilograms. Import actual completed historical shipments with stable IDs. Imports reject changed data under an existing ID, invalid dates and invalid weights. Re-importing identical rows is safe. Future manual internal delivery confirmations add historical outcomes automatically.

Training requires at least 40 completed shipments, at least five examples of each class in training, and both classes in the chronological holdout. The most recent 20% of rows form the holdout. Only training outcomes available before that cutoff are used, reducing temporal leakage.

The logistic regression uses mode, origin, destination, planned duration, log weight and booking weekday. Model weights, preprocessing statistics, feature names, version, dataset size and held-out Brier/AUC/accuracy metrics are persisted as JSON. No pickle files or executable uploaded model artifacts are loaded. The interface compares Brier score with a constant late-rate baseline and flags unseen routes and a model that failed to improve on baseline. These are estimates, not operational guarantees.

CLI training: `python manage.py train_delays --csv path/to/history.csv`. `python manage.py train_delays --demo` generates a synthetic demonstration model. Demo models are excluded from normal shipment predictions and the assistant; `intelligence/?demo=1` is an explicit staff-only demonstration view. A newly initialized installation has no production model until real data is provided.

References: [scikit-learn logistic regression](https://scikit-learn.org/stable/modules/generated/sklearn.linear_model.LogisticRegression.html), [probability evaluation and calibration](https://scikit-learn.org/stable/modules/calibration.html).

## India / INR accounting

Configure Accounting → Company setup, then enter customer billing addresses, GSTINs and state codes in customer administration. Demo identity values are illustrative and must not be used as actual tax identities.

- Invoice creation produces a draft. Post to books validates the GST fields and stores supplier/customer snapshots. Posting debits trade receivables, credits net freight revenue and credits the selected output GST accounts. Revenue/profit exclude GST.
- CGST/SGST is used for a configured same-state supply, IGST for an interstate supply. Operators enter the classification, place of supply and tax rate. Rates are not hardcoded as universally applicable. Exempt invoices require a zero rate.
- Record partial or full receipts against invoices. Entries debit bank and credit receivables. Overpayments, duplicate-key conflicts and nonpositive amounts are rejected; exact replays are safe. These actions record payments already received; they do not initiate a bank transfer.
- Credit notes reduce unpaid invoices and reverse net revenue and GST. Full-credit rounding clears remaining tax exactly. Credits exceeding the unpaid balance are rejected; customer refunds of already-paid invoices are outside this version.
- Enter unpaid vendor costs as Supplier bills, including configured GST and input-tax eligibility. Eligible input tax posts separately; otherwise gross tax is part of expense. Record a supplier's full payment to clear payables. Direct shipment costs represent paid expenses and credit bank. Do not enter the same cost in both places.
- Manual journals support opening balances and adjustments. Every entry must balance with exactly one positive side per line. Manual reversals preserve the original entry. Source-linked postings are adjusted through their source workflow rather than arbitrary reversal.
- The accounting page provides a trial balance, general ledger, profit and loss, balance sheet, current receivables aging, payables, bank movement and GST account movement. The selected dates apply to ledger/P&L/GST; the balance sheet/trial balance are cumulative through the end date. Aging is explicitly current, including drafts.
- Import bank CSV columns `external_id,date,description,amount`. Receipts are positive and payments negative. Imports are atomic and duplicate-safe. A match requires exact equality with the journal's net bank movement and a unique unused journal/statement row.
- Period closure blocks new backdated postings through the selected date. Existing identical posting replays remain readable. Normal app/admin screens do not edit or delete posted journals.
- Export the full general ledger and GST sales register, including credit-note references. These exports are review inputs, not statutory submissions.

This is an INR bookkeeping subsystem, not multi-currency revaluation, payroll, depreciation, TDS, a statutory GST filing engine, IRN/e-invoicing or an e-way-bill service. Reverse-charge and export/SEZ tax determinations require additional workflows. Foreign-currency operational shipments are retained separately and cannot be posted into these INR books without an explicit conversion workflow. Review statutory applicability with the responsible accountant. Relevant official guidance includes [CGST invoice requirements](https://cbic-gst.gov.in/pdf/cgst-rules-18042018.pdf) and [CBIC's place-of-supply invoice circular](https://cbic-gst.gov.in/pdf/circular-cgst-90.pdf).

## Background processing and checks

`python manage.py run_worker --username operator --interval 300` processes pending document batches and polls active DHL consignments every five minutes when credentials and an active staff user exist. `--once` runs a bounded batch, useful for a system scheduler or health check. Run one worker for this local SQLite setup; multiple concurrent workers require a stronger job-claim/queue architecture.

```powershell
python manage.py check
python manage.py makemigrations --check --dry-run --noinput
python manage.py test workspace
```

Docker is optional. OCR's native Linux libraries are installed in the image. Docker Desktop was unavailable in this execution environment, so the image/Compose deployment was not run here.
