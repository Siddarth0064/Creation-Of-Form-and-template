"""Handler for OTCS Date: Field attributes (AttrType = 301)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from otcs_form_gen.config.models import BaseAttributeConfig
from otcs_form_gen.fields.base import (
    BaseFieldHandler,
    FieldRegistry,
    apply_checkbox,
    resolve_select_value,
)
from otcs_form_gen.parsers.attr_form_parser import ParsedAttrCreateForm

# Friendly pattern aliases mapped to OTCS FormatStr strftime codes (05.1_creating_Date_field.html)
DATE_FORMAT_ALIASES: dict[str, str] = {
    "mm/dd/yy": "%m/%d/%y",
    "mm/dd/yyyy": "%m/%d/%Y",
    "dd-mmm-yy": "%d-%b-%y",
    "dd-mmm-yyyy": "%d-%b-%Y",
    "yy-mm-dd": "%y-%m-%d",
    "yyyy-mm-dd": "%Y-%m-%d",
    "yy/mm/dd": "%y/%m/%d",
    "yyyy/mm/dd": "%Y/%m/%d",
    "mmm dd, yyyy": "%b %d, %Y",
    "mmmm dd, yyyy": "%B %d, %Y",
}


class DateFieldOptions(BaseModel):
    """Options specific to OTCS Date: Field (05.1_creating_Date_field.html)."""

    model_config = ConfigDict(extra="forbid")

    format: str = "%Y/%m/%d"
    time_field: bool = False


@FieldRegistry.register("date_field")
class DateFieldHandler(BaseFieldHandler):
    """Field handler for OTCS Date: Field (AttrType=301)."""

    type_key = "date_field"
    attr_type_code = 301
    display_label = "Date: Field"
    options_model = DateFieldOptions

    def build_specific_fields(
        self,
        attr_cfg: BaseAttributeConfig,
        form: ParsedAttrCreateForm,
    ) -> dict[str, str]:
        """Serialize Date-specific TimeField checkbox and validated FormatStr option."""
        opts = self.validate_options(attr_cfg)
        assert isinstance(opts, DateFieldOptions)

        specific: dict[str, str] = {}
        # Omit TimeField completely when False so OTCS does not enable time dropdowns
        apply_checkbox(
            specific,
            form,
            "TimeField",
            opts.time_field,
            default_value="1",
        )
        specific["FormatStr"] = resolve_select_value(
            form,
            "FormatStr",
            opts.format,
            aliases=DATE_FORMAT_ALIASES,
        )
        return specific
