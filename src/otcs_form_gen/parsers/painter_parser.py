"""Parser for OTCS PainterForm HTML returned by attrcreate2 and editformtemplate."""

from __future__ import annotations

from dataclasses import dataclass
import re

from otcs_form_gen.client.exceptions import FormParseError
from otcs_form_gen.parsers.common import (
    extract_error_summary,
    extract_hidden_inputs,
    extract_secure_request_token,
    find_form,
    parse_html,
)

# Exact PainterForm control inputs expected by EditTemplate2 (05.3 / 06.3)
PAINTER_CONTROL_KEYS: tuple[str, ...] = (
    "func",
    "objId",
    "VerNum",
    "objAction",
    "CacheID",
    "nextURL",
    "readOnly",
    "AttrID",
    "AttrType",
    "AttrParentID",
    "AttrFieldName",
    "AttrFieldIndex",
    "secureRequestToken",
)

_EDIT_ATTR_RE = re.compile(r"editAttrSubmit\(\s*['\"]([^'\"]+)['\"]\s*\)", re.IGNORECASE)
_GO_NEW_ATTR_RE = re.compile(
    r"goNewAttr\(\s*(-?\d+)\s*,\s*['\"]([^'\"]+)['\"]\s*\)", re.IGNORECASE
)


@dataclass(slots=True)
class PainterAttribute:
    """Attribute or Set displayed inside PainterForm."""

    attr_id: str
    name: str
    label_id: str


@dataclass(slots=True)
class ParsedPainterForm:
    """Structured state parsed from <form name='PainterForm'>."""

    control_inputs: dict[str, str]
    secure_request_token: str
    cache_id: str
    attributes: list[PainterAttribute]
    parent_menu_ids: set[str]
    supported_attr_types: dict[int, str]
    set_parent_map: dict[str, str]

    def has_attribute(self, name: str) -> bool:
        """Check whether an attribute/set with the given display name exists in PainterForm."""
        target = name.strip()
        return any(attr.name == target for attr in self.attributes)

    def resolve_set_parent_id(
        self,
        set_name: str,
        previous_parent_ids: set[str] | None = None,
    ) -> str | None:
        """Resolve the AttrParentID assigned to a Set container."""
        if set_name in self.set_parent_map:
            return self.set_parent_map[set_name]

        if previous_parent_ids is not None:
            new_ids = self.parent_menu_ids - previous_parent_ids
            if len(new_ids) == 1:
                return next(iter(new_ids))

        # Fallback: check if the Set's editAttrSubmit ID matches a parent menu ID
        for attr in self.attributes:
            if attr.name == set_name and attr.attr_id in self.parent_menu_ids:
                return attr.attr_id
        return None


def parse_painter_form(html_text: str) -> ParsedPainterForm:
    """Parse PainterForm hidden controls, rendered attributes, and Add Attribute menus."""
    doc = parse_html(html_text)
    form = find_form(doc, "PainterForm")
    if form is None:
        raise FormParseError(
            "Expected <form name='PainterForm'> not found in response: "
            + extract_error_summary(doc)
        )

    all_hidden = extract_hidden_inputs(form)
    control_inputs: dict[str, str] = {}
    for key in PAINTER_CONTROL_KEYS:
        if key in all_hidden:
            control_inputs[key] = all_hidden[key]

    token = (control_inputs.get("secureRequestToken") or "").strip() or (
        extract_secure_request_token(doc, preferred_forms=("PainterForm",)) or ""
    )
    if not token:
        raise FormParseError("PainterForm did not contain a secureRequestToken.")
    control_inputs["secureRequestToken"] = token

    cache_id = (control_inputs.get("CacheID") or "").strip()
    if not cache_id:
        raise FormParseError("PainterForm did not contain a CacheID.")

    attributes: list[PainterAttribute] = []
    for link in form.xpath(".//a[contains(@onclick, 'editAttrSubmit') or contains(@onClick, 'editAttrSubmit')]"):
        onclick = link.get("onclick") or link.get("onClick") or ""
        m = _EDIT_ATTR_RE.search(onclick)
        if not m:
            continue
        attr_name = " ".join(link.text_content().split())
        attributes.append(
            PainterAttribute(
                attr_id=m.group(1),
                name=attr_name,
                label_id=link.get("id") or "",
            )
        )

    parent_menu_ids: set[str] = set()
    supported_attr_types: dict[int, str] = {}
    for el in form.xpath(".//*[@onclick or @onClick]"):
        onclick = el.get("onclick") or el.get("onClick") or ""
        for type_code_str, parent_id in _GO_NEW_ATTR_RE.findall(onclick):
            parent_menu_ids.add(parent_id)
            label = " ".join(el.text_content().split())
            if label and int(type_code_str) not in supported_attr_types:
                supported_attr_types[int(type_code_str)] = label

    # Map Set names to nested goNewAttr(..., setParentId) inside the same table row
    set_parent_map: dict[str, str] = {}
    for link in form.xpath(".//a[contains(@onclick, 'editAttrSubmit') or contains(@onClick, 'editAttrSubmit')]"):
        set_name = " ".join(link.text_content().split())
        if not set_name:
            continue
        # Search enclosing TR for a nested Add Attribute menu belonging to this Set
        ancestor_trs = link.xpath("./ancestor::tr")
        for tr in ancestor_trs[:3]:
            nested_menus = tr.xpath(".//*[contains(@onclick, 'goNewAttr') or contains(@onClick, 'goNewAttr')]")
            pids = {
                pid
                for el in nested_menus
                for _, pid in _GO_NEW_ATTR_RE.findall(el.get("onclick") or el.get("onClick") or "")
                if pid != "1"
            }
            if len(pids) == 1:
                set_parent_map[set_name] = next(iter(pids))
                break

    return ParsedPainterForm(
        control_inputs=control_inputs,
        secure_request_token=token,
        cache_id=cache_id,
        attributes=attributes,
        parent_menu_ids=parent_menu_ids,
        supported_attr_types=supported_attr_types,
        set_parent_map=set_parent_map,
    )
