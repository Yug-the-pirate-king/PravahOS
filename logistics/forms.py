import datetime as datetime_
import math

from django import forms
from django.utils import timezone
from django.db import transaction
from django.db.models import Q, F, QuerySet

from .models import (
    User, Waybill, WaybillRouting, Department, Customer, TransportOut, Truck,
    DepartmentPayment, CargoPricePayment, Permission, CustomerScoreLog,
)
from .common import get_global_settings, get_logged_user, is_logged_user_is_goods_yard
from utils.common import SortableModelChoiceField


DATA_MIN = datetime_.date(1970, 1, 1)


def _get_department_group_choices() -> dict:
    return {
        0: "All",
        **{index: dept.name for index, dept in enumerate(Department.objects.filter(is_branch_group=True), 1)}
    }


def _get_department_group_choice_items() -> list:
    return list(_get_department_group_choices().items())


def _get_truck_choices() -> list:
    return [(truck.id, truck.number_plate) for truck in Truck.objects.all()]


def _get_department_choices() -> list:
    return sorted(((dept.id, dept.tree_str) for dept in Department.objects.all()), key=lambda x: x[1])


def _init_form_fields_class(self_: forms.BaseForm):
    """ Configure CSS classes for all form fields """
    for field in self_.fields.values():
        if isinstance(field, (forms.ModelMultipleChoiceField, forms.MultipleChoiceField)):
            # Set multiple-select class for multi-select fields
            field.widget.attrs["class"] = "form-control multiple-select"
        elif isinstance(field, forms.ChoiceField):
            # Set select2 class for single-select fields
            field.widget.attrs["class"] = "form-control select2"
        elif isinstance(field, forms.DateField):
            # Set md-date-picker class for date fields
            field.widget.attrs["class"] = "form-control md-date-picker"
        elif isinstance(field, forms.TimeField):
            # Set md-time-picker class for time fields
            field.widget.attrs["class"] = "form-control md-time-picker"
        else:
            field.widget.attrs["class"] = "form-control"

def _destroy_model_form_save(self_: forms.ModelForm):
    """ Disable ModelForm.save """
    def save_(self__, *args, **kwargs):
        raise NotImplemented
    self_.save = save_

class _FormBase(forms.Form):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _init_form_fields_class(self)

    def need_filter(self, field_name: str, cleaned_value_list: list) -> bool:
        """
        Check whether filtering is needed for a multi-select field (no need if none or all are selected)
        """
        field = self.fields[field_name]
        assert isinstance(field, (forms.ModelMultipleChoiceField, forms.MultipleChoiceField))
        return len(cleaned_value_list) not in (0, len(field.choices))

class _ModelFormBase(forms.ModelForm):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _init_form_fields_class(self)

class ChangePassword(_FormBase):
    old_password = forms.CharField(label="Current Password", widget=forms.PasswordInput)
    new_password = forms.CharField(label="New Password", widget=forms.PasswordInput)
    new_password_again = forms.CharField(label="Confirm New Password", widget=forms.PasswordInput)

class WaybillForm(_ModelFormBase):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Destination department can only be a branch
        self.fields["dst_department"].queryset = Department.queryset_is_branch()
        # Show only enabled customers
        self.fields["src_customer"].queryset = Customer.objects.filter(enabled=True)
        self.fields["src_customer"].sort_key = lambda c: (-c.is_vip, c.name)
        self.fields["dst_customer"].queryset = self.fields["src_customer"].queryset
        self.fields["dst_customer"].sort_key = self.fields["src_customer"].sort_key
        # Handling fee is read-only
        self.fields["cargo_handling_fee"].widget.attrs["readonly"] = True
        # Allow decimal input for cargo volume and weight
        self.fields["cargo_volume"].widget.attrs["step"] = "0.01"
        self.fields["cargo_weight"].widget.attrs["step"] = "0.1"
        # Set minimum values for certain fields
        self.fields["cargo_num"].widget.attrs["min"] = "1"
        self.fields["cargo_volume"].widget.attrs["min"] = "0.01"
        self.fields["cargo_weight"].widget.attrs["min"] = "0.1"
        # Disable tab navigation on these fields
        for field_name in [
            "src_department", "src_customer_credential_num", "src_customer_address",
            "dst_customer_credential_num", "dst_customer_address",
            "cargo_handling_fee", "customer_remark", "company_remark"
        ]:
            self.fields[field_name].widget.attrs["tabindex"] = -1

    class Meta:
        model = Waybill
        fields = [
            "src_department", "dst_department",

            "src_customer", "src_customer_name", "src_customer_phone",
            "src_customer_credential_num", "src_customer_address",

            "dst_customer", "dst_customer_name", "dst_customer_phone",
            "dst_customer_credential_num", "dst_customer_address",

            "cargo_name", "cargo_num", "cargo_volume", "cargo_weight",
            "cargo_price", "cargo_handling_fee",

            "fee", "fee_type", "customer_remark", "company_remark"
        ]
        widgets = {
            "customer_remark": forms.Textarea(attrs={"style": "resize: vertical; height: 60px;"}),
            "company_remark": forms.Textarea(attrs={"style": "resize: vertical; height: 60px;"}),
        }
        field_classes = {
            "src_customer": SortableModelChoiceField,
            "dst_customer": SortableModelChoiceField,
        }

    @classmethod
    def init_from_request(cls, request, *args, **kwargs):
        form_obj = cls(*args, **kwargs)
        # Origin department must be the logged-in user's department
        form_obj.fields["src_department"].queryset = Department.queryset_is_branch().filter(
            id=request.session["user"]["department_id"], enable_src=True,
        )
        # If there is an available origin department, disallow empty selection (normally the user's own dept).
        # Otherwise allow empty selection so form submission won't fail with missing src_department.
        if list(form_obj.fields["src_department"].queryset):
            form_obj.fields["src_department"].empty_label = None
        return form_obj

    def add_id_field(self, id_: int, id_full: str):
        """ Add a full waybill ID field and a hidden id field """
        self.fields["id_"] = forms.CharField(label="Waybill ID", max_length=8)
        self.fields["id_"].widget.attrs = {
            "class": "form-control",
            "readonly": True,
            "value": id_full,
        }
        self.fields["id"] = forms.IntegerField()
        self.fields["id"].widget.attrs = {
            "hidden": "hidden",
            "readonly": True,
            "value": id_,
        }

    def check_again(self, request):
        """ Perform secondary validation on submitted form data """

        def _gen_handling_fee(cargo_price):
            if cargo_price == 0:
                return 0
            return math.ceil(cargo_price * get_global_settings().handling_fee_ratio)

        form_dic = self.cleaned_data
        logged_user = get_logged_user(request)
        _handling_fee = _gen_handling_fee(form_dic["cargo_price"])
        custom_validators = [
            # Origin department must match the logged-in user's department
            (
                form_dic["src_department"] == logged_user.department,
                "Origin department (%s) does not match logged-in user's department (%s, %s)" % (
                    form_dic["src_department"].name, logged_user.name, logged_user.department.name
                )
            ),
            # Handling fee check
            (form_dic["cargo_handling_fee"] == _handling_fee, "Handling fee does not match server calculation (%d)" % _handling_fee),
        ]
        for validator, error_text in custom_validators:
            assert validator, error_text

    def change_to_detail_form(self):
        """ Convert the form into a read-only waybill detail form """
        change_dic = {
            "RO_src_department": {
                "label": Waybill.src_department.field.verbose_name,
                "value": self.instance.src_department.name,
            },
            "RO_dst_department": {
                "label": Waybill.dst_department.field.verbose_name,
                "value": self.instance.dst_department.name,
            },
            "RO_src_customer": {
                "label": Waybill.src_customer.field.verbose_name,
                "value": str(self.instance.src_customer) if self.instance.src_customer else None,
            },
            "RO_dst_customer": {
                "label": Waybill.dst_customer.field.verbose_name,
                "value": str(self.instance.dst_customer) if self.instance.dst_customer else None,
            },
            "RO_fee_type": {
                "label": "Payment Method",
                "value": Waybill.FeeTypes(self.instance.fee_type).label,
            },
            "RO_create_time": {
                "label": Waybill.create_time.field.verbose_name,
                "value": timezone.make_naive(self.instance.create_time).strftime("%Y-%m-%d %H:%M:%S"),
            },
            "RO_status": {
                "label": "Waybill Status",
                "value": self.instance.Statuses(self.instance.status).label,
            },
            # "RO_cargo_price_status": {
            #     "label": Waybill.cargo_price_status.field.verbose_name,
            #     "value": self.instance.cargo_price_status,
            # },
        }
        # Override/add these fields.
        # Since ChoiceField can still be edited on the frontend when readonly, replace them with CharField.
        for name, info in change_dic.items():
            label_ = info["label"]
            value_ = info["value"]
            self.fields[name] = forms.CharField(label=label_)
            self.fields[name].widget.attrs["class"] = "form-control"
            self.fields[name].widget.attrs["value"] = value_
        # Since ChoiceField was replaced by CharField, fee_type's value is the display string.
        # Store the fee_type id in a data attribute so the frontend can still compute totals.
        self.fields["fee_type"].widget.attrs["data-fee_type_id"] = self.instance.fee_type
        # Set all fields to readonly
        for field in self.fields.values():
            field.widget.attrs["readonly"] = True
        _destroy_model_form_save(self)

