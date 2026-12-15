"""Handler for OTCS Set attribute containers (AttrType = -18)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from otcs_form_gen.config.models import BaseAttributeConfig
from otcs_form_gen.fields.base import BaseFieldHandler, FieldRegistry
from otcs_form_gen.parsers.attr_form_parser import ParsedAttrCreateForm


class SetFieldOptions(BaseModel):
    """Options specific to OTCS Set containers (AttrType=-18)."""

    model_config = ConfigDict(extra="forbid")


@FieldRegistry.register("set")
class SetFieldHandler(BaseFieldHandler):
    """Handler for OTCS Set containers (AttrType=-18)."""

    type_key = "set"
    attr_type_code = -18
    display_label = "Set"
    options_model = SetFieldOptions

    def build_specific_fields(
        self,
        attr_cfg: BaseAttributeConfig,
        form: ParsedAttrCreateForm,
    ) -> dict[str, str]:
        """Validate Set options and return empty type-specific fields (uses common row fields)."""
        self.validate_options(attr_cfg)
        return {}
