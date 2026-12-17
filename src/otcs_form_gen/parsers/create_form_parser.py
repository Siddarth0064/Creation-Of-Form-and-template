"""Parser for OTCS Form Template creation form (GET objType=230&objAction=create)."""

from __future__ import annotations

from dataclasses import dataclass

from otcs_form_gen.audit import audit_function, html_input_meta
from otcs_form_gen.parsers.common import (
    extract_hidden_inputs,
    extract_secure_request_token,
    parse_html,
)


@dataclass(slots=True)
class CreateTemplateDefaults:
    """Dynamic defaults extracted from the OTCS Create Form Template HTML page."""

    form_fields: dict[str, str]
    secure_request_token: str | None


@audit_function(
    "Parser.parse_create_template_form",
    params_extractor=html_input_meta,
    response_extractor=lambda res: {
        "field_keys": sorted(res.form_fields.keys()),
        "CTT_ID": res.form_fields.get("CTT_ID"),
        "CTT_Path": res.form_fields.get("CTT_Path"),
        "secure_request_token": res.secure_request_token,
    },
)
def parse_create_template_form(html_text: str) -> CreateTemplateDefaults:
    """Extract hidden/default inputs and token from the Add Form Template page."""
    doc = parse_html(html_text)
    token = extract_secure_request_token(doc)

    # Locate the form whose hidden action is create2 (or has objType=230)
    target_form = None
    for form in doc.xpath("//form"):
        hidden = extract_hidden_inputs(form)
        if hidden.get("objAction", "").lower() == "create2" or hidden.get("objType") == "230":
            target_form = form
            break

    if target_form is None:
        return CreateTemplateDefaults(form_fields={}, secure_request_token=token)

    fields = extract_hidden_inputs(target_form)
    for inp in target_form.xpath(".//input"):
        name = inp.get("name")
        inp_type = (inp.get("type") or "text").strip().lower()
        if not name or inp_type in ("button", "submit", "reset", "hidden"):
            continue
        if inp_type == "checkbox":
            if "checked" in inp.attrib:
                fields[name] = inp.get("value") or "on"
        else:
            fields.setdefault(name, inp.get("value") or "")

    for sel in target_form.xpath(".//select"):
        name = sel.get("name")
        if not name:
            continue
        selected_val: str | None = None
        options = sel.xpath(".//option")
        for opt in options:
            if "selected" in opt.attrib:
                selected_val = (
                    opt.get("value") if opt.get("value") is not None else (opt.text or "").strip()
                )
                break
        if selected_val is None and options:
            first = options[0]
            selected_val = (
                first.get("value") if first.get("value") is not None else (first.text or "").strip()
            )
        fields[name] = selected_val or ""

    return CreateTemplateDefaults(form_fields=fields, secure_request_token=token)
