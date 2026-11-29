import csv
import io
import uuid
from datetime import date
from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction, IntegrityError
from django.http import FileResponse, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from .views import staff_only
from .models import (Shipment, Document, Invoice, CarrierConsignment, DelayModel, DelayTrainingRow, AccountingProfile,
    JournalEntry, JournalLine, SupplierBill, BankTransaction, CreditNote, Account)
from .feature_forms import (AccountingProfileForm, ReceiptForm, CreditNoteForm, SupplierBillForm, JournalForm, CSVForm, RateForm, DHLBookingForm)
from . import accounting, carriers, prediction
from .services import visible_shipments, record


def form_page(request, form, title, submit="Save", description=""):
    return render(request, "workspace/feature_form.html", {"page": title, "form": form, "submit_label": submit, "description": description})


@staff_only
def company(request):
    profile = AccountingProfile.objects.first()
    form = AccountingProfileForm(request.POST or None, instance=profile)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            # Financial identity is snapshotted on each posted invoice.
            form.save()
            accounting.chart()
        messages.success(request, "Accounting company profile saved.")
        return redirect("workspace:accounting")
    return form_page(request, form, "Accounting company", description="Set the supplier identity used on INR invoices. Posted invoices retain their original company snapshot.")


@staff_only
def accounting_home(request):
    accounting.chart()
    try:
        end = date.fromisoformat(request.GET.get("end", str(timezone.localdate())))
        start = date.fromisoformat(request.GET.get("start", str(date(end.year if end.month >= 4 else end.year - 1, 4, 1))))
        if start > end: raise ValueError()
    except ValueError:
        return HttpResponse("Enter valid report dates with start before end.", status=400)
    trial = accounting.trial_balance(end=end)
    period = accounting.trial_balance(start=start, end=end)
    revenue = -sum((r["balance"] for r in period if r["account"].kind == "income"), Decimal(0))
    expense = sum((r["balance"] for r in period if r["account"].kind == "expense"), Decimal(0))
    assets = sum((r["balance"] for r in trial if r["account"].kind == "asset"), Decimal(0))
    liabilities = -sum((r["balance"] for r in trial if r["account"].kind == "liability"), Decimal(0))
    equity = -sum((r["balance"] for r in trial if r["account"].kind == "equity"), Decimal(0))
    retained = -sum((r["balance"] for r in trial if r["account"].kind in {"income", "expense"}), Decimal(0))
    aging = {"Current": Decimal(0), "1–30 days": Decimal(0), "31–60 days": Decimal(0), "61–90 days": Decimal(0), "Over 90 days": Decimal(0)}
    invoices = Invoice.objects.filter(shipment__currency="INR").select_related("shipment__customer").prefetch_related("payments", "credit_notes")
    for invoice in invoices:
        if invoice.balance:
            days = (timezone.localdate() - invoice.due).days
            band = "Current" if days <= 0 else "1–30 days" if days <= 30 else "31–60 days" if days <= 60 else "61–90 days" if days <= 90 else "Over 90 days"
            aging[band] += invoice.balance
    tax_rows = [{"name": r["account"].name, "amount": -r["balance"] if r["account"].kind == "liability" else r["balance"]} for r in period if r["account"].code.startswith(("12", "21"))]
    bank_lines = JournalLine.objects.filter(account__code="1000", entry__date__gte=start, entry__date__lte=end)
    from django.db.models import Sum
    bank_totals = bank_lines.aggregate(receipts=Sum("debit"), payments=Sum("credit"))
    ledger = JournalLine.objects.select_related("entry", "account").filter(entry__date__gte=start, entry__date__lte=end).order_by("entry__date", "entry_id", "pk")
    account_code = request.GET.get("account", "")
    if account_code: ledger = ledger.filter(account__code=account_code)
    return render(request, "workspace/accounting.html", {"page": "Accounting", "profile": AccountingProfile.objects.first(), "trial": trial, "start": start, "end": end,
        "revenue": revenue, "expense": expense, "profit": revenue - expense, "assets": assets, "liabilities": liabilities,
        "equity": equity, "retained": retained, "balance_check": assets - liabilities - equity - retained,
        "debits": sum((r["debit"] for r in trial), Decimal(0)), "credits": sum((r["credit"] for r in trial), Decimal(0)),
        "aging": aging, "tax_rows": tax_rows, "bank_totals": bank_totals, "ledger": ledger[:300], "accounts": Account.objects.order_by("code"), "selected_account": account_code,
        "bills": SupplierBill.objects.select_related("shipment").order_by("due"), "bank_transactions": BankTransaction.objects.select_related("matched_entry").order_by("-date")[:100],
        "bank_entries": JournalEntry.objects.filter(lines__account__code="1000", banktransaction__isnull=True).distinct()[:200]})


