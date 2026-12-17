"""Parser for OTCS PainterForm HTML returned by attrcreate2 and editformtemplate (03.2_View_Templates)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from typing import Any

from lxml.html import HtmlElement

from otcs_form_gen.audit import audit_function, html_input_meta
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
_ROOT_LABEL_RE = re.compile(r"^label_1_1_(\d+)$", re.IGNORECASE)
_CHILD_ID_RE = re.compile(r"__1_1_(\d+)(?:_|$)")
_ROWS_RANGE_RE = re.compile(r"(\d+)\s*\((\d+)\s*max\)", re.IGNORECASE)


@dataclass(slots=True)
class PainterAttribute:
    """Attribute or Set displayed inside PainterForm with extracted structure metadata."""

    attr_id: str
    name: str
    label_id: str
    parent_id: str = "1"
    is_set: bool = False
    set_parent_id: str | None = None
    type_label: str = ""
    rows_info: str = ""
    required: bool = False
    details: dict[str, Any] = field(default_factory=dict)
    index: int | None = None
    sub_index: int | None = None
    index_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize attribute structure details into a plain dict."""
        return asdict(self)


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

    def has_attribute(self, name: str, *, parent_id: str | None = None) -> bool:
        """Check whether an attribute/set with the given display name exists (optionally scoped by parent_id)."""
        target = name.strip()
        return any(
            attr.name == target and (parent_id is None or attr.parent_id == parent_id)
            for attr in self.attributes
        )

    def get_attribute(self, name: str, *, parent_id: str | None = None) -> PainterAttribute | None:
        """Return matching PainterAttribute (optionally scoped by parent_id)."""
        target = name.strip()
        for attr in self.attributes:
            if attr.name == target and (parent_id is None or attr.parent_id == parent_id):
                return attr
        return None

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

    def to_structure_summary(self) -> list[dict[str, Any]]:
        """Return full extracted structure details for all attributes and sets."""
        return [attr.to_dict() for attr in self.attributes]


def _parse_rows_details(rows_info: str) -> dict[str, Any]:
    """Parse row summary strings like '3 (5 max)' or '1 (locked)' into structured details."""
    details: dict[str, Any] = {}
    cleaned = rows_info.strip()
    if not cleaned:
        return details
    if "(locked)" in cleaned.lower():
        m_num = re.match(r"(\d+)", cleaned)
        if m_num:
            n = int(m_num.group(1))
            details["fixed_rows"] = True
            details["num_rows"] = n
            details["max_rows"] = n
        return details

    m_range = _ROWS_RANGE_RE.search(cleaned)
    if m_range:
        details["fixed_rows"] = False
        details["num_rows"] = int(m_range.group(1))
        details["max_rows"] = int(m_range.group(2))
    return details


def _extract_widget_details(
    container_el: HtmlElement, *, attr_id: str, parent_id: str
) -> tuple[str, dict[str, Any]]:
    """Infer OTCS widget type label and field options from rendered PainterForm controls."""
    details: dict[str, Any] = {}
    inferred_type = ""

    if parent_id == "1":
        prefix = f"_1_1_{attr_id}_"
    else:
        prefix = f"_1_1_{parent_id}_1_{attr_id}_"

    matching_inputs = [
        inp
        for inp in container_el.xpath(".//input")
        if (inp.get("name") or "").startswith(prefix)
        or (inp.get("name") or "").startswith(f"_datepicker_{prefix}")
    ]
    datepickers = [
        inp
        for inp in matching_inputs
        if (inp.get("name") or "").startswith("_datepicker_")
    ]
    if datepickers:
        inferred_type = "Date: Field"
        hour_select = [
            sel
            for sel in container_el.xpath(".//select")
            if (sel.get("name") or "") == f"{prefix}1_hour"
        ]
        details["time_field"] = bool(hour_select)
    else:
        user_id_inputs = [
            inp
            for inp in matching_inputs
            if (inp.get("name") or "").endswith(("_ID", "_SavedName"))
        ]
        user_name_inputs = [
            inp
            for inp in matching_inputs
            if (inp.get("name") or "").endswith("_Name")
            and "select user" in (inp.get("alt") or "").lower()
        ]
        if user_id_inputs or user_name_inputs:
            inferred_type = "User: Field"
            dlg_pattern = re.compile(
                rf"fieldprefix={re.escape(prefix)}\d+[^'\"]*?NoGroups=(TRUE|FALSE)",
                re.IGNORECASE,
            )
            for script_el in container_el.xpath(".//script"):
                script_text = script_el.text_content() or ""
                m_dlg = dlg_pattern.search(script_text)
                if m_dlg:
                    details["include_group"] = m_dlg.group(1).upper() == "FALSE"
                    break
        else:
            textareas = [
                ta
                for ta in container_el.xpath(".//textarea")
                if (ta.get("name") or "").startswith(prefix)
            ]
            if textareas:
                inferred_type = "Text: MultiLine"
                ta = textareas[0]
                if (ta.get("rows") or "").isdigit():
                    details["rows"] = int(ta.get("rows"))
                if (ta.get("cols") or "").isdigit():
                    details["columns"] = int(ta.get("cols"))
            else:
                text_inputs = [
                    inp
                    for inp in matching_inputs
                    if (inp.get("type") or "text").strip().lower() == "text"
                ]
                if text_inputs:
                    sample = text_inputs[0]
                    sample_title = (sample.get("title") or "").lower()
                    sample_pattern = sample.get("pattern") or ""
                    if "must be an integer" in sample_title or sample_pattern == "[-+]?[0-9]*[.,]?[0-9]+":
                        inferred_type = "Integer: Field"
                    else:
                        inferred_type = "Text: Field"
                        if (sample.get("maxlength") or "").isdigit():
                            details["length"] = int(sample.get("maxlength"))
                        if (sample.get("size") or "").isdigit():
                            details["display_len"] = int(sample.get("size"))

    return inferred_type, details


