from django import template
from django.urls import reverse
from django.forms.fields import ChoiceField
from django.contrib.messages import constants

from ..common import get_global_settings, is_logged_user_has_perm, get_logged_user, get_permission_tree_list
from ..models import WaybillRouting

register = template.Library()

_message_icons = {
    constants.INFO: "fas fa-info",
    constants.SUCCESS: "fas fa-check",
    constants.WARNING: "fas fa-exclamation-triangle",
    constants.ERROR: "fas fa-ban",
}

class _MenuItem:

    __slots__ = ["name", "url", "icon", "opened", "children", "need_perm", "admin_only"]

    def __init__(self, name="Untitled Item", url="", *,
                 icon="far fa-circle", opened=False, children=tuple(), need_perm="", admin_only=False):
        """
        :param name: Display name shown on the page
        :param url: URL
        :param icon: CSS class for the icon before the text
        :param opened: Whether the item is expanded
        :param children: Child items (currently supports one level of nesting)
        :param need_perm: Required permission
        :param admin_only: Requires administrator privileges when True
        """
        self.name = name
        self.url = url
        self.icon = icon
        self.opened = opened
        self.children = children
        self.need_perm = need_perm
        self.admin_only = admin_only

def get_sidebar_menu_items():
    return [
        _MenuItem(
            name="Waybills",
            icon="fas fa-notes-medical",
            children=(
                _MenuItem(
                    "New Waybill", reverse("logistics:add_waybill"), icon="fas fa-plus-circle", need_perm="add_waybill",
                ),
                _MenuItem(
                    "Manage Waybills", reverse("logistics:manage_waybill"), icon="fas fa-tasks", need_perm="manage_waybill__search",
                ),
            ),
        ),
        _MenuItem(
            name="Dispatch",
            icon="fas fa-truck-moving",
            children=(
                _MenuItem(
                    "Dispatch Out", reverse("logistics:manage_transport_out"),
                    icon="fas fa-truck-pickup", need_perm="manage_transport_out__search",
                ),
            ),
        ),
        _MenuItem(
            name="Arrivals",
            icon="fas fa-truck-loading",
            children=(
                _MenuItem(
                    "Manage Arrivals", reverse("logistics:manage_arrival"), icon="fas fa-plane-arrival", need_perm="manage_arrival",
                ),
                _MenuItem(
                    "Customer Sign-For", reverse("logistics:manage_sign_for"), icon="fas fa-box-open", need_perm="manage_sign_for",
                ),
            ),
        ),
        _MenuItem(
            name="Finance",
            icon="fas fa-dollar-sign",
            children=(
                _MenuItem(
                    "Department Payments", reverse("logistics:manage_department_payment"),
                    icon="fas fa-money-check-alt", need_perm="manage_department_payment__search",
                ),
                _MenuItem(
                    "COD Payments", reverse("logistics:manage_cargo_price_payment"),
                    icon="fas fa-money-check", need_perm="manage_cargo_price_payment__search",
                ),
                _MenuItem(
                    "Customer Points Log", reverse("logistics:manage_customer_score"),
                    icon="fas fa-donate", need_perm="customer_score_log__search",
                ),
            ),
        ),
        _MenuItem(
            name="Reports",
            icon="fas fa-table",
            children=(
                _MenuItem(
                    "Dispatch Report", reverse("logistics:report_table_src_waybill"), need_perm="report_table_src_waybill"
                ),
                _MenuItem(
                    "Outbound Stock", reverse("logistics:report_table_stock_waybill"), need_perm="report_table_stock_waybill"
                ),
                _MenuItem(
                    "Arrival Report", reverse("logistics:report_table_dst_waybill"), need_perm="report_table_dst_waybill"
                ),
                _MenuItem(
                    "Arrival Stock", reverse("logistics:report_table_dst_stock_waybill"),
                    need_perm="report_table_dst_stock_waybill"
                ),
                _MenuItem(
                    "Pickup Report", reverse("logistics:report_table_sign_for_waybill"), need_perm="report_table_sign_for_waybill"
                ),
            ),
        ),
        _MenuItem(
            name="System Settings",
            icon="fas fa-cog",
            children=(
                _MenuItem(
                    "User Management", reverse("logistics:manage_users"),
                    icon="fas fa-users", admin_only=True,
                ),
                _MenuItem(
                    "User Permissions", reverse("logistics:manage_user_permission"),
                    icon="fas fa-users-cog", admin_only=True,
                ),
                _MenuItem(),
            ),
        ),
    ]

@register.filter(name="is_logged_user_has_perm")
def _is_logged_user_has_perm(perm_name, request):
    """ Check if the logged-in user has the perm_name permission.
    Example:
    {% if "report_table_sign_for_waybill"|is_logged_user_has_perm:request %}
      true
    {% endif %}
    """
    return is_logged_user_has_perm(request, perm_name)

