"""Parsers for OTCS Form Template Custom Views / WebReport (objType=30303) pages."""

from __future__ import annotations

from dataclasses import dataclass
from html import unescape
import re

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

_OBJ_ID_RE = re.compile(r"objid=(\d+)", re.IGNORECASE)
_OPEN_URL_WR_RE = re.compile(
    r"openURL\(\s*'([^']*objType=30303[^']*)'",
    re.IGNORECASE,
)


@dataclass(slots=True)
class CustomViewItem:
    """Single custom view / WebReport row listed inside a Form Template's Views tab."""

    obj_id: str
    name: str
    href: str = ""


@dataclass(slots=True)
class ListViewsData:
    """Parsed list of custom WebReports/Views for an OTCS Form Template (00_04 / 00_06)."""

    template_title: str
    items: list[CustomViewItem]
    add_webreport_url: str | None
    secure_request_token: str | None

    def find_view(self, view_name: str) -> CustomViewItem | None:
        """Find a custom view / WebReport matching view_name (prefers highest obj_id on tie)."""
        target = view_name.strip()
        matches = [item for item in self.items if item.name == target]
        if not matches:
            return None
        return max(matches, key=lambda item: int(item.obj_id) if item.obj_id.isdigit() else 0)


@dataclass(slots=True)
class CreateWebReportFormDefaults:
    """Form inputs and token extracted from WebReport creation page (00_05 / objType=30303)."""

    form_fields: dict[str, str]
    selects: dict[str, SelectControl]
    secure_request_token: str | None


def _decode_js_hex_escapes(value: str) -> str:
    return re.sub(r"\\x([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), unescape(value))


@audit_function(
    "Parser.parse_list_views_page",
    params_extractor=html_input_meta,
    response_extractor=lambda res: {
        "template_title": res.template_title,
        "item_count": len(res.items),
        "items": [{"obj_id": i.obj_id, "name": i.name} for i in res.items],
        "secure_request_token": res.secure_request_token,
    },
)
def parse_list_views_page(html_text: str) -> ListViewsData:
    """Parse OTCS objAction=listviews HTML (00_04 / 00_06) for existing custom views & WR Add URL."""
    doc = parse_html(html_text)
    raise_if_otcs_error_page(doc, step="list_custom_views")

    title_els = doc.xpath("//title/text()")
    template_title = " ".join(t.strip() for t in title_els if t.strip())
    token = extract_secure_request_token(doc)

    items: list[CustomViewItem] = []
    seen: set[tuple[str, str]] = set()
    for row in doc.xpath("//tr[contains(@class, 'browseRow1') or contains(@class, 'browseRow2')]"):
        name_links = row.xpath(".//td[contains(@class, 'browseItemName')]//a[contains(@href, 'objId=') or contains(@href, 'objid=')]")
        if not name_links:
            name_links = row.xpath(".//a[contains(@href, 'RunReport') or contains(@href, 'objId=')]")
        for link in name_links:
            href = link.get("href") or ""
            name = " ".join(link.text_content().split())
            if not name or not href:
                continue
            m_id = _OBJ_ID_RE.search(href)
            if not m_id:
                continue
            key = (m_id.group(1), name)
            if key not in seen:
                seen.add(key)
                items.append(CustomViewItem(obj_id=m_id.group(1), name=name, href=href))
            break

    add_webreport_url: str | None = None
    for anchor in doc.xpath(".//a[contains(@href, 'objType=30303')]"):
        href = anchor.get("href") or ""
        m_url = _OPEN_URL_WR_RE.search(_decode_js_hex_escapes(href))
        if m_url:
            add_webreport_url = m_url.group(1)
            break
    if add_webreport_url is None:
        m_js = _OPEN_URL_WR_RE.search(_decode_js_hex_escapes(html_text))
        if m_js:
            add_webreport_url = m_js.group(1)

    return ListViewsData(
        template_title=template_title,
        items=items,
        add_webreport_url=add_webreport_url,
        secure_request_token=token,
    )


@audit_function(
    "Parser.parse_create_webreport_form",
    params_extractor=html_input_meta,
    response_extractor=lambda res: {
        "reportview_options": (
            [o.value for o in res.selects["reportviewList"].options]
            if "reportviewList" in res.selects
            else []
        ),
        "secure_request_token": res.secure_request_token,
    },
)
def parse_create_webreport_form(html_text: str) -> CreateWebReportFormDefaults:
    """Parse CreateForm hidden defaults, selects, and token for WebReport creation (00_05)."""
    doc = parse_html(html_text)
    raise_if_otcs_error_page(doc, step="open_create_webreport")

    target_form = find_form(doc, "CreateForm")
    if target_form is None:
        for form in doc.xpath("//form"):
            hidden = extract_hidden_inputs(form)
            if hidden.get("objAction", "").lower() == "create2":
                target_form = form
                break

    token = extract_secure_request_token(doc, preferred_forms=("CreateForm",))
    if target_form is None:
        raise FormParseError(
            "Expected <form name='CreateForm'> not found in WebReport create response: "
            + extract_error_summary(doc)
        )

    fields = extract_hidden_inputs(target_form)
    for key, val in extract_non_hidden_inputs(target_form).items():
        fields.setdefault(key, val)

    selects = extract_select_controls(target_form)
    for sel_name, sel in selects.items():
        if sel.selected_value is not None:
            fields.setdefault(sel_name, sel.selected_value)

    if token:
        fields["secureRequestToken"] = token

    return CreateWebReportFormDefaults(
        form_fields=fields,
        selects=selects,
        secure_request_token=token,
    )
