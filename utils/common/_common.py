from functools import partial
from itertools import chain
import logging
import traceback

from django import forms
from django.db.models import Model
from django.core.validators import validate_comma_separated_integer_list
from django.core.serializers.json import DjangoJSONEncoder
from django.db.models.fields.related import ForeignKey
from django.http import JsonResponse
from django.utils import timezone


class UnescapedDjangoJSONEncoder(DjangoJSONEncoder):

    """ Custom JSON encoder that forces ensure_ascii=False to prevent non-ASCII characters from being escaped """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Force ensure_ascii to False
        self.ensure_ascii = False

UnescapedJsonResponse = partial(JsonResponse, encoder=UnescapedDjangoJSONEncoder)

class SortableModelChoiceField(forms.ModelChoiceField):

    """
    Sorting choices for ModelChoiceField can be cumbersome.
    Although we can use `order_by` on the queryset, we also need to consider database optimization
    (avoiding `using filesort` in EXPLAIN whenever possible).

    Therefore, we add an optional attribute on ModelChoiceIterator to sort choices before iterating.
    This application-layer sorting aims to reduce database load.
    """

    class _ModelChoiceIterator(forms.models.ModelChoiceIterator):

        def __iter__(self):
            choices = super().__iter__()
            sort_key = self.field.sort_key
            if sort_key is None:
                yield from choices
                return
            if self.field.empty_label is not None:
                yield next(choices)
            yield from sorted(choices, key=lambda choice: sort_key(choice[0].instance))

    iterator = _ModelChoiceIterator

    def __init__(self, queryset, **kwargs):
        super().__init__(queryset, **kwargs)
        self.sort_key = kwargs.get("sort_key", None)

def multi_lines_log(logger: logging.Logger, string: str, level=logging.INFO):
    """ Log multiple lines """
    for line in string.splitlines():
        logger.log(level, line)

def traceback_log(logger: logging.Logger, level=logging.ERROR):
    """ Log exception traceback """
    multi_lines_log(logger=logger, string=traceback.format_exc(), level=level)

def traceback_and_detail_log(request, logger: logging.Logger, level=logging.ERROR):
    """ Log exception traceback along with request details """
    logger.log(level, "=" * 100)
    logger.log(level, "Exception:")
    logger.log(level, "Time: %s" % timezone.make_naive(timezone.now()).strftime("%Y-%m-%d %H:%M:%S"))
    logger.log(level, "Url: %s" % request.path)
    logger.log(level, "Method: %s" % request.method)
    logger.log(level, "Cookies: %s" % request.COOKIES)
    logger.log(level, "Session: %s" % dict(request.session.items()))
    if request.method == "POST":
        logger.log(level, "Post data: %s" % request.POST.dict())
    logger.log(level, "")
    traceback_log(logger=logger, level=level)
    logger.log(level, "=" * 100)

def validate_comma_separated_integer_list_and_split(string: str, auto_strip=True) -> list:
    """ Check whether a string is a comma-separated list of integers.
    If so, split and return a list of ints; otherwise raise ValidationError.
    :param string: The string to parse
    :param auto_strip: If True, strip the string beforehand (default)
    :return: list
    """
    if auto_strip:
        string = string.strip()
    validate_comma_separated_integer_list(string)
    return [int(x) for x in string.split(',')]

def model_to_dict_(instance: Model) -> dict:
    """ Django has a built-in django.forms.models.model_to_dict method, which converts a model to a dict,
    but it omits fields marked as editable=False.
    That makes sense for ModelForm initialization, but our model-to-dict helper needs all fields.
    So we wrote model_to_dict_ based on the built-in implementation (without fields/exclude parameters for now).
    """
    opts = instance._meta
    data = {}
    for f in chain(opts.concrete_fields, opts.private_fields, opts.many_to_many):
        # For one-to-one and many-to-one foreign keys, return the related model object (many-to-many is handled in else).
        # Note: ForeignKey.attname is "<field>_id", so value_from_object returns the foreign key's id.
        if isinstance(f, ForeignKey):
            data[f.name] = getattr(instance, f.name, None)
        else:
            data[f.name] = f.value_from_object(instance)
    return data

def del_session_item(request, *items):
    """ Delete keys from the request session """
    for item in items:
        request.session.pop(item, None)
