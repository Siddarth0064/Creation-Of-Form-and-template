"""Handler for OTCS Text: MultiLine (TextArea) attributes (AttrType = 11)."""

from __future__ import annotations

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from otcs_form_gen.config.models import BaseAttributeConfig
from otcs_form_gen.fields.base import BaseFieldHandler, FieldRegistry, apply_checkbox
from otcs_form_gen.parsers.attr_form_parser import ParsedAttrCreateForm


class TextMultilineOptions(BaseModel):
    """Options specific to OTCS Text: MultiLine / TextArea (07.1_creating_TextArea_Field.html)."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    rows: int = Field(default=3, ge=1, le=9999)
    columns: int = Field(
        default=32,
        ge=1,
        le=9999,
        validation_alias=AliasChoices("columns", "cols"),
    )
    multilingual: bool = False


@FieldRegistry.register("text_multiline")
class TextMultilineHandler(BaseFieldHandler):
    """Field handler for OTCS Text: MultiLine / TextArea (AttrType=11)."""

    type_key = "text_multiline"
    attr_type_code = 11
    display_label = "Text: MultiLine"
    options_model = TextMultilineOptions

    def build_specific_fields(
        self,
        attr_cfg: BaseAttributeConfig,
        form: ParsedAttrCreateForm,
    ) -> dict[str, str]:
        """Serialize TextArea-specific AttrRows, AttrColumns, and AttrMultilingual."""
        opts = self.validate_options(attr_cfg)
        assert isinstance(opts, TextMultilineOptions)

        specific: dict[str, str] = {
            "AttrRows": str(opts.rows),
            "AttrColumns": str(opts.columns),
        }
        apply_checkbox(
            specific,
            form,
            "AttrMultilingual",
            opts.multilingual,
            default_value="on",
        )
        return specific
