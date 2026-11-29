from datetime import datetime, time
from decimal import Decimal
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from workspace.models import Shipment
from workspace.services import record
from workspace.views import staff_only
from courier.models import Hub, MobileActor, Parcel
from courier.security import generate_opaque_token
from courier.workspace_bridge import actor_for_user

class CourierBookingForm(forms.Form):
    origin_hub = forms.ModelChoiceField(Hub.objects.filter(is_active=True))
    destination_hub = forms.ModelChoiceField(Hub.objects.filter(is_active=True))
    driver = forms.ModelChoiceField(MobileActor.objects.filter(role='driver', is_active=True), required=False)
    sender_phone = forms.CharField(max_length=32)
    sender_address = forms.CharField(widget=forms.Textarea(attrs={'rows':2}))
    receiver_name = forms.CharField(max_length=120)
    receiver_phone = forms.CharField(max_length=32)
    receiver_address = forms.CharField(widget=forms.Textarea(attrs={'rows':2}))
    quoted_freight = forms.DecimalField(label='Quoted freight (INR)', min_value=Decimal('0'), max_digits=10, decimal_places=2)
    cod_amount = forms.DecimalField(label='Merchant COD amount (INR)', min_value=Decimal('0'), max_digits=10, decimal_places=2, initial=0, help_text='Use 0 when the driver does not collect payment.')

@staff_only
@transaction.atomic
def connect_courier(request, pk):
    shipment = get_object_or_404(Shipment.objects.select_for_update(), pk=pk)
    if hasattr(shipment, 'courier_parcel'):
        return redirect('workspace:detail', pk=pk)
    if shipment.mode != 'road' or shipment.currency != 'INR' or shipment.status not in {'requested','booked'}:
        messages.error(request, 'Courier dispatch requires an active INR road booking before transit.')
        return redirect('workspace:detail', pk=pk)
    form = CourierBookingForm(request.POST or None, initial={'sender_address':shipment.customer.address})
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        # Reuse a parcel already linked to the legacy waybill; never duplicate the consignment.
        parcel = Parcel.objects.filter(waybill_id=shipment.waybill_id).first() if shipment.waybill_id else None
        if parcel and parcel.shipment_id and parcel.shipment_id != shipment.pk:
            form.add_error(None, 'This waybill is already linked to another workspace shipment.')
        else:
            parcel = parcel or Parcel(waybill_number=shipment.reference, opaque_token=generate_opaque_token())
            parcel.shipment = shipment
            parcel.workspace_origin = True
            parcel.waybill_id = shipment.waybill_id
            parcel.sender_actor = actor_for_user(shipment.customer.user) if shipment.customer.user_id else None
            parcel.assigned_driver = data['driver']
            parcel.sender_name = shipment.customer.name
            parcel.sender_phone = data['sender_phone']
            parcel.sender_address = data['sender_address']
            parcel.receiver_name = data['receiver_name']
            parcel.receiver_phone = data['receiver_phone']
            parcel.receiver_address = data['receiver_address']
            parcel.origin_hub = data['origin_hub']
            parcel.dest_hub = data['destination_hub']
            parcel.current_hub = data['origin_hub']
            parcel.weight_kg = float(shipment.weight)
            parcel.chargeable_weight_kg = float(shipment.weight)
            parcel.cargo_description = shipment.cargo
            parcel.quoted_price = data['quoted_freight']
            parcel.estimated_cost = shipment.estimated_cost
            parcel.cod_amount = data['cod_amount']
            parcel.is_cod = data['cod_amount'] > 0
            parcel.promised_delivery_at = timezone.make_aware(datetime.combine(shipment.eta, time(18)))
            parcel.save()
            if parcel.is_cod:
                from courier.models import CodLedger
                CodLedger.objects.get_or_create(parcel=parcel, defaults={'driver':parcel.assigned_driver,
                    'expected_cod':parcel.cod_amount, 'net_merchant_payable':parcel.cod_amount})
            record(shipment, request.user, f'Connected courier {parcel.waybill_number}')
            messages.success(request, 'Courier connected. Labels, scans and delivery updates now use this shipment.')
            return redirect('workspace:detail', pk=pk)
    return render(request, 'workspace/courier_connect.html', {'page':'Connect courier', 'form':form, 'shipment':shipment,
        'description':f'Assign hubs and a driver for {shipment.reference}. Freight is reviewed through workspace invoices; COD is merchant money.'})


from django.contrib.auth.views import LogoutView
from courier.security import SESSION_COOKIE_NAME

class WorkspaceLogoutView(LogoutView):
    def post(self, request, *args, **kwargs):
        response = super().post(request, *args, **kwargs)
        response.delete_cookie(SESSION_COOKIE_NAME, path='/')
        return response


from django.views.decorators.http import require_POST

@staff_only
@require_POST
def post_courier_cost(request, pk):
    from workspace.models import Cost
    from workspace.accounting import post_cost
    cost = get_object_or_404(Cost, pk=pk)
    try:
        post_cost(cost, request.user)
        messages.success(request, 'Courier expense posted to the INR books.')
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect('workspace:detail', pk=cost.shipment_id)
