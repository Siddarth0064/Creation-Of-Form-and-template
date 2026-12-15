"""Catalog of OTCS Form Template attribute types observed in the Add Attribute menu."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class OtcsAttrTypeSpec:
    """Metadata describing an OTCS Form Template attribute type."""

    type_key: str
    attr_type_code: int
    otcs_label: str


# Complete mapping from the OTCS PainterForm 1M Add Attribute menu (05.2_adding_Date_field.html)
OTCS_ATTR_TYPE_CATALOG: dict[str, OtcsAttrTypeSpec] = {
    "text_field": OtcsAttrTypeSpec("text_field", -1, "Text: Field"),
    "date_field": OtcsAttrTypeSpec("date_field", 301, "Date: Field"),
    "set": OtcsAttrTypeSpec("set", -18, "Set"),
    "date_popup": OtcsAttrTypeSpec("date_popup", 13, "Date: Popup"),
    "flag_checkbox": OtcsAttrTypeSpec("flag_checkbox", 300, "Flag: Checkbox"),
    "integer_field": OtcsAttrTypeSpec("integer_field", 2, "Integer: Field"),
    "integer_popup": OtcsAttrTypeSpec("integer_popup", 12, "Integer: Popup"),
    "ou_field": OtcsAttrTypeSpec("ou_field", 11480, "OU: Field"),
    "real_field": OtcsAttrTypeSpec("real_field", -4, "Real: Field"),
    "real_popup": OtcsAttrTypeSpec("real_popup", 20, "Real: Popup"),
    "signer_field": OtcsAttrTypeSpec("signer_field", 101, "Signer: Field"),
    "text_adn_ce_lookup": OtcsAttrTypeSpec(
        "text_adn_ce_lookup", 10137, "Text: ADN CE Table Key Lookup"
    ),
    "text_multiline": OtcsAttrTypeSpec("text_multiline", 11, "Text: MultiLine"),
    "text_popup": OtcsAttrTypeSpec("text_popup", 10, "Text: Popup"),
    "text_table_key_lookup": OtcsAttrTypeSpec(
        "text_table_key_lookup", 10013, "Text: Table Key Lookup"
    ),
    "user_field": OtcsAttrTypeSpec("user_field", 14, "User: Field"),
}
