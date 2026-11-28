from django import template
from django.utils.safestring import mark_safe

register = template.Library()

# Unused
@register.simple_tag()
def csrfmiddlewaretoken_js():
    """ Used to add csrf_token data in AJAX requests (no trailing comma needed).
    Example:
    $.post(
      "post/url",
      {
        "key": "value",
        // "csrfmiddlewaretoken": $("[name='csrfmiddlewaretoken']").val(),
        // Replace with:
        {% csrfmiddlewaretoken_js %}
      },
      ...
    );
    """
    return mark_safe('"csrfmiddlewaretoken": $("[name=\'csrfmiddlewaretoken\']").val(),')

register.filter(name="max")(lambda value: max(value))
register.filter(name="abs")(lambda value: abs(value))
register.filter(name="sum")(lambda value: sum(value))
register.filter(name="subtract")(lambda value, arg: int(value) - int(arg))
register.filter(name="bool")(lambda value: value and 1 or 0)