def _extract_root_row_metadata(link: HtmlElement) -> tuple[str, str, HtmlElement | None]:
    """Extract (type_label, rows_info, row_tr) from the root attribute table row if present."""
    for tr in reversed(link.xpath("./ancestor::tr")):
        tds = tr.xpath("./td")
        if len(tds) >= 3 and "attrLabel" in (tds[0].get("class") or ""):
            type_label = " ".join(tds[0].text_content().split())
            rows_info = " ".join(tds[1].text_content().split())
            return type_label, rows_info, tr
    return "", "", None


@audit_function(
    "Parser.parse_painter_form",
    params_extractor=html_input_meta,
    response_extractor=lambda res: {
        "cache_id": res.cache_id,
        "attribute_count": len(res.attributes),
        "attributes": [
            {
                "name": a.name,
                "attr_id": a.attr_id,
                "parent_id": a.parent_id,
                "index_path": a.index_path,
                "type_label": a.type_label,
            }
            for a in res.attributes
        ],
        "secure_request_token": res.secure_request_token,
    },
)
def parse_painter_form(html_text: str) -> ParsedPainterForm:
    """Parse PainterForm hidden controls, full field/set hierarchy, and Add Attribute menus."""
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

    parent_menu_ids: set[str] = set()
    supported_attr_types: dict[int, str] = {}
    for el in form.xpath(".//*[@onclick or @onClick]"):
        onclick = el.get("onclick") or el.get("onClick") or ""
        for type_code_str, parent_id in _GO_NEW_ATTR_RE.findall(onclick):
            parent_menu_ids.add(parent_id)
            label = " ".join(el.text_content().split())
            if label and int(type_code_str) not in supported_attr_types:
                supported_attr_types[int(type_code_str)] = label

    attributes: list[PainterAttribute] = []
    set_parent_map: dict[str, str] = {}
    root_index = 0
    child_counters: dict[str, int] = {}
    parent_meta_by_set_pid: dict[str, tuple[int, str]] = {}

    for link in form.xpath(
        ".//a[contains(@onclick, 'editAttrSubmit') or contains(@onClick, 'editAttrSubmit')]"
    ):
        onclick = link.get("onclick") or link.get("onClick") or ""
        m = _EDIT_ATTR_RE.search(onclick)
        if not m:
            continue

        attr_id = m.group(1)
        attr_name = " ".join(link.text_content().split())
        label_id = link.get("id") or ""

        immediate_trs = link.xpath("./ancestor::tr")
        immediate_tr = immediate_trs[-1] if immediate_trs else None
        immediate_tr_classes = (
            {c.lower() for c in (immediate_tr.get("class") or "").split()}
            if immediate_tr is not None
            else set()
        )
        immediate_tds = link.xpath("./ancestor::td")
        immediate_td = immediate_tds[-1] if immediate_tds else None

        # Detect Required icon inside the same cell/TD
        required = False
        if immediate_td is not None:
            req_imgs = immediate_td.xpath(
                ".//img[contains(translate(@title, 'REQUIRED', 'required'), 'required') "
                "or contains(translate(@alt, 'REQUIRED', 'required'), 'required')]"
            )
            required = bool(req_imgs)

        # A Set container header sits inside TR.containerAttributeHeader (exact class token)
        # or directly shares its innermost TR with a non-root goNewAttr menu
        is_set = False
        set_parent_id: str | None = None
        if immediate_tr is not None:
            direct_menus = immediate_tr.xpath(
                ".//*[contains(@onclick, 'goNewAttr') or contains(@onClick, 'goNewAttr')]"
            )
            direct_pids = {
                pid
                for el in direct_menus
                for _, pid in _GO_NEW_ATTR_RE.findall(el.get("onclick") or el.get("onClick") or "")
                if pid != "1"
            }
            if "containerattributeheader" in immediate_tr_classes or len(direct_pids) == 1:
                is_set = True
                if len(direct_pids) == 1:
                    set_parent_id = next(iter(direct_pids))
                elif attr_id in parent_menu_ids:
                    set_parent_id = attr_id

        parent_id = "1"
        if not is_set:
            if _ROOT_LABEL_RE.match(label_id):
                parent_id = "1"
            else:
                m_child = _CHILD_ID_RE.search(label_id)
                if m_child:
                    parent_id = m_child.group(1)
                else:
                    # Fallback for custom/mocked Set tables: check innermost specificAttrTable only
                    for tbl in reversed(link.xpath("./ancestor::table")):
                        tbl_classes = {c.lower() for c in (tbl.get("class") or "").split()}
                        if "attrtable" in tbl_classes:
                            break
                        hdr = tbl.xpath(".//tr[contains(concat(' ', @class, ' '), ' containerAttributeHeader ')]")
                        if hdr:
                            hdr_pids = {
                                pid
                                for el in hdr[0].xpath(
                                    ".//*[contains(@onclick, 'goNewAttr') or contains(@onClick, 'goNewAttr')]"
                                )
                                for _, pid in _GO_NEW_ATTR_RE.findall(
                                    el.get("onclick") or el.get("onClick") or ""
                                )
                                if pid != "1"
                            }
                            if len(hdr_pids) == 1:
                                parent_id = next(iter(hdr_pids))
                                break

        type_label, rows_info, root_tr = _extract_root_row_metadata(link)
        details: dict[str, Any] = {}

        if is_set:
            type_label = type_label or "Set"
            details.update(_parse_rows_details(rows_info))
            if set_parent_id:
                set_parent_map[attr_name] = set_parent_id
        elif parent_id == "1":
            details.update(_parse_rows_details(rows_info))
            if root_tr is not None:
                inferred_type, widget_details = _extract_widget_details(
                    root_tr, attr_id=attr_id, parent_id="1"
                )
                type_label = type_label or inferred_type
                details.update(widget_details)
        else:
            # Child field inside a Set: do not inherit parent Set's rows_info or 'Set' type_label
            rows_info = ""
            type_label = ""
            scope_el = root_tr
            for tbl in reversed(link.xpath("./ancestor::table")):
                if "specificattrtable" in (tbl.get("class") or "").lower():
                    scope_el = tbl
                    break
            if scope_el is not None:
                inferred_type, widget_details = _extract_widget_details(
                    scope_el, attr_id=attr_id, parent_id=parent_id
                )
                type_label = inferred_type
                details.update(widget_details)

        if parent_id == "1":
            root_index += 1
            item_index = root_index
            item_sub_index: int | None = None
            item_index_path = str(root_index)
        else:
            pos = child_counters.get(parent_id, 0) + 1
            child_counters[parent_id] = pos
            top_idx, parent_path = parent_meta_by_set_pid.get(
                parent_id,
                (root_index or 1, str(root_index or 1)),
            )
            item_index = top_idx
            item_sub_index = pos
            item_index_path = f"{parent_path}.{pos}"

        if is_set and set_parent_id:
            parent_meta_by_set_pid[set_parent_id] = (item_index, item_index_path)

        attributes.append(
            PainterAttribute(
                attr_id=attr_id,
                name=attr_name,
                label_id=label_id,
                parent_id=parent_id,
                is_set=is_set,
                set_parent_id=set_parent_id,
                type_label=type_label,
                rows_info=rows_info,
                required=required,
                details=details,
                index=item_index,
                sub_index=item_sub_index,
                index_path=item_index_path,
            )
        )

    return ParsedPainterForm(
        control_inputs=control_inputs,
        secure_request_token=token,
        cache_id=cache_id,
        attributes=attributes,
        parent_menu_ids=parent_menu_ids,
        supported_attr_types=supported_attr_types,
        set_parent_map=set_parent_map,
    )
