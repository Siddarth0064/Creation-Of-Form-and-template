"""Parser for OTCS CreateAttrForm HTML returned by objAction=AttrCreate (Step x.1)."""

from __future__ import annotations

from dataclasses import dataclass

from otcs_form_gen.audit import audit_function, html_input_meta
from otcs_form_gen.client.exceptions import FormParseError
from otcs_form_gen.parsers.common import (
    extract_error_summary,
    extract_hidden_inputs,
    extract_secure_request_token,
    find_form,
    parse_html,
)


@dataclass(slots=True)
class CheckboxControl:
    """Metadata for an HTML checkbox input inside CreateAttrForm."""

    name: str
    checked_value: str
    default_checked: bool


@dataclass(slots=True)
class SelectOption:
    """Single <option> inside a CreateAttrForm <select> element."""

    value: str
    text: str
    selected: bool


@dataclass(slots=True)
class SelectControl:
    """Metadata and options for a <select> control inside CreateAttrForm."""

    name: str
    options: list[SelectOption]

    @property
    def selected_value(self) -> str | None:
        """Return the pre-selected option value, or first option value if none marked."""
        for opt in self.options:
            if opt.selected:
                return opt.value
        return self.options[0].value if self.options else None

    def values(self) -> list[str]:
        """Return all valid option values."""
        return [opt.value for opt in self.options]

    def find_by_text_or_value(self, target: str) -> str | None:
        """Resolve an option value matching either exact value or case-insensitive label text."""
        for opt in self.options:
            if opt.value == target:
                return opt.value
        lowered = target.strip().lower()
        for opt in self.options:
            if opt.text.strip().lower() == lowered:
                return opt.value
        return None


@dataclass(slots=True)
class ParsedAttrCreateForm:
    """Structured representation of <form name='CreateAttrForm'>."""

    hidden_inputs: dict[str, str]
    text_inputs: dict[str, str]
    checkboxes: dict[str, CheckboxControl]
    selects: dict[str, SelectControl]
    secure_request_token: str
    cache_id: str


@audit_function(
    "Parser.parse_create_attr_form",
    params_extractor=html_input_meta,
    response_extractor=lambda res: {
        "cache_id": res.cache_id,
        "selects": sorted(res.selects.keys()),
        "checkboxes": sorted(res.checkboxes.keys()),
        "secure_request_token": res.secure_request_token,
    },
)
def parse_create_attr_form(html_text: str) -> ParsedAttrCreateForm:
    """Parse CreateAttrForm controls, hidden tokens, CacheID, and select options."""
    doc = parse_html(html_text)
    form = find_form(doc, "CreateAttrForm")
    if form is None:
        raise FormParseError(
            "Expected <form name='CreateAttrForm'> not found in AttrCreate response: "
            + extract_error_summary(doc)
        )

    hidden_inputs = extract_hidden_inputs(form)
    token = (hidden_inputs.get("secureRequestToken") or "").strip() or (
        extract_secure_request_token(doc, preferred_forms=("CreateAttrForm",)) or ""
    )
    if not token:
        raise FormParseError("CreateAttrForm did not contain a secureRequestToken.")

    cache_id = (hidden_inputs.get("CacheID") or "").strip()
    if not cache_id:
        raise FormParseError("CreateAttrForm did not contain a CacheID.")

    text_inputs: dict[str, str] = {}
    checkboxes: dict[str, CheckboxControl] = {}
    for inp in form.xpath(".//input"):
        name = inp.get("name")
        if not name:
            continue
        inp_type = (inp.get("type") or "text").strip().lower()
        if inp_type == "checkbox":
            checkboxes[name] = CheckboxControl(
                name=name,
                checked_value=(inp.get("value") or "on"),
                default_checked=("checked" in inp.attrib),
            )
        elif inp_type in ("text", "number"):
            text_inputs[name] = inp.get("value") or ""

    for ta in form.xpath(".//textarea"):
        name = ta.get("name")
        if name:
            text_inputs[name] = ta.text or ""

    selects = extract_select_controls(form)

    return ParsedAttrCreateForm(
        hidden_inputs=hidden_inputs,
        text_inputs=text_inputs,
        checkboxes=checkboxes,
        selects=selects,
        secure_request_token=token,
        cache_id=cache_id,
    )


def extract_select_controls(form) -> dict[str, SelectControl]:
    """Parse all <select> elements and their <option> items inside an HTML form."""
    selects: dict[str, SelectControl] = {}
    for sel in form.xpath(".//select"):
        name = sel.get("name")
        if not name:
            continue
        options: list[SelectOption] = []
        for opt in sel.xpath(".//option"):
            text = (opt.text or "").strip()
            val = opt.get("value")
            if val is None:
                val = text
            options.append(
                SelectOption(
                    value=val,
                    text=text,
                    selected=("selected" in opt.attrib),
                )
            )
        selects[name] = SelectControl(name=name, options=options)
    return selects
