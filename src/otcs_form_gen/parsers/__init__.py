"""HTML parsers for OTCS Form Template pages."""

from otcs_form_gen.parsers.attr_form_parser import (
    CheckboxControl,
    ParsedAttrCreateForm,
    SelectControl,
    SelectOption,
    extract_select_controls,
    parse_create_attr_form,
)
from otcs_form_gen.parsers.browse_parser import (
    BrowsePageData,
    BrowseRow,
    find_row_by_name_and_type,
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
from otcs_form_gen.parsers.form_parser import (
    CreateFormStep2Defaults,
    MakeFormMenuLinks,
    parse_create_form_step2,
    parse_functions_menu_for_form,
)
from otcs_form_gen.parsers.painter_parser import (
    PAINTER_CONTROL_KEYS,
    PainterAttribute,
    ParsedPainterForm,
    parse_painter_form,
)
from otcs_form_gen.parsers.table_parser import (
    PublishTableResponse,
    VerifyTableResponse,
    parse_publish_table_response,
    parse_verify_table_response,
)
from otcs_form_gen.parsers.webreport_parser import (
    CreateWebReportFormDefaults,
    CustomViewItem,
    ListViewsData,
    WebReportVersionResponse,
    parse_add_webreport_version_response,
    parse_create_webreport_form,
    parse_list_views_page,
)

__all__ = [
    "BrowsePageData",
    "BrowseRow",
    "CheckboxControl",
    "CreateFormStep2Defaults",
    "CreateTemplateDefaults",
    "CreateWebReportFormDefaults",
    "CustomViewItem",
    "ListViewsData",
    "MakeFormMenuLinks",
    "PAINTER_CONTROL_KEYS",
    "PainterAttribute",
    "ParsedAttrCreateForm",
    "ParsedPainterForm",
    "PublishTableResponse",
    "SelectControl",
    "SelectOption",
    "VerifyTableResponse",
    "WebReportVersionResponse",
    "extract_error_summary",
    "extract_secure_request_token",
    "extract_select_controls",
    "find_row_by_name_and_type",
    "find_template_row",
    "parse_add_webreport_version_response",
    "parse_browse_page",
    "parse_create_attr_form",
    "parse_create_form_step2",
    "parse_create_template_form",
    "parse_create_webreport_form",
    "parse_functions_menu_for_form",
    "parse_html",
    "parse_list_views_page",
    "parse_painter_form",
    "parse_publish_table_response",
    "parse_verify_table_response",
]
