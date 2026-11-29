import csv
import uuid
from functools import wraps
from pathlib import Path

from django import forms as django_forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import FileResponse, HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import ShipmentForm, DocumentForm, InvoiceForm, CostForm, IncidentForm, MessageForm
from .models import Shipment, Customer, Document, Invoice, Incident, AuditEvent, ExchangeEvent, Milestone
from .services import visible_shipments, metrics, compliance, advance, record, assistant_answer, TRANSITIONS


def staff_only(view):
    @wraps(view)
    @login_required
    def wrapped(request, *args, **kwargs):
        if not request.user.is_staff:
            return HttpResponseForbidden("This action is restricted to the operations team.")
        return view(request, *args, **kwargs)
    return wrapped


@login_required
def dashboard(request):
    shipments = list(visible_shipments(request.user))
    alerts = [{"shipment": s, "missing": compliance(s)} for s in shipments if s.delayed or s.incidents.filter(resolved=False).exists()]
    return render(request, "workspace/dashboard.html", {"page": "Overview", "stats": metrics(shipments), "shipments": shipments[:6], "alerts": alerts[:6],
        "events": AuditEvent.objects.filter(shipment__in=shipments).select_related("shipment")[:8]})


@login_required
def shipments(request):
    qs = visible_shipments(request.user)
    q = request.GET.get("q", "").strip()
    if q:
        from django.db.models import Q
        qs = qs.filter(Q(reference__icontains=q) | Q(customer__name__icontains=q) | Q(origin__icontains=q) | Q(destination__icontains=q))
    status = request.GET.get("status", "")
    if status:
        qs = qs.filter(status=status)
    return render(request, "workspace/shipments.html", {"page": "Shipments", "shipments": qs, "q": q, "selected_status": status, "statuses": Shipment.Status.choices})


@login_required
def booking(request):
    customer = Customer.objects.filter(user=request.user).first()
    form = ShipmentForm(request.POST or None)
    if not request.user.is_staff:
        form.fields["customer"].queryset = Customer.objects.filter(user=request.user)
        form.fields["customer"].initial = customer
        form.fields["customer"].widget = django_forms.HiddenInput()
        for field in ("estimated_cost",):
            form.fields.pop(field)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            s = form.save()
            Milestone.objects.create(shipment=s, status=s.status, location=s.origin, note="Booking request received")
            record(s, request.user, "Booking requested")
        messages.success(request, f"Booking {s.reference} created.")
        return redirect("workspace:detail", pk=s.pk)
    return render(request, "workspace/booking.html", {"page": "New shipment", "form": form, "booking_customer": customer})


@login_required
def detail(request, pk):
    s = get_object_or_404(visible_shipments(request.user), pk=pk)
    forms = {name: cls(auto_id=f"id_{name}_%s") for name, cls in {
        "document": DocumentForm, "invoice": InvoiceForm, "cost": CostForm,
        "incident": IncidentForm, "message": MessageForm,
    }.items()}
    if hasattr(s, "courier_parcel"):
        forms["invoice"].initial["amount"] = s.courier_parcel.quoted_price
    if request.method == "POST":
        action = request.POST.get("action")
        if action not in forms:
            return HttpResponse("Unknown action", status=400)
        if action in {"invoice", "cost", "incident"} and not request.user.is_staff:
            return HttpResponseForbidden()
        cls = type(forms[action])
        form = cls(request.POST, request.FILES, auto_id=f"id_{action}_%s")
        forms[action] = form
        if form.is_valid() and action == "cost":
            from .models import AccountingProfile
            profile = AccountingProfile.objects.first()
            if profile and profile.closed_through and profile.closed_through >= timezone.localdate():
                form.add_error(None, "The accounting period is closed. No expense was saved.")
        if form.is_valid():
            with transaction.atomic():
                obj = form.save(commit=False)
                obj.shipment = s
                if action == "document":
                    obj.original_name = Path(obj.file.name).name
                if action == "message":
                    obj.author = request.user
                obj.save()
                if action == "cost":
                    from .accounting import post_cost
                    from .models import AccountingProfile
                    if AccountingProfile.objects.exists() and s.currency == "INR":
                        post_cost(obj, request.user)
                record(s, request.user, f"Added {action}")
            if action == "document":
                from .ocr import process_document
                process_document(obj)
            messages.success(request, f"{action.title()} saved.")
            return redirect("workspace:detail", pk=s.pk)
    transitions = [(value, Shipment.Status(value).label) for value in TRANSITIONS[s.status]]
    from .prediction import predict
    from .carriers import environment
    from .models import JournalEntry
    return render(request, "workspace/detail.html", {"page": s.reference, "shipment": s, "forms": forms, "missing": compliance(s), "transitions": transitions,
        "prediction": predict(s), "carrier": getattr(s, "carrier", None), "carrier_demo": environment() == "demo",
        "posted_costs": list(JournalEntry.objects.filter(shipment=s, key__startswith="cost:").values_list("key", flat=True)),
        "posted_invoices": list(JournalEntry.objects.filter(shipment=s, key__startswith="invoice:").values_list("key", flat=True))})


@staff_only
@require_POST
def milestone(request, pk):
    s = get_object_or_404(Shipment, pk=pk)
    try:
        advance(s, request.user, request.POST.get("status"), request.POST.get("location", ""), request.POST.get("note", ""))
        messages.success(request, "Shipment milestone recorded.")
    except ValueError as e:
        messages.error(request, str(e))
    return redirect("workspace:detail", pk=pk)


