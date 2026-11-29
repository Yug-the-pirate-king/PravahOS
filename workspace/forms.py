from pathlib import Path

from django import forms
from django.core.exceptions import ValidationError

from .models import Shipment, Document, Invoice, Cost, Incident, Message


class ShipmentForm(forms.ModelForm):
    class Meta:
        model = Shipment
        fields = ["customer", "mode", "origin", "destination", "country", "cargo", "weight", "eta", "currency", "estimated_cost"]
        widgets = {"eta": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        labels = {'mode':'Transport mode', 'origin':'Origin city / port', 'destination':'Destination city / port',
                  'country':'Destination country', 'cargo':'Cargo description', 'weight':'Total weight (kg)',
                  'eta':'Expected arrival', 'estimated_cost':'Estimated operating cost'}
        for name, label in labels.items():
            self.fields[name].label = label
        placeholders = {'origin':'e.g. Mumbai, IN', 'destination':'e.g. Dubai, AE',
                        'cargo':'What are you shipping?', 'weight':'0.00', 'country':'IN'}
        for name, placeholder in placeholders.items():
            self.fields[name].widget.attrs['placeholder'] = placeholder
        self.fields['customer'].empty_label = 'Select a customer'
        self.fields['mode'].choices = [('', 'Select a transport mode')] + [(value, label) for value, label in self.fields['mode'].choices if value]
        self.fields['weight'].widget.attrs['inputmode'] = 'decimal'
        self.fields['country'].help_text = 'Two-letter country code, such as IN or AE.'
        self.fields['estimated_cost'].help_text = 'Internal estimate, in the selected billing currency.'
        self.fields['cargo'].widget = forms.Textarea(attrs={'rows':3, 'placeholder':'Describe the goods, packaging or handling needs'})

    def clean_country(self):
        value = self.cleaned_data["country"].upper()
        if len(value) != 2 or not value.isalpha():
            raise ValidationError("Use a two-letter country code, such as IN.")
        return value


class DocumentForm(forms.ModelForm):
    class Meta:
        model = Document
        fields = ["kind", "file"]

    def clean_file(self):
        file = self.cleaned_data["file"]
        if file.size > 5 * 1024 * 1024:
            raise ValidationError("Files must be 5 MB or smaller.")
        if Path(file.name).suffix.lower() not in {".pdf", ".txt", ".png", ".jpg", ".jpeg"}:
            raise ValidationError("Upload a PDF, text file, PNG or JPEG.")
        return file


class InvoiceForm(forms.ModelForm):
    class Meta:
        model = Invoice
        fields = ["number", "amount", "tax_rate", "tax_kind", "place_of_supply", "sac", "issued_on", "due"]
        widgets = {"due": forms.DateInput(attrs={"type": "date"}), "issued_on": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["tax_kind"].required = False
        self.fields["issued_on"].required = False

    def clean_number(self):
        import re
        value = self.cleaned_data["number"]
        if not re.fullmatch(r"[A-Za-z0-9/-]{1,16}", value):
            raise ValidationError("Use up to 16 letters, digits, hyphens or slashes.")
        return value

    def clean_place_of_supply(self):
        value = self.cleaned_data["place_of_supply"]
        if value and (len(value) != 2 or not value.isdigit()):
            raise ValidationError("Enter a two-digit GST state code.")
        return value

    def clean_sac(self):
        value = self.cleaned_data["sac"]
        if value and (not value.isdigit() or len(value) not in {4, 6, 8}):
            raise ValidationError("Enter a 4, 6 or 8 digit classification code.")
        return value

    def clean_tax_rate(self):
        rate = self.cleaned_data["tax_rate"]
        if rate > 100:
            raise ValidationError("Tax rate must be between 0 and 100.")
        return rate


class CostForm(forms.ModelForm):
    class Meta:
        model = Cost
        fields = ["description", "amount"]


class IncidentForm(forms.ModelForm):
    class Meta:
        model = Incident
        fields = ["category", "description"]


class MessageForm(forms.ModelForm):
    class Meta:
        model = Message
        fields = ["body"]
        widgets = {"body": forms.Textarea(attrs={"rows": 2, "placeholder": "Share an update with the shipment team…"})}
