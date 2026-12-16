"""Handler for OTCS Integer: Field attributes (AttrType = 2)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from otcs_form_gen.config.models import BaseAttributeConfig
from otcs_form_gen.fields.base import BaseFieldHandler, FieldRegistry
from otcs_form_gen.parsers.attr_form_parser import ParsedAttrCreateForm


class IntegerFieldOptions(BaseModel):
    """Options specific to OTCS Integer: Field (09.1_Creating_Int_Field.html)."""

    model_config = ConfigDict(extra="forbid")


@FieldRegistry.register("integer_field")
class IntegerFieldHandler(BaseFieldHandler):
    """Field handler for OTCS Integer: Field (AttrType=2)."""

    type_key = "integer_field"
    attr_type_code = 2
    display_label = "Integer: Field"
    options_model = IntegerFieldOptions

    def build_specific_fields(
        self,
        attr_cfg: BaseAttributeConfig,
        form: ParsedAttrCreateForm,
    ) -> dict[str, str]:
        """Validate Integer options and return empty type-specific fields (uses common fields)."""
        self.validate_options(attr_cfg)
        return {}