@staff_only
@require_POST
def post_invoice(request, pk):
    invoice = get_object_or_404(Invoice, pk=pk)
    try:
        with transaction.atomic():
            entry = accounting.post_invoice(invoice, request.user)
            messages.success(request, f"Invoice posted to journal {entry.pk}.")
    except ValueError as error:
        messages.error(request, str(error))
    return redirect("workspace:detail", pk=invoice.shipment_id)


@staff_only
def receipt(request, pk):
    invoice = get_object_or_404(Invoice, pk=pk)
    form = ReceiptForm(request.POST or None, initial={"amount": invoice.balance, "key": uuid.uuid4()})
    if request.method == "POST" and form.is_valid():
        try:
            accounting.receive_payment(invoice, user=request.user, **form.cleaned_data)
            messages.success(request, "Receipt posted and invoice balance updated.")
            return redirect("workspace:detail", pk=invoice.shipment_id)
        except ValueError as error: form.add_error(None, str(error))
    return form_page(request, form, f"Receipt · {invoice.number}", "Post receipt", f"Unpaid balance: INR {invoice.balance}. This records a payment already received; it does not transfer money.")


@staff_only
def credit_note(request, pk):
    invoice = get_object_or_404(Invoice, pk=pk)
    form = CreditNoteForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            accounting.credit_invoice(invoice, user=request.user, **form.cleaned_data)
            messages.success(request, "Credit note posted.")
            return redirect("workspace:detail", pk=invoice.shipment_id)
        except ValueError as error: form.add_error(None, str(error))
    return form_page(request, form, f"Credit note · {invoice.number}", "Issue credit note", "The original invoice tax rate is applied. Credits reduce the unpaid invoice balance and reverse revenue and GST.")


@staff_only
def supplier_bill(request):
    form = SupplierBillForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                bill = form.save()
                accounting.post_bill(bill, request.user)
                record(bill.shipment, request.user, f"Supplier bill {bill.number} posted")
            messages.success(request, "Supplier bill posted to payables.")
            return redirect("workspace:accounting")
        except ValueError as error: form.add_error(None, str(error))
    return form_page(request, form, "Supplier bill", "Post supplier bill", "Record unpaid carrier/vendor expenses here. Direct paid expenses belong in the shipment cost form; enter each expense once.")


@staff_only
@require_POST
def pay_supplier(request, pk):
    bill = get_object_or_404(SupplierBill, pk=pk)
    try:
        accounting.pay_bill(bill, request.user)
        messages.success(request, "Supplier payment recorded.")
    except ValueError as error: messages.error(request, str(error))
    return redirect("workspace:accounting")


@staff_only
def journal(request):
    accounting.chart()
    form = JournalForm(request.POST or None, initial={"key": uuid.uuid4()})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            accounting.post_entry(key=f"manual:{d['key']}", date=d["date"], description=d["description"], lines=[(d["debit_account"].code, d["amount"], 0), (d["credit_account"].code, 0, d["amount"])], user=request.user)
            messages.success(request, "Balanced journal posted.")
            return redirect("workspace:accounting")
        except ValueError as error: form.add_error(None, str(error))
    return form_page(request, form, "Manual journal", "Post journal", "Use this for opening balances and adjustments. Source invoices and bills post their own journals.")


@staff_only
@require_POST
def reverse_journal(request, pk):
    entry = get_object_or_404(JournalEntry, pk=pk)
    try:
        accounting.reverse_entry(entry, request.user, timezone.localdate())
        messages.success(request, "Reversing journal posted; the original is preserved.")
    except ValueError as error: messages.error(request, str(error))
    return redirect("workspace:accounting")


