"""HTML parsers for OTCS Form Template pages."""

from otcs_form_gen.parsers.attr_form_parser import (
    CheckboxControl,
    ParsedAttrCreateForm,
    SelectControl,
    SelectOption,
    parse_create_attr_form,
)
from otcs_form_gen.parsers.browse_parser import (
    BrowsePageData,
    BrowseRow,
    find_template_row,
    parse_browse_page,
)
from otcs_form_gen.parsers.common import (
    extract_error_summary,
    extract_secure_request_token,
    parse_html,
)
from otcs_form_gen.parsers.create_form_parser import (
    CreateTemplateDefaults,
    parse_create_template_form,
)
from otcs_form_gen.parsers.painter_parser import (
    PAINTER_CONTROL_KEYS,
    PainterAttribute,
    ParsedPainterForm,
    parse_painter_form,
)

__all__ = [
    "BrowsePageData",
    "BrowseRow",
    "CheckboxControl",
    "CreateTemplateDefaults",
    "PAINTER_CONTROL_KEYS",
    "PainterAttribute",
    "ParsedAttrCreateForm",
    "ParsedPainterForm",
    "SelectControl",
    "SelectOption",
    "extract_error_summary",
    "extract_secure_request_token",
    "find_template_row",
    "parse_browse_page",
    "parse_create_attr_form",
    "parse_create_template_form",
    "parse_html",
    "parse_painter_form",
]