@register.filter()
def is_logged_user_is_admin(request):
    """ Check if the logged-in user is an administrator.
    Example:
    {% if request|is_logged_user_is_admin %}
      true
    {% endif %}
    """
    return get_logged_user(request).administrator

@register.simple_tag()
def get_company_name():
    """ Get company name """
    global_settings = get_global_settings()
    return global_settings.company_name if global_settings else "PravahOS"

@register.simple_tag(takes_context=True)
def get_breadcrumbs(context):
    """ Generate breadcrumb items for the current page """
    request = context.get("request")
    if request is None:
        return []
    current_url = request.path
    if current_url == reverse("logistics:welcome"):
        return []
    for item in get_sidebar_menu_items():
        for child in item.children:
            if child is None:
                continue
            if child.url == current_url:
                return [{"label": item.name}, {"label": child.name}]
    resolver_match = getattr(request, "resolver_match", None)
    if resolver_match and resolver_match.url_name:
        label = resolver_match.url_name.replace("_", " ").title()
        return [{"label": label}]
    return []

@register.simple_tag(takes_context=True)
def get_permitted_nav_items(context):
    """ Return flat list of permitted navigation items for the Command Menu """
    request = context.get("request")
    if request is None:
        return []
    is_admin = False
    try:
        is_admin = bool(get_logged_user(request).administrator)
    except Exception:
        is_admin = False
    results = [{"group": "General", "name": "Dashboard", "url": reverse("logistics:welcome"), "icon": "ri-dashboard-3-line"}]
    for item in get_sidebar_menu_items():
        for child in item.children:
            if not child or not child.url:
                continue
            if child.need_perm and not is_logged_user_has_perm(request, child.need_perm):
                continue
            if child.admin_only and not is_admin:
                continue
            results.append({
                "group": item.name,
                "name": child.name,
                "url": child.url,
                "icon": child.icon,
            })
    results.append({
        "group": "Account",
        "name": "Change Password",
        "url": reverse("logistics:change_password"),
        "icon": "ri-lock-password-line",
    })
    return results

@register.inclusion_tag('logistics/_inclusions/_message.html')
def show_message(message):
    """ Page message banner
    :param message: Message object
    """
    return {
        "message": message,
        "icon": _message_icons.get(message.level, _message_icons[constants.INFO]),
    }

@register.inclusion_tag('logistics/_inclusions/_sidebar_menu_items.html', takes_context=True)
def show_sidebar_menu_items(context):
    """ Sidebar tree menu """
    current_url = context.request.path
    items = get_sidebar_menu_items()
    for item in items:
        for child in item.children:
            if child is None:
                continue
            # Expand menu item based on current URL
            if child.url == current_url:
                item.opened = True
                child.opened = True
                break
    return {"items": items, "request": context.request}

@register.inclusion_tag('logistics/_inclusions/_form_input_field.html')
def show_form_input_field(field, label="", div_class="col-md"):
    """ Form input field
    :param field: Form field object
    :param label: Custom label, defaults to the field's label attribute
    :param div_class: Custom CSS class
    """
    if not label:
        label = field.label
    return {"field": field, "label": label, "div_class": div_class}

@register.inclusion_tag('logistics/_inclusions/_form_input_field_with_append_select.html')
def show_form_input_field_with_append_select(field, field_append, label="", div_class="col-md"):
    """ Form input field with a dropdown button group on the right
    :param field: Form field object
    :param field_append: Dropdown button group form field (must be a ChoiceField)
    :param label: Custom label, defaults to the field's label attribute
    :param div_class: Custom CSS class
    """
    assert isinstance(field_append.field, ChoiceField)
    field_append_choices = [(str(k), v) for k, v in field_append.field.choices]
    field_append_initial_value = str(field_append.value() or field_append.initial)
    field_append_initial_string = dict(field_append_choices).get(field_append_initial_value, "")
    return {
        "field": field,
        "field_append": field_append,
        "field_append_choices": field_append_choices,
        "field_append_initial_value": field_append_initial_value,
        "field_append_initial_string": field_append_initial_string,
        "label": label,
        "div_class": div_class
    }

@register.inclusion_tag('logistics/_inclusions/_waybill_routing_operation_info.html')
def show_waybill_routing_operation_info(wr: WaybillRouting):
    """ Generate detailed HTML text for waybill routing
    :param wr: WaybillRouting object
    """
    return wr._template_context()

