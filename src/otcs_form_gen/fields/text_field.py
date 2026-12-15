"""Handler for OTCS Text: Field attributes (AttrType = -1)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from otcs_form_gen.config.models import BaseAttributeConfig
from otcs_form_gen.fields.base import BaseFieldHandler, FieldRegistry, apply_checkbox
from otcs_form_gen.parsers.attr_form_parser import ParsedAttrCreateForm


class TextFieldOptions(BaseModel):
    """Options specific to OTCS Text: Field (06.1_creating_text_field.html)."""

    model_config = ConfigDict(extra="forbid")

    length: int = Field(default=32, ge=1, le=9999)
    display_len: int = Field(default=32, ge=1, le=9999)
    multilingual: bool = False


@FieldRegistry.register("text_field")
class TextFieldHandler(BaseFieldHandler):
    """Field handler for OTCS Text: Field (AttrType=-1)."""

    type_key = "text_field"
    attr_type_code = -1
    display_label = "Text: Field"
    options_model = TextFieldOptions

    def build_specific_fields(
        self,
        attr_cfg: BaseAttributeConfig,
        form: ParsedAttrCreateForm,
    ) -> dict[str, str]:
        """Serialize Text-specific AttrLength, AttrDisplayLen, and AttrMultilingual."""
        opts = self.validate_options(attr_cfg)
        assert isinstance(opts, TextFieldOptions)

        specific: dict[str, str] = {
            "AttrLength": str(opts.length),
            "AttrDisplayLen": str(opts.display_len),
        }
        apply_checkbox(
            specific,
            form,
            "AttrMultilingual",
            opts.multilingual,
            default_value="on",
        )
        return specific
