"""Field handlers and registry exports (importing handlers registers them)."""

from otcs_form_gen.fields.base import (
    BaseFieldHandler,
    FieldRegistry,
    apply_checkbox,
    resolve_select_value,
)
from otcs_form_gen.fields.date_field import DATE_FORMAT_ALIASES, DateFieldHandler, DateFieldOptions
from otcs_form_gen.fields.integer_field import IntegerFieldHandler, IntegerFieldOptions
from otcs_form_gen.fields.registry_catalog import OTCS_ATTR_TYPE_CATALOG, OtcsAttrTypeSpec
from otcs_form_gen.fields.set_field import SetFieldHandler, SetFieldOptions
from otcs_form_gen.fields.text_field import TextFieldHandler, TextFieldOptions
from otcs_form_gen.fields.text_multiline import TextMultilineHandler, TextMultilineOptions
from otcs_form_gen.fields.user_field import UserFieldHandler, UserFieldOptions

__all__ = [
    "BaseFieldHandler",
    "DATE_FORMAT_ALIASES",
    "DateFieldHandler",
    "DateFieldOptions",
    "FieldRegistry",
    "IntegerFieldHandler",
    "IntegerFieldOptions",
    "OTCS_ATTR_TYPE_CATALOG",
    "OtcsAttrTypeSpec",
    "SetFieldHandler",
    "SetFieldOptions",
    "TextFieldHandler",
    "TextFieldOptions",
    "TextMultilineHandler",
    "TextMultilineOptions",
    "UserFieldHandler",
    "UserFieldOptions",
    "apply_checkbox",
    "resolve_select_value",
]
