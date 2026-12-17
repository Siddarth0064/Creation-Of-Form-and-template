"""Parsers for OTCS Form (objType=223) creation wizard responses (00_07 & 00_09_01)."""

from __future__ import annotations

from dataclasses import dataclass
import re
from urllib.parse import parse_qs, unquote, urlsplit

from otcs_form_gen.audit import audit_function, html_input_meta
from otcs_form_gen.client.exceptions import FormParseError
from otcs_form_gen.parsers.attr_form_parser import SelectControl, extract_select_controls
from otcs_form_gen.parsers.common import (
    extract_error_summary,
    extract_hidden_inputs,
    extract_non_hidden_inputs,
    extract_secure_request_token,
    find_form,
    parse_html,
    raise_if_otcs_error_page,
)

_POPUP_CALLBACK_AFT_RE = re.compile(
    r"popup_callback\(\s*'([^']*AFT_ID[^']*)'",
    re.IGNORECASE,
)


@dataclass(slots=True)
class MakeFormMenuLinks:
    """Parameters extracted from template functionsmenu2 'Make Form' menu item (00_07)."""

    make_form_url: str
    aft_id: str
    aft_path: str
    parent_id: str
    folder_name: str = ""


@dataclass(slots=True)
class CreateFormStep2Defaults:
    """Parsed step-2 Add Form form defaults, LL_FormView options, and token (00_09_01)."""

    form_fields: dict[str, str]
    selects: dict[str, SelectControl]
    secure_request_token: str


@audit_function(
    "Parser.parse_functions_menu_for_form",
    params_extractor=html_input_meta,
    response_extractor=lambda res: {
        "aft_id": res.aft_id,
        "aft_path": res.aft_path,
        "parent_id": res.parent_id,
        "folder_name": res.folder_name,
    },
)
def parse_functions_menu_for_form(html_text: str) -> MakeFormMenuLinks:
    """Extract Make Form URL, AFT_ID, AFT_PATH, and parentid from functionsmenu2 HTML (00_07)."""
    if not html_text or not html_text.strip():
        raise FormParseError("Received empty HTML response from OTCS functionsmenu2.")

    match = _POPUP_CALLBACK_AFT_RE.search(html_text)
    if not match:
        doc = parse_html(html_text)
        raise FormParseError(
            "Make Form menu URL containing AFT_ID not found in functionsmenu2 response: "
            + extract_error_summary(doc)
        )

    decoded_url = unquote(match.group(1))
    parsed = urlsplit(decoded_url)
    query_ci = {k.lower(): v[0] for k, v in parse_qs(parsed.query, keep_blank_values=True).items() if v}

    aft_id = query_ci.get("aft_id", "").strip()
    aft_path = query_ci.get("aft_path", "").strip()
    parent_id = query_ci.get("parentid", "").strip()
    if not aft_id or not aft_path:
        raise FormParseError(
            f"Make Form menu URL missing AFT_ID or AFT_PATH: {decoded_url!r}"
        )

    path_parts = [part.strip() for part in aft_path.split(":") if part.strip()]
    folder_name = path_parts[-2] if len(path_parts) >= 2 else ""

    return MakeFormMenuLinks(
        make_form_url=decoded_url,
        aft_id=aft_id,
        aft_path=aft_path,
        parent_id=parent_id,
        folder_name=folder_name,
    )


@audit_function(
    "Parser.parse_create_form_step2",
    params_extractor=html_input_meta,
    response_extractor=lambda res: {
        "ll_form_view_options": (
            [o.value for o in res.selects["LL_FormView"].options]
            if "LL_FormView" in res.selects
            else []
        ),
        "secure_request_token": res.secure_request_token,
    },
)
def parse_create_form_step2(html_text: str) -> CreateFormStep2Defaults:
    """Parse OTCS Add Form step-2 response (00_09_01) for CreateForm fields, LL_FormView, & token."""
    doc = parse_html(html_text)
    raise_if_otcs_error_page(doc, step="submit_form_step1")

    target_form = find_form(doc, "CreateForm")
    if target_form is None:
        for form in doc.xpath("//form"):
            hidden = extract_hidden_inputs(form)
            if hidden.get("objType") == "223" and hidden.get("objAction", "").lower() == "create2":
                target_form = form
                break

    if target_form is None:
        raise FormParseError(
            "Expected <form name='CreateForm'> for objType=223 not found in response: "
            + extract_error_summary(doc)
        )

    fields = extract_hidden_inputs(target_form)
    for key, val in extract_non_hidden_inputs(target_form).items():
        fields.setdefault(key, val)

    selects = extract_select_controls(target_form)
    token = (fields.get("secureRequestToken") or "").strip() or (
        extract_secure_request_token(doc, preferred_forms=("CreateForm",)) or ""
    )
    if not token:
        raise FormParseError("Form creation step-2 page did not contain a secureRequestToken.")
    fields["secureRequestToken"] = token

    return CreateFormStep2Defaults(
        form_fields=fields,
        selects=selects,
        secure_request_token=token,
    )