@register.inclusion_tag('logistics/_inclusions/_tables/_waybill_table.html')
def show_waybill_table(waybills_info_list, table_id, have_check_box=True, high_light_fee=False, high_light_dept_id=-1):
    """ Waybill table
    :param waybills_info_list: List of waybill info dictionaries
    :param table_id: DataTables element id
    :param have_check_box: Hide checkboxes when False
    :param high_light_fee: Highlight payable fee cells (used only in department payments)
    :param high_light_dept_id: Highlight department cell id (used only in department payments)
    """
    return {
        "waybills_info_list": waybills_info_list,
        "table_id": table_id,
        "have_check_box": have_check_box,
        "high_light_fee": high_light_fee,
        "high_light_dept_id": high_light_dept_id,
    }

@register.inclusion_tag('logistics/_inclusions/_tables/_waybill_table_row.html')
def show_waybill_table_row(waybill_dic, table_id, have_check_box=True):
    return {
        "waybill": waybill_dic,
        "table_id": table_id,
        "have_check_box": have_check_box,
    }

@register.inclusion_tag('logistics/_inclusions/_tables/_stock_waybill_table.html')
def show_stock_waybill_table(waybills_info_list, table_id):
    return {
        "waybills_info_list": waybills_info_list,
        "table_id": table_id,
    }

@register.inclusion_tag('logistics/_inclusions/_tables/_dst_stock_waybill_table.html')
def show_dst_stock_waybill_table(waybills_info_list, table_id):
    return {
        "waybills_info_list": waybills_info_list,
        "table_id": table_id,
    }

@register.inclusion_tag('logistics/_inclusions/_tables/_transport_out_table.html')
def show_transport_out_table(transport_out_list, table_id):
    return {
        "transport_out_list": transport_out_list,
        "table_id": table_id,
    }

@register.inclusion_tag('logistics/_inclusions/_tables/_department_payment_table.html')
def show_department_payment_table(department_payment_list, table_id):
    return {
        "department_payment_list": department_payment_list,
        "table_id": table_id,
    }

@register.inclusion_tag('logistics/_inclusions/_tables/_cargo_price_payment_table.html')
def show_cargo_price_payment_table(cargo_price_payment_list, table_id):
    return {
        "cargo_price_payment_list": cargo_price_payment_list,
        "table_id": table_id,
    }

@register.inclusion_tag('logistics/_inclusions/_tables/_customer_score_log_table.html')
def show_customer_score_log_table(customer_score_logs, table_id):
    return {
        "customer_score_logs": customer_score_logs,
        "table_id": table_id,
    }

@register.inclusion_tag('logistics/_inclusions/_sign_for_waybill_info.html')
def show_sign_for_waybill_info(waybill_info_dic):
    return {"waybill": waybill_info_dic}

@register.inclusion_tag('logistics/_inclusions/_permission_tree.html')
def _show_permission_tree(list_):
    """ Permission tree (recursive) """
    return {"list": list_}

@register.inclusion_tag('logistics/_inclusions/_full_permission_tree.html')
def show_full_permission_tree(div_id):
    """ Full permission tree (with JS) """
    return {"div_id": div_id, "list": get_permission_tree_list()}

@register.inclusion_tag('logistics/_inclusions/_js/_export_table_to_excel.js.html')
def js_export_table_to_excel(table_id, button_css_selector, skip_td_num=1,
                             table_title="", table_title_is_js=False, min_time_interval=60):
    """ JS implementation for exporting an Excel spreadsheet, already wrapped in <script> tags.
    :param table_id: DataTables element id
    :param button_css_selector: CSS selector for the export button (escape single quotes if any)
    :param skip_td_num: Number of leading columns to skip when exporting (default 1 for row index; use 2 if table has checkboxes)
    :param table_title: Custom exported table title and filename (defaults to h1 text on the page;
                        avoid special characters when table_title_is_js is False; quotes are stripped automatically)
    :param table_title_is_js: Whether table_title is a JS expression (default False)
    :param min_time_interval: Minimum export interval in seconds (default 60s)
    """
    if table_title and not table_title_is_js:
        table_title = '"%s"' % table_title.replace('\"', "").replace("\'", "")
    return {
        "table_id": table_id,
        "button_css_selector": button_css_selector,
        "skip_td_num": skip_td_num,
        "table_title": table_title,
        "min_time_interval": min_time_interval,
    }

@register.inclusion_tag('logistics/_inclusions/_js/_init_datatable.js.html')
def js_init_datatable(table_id, have_check_box=True, custom_fixed_columns_left=None):
    """ JS implementation to initialize DataTable (init, select-all, row numbers), already wrapped in <script> tags.
    :param table_id: DataTables element id
    :param have_check_box: Whether the second column has checkboxes (default True)
    :param custom_fixed_columns_left: Custom number of fixed left columns
                                      (defaults to 2 when None, freezing the checkbox column if have_check_box is True)
    """
    return {
        "table_id": table_id,
        "have_check_box": have_check_box,
        "custom_fixed_columns_left": custom_fixed_columns_left
    }
