import json
from datetime import timedelta, datetime, time
from decimal import Decimal
from django import forms
from django.core.validators import RegexValidator
from django.utils import timezone
from .models import AccountingProfile, SupplierBill, Shipment, Account

GSTIN = RegexValidator(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$", "Enter a 15-character GSTIN in uppercase.")
STATE = RegexValidator(r"^\d{2}$", "Enter a two-digit GST state code.")
POSITIVE = {"max_digits": 14, "decimal_places": 2, "min_value": Decimal("0.01")}


class AccountingProfileForm(forms.ModelForm):
    class Meta:
        model = AccountingProfile
        fields = ["name", "gstin", "address", "state_code"]
        widgets = {"address": forms.Textarea(attrs={"rows": 3})}

    def clean_gstin(self):
        value = self.cleaned_data["gstin"].upper()
        GSTIN(value)
        return value

    def clean_state_code(self):
        value = self.cleaned_data["state_code"]
        STATE(value)
        if self.cleaned_data.get("gstin", "")[:2] != value:
            raise forms.ValidationError("The state code must match the GSTIN prefix.")
        return value


class ReceiptForm(forms.Form):
    amount = forms.DecimalField(**POSITIVE)
    date = forms.DateField(initial=timezone.localdate, widget=forms.DateInput(attrs={"type": "date"}))
    reference = forms.CharField(max_length=80)
    key = forms.UUIDField(widget=forms.HiddenInput)


class CreditNoteForm(forms.Form):
    number = forms.RegexField(r"^[A-Za-z0-9/-]{1,16}$", max_length=16)
    amount = forms.DecimalField(label="Taxable credit amount (INR)", **POSITIVE)
    date = forms.DateField(initial=timezone.localdate, widget=forms.DateInput(attrs={"type": "date"}))
    reason = forms.CharField(max_length=200)


class SupplierBillForm(forms.ModelForm):
    class Meta:
        model = SupplierBill
        fields = ["shipment", "supplier", "number", "amount", "tax_rate", "tax_kind", "gstin", "input_tax_eligible", "due", "posted_on"]
        widgets = {"due": forms.DateInput(attrs={"type": "date"}), "posted_on": forms.DateInput(attrs={"type": "date"})}

    def clean_tax_rate(self):
        value = self.cleaned_data["tax_rate"]
        if not 0 <= value <= 100: raise forms.ValidationError("Tax rate must be from 0 to 100.")
        return value

    def clean_gstin(self):
        value = self.cleaned_data["gstin"].upper()
        if value: GSTIN(value)
        return value

    def clean(self):
        data = super().clean()
        if data.get("shipment") and data["shipment"].currency != "INR":
            self.add_error("shipment", "Choose an INR shipment.")
        return data


class JournalForm(forms.Form):
    key = forms.UUIDField(widget=forms.HiddenInput)
    date = forms.DateField(initial=timezone.localdate, widget=forms.DateInput(attrs={"type": "date"}))
    description = forms.CharField(max_length=250)
    debit_account = forms.ModelChoiceField(queryset=Account.objects.all())
    credit_account = forms.ModelChoiceField(queryset=Account.objects.all())
    amount = forms.DecimalField(**POSITIVE)

    def clean(self):
        values = super().clean()
        if values.get("debit_account") == values.get("credit_account"):
            raise forms.ValidationError("Debit and credit accounts must differ.")
        return values


class CSVForm(forms.Form):
    file = forms.FileField(label="CSV file")

    def clean_file(self):
        value = self.cleaned_data["file"]
        if value.size > 5 * 1024 * 1024: raise forms.ValidationError("CSV must be 5 MB or smaller.")
        return value


class RateForm(forms.Form):
    origin_country = forms.RegexField(r"^[A-Z]{2}$", initial="IN", max_length=2)
    origin_postcode = forms.CharField(max_length=12)
    origin_city = forms.CharField(max_length=80)
    destination_country = forms.RegexField(r"^[A-Z]{2}$", max_length=2)
    destination_postcode = forms.CharField(max_length=12)
    destination_city = forms.CharField(max_length=80)
    weight = forms.DecimalField(label="Weight (kg)", min_value=Decimal(".01"), max_value=3000)
    length = forms.DecimalField(label="Length (cm)", min_value=1, max_value=300)
    width = forms.DecimalField(label="Width (cm)", min_value=1, max_value=300)
    height = forms.DecimalField(label="Height (cm)", min_value=1, max_value=300)
    shipping_date = forms.DateField(initial=lambda: timezone.localdate() + timedelta(days=1), widget=forms.DateInput(attrs={"type": "date"}))

    def clean_shipping_date(self):
        value = self.cleaned_data["shipping_date"]
        if not timezone.localdate() <= value <= timezone.localdate() + timedelta(days=10):
            raise forms.ValidationError("Choose a shipping date within the next 10 days.")
        return value


class DHLBookingForm(RateForm):
    key = forms.UUIDField(widget=forms.HiddenInput)
    product_code = forms.RegexField(r"^[A-Z0-9-]{1,8}$", help_text="Select a product code from the rate response. Local demo: DEMO-S or DEMO-P.")
    description = forms.CharField(max_length=70)
    documents_only = forms.BooleanField(required=False, label="This shipment contains documents only")
    declared_value = forms.DecimalField(min_value=Decimal(".01"), max_digits=12, decimal_places=2)
    hs_code = forms.RegexField(r"^\d{6,12}$", required=False, label="Commodity HS code")
    invoice_number = forms.RegexField(r"^[A-Za-z0-9/-]{1,35}$", required=False)
    manufacturer_country = forms.RegexField(r"^[A-Z]{2}$", required=False, label="Commodity country of manufacture")
    confirm_live = forms.BooleanField(required=False, label="I authorize creating this shipment in the DHL live account (charges may apply)")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for prefix in ("sender", "receiver"):
            for field, maximum in [("name", 100), ("company", 100), ("phone", 40), ("address", 100)]:
                self.fields[f"{prefix}_{field}"] = forms.CharField(label=f"{prefix.title()} {field}", max_length=maximum)
            self.fields[f"{prefix}_email"] = forms.EmailField(label=f"{prefix.title()} email")

    def clean(self):
        values = super().clean()
        international_goods = values.get("origin_country") != values.get("destination_country") and not values.get("documents_only")
        if international_goods:
            for field in ("hs_code", "invoice_number", "manufacturer_country"):
                if not values.get(field): self.add_error(field, "Required for international goods.")
        from .carriers import environment
        if environment() == "live" and not values.get("confirm_live"):
            self.add_error("confirm_live", "Confirm the live shipment booking before submitting.")
        return values

    def payload(self):
        d = self.cleaned_data
        customs = d["origin_country"] != d["destination_country"] and not d["documents_only"]
        def address(prefix, route):
            return {"postalAddress": {"postalCode": d[route + "_postcode"], "cityName": d[route + "_city"], "countryCode": d[route + "_country"], "addressLine1": d[prefix + "_address"]},
                "contactInformation": {"fullName": d[prefix + "_name"], "companyName": d[prefix + "_company"], "phone": d[prefix + "_phone"], "email": d[prefix + "_email"]}}
        content = {"packages": [{"weight": float(d["weight"]), "dimensions": {k: float(d[k]) for k in ("length", "width", "height")}}],
            "isCustomsDeclarable": customs, "description": d["description"], "incoterm": "DAP", "unitOfMeasurement": "metric"}
        if customs:
            content.update({"declaredValue": float(d["declared_value"]), "declaredValueCurrency": "INR", "exportDeclaration": {
                "lineItems": [{"number": 1, "description": d["description"], "price": float(d["declared_value"]), "quantity": {"value": 1, "unitOfMeasurement": "PCS"},
                    "commodityCodes": [{"typeCode": "outbound", "value": d["hs_code"]}], "manufacturerCountry": d["manufacturer_country"],
                    "weight": {"netValue": float(d["weight"]), "grossValue": float(d["weight"])}}],
                "invoice": {"number": d["invoice_number"], "date": str(timezone.localdate())}, "exportReasonType": "permanent", "exportReason": "Sale"}})
        shipping_time = timezone.make_aware(datetime.combine(d["shipping_date"], time(16)))
        if shipping_time <= timezone.now():
            raise ValueError("The planned shipping time has passed. Choose a later shipping date.")
        formatted_time = shipping_time.strftime("%Y-%m-%dT%H:%M:%S GMT%z")
        formatted_time = formatted_time[:-2] + ":" + formatted_time[-2:]
        return {"plannedShippingDateAndTime": formatted_time, "pickup": {"isRequested": False}, "productCode": d["product_code"],
            "customerDetails": {"shipperDetails": address("sender", "origin"), "receiverDetails": address("receiver", "destination")},
            "content": content, "outputImageProperties": {"imageOptions": [{"typeCode": "label", "templateName": "ECOM26_84_001"}], "encodingFormat": "pdf"}}