class WaybillSearchForm(_FormBase):
    create_date_start = forms.DateField(
        label="Created Date", required=False,
        initial=timezone.make_naive(timezone.now() - timezone.timedelta(days=7)).strftime("%Y-%m-%d"),
    )
    create_time_start = forms.TimeField(label="-", required=False, initial="00:00")
    create_date_end = forms.DateField(
        label="to", required=False,
        initial=timezone.make_naive(timezone.now()).strftime("%Y-%m-%d"),
    )
    create_time_end = forms.TimeField(label="-", required=False, initial="23:59")

    arrival_date_start = forms.DateField(label="Arrival Date", required=False)
    arrival_date_end = forms.DateField(label="to", required=False)
    sign_for_date_start = forms.DateField(label="Sign-For Date", required=False)
    sign_for_date_end = forms.DateField(label="to", required=False)

    src_department = forms.ModelChoiceField(Department.queryset_is_branch(), required=False, label="Origin Dept")
    dst_department = forms.ModelChoiceField(Department.queryset_is_branch(), required=False, label="Destination Dept")

    src_department_group = forms.ChoiceField(
        label="-", required=False, choices=_get_department_group_choice_items, initial=0,
    )
    dst_department_group = forms.ChoiceField(
        label="-", required=False, choices=_get_department_group_choice_items, initial=0,
    )

    src_customer_name = forms.CharField(label="Shipper", required=False)
    src_customer_phone = forms.CharField(label="Shipper Phone", required=False)
    dst_customer_name = forms.CharField(label="Consignee", required=False)
    dst_customer_phone = forms.CharField(label="Consignee Phone", required=False)

    waybill_id = forms.CharField(label="Waybill ID", required=False, max_length=8)
    waybill_status = forms.MultipleChoiceField(
        label="Waybill Status", required=False,
        choices=Waybill.Statuses.choices,
        initial=[Waybill.Statuses.Created, ],
    )
    waybill_fee_type = forms.MultipleChoiceField(
        label="Payment Method", required=False,
        choices=Waybill.FeeTypes.choices,
        initial=Waybill.FeeTypes.values,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Hide arrival date and sign-for date ranges
        for field_name in "arrival_date_start arrival_date_end sign_for_date_start sign_for_date_end".split():
            self.fields[field_name].widget.attrs["hidden"] = True

    @classmethod
    def init_from_request(cls, request, *args, **kwargs):
        form_obj = cls(*args, **kwargs)
        user = get_logged_user(request)
        user_type = user.get_type
        # Branch users can only manage waybills for their own department
        if user_type == User.Types.Branch:
            form_obj.fields["src_department"].choices = [(user.department_id, user.department.name), ]
            form_obj.fields["src_department_group"].choices = [(0, "All"), ]
        # Goods Yard users have no default start date restriction
        elif user_type == User.Types.GoodsYard:
            form_obj.fields["create_date_start"].initial = None
            form_obj.fields["waybill_status"].initial = [Waybill.Statuses.GoodsYardArrived, ]
        # Company and admin users have no restrictions
        return form_obj

    @staticmethod
    def filter_by_create_time(form_dic: dict, queryset: QuerySet) -> QuerySet:
        create_time_start = form_dic["create_time_start"] or datetime_.time()
        create_time_end = form_dic["create_time_end"] or datetime_.time(23, 59, 59)
        q_obj = Q()
        if form_dic["create_date_start"]:
            q_obj &= Q(create_time__gte=timezone.make_aware(
                timezone.datetime.combine(form_dic["create_date_start"], create_time_start)
            ))
        if form_dic["create_date_end"]:
            q_obj &= Q(create_time__lte=timezone.make_aware(
                timezone.datetime.combine(form_dic["create_date_end"], create_time_end)
            ))
        return queryset.filter(q_obj)

    @staticmethod
    def filter_by_arrival_time(form_dic: dict, queryset: QuerySet) -> QuerySet:
        q_obj = Q()
        if form_dic["arrival_date_start"]:
            q_obj &= Q(arrival_time__gte=timezone.make_aware(
                timezone.datetime.combine(form_dic["arrival_date_start"], datetime_.time())
            ))
        if form_dic["arrival_date_end"]:
            q_obj &= Q(arrival_time__lte=timezone.make_aware(
                timezone.datetime.combine(form_dic["arrival_date_end"], datetime_.time(23, 59, 59))
            ))
        return queryset.filter(q_obj)

    @staticmethod
    def filter_by_sign_for_time(form_dic: dict, queryset: QuerySet) -> QuerySet:
        q_obj = Q()
        if form_dic["sign_for_date_start"]:
            q_obj &= Q(sign_for_time__gte=timezone.make_aware(
                timezone.datetime.combine(form_dic["sign_for_date_start"], datetime_.time())
            ))
        if form_dic["sign_for_date_end"]:
            q_obj &= Q(sign_for_time__lte=timezone.make_aware(
                timezone.datetime.combine(form_dic["sign_for_date_end"], datetime_.time(23, 59, 59))
            ))
        return queryset.filter(q_obj)

    def gen_waybill_list_to_queryset(self) -> QuerySet:
        """ Execute query based on form data and return a QuerySet """
        form_dic = self.cleaned_data
        if form_dic["src_department_group"]:
            form_dic["src_department_group"] = int(form_dic["src_department_group"])
        if form_dic["dst_department_group"]:
            form_dic["dst_department_group"] = int(form_dic["dst_department_group"])
        # Eager-load origin and destination departments to avoid N+1 queries
        r_queryset = Waybill.objects.all().select_related("src_department", "dst_department")
        # Filter by waybill ID
        if form_dic["waybill_id"]:
            str_waybill_id = str(form_dic["waybill_id"]).upper()
            if str_waybill_id.upper().startswith("YF"):
                str_waybill_id = str_waybill_id[2:]
            try:
                r_queryset = r_queryset.filter(
                    Q(id=int(str_waybill_id)) | Q(return_waybill_id=int(str_waybill_id))
                )
            except ValueError:
                return Waybill.objects.none()
        # Filter by created date range if start or end date is specified
        if form_dic["create_date_start"] or form_dic["create_date_end"]:
            r_queryset = self.filter_by_create_time(form_dic, r_queryset)
        # Filter by waybill status
        if form_dic["waybill_status"] and self.need_filter("waybill_status", form_dic["waybill_status"]):
            r_queryset = r_queryset.filter(status__in=form_dic["waybill_status"])
        # Filter by payment method
        if form_dic["waybill_fee_type"] and self.need_filter("waybill_fee_type", form_dic["waybill_fee_type"]):
            r_queryset = r_queryset.filter(fee_type__in=form_dic["waybill_fee_type"])
        # Filter by origin/destination department
        if form_dic["src_department"]:
            # If a specific department is selected, filter directly by it
            r_queryset = r_queryset.filter(src_department=form_dic["src_department"])
        elif form_dic["src_department_group"]:
            r_queryset = r_queryset.filter(
                src_department__father_department__name=(
                    _get_department_group_choices().get(form_dic["src_department_group"])
                )
            )
        if form_dic["dst_department"]:
            r_queryset = r_queryset.filter(dst_department=form_dic["dst_department"])
        elif form_dic["dst_department_group"]:
            r_queryset = r_queryset.filter(
                dst_department__father_department__name=(
                    _get_department_group_choices().get(form_dic["dst_department_group"])
                )
            )
        # Filter by shipper/consignee name or phone (phone takes precedence over name)
        if form_dic["src_customer_phone"]:
            r_queryset = r_queryset.filter(src_customer_phone=form_dic["src_customer_phone"])
        elif form_dic["src_customer_name"]:
            r_queryset = r_queryset.filter(src_customer_name=form_dic["src_customer_name"])
        if form_dic["dst_customer_phone"]:
            r_queryset = r_queryset.filter(dst_customer_phone=form_dic["dst_customer_phone"])
        elif form_dic["dst_customer_name"]:
            r_queryset = r_queryset.filter(dst_customer_name=form_dic["dst_customer_name"])
        return r_queryset

class WaybillQuickSearchForm(forms.Form):
    search_string = forms.CharField(max_length=32)

    def gen_waybill_list_to_queryset(self) -> QuerySet:
        search_str = self.cleaned_data["search_string"]
        if not search_str:
            return Waybill.objects.none()
        # Eager-load origin and destination departments to avoid N+1 queries
        r_queryset = Waybill.objects.all().select_related("src_department", "dst_department")
        # Assume input is a waybill ID
        _waybill_id = search_str
        if search_str.upper().startswith("YF"):
            _waybill_id = _waybill_id[2:]
        try:
            r_queryset = r_queryset.filter(Q(id=int(_waybill_id)) | Q(return_waybill_id=int(_waybill_id)))
        except ValueError:
            pass
        else:
            if r_queryset.exists():
                return r_queryset
        # Assume input is shipper/consignee name or phone number
        return Waybill.objects.filter(
            Q(src_customer_name=search_str) | Q(dst_customer_name=search_str) |
            Q(src_customer_phone=search_str) | Q(dst_customer_phone=search_str)
        )

class SignForSearchForm(WaybillSearchForm):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name in "create_date_start create_time_start create_date_end create_time_end".split():
            self.fields[field_name].widget.attrs["hidden"] = True
        for field_name in "arrival_date_start arrival_date_end sign_for_date_start sign_for_date_end".split():
            self.fields[field_name].widget.attrs["hidden"] = False
        # Clear created date range
        self.fields["create_date_start"].initial = None
        self.fields["create_date_end"].initial = None
        # Waybill status can only be "Arrived" or "Signed For"
        self.fields["waybill_status"].choices = [
            (Waybill.Statuses.Arrived, Waybill.Statuses.Arrived.label),
            (Waybill.Statuses.SignedFor, Waybill.Statuses.SignedFor.label),
        ]
        self.fields["waybill_status"].initial = [Waybill.Statuses.Arrived, ]
        # Initialize arrival date fields
        self.fields["arrival_date_start"].initial = timezone.make_naive(
                timezone.now() - timezone.timedelta(days=7)
            ).strftime("%Y-%m-%d")
        self.fields["arrival_date_end"].initial = timezone.make_naive(timezone.now()).strftime("%Y-%m-%d")

    @classmethod
    def init_from_request(cls, request, *args, **kwargs):
        form_obj = cls(*args, **kwargs)
        user = get_logged_user(request)
        # Origin dept is unrestricted; for Branch and Goods Yard, destination dept must be their own dept
        if user.get_type in (User.Types.Branch, User.Types.GoodsYard):
            form_obj.fields["dst_department"].choices = [(user.department_id, user.department.name), ]
            form_obj.fields["dst_department_group"].choices = [(0, "All"), ]
        return form_obj

    def gen_waybill_list_to_queryset(self) -> QuerySet:
        r_queryset = super().gen_waybill_list_to_queryset()
        form_dic = self.cleaned_data
        # When status is specifically "Arrived" or "Signed For", filter by arrival/sign-for date
        if len(form_dic["waybill_status"]) == 1:
            waybill_status = int(form_dic["waybill_status"][0])
            if waybill_status == Waybill.Statuses.Arrived:
                if form_dic["arrival_date_start"] or form_dic["arrival_date_end"]:
                    r_queryset = self.filter_by_arrival_time(form_dic, r_queryset)
            elif waybill_status == Waybill.Statuses.SignedFor:
                if form_dic["sign_for_date_start"] or form_dic["sign_for_date_end"]:
                    r_queryset = self.filter_by_sign_for_time(form_dic, r_queryset)
        # When status is "All", filter by arrival date range first, then by sign-for date range
        else:
            r_queryset = r_queryset.filter(
                status__in=(Waybill.Statuses.Arrived, Waybill.Statuses.SignedFor)
            )
            if form_dic["arrival_date_start"] or form_dic["arrival_date_end"]:
                r_queryset = self.filter_by_arrival_time(form_dic, r_queryset)
            elif form_dic["sign_for_date_start"] or form_dic["sign_for_date_end"]:
                r_queryset = self.filter_by_sign_for_time(form_dic, r_queryset)
        return r_queryset

class TransportOutForm(_ModelFormBase):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Disallow empty origin department
        self.fields["src_department"].empty_label = None

    class Meta:
        model = TransportOut
        exclude = ["status", "create_time", "start_time", "end_time"]

    @classmethod
    def init_from_request(cls, request, *args, **kwargs):
        form_obj = cls(*args, **kwargs)
        user = get_logged_user(request)
        user_type = user.get_type
        # For any user, origin department must be the user's own department
        form_obj.fields["src_department"].queryset = Department.objects.filter(id=user.department_id)
        # Goods Yard can only dispatch to branches
        if user_type == User.Types.GoodsYard:
            form_obj.fields["dst_department"].queryset = Department.queryset_is_branch()
        # Any other department can only dispatch to the Goods Yard
        else:
            form_obj.fields["dst_department"].queryset = Department.queryset_is_goods_yard()
        return form_obj

    def add_id_field(self, id_: int, id_full: str):
        """ Add a full dispatch ID field and a hidden id field """
        self.fields["id_"] = forms.CharField(label="Dispatch ID", max_length=8)
        self.fields["id_"].widget.attrs = {
            "class": "form-control",
            "readonly": True,
            "value": id_full,
        }
        self.fields["id"] = forms.IntegerField()
        self.fields["id"].widget.attrs = {
            "hidden": "hidden",
            "readonly": True,
            "value": id_,
        }

    def check_again(self, request, transport_out_id=None):
        """ Perform secondary validation on submitted form data """
        form_dic = self.cleaned_data
        logged_user_is_goods_yard = is_logged_user_is_goods_yard(request)

        # Origin department must match the logged-in user's department
        assert form_dic["src_department"] == get_logged_user(request).department, "Origin department must match logged-in user's department"
        # Branches can only dispatch to Goods Yard, and Goods Yard can only dispatch to branches
        assert (
            form_dic["dst_department"].is_goods_yard if not logged_user_is_goods_yard else True
        ), "Branches can only dispatch to Goods Yard"
        assert (
            form_dic["dst_department"].is_branch if logged_user_is_goods_yard else True
        ), "Goods Yard can only dispatch to branches"
        # For Goods Yard, only waybills with "Goods Yard Arrived" or "Goods Yard Loaded" are allowed
        if is_logged_user_is_goods_yard(request):
            assert not form_dic["waybills"].exclude(
                status__in=[Waybill.Statuses.GoodsYardArrived, Waybill.Statuses.GoodsYardLoaded]
            ).exists(), 'Only waybills with status "Goods Yard Arrived" or "Goods Yard Loaded" are allowed'
        # Otherwise, only "Created" or "Loaded" waybills are allowed, and origin dept must match
        else:
            assert not form_dic["waybills"].filter(
                status__gt=Waybill.Statuses.Loaded
            ).exists(), 'Only waybills with status "Created" or "Loaded" are allowed'
            assert (
                not form_dic["waybills"].exclude(src_department__id=request.session["user"]["department_id"]).exists()
            ), "Some waybills have an origin department different from the dispatch origin department"
        # For an existing dispatch, check that loaded waybills belong to this dispatch
        if transport_out_id:
            assert (
                not form_dic["waybills"].filter(
                    status__in=[Waybill.Statuses.Loaded, Waybill.Statuses.GoodsYardLoaded]
                ).exclude(transportout_id=transport_out_id).exists()
            ), "Some loaded waybills belong to a different dispatch"
        # For a new dispatch, disallow already-loaded waybills
        else:
            assert (
                not form_dic["waybills"].filter(
                    status__in=[Waybill.Statuses.Loaded, Waybill.Statuses.GoodsYardLoaded]
                ).exists()
            ), "Loaded waybills cannot be added to a new dispatch"

    def change_to_detail_form(self):
        """ Convert the form into a read-only dispatch detail form """
        change_dic = {
            "RO_src_department": {
                "label": TransportOut.src_department.field.verbose_name,
                "value": self.instance.src_department.name,
            },
            "RO_dst_department": {
                "label": TransportOut.dst_department.field.verbose_name,
                "value": self.instance.dst_department.name,
            },
            "RO_truck": {
                "label": "License Plate",
                "value": self.instance.truck.number_plate,
            },
            "RO_status": {
                "label": "Dispatch Status",
                "value": self.instance.Statuses(self.instance.status).label,
            },
            "RO_create_time": {
                "label": TransportOut.create_time.field.verbose_name,
                "value": timezone.make_naive(self.instance.create_time).strftime("%Y-%m-%d %H:%M:%S"),
            },
            "RO_start_time": {
                "label": TransportOut.start_time.field.verbose_name,
                "value": (
                    timezone.make_naive(self.instance.start_time).strftime("%Y-%m-%d %H:%M:%S")
                    if self.instance.start_time else ""
                ),
            },
            "RO_end_time": {
                "label": TransportOut.end_time.field.verbose_name,
                "value": (
                    timezone.make_naive(self.instance.end_time).strftime("%Y-%m-%d %H:%M:%S")
                    if self.instance.end_time else ""
                ),
            },
        }
        # Override these fields
        for name, info in change_dic.items():
            label_ = info["label"]
            value_ = info["value"]
            self.fields[name] = forms.CharField(label=label_)
            self.fields[name].widget.attrs["class"] = "form-control"
            self.fields[name].widget.attrs["value"] = value_
        # Set all fields to readonly
        for field in self.fields.values():
            field.widget.attrs["readonly"] = True
        _destroy_model_form_save(self)

class TransportOutSearchForm(_FormBase):
    transport_out_id = forms.CharField(label="Dispatch ID", required=False, max_length=8)
    truck_number_plate = forms.MultipleChoiceField(
        label="License Plate", required=False,
        choices=_get_truck_choices,
    )
    driver_name = forms.CharField(label="Driver Name", required=False)
    status = forms.MultipleChoiceField(
        label="Dispatch Status", required=False,
        choices=TransportOut.Statuses.choices, initial=[TransportOut.Statuses.Ready, ],
    )
    create_date_start = forms.DateField(
        label="Created Date", required=False,
        initial=timezone.make_naive(timezone.now() - timezone.timedelta(days=7)).strftime("%Y-%m-%d"),
    )
    create_date_end = forms.DateField(
        label="to", required=False,
        initial=timezone.make_naive(timezone.now()).strftime("%Y-%m-%d"),
    )
    start_date_start = forms.DateField(
        label="Departure Date", required=False,
        initial=timezone.make_naive(timezone.now() - timezone.timedelta(days=7)).strftime("%Y-%m-%d"),
    )
    start_date_end = forms.DateField(
        label="to", required=False,
        initial=timezone.make_naive(timezone.now()).strftime("%Y-%m-%d"),
    )
    src_department = forms.ModelChoiceField(
        Department.queryset_is_branch() | Department.queryset_is_goods_yard(),
        required=False, label="Origin Dept",
    )
    dst_department = forms.ModelChoiceField(
        Department.queryset_is_branch() | Department.queryset_is_goods_yard(),
        required=False, label="Destination Dept",
    )

    def __init__(self, *args, search_mode="src", **kwargs):
        super().__init__(*args, **kwargs)
        assert search_mode in ("src", "dst"), 'search_mode must be "src" or "dst"'
        self._search_mode = search_mode

    @classmethod
    def init_from_request(cls, request, *args, search_mode="src", **kwargs):
        form_obj = cls(*args, search_mode=search_mode, **kwargs)
        user = get_logged_user(request)
        if user.get_type in (User.Types.Branch, User.Types.GoodsYard):
            # Branch and Goods Yard users can only manage dispatches from their own department
            if form_obj._search_mode == "src":
                form_obj.fields["src_department"].choices = [
                    (user.department_id, user.department.name),
                ]
            # Branch and Goods Yard users can only manage dispatches arriving at their own department
            elif form_obj._search_mode == "dst":
                form_obj.fields["dst_department"].choices = [
                    (user.department_id, user.department.name),
                ]
        if form_obj._search_mode == "dst":
            form_obj.fields["status"].initial = [TransportOut.Statuses.OnTheWay, ]
        return form_obj

    @staticmethod
    def filter_by_create_date(form_dic: dict, queryset: QuerySet) -> QuerySet:
        q_obj = Q()
        if form_dic["create_date_start"]:
            q_obj &= Q(create_time__gte=timezone.make_aware(
                timezone.datetime.combine(form_dic["create_date_start"], datetime_.time())
            ))
        if form_dic["create_date_end"]:
            q_obj &= Q(create_time__lte=timezone.make_aware(
                timezone.datetime.combine(form_dic["create_date_end"], datetime_.time(23, 59, 59))
            ))
        return queryset.filter(q_obj)

    @staticmethod
    def filter_by_start_date(form_dic: dict, queryset: QuerySet) -> QuerySet:
        q_obj = Q()
        if form_dic["start_date_start"]:
            q_obj &= Q(start_time__gte=timezone.make_aware(
                timezone.datetime.combine(form_dic["start_date_start"], datetime_.time())
            ))
        if form_dic["start_date_end"]:
            q_obj &= Q(start_time__lte=timezone.make_aware(
                timezone.datetime.combine(form_dic["start_date_end"], datetime_.time(23, 59, 59))
            ))
        return queryset.filter(q_obj)

    def gen_transport_out_list_to_queryset(self) -> QuerySet:
        """ Execute query based on form data and return a QuerySet """
        form_dic = self.cleaned_data
        r_queryset = TransportOut.objects.all().select_related("truck", "src_department", "dst_department")
        # If dispatch ID is specified, filter directly by it
        if form_dic["transport_out_id"]:
            if str(form_dic["transport_out_id"]).upper().startswith("SN"):
                transport_out_id = str(form_dic["transport_out_id"])[2:]
            else:
                transport_out_id = form_dic["transport_out_id"]
            try:
                r_queryset = r_queryset.filter(id=int(transport_out_id))
            except ValueError:
                return TransportOut.objects.none()
        # Filter by created/departure date
        if self._search_mode == "src":
            if form_dic["create_date_start"] or form_dic["create_date_end"]:
                r_queryset = self.filter_by_create_date(form_dic, r_queryset)
        else:
            if form_dic["start_date_start"] or form_dic["start_date_end"]:
                r_queryset = self.filter_by_start_date(form_dic, r_queryset)
        # Filter by origin/destination department
        if form_dic["src_department"]:
            r_queryset = r_queryset.filter(src_department=form_dic["src_department"])
        if form_dic["dst_department"]:
            r_queryset = r_queryset.filter(dst_department=form_dic["dst_department"])
        # Filter by license plate / driver name
        if form_dic["truck_number_plate"]:
            r_queryset = r_queryset.filter(truck_id__in=form_dic["truck_number_plate"])
        if form_dic["driver_name"]:
            r_queryset = r_queryset.filter(driver_name=form_dic["driver_name"])
        # Filter by dispatch status
        if form_dic["status"] and self.need_filter("status", form_dic["status"]):
            r_queryset = r_queryset.filter(status__in=form_dic["status"])
        for transport_out_obj in r_queryset:
            transport_out_waybills_info = transport_out_obj.gen_waybills_info()
            for k, v in transport_out_waybills_info.items():
                setattr(transport_out_obj, k, v)
        return r_queryset

class DepartmentPaymentDetailForm(_ModelFormBase):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        change_dic = {
            "id_": {
                "label": "Payment ID",
                "value": self.instance.get_full_id,
            },
            "RO_status": {
                "label": DepartmentPayment.status.field.verbose_name,
                "value": DepartmentPayment.Statuses(self.instance.status).label,
            },
            "RO_src_department": {
                "label": DepartmentPayment.src_department.field.verbose_name,
                "value": self.instance.src_department.name,
            },
            "RO_dst_department": {
                "label": DepartmentPayment.dst_department.field.verbose_name,
                "value": self.instance.dst_department.name,
            },
            "RO_create_time": {
                "label": DepartmentPayment.create_time.field.verbose_name,
                "value": timezone.make_naive(self.instance.create_time).strftime("%Y-%m-%d %H:%M:%S"),
            },
        }
        for name, info in change_dic.items():
            label_ = info["label"]
            value_ = info["value"]
            self.fields[name] = forms.CharField(label=label_)
            self.fields[name].widget.attrs["class"] = "form-control"
            self.fields[name].widget.attrs["value"] = value_
        # Set all fields to readonly
        for field in self.fields.values():
            if isinstance(field, forms.DateField):
                field.widget.attrs["class"] = "form-control"
            field.widget.attrs["readonly"] = True
        _destroy_model_form_save(self)

    class Meta:
        model = DepartmentPayment
        exclude = ["waybills"]
        widgets = {
            "src_remark": forms.Textarea(attrs={"style": "resize: vertical; height: 60px;"}),
            "dst_remark": forms.Textarea(attrs={"style": "resize: vertical; height: 60px;"}),
        }

class DepartmentPaymentAddForm(_FormBase):
    src_department = forms.ModelMultipleChoiceField(
        Department.queryset_is_branch(), required=False, label="Paying Dept",
    )
    src_department_group = forms.ChoiceField(
        label="-", choices=_get_department_group_choice_items, initial=0,
    )
    dst_department = forms.ModelChoiceField(Department.objects.all(), label="Receiving Dept")
    payment_date = forms.DateField(
        label="Payment Due Date",
        initial=timezone.make_naive(timezone.now() - timezone.timedelta(days=1)).strftime("%Y-%m-%d"),
    )
    dst_remark = forms.CharField(
        label="Receiving Dept Remark", required=False,
        widget=forms.Textarea(attrs={"style": "resize: vertical; height: 60px;"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Disallow empty receiving department
        self.fields["dst_department"].empty_label = None
        # Max payment due date is yesterday
        self.fields["payment_date"].widget.attrs["data-maxdate"] = self.fields["payment_date"].initial
        self.fields["src_department"].widget.attrs["data-placeholder"] = "Please select..."

    @classmethod
    def init_from_request(cls, request, *args, **kwargs):
        form_obj = cls(*args, **kwargs)
        # Receiving department must be the current department
        form_obj.fields["dst_department"].queryset = Department.objects.filter(
            id=request.session["user"]["department_id"]
        )
        return form_obj

    def save_(self):
        form_dic = self.cleaned_data
        if form_dic["payment_date"] > datetime_.date.today() - timezone.timedelta(days=1):
            raise Exception("Payment due date cannot be later than yesterday!")
        if form_dic["src_department"]:
            src_depts = form_dic["src_department"]
        else:
            if form_dic["src_department_group"] != 0:
                src_depts = Department.objects.filter(
                    father_department__name=_get_department_group_choices()[form_dic["src_department_group"]]
                )
            else:
                src_depts = Department.objects.all()
        existed_dp = DepartmentPayment.objects.filter(
            src_department__in=src_depts, payment_date=form_dic["payment_date"]
        )
        if existed_dp.exists():
            raise Exception("Department(s) %s already have a payment record on %s; duplicate creation is not allowed!" % (
                ", ".join(['"%s"' % dp_obj.src_department.name for dp_obj in existed_dp]),
                form_dic["payment_date"],
            ))
        with transaction.atomic():
            # Do not use bulk_create because DepartmentPayment has a many-to-many field
            for dept in src_depts:
                new_dp_obj = DepartmentPayment(
                    src_department=dept,
                    dst_department=form_dic["dst_department"],
                    payment_date=form_dic["payment_date"],
                    dst_remark=form_dic["dst_remark"],
                )
                new_dp_obj.save()
                new_dp_obj.set_waybills_auto()

class DepartmentPaymentSearchForm(_FormBase):
    src_department = forms.ModelChoiceField(Department.queryset_is_branch(), required=False, label="Paying Dept")
    src_department_group = forms.ChoiceField(
        label="-", required=False, choices=_get_department_group_choice_items, initial=0,
    )
    payment_date_start = forms.DateField(
        label="Payment Due Date", required=False,
        initial=timezone.make_naive(timezone.now() - timezone.timedelta(days=1)).strftime("%Y-%m-%d"),
    )
    payment_date_end = forms.DateField(
        label="to", required=False,
        initial=timezone.make_naive(timezone.now() - timezone.timedelta(days=1)).strftime("%Y-%m-%d"),
    )
    status = forms.MultipleChoiceField(
        label="Status", required=False,
        choices=DepartmentPayment.Statuses.choices,
        initial=DepartmentPayment.Statuses.values,
    )

    @classmethod
    def init_from_request(cls, request, *args, **kwargs):
        form_obj = cls(*args, **kwargs)
        user = get_logged_user(request)
        # Branch users can only manage payment records for their own department
        if user.get_type == User.Types.Branch:
            form_obj.fields["src_department"].choices = [(user.department_id, user.department.name), ]
            form_obj.fields["src_department_group"].choices = [(0, "All"), ]
            form_obj.fields["status"].initial = [
                DepartmentPayment.Statuses.Created, DepartmentPayment.Statuses.Reviewed,
            ]
        return form_obj

    def gen_department_payment_list_to_queryset(self) -> QuerySet:
        form_dic = self.cleaned_data
        if form_dic["src_department_group"]:
            form_dic["src_department_group"] = int(form_dic["src_department_group"])
        r_queryset = DepartmentPayment.objects.all().select_related("src_department", "dst_department")
        # Filter by payment due date range if start or end date is specified
        if form_dic["payment_date_start"] or form_dic["payment_date_end"]:
            payment_date_start = form_dic["payment_date_start"] or DATA_MIN
            payment_date_end = form_dic["payment_date_end"] or datetime_.date.today()
            r_queryset = r_queryset.filter(
                payment_date__gte=payment_date_start, payment_date__lte=payment_date_end,
            )
        # Filter by paying department
        if form_dic["src_department"]:
            # If a specific department is selected, filter directly by it
            r_queryset = r_queryset.filter(src_department=form_dic["src_department"])
        elif form_dic["src_department_group"]:
            r_queryset = r_queryset.filter(
                src_department__father_department__name=(
                    _get_department_group_choices().get(form_dic["src_department_group"])
                )
            )
        # Filter by status
        if form_dic["status"] and self.need_filter("status", form_dic["status"]):
            r_queryset = r_queryset.filter(status__in=form_dic["status"])
        return r_queryset

class CargoPricePaymentForm(_ModelFormBase):

    customer = forms.ModelChoiceField(
        Customer.objects.filter(enabled=True), required=False, label="Select Customer",
    )

    class Meta:
        model = CargoPricePayment
        exclude = [
            "create_time", "settle_accounts_time", "create_user", "status", "reject_reason"
        ]

    def add_id_field(self, id_: int, id_full: str):
        """ Add a full payment ID field and a hidden id field """
        self.fields["id_"] = forms.CharField(label="Payment ID", max_length=8)
        self.fields["id_"].widget.attrs = {
            "class": "form-control",
            "readonly": True,
            "value": id_full,
        }
        self.fields["id"] = forms.IntegerField()
        self.fields["id"].widget.attrs = {
            "hidden": "hidden",
            "readonly": True,
            "value": id_,
        }

    def change_to_detail_form(self):
        """ Convert the form into a read-only detail form """
        change_dic = {
            "RO_create_time": {
                "label": CargoPricePayment.create_time.field.verbose_name,
                "value": timezone.make_naive(self.instance.create_time).strftime("%Y-%m-%d %H:%M:%S"),
            },
            "RO_settle_accounts_time": {
                "label": CargoPricePayment.settle_accounts_time.field.verbose_name,
                "value": (
                    timezone.make_naive(self.instance.settle_accounts_time).strftime("%Y-%m-%d %H:%M:%S")
                    if self.instance.settle_accounts_time else ""
                ),
            },
            "RO_status": {
                "label": CargoPricePayment.status.field.verbose_name,
                "value": CargoPricePayment.Statuses(self.instance.status).label
            },
            "RO_reject_reason": {
                "label": CargoPricePayment.reject_reason.field.verbose_name,
                "value": self.instance.reject_reason,
            },
        }
        # Override/add these fields.
        # Since ChoiceField can still be edited on the frontend when readonly, replace them with CharField.
        for name, info in change_dic.items():
            label_ = info["label"]
            value_ = info["value"]
            self.fields[name] = forms.CharField(label=label_)
            self.fields[name].widget.attrs["class"] = "form-control"
            self.fields[name].widget.attrs["value"] = value_
        for field in self.fields.values():
            field.widget.attrs["readonly"] = True
        _destroy_model_form_save(self)

class CargoPricePaymentSearchForm(_FormBase):
    create_user = forms.ModelChoiceField(User.objects.all(), required=False, label="Created By")
    create_department = forms.ModelChoiceField(Department.objects.all(), required=False, label="Created Dept")
    payee_name = forms.CharField(label="Payee", required=False)
    status = forms.MultipleChoiceField(
        label="Status", required=False,
        choices=CargoPricePayment.Statuses.choices,
        initial=CargoPricePayment.Statuses.values,
    )
    create_date_start = forms.DateField(
        label="Created Date", required=False,
        initial=timezone.make_naive(timezone.now() - timezone.timedelta(days=7)).strftime("%Y-%m-%d"),
    )
    create_date_end = forms.DateField(
        label="to", required=False,
        initial=timezone.make_naive(timezone.now()).strftime("%Y-%m-%d"),
    )
    settle_accounts_date_start = forms.DateField(label="Payment Date", required=False)
    settle_accounts_date_end = forms.DateField(label="to", required=False)

    @classmethod
    def init_from_request(cls, request, *args, **kwargs):
        form_obj = cls(*args, **kwargs)
        user = get_logged_user(request)
        # Branch and Goods Yard users can only query COD payments they created
        if user.get_type in (User.Types.Branch, User.Types.GoodsYard):
            form_obj.fields["create_user"].queryset = User.objects.filter(id=user.id)
            form_obj.fields["create_department"].queryset = Department.objects.none()
        return form_obj

    def gen_cargo_price_payment_list_to_queryset(self) -> QuerySet:
        form_dic = self.cleaned_data
        r_queryset = CargoPricePayment.objects.all().select_related("create_user")
        # Filter by created date or settlement date range
        if form_dic["create_date_start"] or form_dic["create_date_end"]:
            create_date_start = form_dic["create_date_start"] or DATA_MIN
            create_date_end = form_dic["create_date_end"] or datetime_.date.today()
            r_queryset = r_queryset.filter(
                create_time__gte=timezone.make_aware(
                    timezone.datetime.combine(create_date_start, datetime_.time())
                ),
                create_time__lte=timezone.make_aware(
                    timezone.datetime.combine(create_date_end, datetime_.time(23, 59, 59))
                ),
            )
        elif form_dic["settle_accounts_date_start"] or form_dic["settle_accounts_date_end"]:
            settle_accounts_date_start = form_dic["settle_accounts_date_start"] or DATA_MIN
            settle_accounts_date_end = form_dic["settle_accounts_date_end"] or datetime_.date.today()
            r_queryset = r_queryset.filter(
                settle_accounts_time__gte=timezone.make_aware(
                    timezone.datetime.combine(settle_accounts_date_start, datetime_.time())
                ),
                settle_accounts_time__lte=timezone.make_aware(
                    timezone.datetime.combine(settle_accounts_date_end, datetime_.time(23, 59, 59))
                ),
            )
        # Filter by creator
        if form_dic["create_user"]:
            r_queryset = r_queryset.filter(create_user=form_dic["create_user"])
        # Filter by creator department
        elif form_dic["create_department"]:
            r_queryset = r_queryset.filter(create_user__department=form_dic["create_department"])
        # Filter by status
        if form_dic["status"] and self.need_filter("status", form_dic["status"]):
            r_queryset = r_queryset.filter(status__in=form_dic["status"])
        # Filter by payee name
        if form_dic["payee_name"]:
            r_queryset = r_queryset.filter(payee_name=form_dic["payee_name"])
        return r_queryset

class CustomerScoreLogFrom(_ModelFormBase):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._logged_in_user = None
        # Only enabled VIP customers can be selected
        self.fields["customer"].queryset = Customer.objects.filter(enabled=True, is_vip=True)

    @classmethod
    def init_from_request(cls, request, *args, **kwargs):
        form_obj = cls(*args, **kwargs)
        form_obj._logged_in_user = get_logged_user(request)
        return form_obj

    class Meta:
        model = CustomerScoreLog
        exclude = ["create_time", "waybill", "user"]
        widgets = {
            "remark": forms.Textarea(attrs={"style": "resize: vertical; height: 60px;"}),
            "inc_or_dec": forms.Select(choices=((1, "Increase"), (0, "Decrease"))),
        }

    def save(self, *args, **kwargs):
        assert self._logged_in_user is not None, (
            "Form should be initialized via %s.init_from_request to carry the logged-in user." % self.__class__.__name__
        )
        assert self._logged_in_user.has_perm("customer_score_log__add"), "You do not have permission to modify points."
        self.instance.user = self._logged_in_user
        customer = self.instance.customer
        assert customer.is_vip, 'Customer "%s" is not a VIP member.' % customer.name
        assert customer.enabled, 'VIP customer "%s" is disabled.' % customer.name
        if not self.instance.inc_or_dec:
            assert customer.score >= self.instance.score, 'Customer "%s" has insufficient points (%s).' % (customer.name, customer.score)
        with transaction.atomic():
            instance = super().save(*args, **kwargs)
            if self.instance.inc_or_dec:
                customer.score = F("score") + self.instance.score
            else:
                customer.score = F("score") - self.instance.score
            customer.save()
            return instance

class CustomerScoreLogSearchForm(_FormBase):
    customer_name = forms.CharField(label="Customer Name", required=False)
    customer_phone = forms.CharField(label="Customer Phone", required=False)
    create_date_start = forms.DateField(
        label="Points Change Date", required=False,
        initial=timezone.make_naive(timezone.now() - timezone.timedelta(days=7)).strftime("%Y-%m-%d"),
    )
    create_date_end = forms.DateField(
        label="to", required=False,
        initial=timezone.make_naive(timezone.now()).strftime("%Y-%m-%d"),
    )

    def gen_log_list_to_queryset(self) -> QuerySet:
        """ Execute query based on form data and return a QuerySet """
        form_dic = self.cleaned_data
        r_queryset = CustomerScoreLog.objects.select_related(
                "customer", "user", "waybill"
            ).filter(customer__is_vip=True)
        # Filter by points change date range
        if form_dic["create_date_start"] or form_dic["create_date_end"]:
            r_queryset = TransportOutSearchForm.filter_by_create_date(form_dic, r_queryset)
        # Filter by customer name/phone (phone takes precedence over name)
        if form_dic["customer_phone"]:
            r_queryset = r_queryset.filter(customer__phone=form_dic["customer_phone"])
        elif form_dic["customer_name"]:
            r_queryset = r_queryset.filter(customer__name=form_dic["customer_name"])
        # Order descending (newest first)
        return r_queryset.order_by("-id")

class ReportTableSrcWaybill(WaybillSearchForm):
    cargo_price_status = forms.MultipleChoiceField(
        label="COD Status", required=False,
        choices=[(0, "No COD"), (1, "Unpaid"), (2, "Paid")],
        initial=[0, 1, 2],
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["waybill_status"].initial = []

    def gen_waybill_list_to_queryset(self) -> QuerySet:
        r_queryset = super().gen_waybill_list_to_queryset()
        form_dic = self.cleaned_data
        form_dic_cargo_price_status = set(form_dic["cargo_price_status"])
        if self.need_filter("cargo_price_status", form_dic["cargo_price_status"]):
            if form_dic_cargo_price_status == {"0"}:
                # No COD
                r_queryset = r_queryset.filter(cargo_price=0)
            elif form_dic_cargo_price_status == {"1", "2"}:
                # Has COD
                r_queryset = r_queryset.exclude(cargo_price=0)
            else:
                q_obj = Q()
                if "0" in form_dic_cargo_price_status:
                    # No COD
                    q_obj |= Q(cargo_price=0)
                if "1" in form_dic_cargo_price_status:
                    # Unpaid (no COD payment or COD payment status is not Paid)
                    q_obj |= (
                        Q(cargo_price__gt=0, cargo_price_payment__isnull=True) |
                        (Q(cargo_price__gt=0) & ~Q(cargo_price_payment__status=CargoPricePayment.Statuses.Paid))
                    )
                if "2" in form_dic_cargo_price_status:
                    # Paid (COD payment status is Paid)
                    q_obj |= Q(cargo_price__gt=0, cargo_price_payment__status=CargoPricePayment.Statuses.Paid)
                r_queryset = r_queryset.filter(q_obj)
        return r_queryset

class ReportTableStockWaybill(WaybillSearchForm):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["waybill_status"].initial = [
            Waybill.Statuses.Created, Waybill.Statuses.Loaded, Waybill.Statuses.Departed
        ]

    def gen_waybill_list_to_queryset(self):
        r_queryset = super().gen_waybill_list_to_queryset()
        r_queryset = r_queryset.only(
            *"id create_time src_department dst_department fee status arrival_time".split()
        )
        for wb_obj in r_queryset:
            waybill_routing = wb_obj.waybillrouting_set.all()
            for key, operation_type in (
                ("departed", Waybill.Statuses.Departed),
                ("goods_yard_arrived", Waybill.Statuses.GoodsYardArrived),
                ("goods_yard_departed", Waybill.Statuses.GoodsYardDeparted)
            ):
                key += "_time"
                try:
                    setattr(wb_obj, key, waybill_routing.get(operation_type=operation_type).time)
                except WaybillRouting.DoesNotExist:
                    setattr(wb_obj, key, None)
        return r_queryset

class ReportTableDstWaybill(SignForSearchForm):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["waybill_status"].initial = [Waybill.Statuses.Arrived, Waybill.Statuses.SignedFor]

class ReportTableDstStockWaybill(WaybillSearchForm):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Show "Arrival Date" range
        for field_name in "arrival_date_start arrival_date_end".split():
            self.fields[field_name].widget.attrs["hidden"] = False
        # Default "waybill_status" to "Arrived", remove styling and hide
        self.fields["waybill_status"].initial = [Waybill.Statuses.Arrived, ]
        self.fields["waybill_status"].widget.attrs["class"] = ""
        self.fields["waybill_status"].widget.attrs["hidden"] = True
        # Initialize arrival date fields
        self.fields["arrival_date_start"].initial = timezone.make_naive(
                timezone.now() - timezone.timedelta(days=7)
            ).strftime("%Y-%m-%d")
        self.fields["arrival_date_end"].initial = timezone.make_naive(timezone.now()).strftime("%Y-%m-%d")

    @classmethod
    def init_from_request(cls, request, *args, **kwargs):
        form_obj = cls(*args, **kwargs)
        user = get_logged_user(request)
        user_type = user.get_type
        # Branch users can only manage waybills for their own department
        if user_type == User.Types.Branch:
            form_obj.fields["dst_department"].choices = [(user.department_id, user.department.name), ]
            form_obj.fields["dst_department_group"].choices = [(0, "All"), ]
        return form_obj

    def gen_waybill_list_to_queryset(self) -> QuerySet:
        r_queryset = super().gen_waybill_list_to_queryset()
        form_dic = self.cleaned_data
        if form_dic["arrival_date_start"] or form_dic["arrival_date_end"]:
            r_queryset = self.filter_by_arrival_time(form_dic, r_queryset)
        timezone_now = timezone.now()
        for wb_obj in r_queryset:
            wb_obj.stay_days = (timezone_now - wb_obj.arrival_time).days
        return r_queryset

class ReportTableSignForWaybill(SignForSearchForm):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Default "waybill_status" to "Signed For", remove styling and hide
        self.fields["waybill_status"].initial = [Waybill.Statuses.SignedFor, ]
        self.fields["waybill_status"].widget.attrs["class"] = ""
        self.fields["waybill_status"].widget.attrs["hidden"] = True
        # Initialize sign-for date fields
        self.fields["sign_for_date_start"].initial = timezone.make_naive(
                timezone.now() - timezone.timedelta(days=7)
            ).strftime("%Y-%m-%d")
        self.fields["sign_for_date_end"].initial = timezone.make_naive(timezone.now()).strftime("%Y-%m-%d")

class ManageUsers(_FormBase):
    user = forms.ModelChoiceField(
        User.objects.all(), required=False, label="User",
    )
    reset_password = forms.CharField(label="Reset Password (leave blank to keep)", widget=forms.PasswordInput, required=False)
    reset_password_again = forms.CharField(label="Confirm Password", widget=forms.PasswordInput, required=False)
    enabled = forms.BooleanField(label="User Status", required=False, initial=False)
    administrator = forms.BooleanField(label="Administrator", required=False, initial=False)
    department = forms.ChoiceField(
        label="Department",
        choices=_get_department_choices,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["enabled"].widget.attrs |= {
            "data-on-text": "Enabled",
            "data-off-text": "Disabled",
            "data-bootstrap-switch": "",
        }
        self.fields["administrator"].widget.attrs |= {
            "data-on-text": "Yes",
            "data-off-text": "No",
            "data-bootstrap-switch": "",
        }

class UserForm(_ModelFormBase):
    password_again = forms.CharField(label="Confirm Password", widget=forms.PasswordInput)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["password"].widget.input_type = "password"
        self.fields["enabled"].widget.attrs |= {
            "data-on-text": "Enabled",
            "data-off-text": "Disabled",
            "checked": "",
            "data-bootstrap-switch": "",
        }
        self.fields["administrator"].widget.attrs |= {
            "data-on-text": "Yes",
            "data-off-text": "No",
            "data-bootstrap-switch": "",
        }

    class Meta:
        model = User
        fields = ["name", "password", "enabled", "administrator", "department"]

class ManageUserPermission(_FormBase):
    user = forms.ModelChoiceField(User.objects.all(), required=False, label="User")
    permission = forms.ModelMultipleChoiceField(Permission.objects.all(), label="Permissions", required=False)
    permission_source_user = forms.ModelChoiceField(User.objects.all(), required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["permission"].widget.attrs["hidden"] = True
        self.fields["permission_source_user"].widget.attrs["hidden"] = True

class BatchEditUserPermission(ManageUserPermission):
    user = forms.ModelMultipleChoiceField(User.objects.all(), label="Users")
    grant_or_deny = forms.BooleanField(required=False, initial=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["grant_or_deny"].widget.attrs |= {
            "data-on-text": "Grant",
            "data-off-text": "Revoke",
            "data-bootstrap-switch": "",
        }