@staff_only
@require_POST
def close_period(request):
    try:
        date_value = date.fromisoformat(request.POST.get("date", ""))
        with transaction.atomic():
            profile = AccountingProfile.objects.select_for_update().first()
            if not profile: raise ValueError("Configure the company first.")
            if date_value > timezone.localdate() or (profile.closed_through and date_value <= profile.closed_through):
                raise ValueError("Choose a date after the existing lock and no later than today.")
            profile.closed_through = date_value
            profile.save(update_fields=["closed_through"])
        messages.success(request, "Accounting period locked through " + str(date_value))
    except ValueError as error: messages.error(request, str(error))
    return redirect("workspace:accounting")


def csv_response(name, header, rows):
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    writer = csv.writer(response)
    writer.writerow(header)
    for row in rows:
        writer.writerow(["'" + str(value) if str(value).startswith(("=", "+", "@", "\t", "\r")) else value for value in row])
    return response


@staff_only
def ledger_export(request):
    rows = JournalLine.objects.select_related("entry", "account").order_by("entry__date", "entry_id", "pk")
    return csv_response("general-ledger.csv", ["Date", "Journal", "Description", "Account", "Debit INR", "Credit INR"],
        ([r.entry.date, r.entry_id, r.entry.description, str(r.account), r.debit, r.credit] for r in rows))


@staff_only
def gst_export(request):
    keys = list(JournalEntry.objects.filter(key__startswith="invoice:").values_list("key", flat=True))
    invoices = Invoice.objects.filter(pk__in=[int(k.split(":")[1]) for k in keys]).select_related("shipment__customer")
    rows = []
    for i in invoices:
        tax = i.tax_components
        rows.append(["Invoice", i.number, i.issued_on, i.customer_snapshot.get("gstin", ""), i.customer_snapshot.get("name", ""), i.place_of_supply, i.sac, i.amount, i.tax_rate, tax.get("CGST", 0), tax.get("SGST", 0), tax.get("IGST", 0), i.total, ""])
    for note in CreditNote.objects.select_related("invoice"):
        components = {l.account.code: l.debit for l in note.entry.lines.select_related("account")}
        i = note.invoice
        rows.append(["Credit note", note.number, note.date, i.customer_snapshot.get("gstin", ""), i.customer_snapshot.get("name", ""), i.place_of_supply, i.sac, -note.amount, i.tax_rate, -components.get("2101", 0), -components.get("2102", 0), -components.get("2103", 0), -note.total, i.number])
    return csv_response("gst-sales-register.csv", ["Type", "Number", "Date", "Customer GSTIN", "Customer", "Place of supply", "SAC", "Taxable INR", "Rate", "CGST", "SGST", "IGST", "Total INR", "Original invoice"], rows)


@staff_only
def bank_import(request):
    form = CSVForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            reader = csv.DictReader(io.StringIO(form.cleaned_data["file"].read().decode("utf-8-sig")))
            if not reader.fieldnames or set(["external_id", "date", "description", "amount"]) - set(reader.fieldnames):
                raise ValueError("CSV columns: external_id,date,description,amount. Receipts positive, payments negative.")
            rows, seen = [], set()
            for index, row in enumerate(reader, 2):
                if index > 10001: raise ValueError("Maximum 10,000 bank rows.")
                value = {"external_id": row["external_id"].strip(), "date": date.fromisoformat(row["date"]), "description": row["description"].strip(), "amount": accounting.money(row["amount"])}
                if not value["external_id"] or len(value["external_id"]) > 100 or value["external_id"] in seen or not value["amount"] or len(value["description"]) > 250:
                    raise ValueError(f"Invalid or duplicate bank row {index}.")
                rows.append(value)
                seen.add(value["external_id"])
            with transaction.atomic():
                for values in rows:
                    existing = BankTransaction.objects.filter(external_id=values["external_id"]).first()
                    if existing and any(getattr(existing, k) != v for k, v in values.items()): raise ValueError("Existing bank ID has different data.")
                    BankTransaction.objects.get_or_create(external_id=values["external_id"], defaults=values)
            messages.success(request, f"Imported {len(rows)} bank rows. Existing identical rows were preserved.")
            return redirect("workspace:accounting")
        except (ValueError, UnicodeError, KeyError) as error: form.add_error(None, str(error))
    return form_page(request, form, "Import bank statement", "Import CSV", "Columns: external_id,date,description,amount. Dates use YYYY-MM-DD; receipts are positive and payments negative. Match imported rows to ledger entries after import.")