@staff_only
@require_POST
def review(request, pk):
    doc = get_object_or_404(Document, pk=pk)
    status = request.POST.get("status")
    if status not in {"approved", "rejected"}:
        return HttpResponse(status=400)
    with transaction.atomic():
        doc.status = status
        doc.save(update_fields=["status"])
        record(doc.shipment, request.user, f"Document {doc.original_name} {status}")
    return redirect("workspace:detail", pk=doc.shipment_id)


@login_required
def download(request, pk):
    doc = get_object_or_404(Document, pk=pk, shipment__in=visible_shipments(request.user))
    return FileResponse(doc.file.open("rb"), as_attachment=True, filename=doc.original_name)


@staff_only
@require_POST
def paid(request, pk):
    inv = get_object_or_404(Invoice, pk=pk)
    from .accounting import receive_payment
    try:
        if not inv.paid:
            key = uuid.uuid5(uuid.NAMESPACE_URL, f"pravah/full-payment/{inv.pk}")
            receive_payment(inv, amount=inv.balance, date=timezone.localdate(), reference=f"Full receipt {inv.number}", key=key, user=request.user)
    except ValueError as error:
        messages.error(request, str(error))
    return redirect("workspace:detail", pk=inv.shipment_id)


@staff_only
@require_POST
def resolve(request, pk):
    with transaction.atomic():
        incident = get_object_or_404(Incident.objects.select_for_update(), pk=pk)
        if not incident.resolved:
            incident.resolved = True
            incident.save(update_fields=["resolved"])
            record(incident.shipment, request.user, f"Resolved {incident.get_category_display()} incident")
    return redirect("workspace:detail", pk=incident.shipment_id)


@login_required
def documents(request):
    docs = Document.objects.filter(shipment__in=visible_shipments(request.user)).select_related("shipment").order_by("-created_at")
    return render(request, "workspace/documents.html", {"page": "Documents", "documents": docs})


@login_required
def finance(request):
    qs = visible_shipments(request.user)
    return render(request, "workspace/finance.html", {"page": "Finance", "stats": metrics(qs), "shipments": qs})


@login_required
def compliance_page(request):
    qs = list(visible_shipments(request.user))
    return render(request, "workspace/compliance.html", {"page": "Compliance", "checks": [{"shipment": s, "missing": compliance(s)} for s in qs],
        "incidents": Incident.objects.filter(shipment__in=qs).select_related("shipment").order_by("resolved", "-created_at")})


@staff_only
def integrations(request):
    from courier.sms import configuration as sms_configuration
    from .carriers import configured, environment
    from .models import CarrierConsignment
    return render(request, "workspace/integrations.html", {"page": "Integrations", "events": ExchangeEvent.objects.select_related("shipment").order_by("-created_at")[:30],
        "sms_setup": sms_configuration(), "dhl_configured": configured(), "dhl_environment": environment(), "carrier_demo": environment() == "demo", "consignments": CarrierConsignment.objects.select_related("shipment").all()})


@login_required
def assistant(request):
    answer = None
    query = ""
    if request.method == "POST":
        query = request.POST.get("query", "")[:500]
        answer = assistant_answer(request.user, query)
    return render(request, "workspace/assistant.html", {"page": "Operations assistant", "answer": answer, "query": query})


@login_required
def api_shipments(request):
    qs = visible_shipments(request.user)
    stats = metrics(qs)
    if not request.user.is_staff:
        for values in stats["currencies"].values():
            for key in ("cost", "profit", "estimated", "variance"):
                values.pop(key, None)
    return JsonResponse({"shipments": [{"reference": s.reference, "customer": s.customer.name, "origin": s.origin, "destination": s.destination, "status": s.status, "eta": s.eta, "currency": s.currency} for s in qs], "stats": stats})


@staff_only
def api_events(request):
    try:
        after = max(0, int(request.GET.get("after", 0)))
    except ValueError:
        return JsonResponse({"error": "after must be a nonnegative integer"}, status=400)
    events = list(ExchangeEvent.objects.filter(pk__gt=after).order_by("pk")[:100])
    return JsonResponse({"events": [{"id": e.pk, "key": str(e.key), "topic": e.topic, "payload": e.payload, "created_at": e.created_at} for e in events], "next_cursor": events[-1].pk if events else after})


@login_required
def export(request):
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="pravah-shipments.csv"'
    writer = csv.writer(response)
    writer.writerow(["Reference", "Customer", "Origin", "Destination", "Status", "ETA", "Currency", "Revenue", "Actual cost", "Profit"])
    def safe(value):
        value = str(value)
        return "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value
    for s in visible_shipments(request.user):
        financials = [s.revenue, s.actual_cost, s.profit] if request.user.is_staff else [s.revenue, "", ""]
        writer.writerow([safe(v) for v in [s.reference, s.customer.name, s.origin, s.destination, s.get_status_display(), s.eta, s.currency, *financials]])
    return response


@login_required
def invoice_print(request, pk):
    invoice = get_object_or_404(Invoice, pk=pk, shipment__in=visible_shipments(request.user))
    return render(request, "workspace/invoice.html", {"invoice": invoice})
