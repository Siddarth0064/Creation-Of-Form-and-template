"""Parser for OTCS folder browse HTML pages (04_Read_Created_Form & x.3 responses)."""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

from otcs_form_gen.audit import audit_function, html_input_meta
from otcs_form_gen.client.exceptions import FormParseError
from otcs_form_gen.parsers.common import (
    extract_error_summary,
    extract_hidden_inputs,
    extract_secure_request_token,
    find_form,
    parse_html,
    raise_if_otcs_error_page,
)


@dataclass(slots=True)
class BrowseRow:
    """Single item row inside DataStringToVariables.myRows."""

    data_id: str
    name: str
    obj_type: str
    type_name: str
    version_num: str
    date_real: str
    link: str
    raw: dict[str, Any]


@dataclass(slots=True)
class BrowsePageData:
    """Parsed contents of an OTCS browse page."""

    current_page: int
    total_pages: int
    total_count: int
    rows: list[BrowseRow]
    secure_request_token: str | None
    folder_name: str = ""


def _extract_js_string_arg(text: str, marker: str = "DataStringToVariables") -> str | None:
    """Extract the string literal argument passed to DataStringToVariables(...)."""
    idx = text.find(marker)
    if idx < 0:
        return None
    paren_idx = text.find("(", idx + len(marker))
    if paren_idx < 0:
        return None

    pos = paren_idx + 1
    n = len(text)
    while pos < n and text[pos].isspace():
        pos += 1
    if pos >= n or text[pos] not in ("'", '"'):
        return None

    quote = text[pos]
    pos += 1
    chars: list[str] = []
    while pos < n:
        ch = text[pos]
        if ch == "\\" and pos + 1 < n:
            nxt = text[pos + 1]
            if nxt == quote:
                # Unescape the enclosing JS quote so JSON parsing stays valid
                chars.append(quote)
                pos += 2
                continue
            chars.append(ch)
            chars.append(nxt)
            pos += 2
            continue
        if ch == quote:
            return "".join(chars)
        chars.append(ch)
        pos += 1
    return None


@audit_function(
    "Parser.parse_browse_page",
    params_extractor=html_input_meta,
    response_extractor=lambda res: {
        "folder_name": res.folder_name,
        "row_count": len(res.rows),
        "total_pages": res.total_pages,
        "secure_request_token": res.secure_request_token,
    },
)
def parse_browse_page(html_text: str) -> BrowsePageData:
    """Parse DataStringToVariables JSON and BrowseViewFrm token from an OTCS browse page."""
    doc = parse_html(html_text)
    token = extract_secure_request_token(doc, preferred_forms=("BrowseViewFrm",))
    browse_form = find_form(doc, "BrowseViewFrm")

    js_payload = _extract_js_string_arg(html_text)
    if js_payload is None:
        raise_if_otcs_error_page(doc, step="browse_folder")
        if browse_form is not None:
            folder_name = extract_hidden_inputs(browse_form).get("name", "").strip()
            return BrowsePageData(
                current_page=0,
                total_pages=1,
                total_count=0,
                rows=[],
                secure_request_token=token,
                folder_name=folder_name,
            )
        raise FormParseError(
            "Expected DataStringToVariables payload not found in browse HTML: "
            + extract_error_summary(doc)
        )

    try:
        payload = json.loads(js_payload)
    except json.JSONDecodeError as exc:
        raise FormParseError(f"Failed decoding DataStringToVariables JSON: {exc}") from exc

    rows: list[BrowseRow] = []
    for raw_row in payload.get("myRows") or []:
        if not isinstance(raw_row, dict):
            continue
        rows.append(
            BrowseRow(
                data_id=str(raw_row.get("dataId", "")).strip(),
                name=str(raw_row.get("name", "")).strip(),
                obj_type=str(raw_row.get("type", "")).strip(),
                type_name=str(raw_row.get("typeName", "")).strip(),
                version_num=str(raw_row.get("versionNum", "0")).strip() or "0",
                date_real=str(raw_row.get("dateReal", "")).strip(),
                link=str(raw_row.get("link", "")).strip(),
                raw=raw_row,
            )
        )

    folder_name = ""
    if browse_form is not None:
        folder_name = extract_hidden_inputs(browse_form).get("name", "").strip()

    return BrowsePageData(
        current_page=int(payload.get("currentPageNum", 0)),
        total_pages=int(payload.get("totalPages", 1)),
        total_count=int(payload.get("totalCount", len(rows))),
        rows=rows,
        secure_request_token=token,
        folder_name=folder_name,
    )


def find_row_by_name_and_type(
    rows: list[BrowseRow],
    item_name: str,
    *,
    obj_type: str,
    type_name: str | None = None,
) -> BrowseRow | None:
    """Find a browse row matching exact name and OTCS subtype, preferring newest if duplicated."""
    matches = [
        row
        for row in rows
        if row.name == item_name
        and (
            row.obj_type == obj_type
            or (type_name is not None and row.type_name.lower() == type_name.lower())
        )
    ]
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]
    return max(
        matches,
        key=lambda r: (r.date_real, int(r.data_id) if r.data_id.isdigit() else 0),
    )


def find_template_row(
    rows: list[BrowseRow],
    template_name: str,
    *,
    obj_type: str = "230",
) -> BrowseRow | None:
    """Find a Form Template row by name (and type='230'), preferring newest if duplicated."""
    return find_row_by_name_and_type(
        rows,
        template_name,
        obj_type=obj_type,
        type_name="Form Template",
    )