@staff_only
@require_POST
def bank_match(request, pk):
    get_object_or_404(BankTransaction, pk=pk)
    try:
        accounting.reconcile(pk, int(request.POST.get("entry", "")))
        messages.success(request, "Bank row reconciled.")
    except (ValueError, JournalEntry.DoesNotExist) as error: messages.error(request, str(error))
    return redirect("workspace:accounting")


@staff_only
def predictions(request):
    form = CSVForm(request.POST or None, request.FILES or None)
    if request.method == "POST":
        try:
            if request.POST.get("action") == "train":
                model = prediction.train()
                messages.success(request, f"Trained model {model.version}; held-out Brier score {model.evaluation['brier']:.3f}.")
                return redirect("workspace:predictions")
            if form.is_valid():
                count = prediction.import_history(form.cleaned_data["file"].read().decode("utf-8-sig"))
                messages.success(request, f"Imported {count} new historical outcomes.")
                return redirect("workspace:predictions")
        except (ValueError, UnicodeError) as error: form.add_error(None, str(error))
    demo_mode = request.GET.get("demo") == "1"
    model = DelayModel.objects.filter(is_demo=demo_mode).first()
    return render(request, "workspace/predictions.html", {"page": "Delay intelligence", "form": form, "model": model, "demo_mode": demo_mode,
        "models": DelayModel.objects.all()[:10], "history_count": DelayTrainingRow.objects.filter(is_demo=False).count(),
        "predictions": [{"shipment": s, "result": prediction.predict(s, include_demo=demo_mode)} for s in Shipment.objects.exclude(status__in=["delivered", "cancelled"])[:50]]})


@staff_only
def history_template(request):
    return csv_response("delay-history-template.csv", prediction.FIELDS, [])


@staff_only
@require_POST
def retry_ocr(request, pk):
    document = get_object_or_404(Document, pk=pk)
    from .ocr import process_document
    document = process_document(document)
    record(document.shipment, request.user, f"Document extraction retried: {document.extraction_status}")
    messages.success(request, "Extraction finished. Review suggestions before applying them.")
    return redirect("workspace:detail", pk=document.shipment_id)


@staff_only
def extracted_invoice(request, pk):
    doc = get_object_or_404(Document, pk=pk)
    from .forms import InvoiceForm
    initial = {"number": doc.extracted_fields.get("invoice_number", ""), "amount": doc.extracted_fields.get("amount", ""), "tax_rate": 0}
    form = InvoiceForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            invoice = form.save(commit=False)
            invoice.shipment = doc.shipment
            invoice.save()
            record(doc.shipment, request.user, f"Invoice {invoice.number} created after reviewing extracted document fields")
        return redirect("workspace:detail", pk=doc.shipment_id)
    return form_page(request, form, "Review extracted invoice", "Create invoice draft", "The extracted total may include tax. Confirm the taxable amount, tax rate and invoice number against the original document. Nothing is posted automatically.")


@staff_only
def dhl_rates(request):
    form = RateForm(request.POST or None)
    products = None
    if request.method == "POST" and form.is_valid():
        try: products = carriers.adapter().rates(form.cleaned_data).get("products", [])
        except carriers.CarrierError as error: form.add_error(None, str(error))
    return render(request, "workspace/dhl_rates.html", {"page": "Demo carrier rates" if carriers.environment() == "demo" else "DHL Express rates", "form": form, "products": products, "environment": carriers.environment()})


@staff_only
def dhl_booking(request, pk):
    shipment = get_object_or_404(Shipment, pk=pk)
    if carriers.environment() == "demo":
        return render(request, "workspace/demo_booking.html", {"page": "Simulated carrier booking", "shipment": shipment})
    form = DHLBookingForm(request.POST or None, initial={"key": uuid.uuid4(), "weight": shipment.weight, "description": shipment.cargo, "origin_country": "IN", "destination_country": shipment.country})
    if request.method == "POST" and form.is_valid():
        try:
            from .services import compliance
            if compliance(shipment): raise carriers.CarrierError("Approve the required shipment documents before making a carrier booking.")
            if shipment.status in {"delivered", "cancelled"}: raise carriers.CarrierError("Completed shipments cannot be booked with DHL.")
            consignment = carriers.book_shipment(shipment, form.payload(), form.cleaned_data["key"], request.user)
            messages.success(request, f"DHL {consignment.environment} booking created: {consignment.tracking_number}")
            return redirect("workspace:detail", pk=pk)
        except (ValueError, IntegrityError) as error: form.add_error(None, str(error) if isinstance(error, ValueError) else "This consignment already exists. Verify the tracking association.")
    return form_page(request, form, f"Book DHL Express · {shipment.reference}", "Create DHL booking", f"Environment: {carriers.environment().upper()}. This creates a carrier shipment and requests a PDF label. DAP terms, one parcel and one commodity are supported. No pickup is requested.")


