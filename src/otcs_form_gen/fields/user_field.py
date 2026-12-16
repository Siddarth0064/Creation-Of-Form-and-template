"""Handler for OTCS User: Field attributes (AttrType = 14)."""

from __future__ import annotations

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from otcs_form_gen.config.models import BaseAttributeConfig
from otcs_form_gen.fields.base import BaseFieldHandler, FieldRegistry, apply_checkbox
from otcs_form_gen.parsers.attr_form_parser import ParsedAttrCreateForm


class UserFieldOptions(BaseModel):
    """Options specific to OTCS User: Field (08.1_creating_User_Field.html)."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    include_group: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "include_group",
            "select_group",
            "include_groups",
            "SelectGroup",
        ),
    )


@FieldRegistry.register("user_field")
class UserFieldHandler(BaseFieldHandler):
    """Field handler for OTCS User: Field (AttrType=14)."""

    type_key = "user_field"
    attr_type_code = 14
    display_label = "User: Field"
    options_model = UserFieldOptions

    def build_specific_fields(
        self,
        attr_cfg: BaseAttributeConfig,
        form: ParsedAttrCreateForm,
    ) -> dict[str, str]:
        """Serialize User-specific SelectGroup checkbox (omit when include_group=False)."""
        opts = self.validate_options(attr_cfg)
        assert isinstance(opts, UserFieldOptions)

        specific: dict[str, str] = {}
        # Omit SelectGroup completely when False so OTCS does not treat it as checked
        apply_checkbox(
            specific,
            form,
            "SelectGroup",
            opts.include_group,
            default_value="1",
        )
        return specific
