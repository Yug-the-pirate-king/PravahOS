"""INR double-entry posting services. All financial mutations are transactional."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from .models import (Account, AccountingProfile, JournalEntry, JournalLine, Invoice,
                     InvoicePayment, SupplierBill, Cost, BankTransaction, CreditNote)
from .services import record

CHART = {
    "1000": ("Bank", "asset"), "1100": ("Trade receivables", "asset"),
    "1201": ("Input CGST", "asset"), "1202": ("Input SGST", "asset"), "1203": ("Input IGST", "asset"),
    "2000": ("Trade payables", "liability"), "2101": ("Output CGST", "liability"),
    "2102": ("Output SGST", "liability"), "2103": ("Output IGST", "liability"),
    "3000": ("Opening equity", "equity"), "4000": ("Freight revenue", "income"),
    "5000": ("Freight and handling expense", "expense"), "5100": ("Bank charges", "expense"),
}


def money(value):
    try:
        number = Decimal(str(value))
        if not number.is_finite():
            raise ValueError("Amount must be finite.")
        rounded = number.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if abs(rounded) >= Decimal("1000000000000"):
            raise ValueError("Amount is too large.")
        return rounded
    except (InvalidOperation, TypeError):
        raise ValueError("Enter a valid monetary amount.")


def chart():
    for code, (name, kind) in CHART.items():
        Account.objects.get_or_create(code=code, defaults={"name": name, "kind": kind})


@transaction.atomic
def post_entry(*, key, date, description, lines, user, shipment=None, reversal_of=None):
    # Serialize postings with period closure using the company profile row.
    profile = AccountingProfile.objects.select_for_update().first()
    if not profile:
        raise ValueError("Set up the accounting company profile before posting.")
    normalized = [(str(code), money(debit), money(credit)) for code, debit, credit in lines]
    existing = JournalEntry.objects.filter(key=key).first()
    if existing:
        old_lines = [(l.account.code, l.debit, l.credit) for l in existing.lines.select_related("account").order_by("pk")]
        if old_lines != normalized or existing.date != date or existing.description != description or existing.shipment_id != (shipment.pk if shipment else None):
            raise ValueError("Journal key was already used for a different posting.")
        return existing
    if profile.closed_through and date <= profile.closed_through:
        raise ValueError("This accounting period is closed.")
    if date > timezone.localdate():
        raise ValueError("Cannot post a journal in the future.")
    if len(normalized) < 2 or any(d < 0 or c < 0 or (d > 0) == (c > 0) for _, d, c in normalized):
        raise ValueError("Each journal line needs a positive debit or credit, on one side only.")
    if sum(d for _, d, _ in normalized) != sum(c for _, _, c in normalized):
        raise ValueError("Journal debits and credits must balance.")
    chart()
    accounts = {a.code: a for a in Account.objects.filter(code__in=[v[0] for v in normalized])}
    if any(code not in accounts for code, _, _ in normalized):
        raise ValueError("Unknown ledger account.")
    entry = JournalEntry.objects.create(key=key, date=date, description=description, shipment=shipment, created_by=user, reversal_of=reversal_of)
    JournalLine.objects.bulk_create([JournalLine(entry=entry, account=accounts[code], debit=d, credit=c) for code, d, c in normalized])
    return entry


@transaction.atomic
def post_invoice(invoice, user):
    invoice = Invoice.objects.select_for_update().select_related("shipment__customer").get(pk=invoice.pk)
    existing = JournalEntry.objects.filter(key=f"invoice:{invoice.pk}").first()
    if existing:
        return existing
    if invoice.shipment.currency != "INR":
        raise ValueError("The Indian books accept INR invoices only. Foreign-currency conversion requires a separate INR posting.")
    profile = AccountingProfile.objects.first()
    if not profile:
        raise ValueError("Configure the accounting company profile first.")
    if invoice.tax_rate and (not invoice.place_of_supply or not invoice.sac):
        raise ValueError("GST invoices need a place-of-supply state code and SAC.")
    if invoice.tax_rate and not invoice.shipment.customer.address:
        raise ValueError("Enter the customer's billing address before posting a GST invoice.")
    if invoice.tax_kind == "exempt" and invoice.tax_rate:
        raise ValueError("An exempt invoice must have a zero tax rate.")
    if invoice.tax_rate and (invoice.tax_kind == "cgst_sgst") != (invoice.place_of_supply == profile.state_code):
        raise ValueError("Choose CGST + SGST for the supplier state, or IGST for an interstate supply.")
    if len(invoice.number) > 16:
        raise ValueError("GST invoice numbers must be at most 16 characters.")
    invoice.supplier_snapshot = {"name": profile.name, "gstin": profile.gstin, "address": profile.address, "state_code": profile.state_code}
    customer = invoice.shipment.customer
    invoice.customer_snapshot = {"name": customer.name, "gstin": customer.gstin, "address": customer.address, "state_code": customer.state_code}
    invoice.save(update_fields=["supplier_snapshot", "customer_snapshot"])
    lines = [("1100", invoice.total, 0), ("4000", 0, invoice.amount)]
    codes = {"CGST": "2101", "SGST": "2102", "IGST": "2103"}
    lines.extend((codes[k], 0, v) for k, v in invoice.tax_components.items() if v)
    return post_entry(key=f"invoice:{invoice.pk}", date=invoice.issued_on, description=f"Sales invoice {invoice.number}", lines=lines, user=user, shipment=invoice.shipment)


@transaction.atomic
def receive_payment(invoice, *, amount, date, reference, key, user):
    invoice = Invoice.objects.select_for_update().get(pk=invoice.pk)
    existing = InvoicePayment.objects.filter(key=key).first()
    if existing:
        if existing.invoice_id != invoice.pk or existing.amount != money(amount) or existing.reference != reference or existing.date != date:
            raise ValueError("This payment key was already used for a different payment.")
        return existing
    amount = money(amount)
    if date < invoice.issued_on:
        raise ValueError("A receipt applied to this invoice cannot predate its issue date.")
    if amount <= 0 or amount > invoice.balance:
        raise ValueError("Payment must be positive and cannot exceed the invoice balance.")
    post_invoice(invoice, user)
    entry = post_entry(key=f"receipt:{key}", date=date, description=f"Receipt {reference}: {invoice.number}",
        lines=[("1000", amount, 0), ("1100", 0, amount)], user=user, shipment=invoice.shipment)
    payment = InvoicePayment.objects.create(invoice=invoice, amount=amount, date=date, reference=reference, key=key, entry=entry)
    invoice.paid = invoice.balance == 0
    invoice.save(update_fields=["paid"])
    record(invoice.shipment, user, f"Receipt recorded for invoice {invoice.number}: INR {amount}")
    return payment


@transaction.atomic
def post_cost(cost, user):
    if cost.shipment.currency != "INR":
        raise ValueError("Only INR costs can be posted to these books.")
    return post_entry(key=f"cost:{cost.pk}", date=timezone.localdate(), description=cost.description,
        lines=[("5000", cost.amount, 0), ("1000", 0, cost.amount)], user=user, shipment=cost.shipment)


@transaction.atomic
def post_bill(bill, user):
    if bill.shipment.currency != "INR":
        raise ValueError("Supplier bills in these books must be INR.")
    lines = [("5000", bill.amount if bill.input_tax_eligible else bill.total, 0), ("2000", 0, bill.total)]
    if bill.input_tax_eligible and bill.tax_amount:
        if not bill.gstin:
            raise ValueError("Eligible input tax requires a supplier GSTIN.")
        if bill.tax_kind == "cgst_sgst":
            half = money(bill.tax_amount / 2)
            if half: lines.append(("1201", half, 0))
            if bill.tax_amount - half: lines.append(("1202", bill.tax_amount - half, 0))
        else:
            lines.append(("1203", bill.tax_amount, 0))
    return post_entry(key=f"bill:{bill.pk}", date=bill.posted_on, description=f"Supplier {bill.supplier}: {bill.number}",
        lines=lines, user=user, shipment=bill.shipment)


@transaction.atomic
def pay_bill(bill, user):
    bill = SupplierBill.objects.select_for_update().get(pk=bill.pk)
    if bill.paid:
        return
    post_bill(bill, user)
    post_entry(key=f"bill-payment:{bill.pk}", date=timezone.localdate(), description=f"Payment {bill.supplier}: {bill.number}",
        lines=[("2000", bill.total, 0), ("1000", 0, bill.total)], user=user, shipment=bill.shipment)
    bill.paid = True
    bill.save(update_fields=["paid"])
    record(bill.shipment, user, f"Supplier bill {bill.number} paid")


@transaction.atomic
def reverse_entry(entry, user, date):
    entry = JournalEntry.objects.select_for_update().get(pk=entry.pk)
    if not entry.key.startswith("manual:"):
        raise ValueError("Source-linked postings cannot be reversed with a manual journal. Use a credit note or source adjustment.")
    if date < entry.date:
        raise ValueError("A reversal cannot predate the original entry.")
    return post_entry(key=f"reversal:{entry.pk}", date=date, description=f"Reversal of journal {entry.pk}",
        lines=[(l.account.code, l.credit, l.debit) for l in entry.lines.select_related("account")], user=user, reversal_of=entry)


def trial_balance(start=None, end=None):
    lines = JournalLine.objects.select_related("account")
    if start: lines = lines.filter(entry__date__gte=start)
    if end: lines = lines.filter(entry__date__lte=end)
    rows = []
    for account in Account.objects.order_by("code"):
        totals = lines.filter(account=account).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        debit, credit = totals["debit"] or Decimal(0), totals["credit"] or Decimal(0)
        rows.append({"account": account, "debit": debit, "credit": credit, "balance": debit - credit})
    return rows


@transaction.atomic
def reconcile(transaction_id, entry_id):
    bank = BankTransaction.objects.select_for_update().get(pk=transaction_id)
    entry = JournalEntry.objects.get(pk=entry_id)
    totals = entry.lines.filter(account__code="1000").aggregate(debit=Sum("debit"), credit=Sum("credit"))
    net = (totals["debit"] or Decimal(0)) - (totals["credit"] or Decimal(0))
    if bank.matched_entry_id or BankTransaction.objects.filter(matched_entry=entry).exists():
        raise ValueError("This bank transaction or journal is already reconciled.")
    if bank.amount != net:
        raise ValueError("Bank amount does not equal the journal bank movement.")
    bank.matched_entry = entry
    bank.save(update_fields=["matched_entry"])


@transaction.atomic
def credit_invoice(invoice, *, number, amount, date, reason, user):
    invoice = Invoice.objects.select_for_update().get(pk=invoice.pk)
    if CreditNote.objects.filter(number=number).exists():
        raise ValueError("Credit note number already exists.")
    if date < invoice.issued_on:
        raise ValueError("A credit note cannot predate its invoice.")
    amount = money(amount)
    remaining_base = invoice.amount - sum((n.amount for n in invoice.credit_notes.all()), Decimal(0))
    if amount <= 0 or amount > remaining_base:
        raise ValueError("Credit amount must be positive and within the uncredited invoice value.")
    remaining_tax = invoice.tax_amount - sum((n.tax_amount for n in invoice.credit_notes.all()), Decimal(0))
    tax = min(money(amount * invoice.tax_rate / 100), remaining_tax)
    if amount == remaining_base:
        tax = remaining_tax
    if amount + tax > invoice.balance:
        raise ValueError("Credit exceeds the unpaid balance. Refunds of paid invoices require a separate refund workflow.")
    post_invoice(invoice, user)
    lines = [("4000", amount, 0), ("1100", 0, amount + tax)]
    if tax:
        if invoice.tax_kind == "cgst_sgst":
            remaining = {}
            for name, code in [("CGST", "2101"), ("SGST", "2102")]:
                used = sum((line.debit for note in invoice.credit_notes.all() for line in note.entry.lines.filter(account__code=code)), Decimal(0))
                remaining[name] = invoice.tax_components[name] - used
            half = min(remaining["CGST"], max(tax - remaining["SGST"], money(tax / 2)))
            if half: lines.append(("2101", half, 0))
            if tax - half: lines.append(("2102", tax - half, 0))
        else: lines.append(("2103", tax, 0))
    entry = post_entry(key=f"credit:{number}", date=date, description=f"Credit note {number}: {reason}", lines=lines, user=user, shipment=invoice.shipment)
    note = CreditNote.objects.create(invoice=invoice, number=number, amount=amount, tax_amount=tax, date=date, reason=reason, entry=entry)
    invoice.paid = invoice.balance == 0
    invoice.save(update_fields=["paid"])
    record(invoice.shipment, user, f"Credit note {number} issued")
    return note