@staff_only
@require_POST
def dhl_attach(request, pk):
    shipment = get_object_or_404(Shipment, pk=pk)
    try:
        carriers.attach(shipment, request.POST.get("tracking_number", "").strip(), request.user)
        messages.success(request, "DHL tracking attached.")
    except (ValueError, IntegrityError) as error: messages.error(request, str(error) if isinstance(error, ValueError) else "This DHL tracking number is already attached.")
    return redirect("workspace:detail", pk=pk)


@staff_only
@require_POST
def dhl_sync(request, pk):
    consignment = get_object_or_404(CarrierConsignment, shipment_id=pk)
    try:
        count = carriers.sync_tracking(consignment, request.user)
        messages.success(request, f"{'Simulator advanced' if consignment.environment == 'demo' else 'DHL synchronized'}: {count} new checkpoints. Internal shipment status is unchanged.")
    except carriers.CarrierError as error: messages.error(request, str(error))
    return redirect("workspace:detail", pk=pk)


@login_required
def dhl_label(request, pk):
    consignment = get_object_or_404(CarrierConsignment, shipment__in=visible_shipments(request.user), shipment_id=pk)
    if not consignment.label: return HttpResponse("No label available.", status=404)
    return FileResponse(consignment.label.open("rb"), as_attachment=True, filename=f"dhl-{consignment.tracking_number}.pdf")


@staff_only
@require_POST
def dhl_pod(request, pk):
    import base64
    import hashlib
    from django.core.files.base import ContentFile
    consignment = get_object_or_404(CarrierConsignment, shipment_id=pk)
    try:
        response = carriers.adapter(consignment.environment).proof_of_delivery(consignment.tracking_number)
        documents = response.get("documents", [])
        if not documents: raise carriers.CarrierError("DHL has no proof of delivery available yet.")
        content = base64.b64decode(documents[0].get("content", ""), validate=True)
        if not content.startswith(b"%PDF") or len(content) > 5 * 1024 * 1024:
            raise carriers.CarrierError("DHL returned an unsupported proof-of-delivery document.")
        name = f"dhl-pod-{consignment.tracking_number}-{hashlib.sha256(content).hexdigest()[:12]}.pdf"
        with transaction.atomic():
            if not Document.objects.filter(shipment=consignment.shipment, original_name=name).exists():
                doc = Document(shipment=consignment.shipment, kind="pod", original_name=name)
                doc.file.save(name, ContentFile(content), save=True)
                record(consignment.shipment, request.user, "SIMULATED proof of delivery generated; not evidence of a real delivery" if consignment.environment == "demo" else "DHL proof of delivery retrieved; approval pending")
        messages.success(request, "Simulated proof of delivery generated. It is not evidence of a real delivery." if consignment.environment == "demo" else "Proof of delivery retrieved. Review and approve it before marking the shipment delivered.")
    except (ValueError, KeyError) as error:
        messages.error(request, str(error))
    return redirect("workspace:detail", pk=pk)


@staff_only
@require_POST
def demo_booking(request, pk):
    shipment = get_object_or_404(Shipment, pk=pk)
    try:
        if carriers.environment() != "demo":
            raise carriers.CarrierError("The local simulator is disabled in this environment.")
        if shipment.status in {"delivered", "cancelled"}:
            raise carriers.CarrierError("Use an active shipment for this demonstration.")
        # Stable per-shipment demo key makes repeated button submissions safe.
        key = uuid.uuid5(uuid.NAMESPACE_URL, f"pravah/demo-carrier/{shipment.pk}")
        consignment = carriers.book_shipment(shipment, {"productCode": "DEMO-S"}, key, request.user)
        messages.success(request, f"Simulated booking {consignment.tracking_number} created locally. No actual shipment or charge.")
    except (ValueError, IntegrityError) as error:
        messages.error(request, str(error) if isinstance(error, ValueError) else "A carrier booking already exists for this shipment.")
    return redirect("workspace:detail", pk=pk)
