"""Dynamic HTML parsers & payload builders for OTCS Form Data CRUD (00_012 - 00_015, ListData)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
import json
import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

from lxml.html import HtmlElement

from otcs_form_gen.audit import audit_function, html_input_meta
from otcs_form_gen.client.exceptions import ConfigValidationError, FormParseError
from otcs_form_gen.parsers.common import (
    extract_error_summary,
    extract_hidden_inputs,
    extract_secure_request_token,
    find_form,
    parse_html,
    raise_if_otcs_error_page,
)

# Hidden system dispatch keys managed internally inside <form name="myForm">
SYSTEM_FORM_CONTROL_KEYS: tuple[str, ...] = (
    "secureRequestToken",
    "func",
    "LL_FUNC_VALUES",
    "LL_AttrCacheID",
    "LL_AttrFieldName",
    "LL_AttrFieldIndex",
    "LL_NextURL",
    "LL_FormData",
)

_SYSTEM_KEY_SET = frozenset(SYSTEM_FORM_CONTROL_KEYS)
_DATE_SUFFIX_SET = ("_hour", "_minute", "_ampm", "_second", "_dirtyFlag")
_USER_SUFFIX_SET = ("_ID", "_SavedName", "_Name")

_OTVAR_RE = re.compile(
    r"OTvar\s*=\s*jQuery\.parseJSON\(\s*'([^']*)'\s*\)",
    re.IGNORECASE | re.DOTALL,
)
_LL_FUNC_KV_RE = re.compile(r"'([^']+)'=([^,>]+)")
_INT_TITLE_RE = re.compile(
    r"value of the attribute\s+['\"]([^'\"]+)['\"]\s+must be an integer",
    re.IGNORECASE,
)
_ADD_ROW_RE = re.compile(
    r"addRowSubmit\(\s*['\"]([^'\"]+)['\"]\s*,\s*['\"]?(\d+)['\"]?\s*\)",
    re.IGNORECASE,
)
_DEL_ROW_RE = re.compile(
    r"delRowSubmit\(\s*['\"]([^'\"]+)['\"]",
    re.IGNORECASE,
)
_SET_PREFIX_FROM_CHILD_RE = re.compile(r"^(_\d+_\d+_\d+)_\d+_\d+_\d+$")
_RECORD_HEADER_RE = re.compile(r"Record\s+(\d+)\s*:", re.IGNORECASE)
_ROW_MARKER_RE = re.compile(r"^Row\s+(\d+)\s*:$", re.IGNORECASE)
_OSCRIPT_DATE_RE = re.compile(
    r"^D/(\d{1,4})/(\d{1,2})/(\d{1,2}):(\d{1,2}):(\d{1,2}):(\d{1,2})$",
    re.IGNORECASE,
)
_MM_DD_YYYY_RE = re.compile(
    r"^(\d{1,2})/(\d{1,2})/(\d{2,4})(?:\s+(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?\s*(AM|PM)?)?$",
    re.IGNORECASE,
)
_GENERIC_BUTTON_PREFIXES = ("IgnoreMe", "_clearDate_")
_GENERIC_CONTROL_TITLES = frozenset(
    {
        "select an hour",
        "select a minute",
        "select am or pm",
        "clear date",
        "select user",
    }
)


@dataclass(slots=True)
class FormControlField:
    """Single discovered OTCS form field control with metadata, defaults, and current value."""

    field_id: str
    field_name: str
    field_type: str
    field_value: Any = None
    raw_value: str = ""
    is_set_field: bool = False
    set_id: str | None = None
    set_name: str | None = None
    row_index: int | None = None
    comment: str = ""
    max_length: int | None = None
    has_time: bool = False
    checked_value: str = "1"
    options: list[dict[str, Any]] = field(default_factory=list)
    control_names: list[str] = field(default_factory=list)

    def to_schema_dict(self) -> dict[str, Any]:
        """Serialize field definition for Endpoint 1 (fields schema)."""
        return {
            "field_id": self.field_id,
            "field_name": self.field_name,
            "type": self.field_type,
            "is_set_field": self.is_set_field,
            "set_id": self.set_id,
            "set_name": self.set_name,
            "row_index": self.row_index,
            "comment": self.comment,
            "max_length": self.max_length,
            "has_time": self.has_time,
            **({"options": self.options} if self.options else {}),
        }

    def to_value_dict(self) -> dict[str, Any]:
        """Serialize field definition + saved value for Endpoint 2 (edit record)."""
        return {
            "field_id": self.field_id,
            "field_name": self.field_name,
            "field_value": self.field_value,
            "type": self.field_type,
            "is_set_field": self.is_set_field,
            "set_id": self.set_id,
            "set_name": self.set_name,
            "row_index": self.row_index,
        }


@dataclass(slots=True)
class FormSetRow:
    """Single row inside an OTCS Form Set container."""

    row_index: int
    fields: list[FormControlField] = field(default_factory=list)
    del_row_arg: str | None = None


@dataclass(slots=True)
class FormSetSchema:
    """Discovered OTCS Set table inside an EditForm page."""

    set_id: str
    set_name: str
    comment: str = ""
    column_names: list[str] = field(default_factory=list)
    rows: list[FormSetRow] = field(default_factory=list)
    add_row_prefix: str | None = None
    add_row_next_index: str | None = None

    @property
    def field_map(self) -> dict[str, str]:
        """Map every rendered Set child field_id -> field_name."""
        mapping: dict[str, str] = {}
        for row in self.rows:
            for item in row.fields:
                mapping[item.field_id] = item.field_name
        return mapping

    def to_schema_dict(self) -> dict[str, Any]:
        """Serialize Set container metadata for Endpoint 1."""
        return {
            "set_id": self.set_id,
            "set_name": self.set_name,
            "comment": self.comment,
            "columns": list(self.column_names),
            "rendered_rows": len(self.rows),
            "can_add_rows": bool(self.add_row_prefix and self.add_row_next_index),
            "field_map": self.field_map,
            "fields": [
                item.to_schema_dict() for row in self.rows for item in row.fields
            ],
        }


@dataclass(slots=True)
class ParsedEditForm:
    """Structured state parsed dynamically from OTCS EditForm HTML (00_012 / 00_012_01 / 00_013)."""

    form_id: str
    form_name: str
    parent_folder_id: str
    template_id: str
    template_version: str
    ll_seq: int | None
    secure_request_token: str
    action_url: str
    system_inputs: dict[str, str]
    initial_post_items: list[tuple[str, str]]
    root_fields: list[FormControlField]
    sets: list[FormSetSchema]
    current_user: dict[str, str] | None = None

    @property
    def all_fields(self) -> list[FormControlField]:
        """Return ordered root fields followed by all rendered Set row fields."""
        items = list(self.root_fields)
        for s in self.sets:
            for row in s.rows:
                items.extend(row.fields)
        return items

    @property
    def field_map(self) -> dict[str, str]:
        """Flat field_id -> field_name mapping across root fields and rendered Set fields."""
        return {item.field_id: item.field_name for item in self.all_fields}

    @property
    def main_field_map(self) -> dict[str, str]:
        """Root/main field_id -> field_name mapping (excluding Set fields)."""
        return {item.field_id: item.field_name for item in self.root_fields}


@dataclass(slots=True)
class ListDataRecord:
    """Single stored record parsed from OTCS ListData HTML."""

    record_number: int
    ll_seq: int
    ll_seq_prev: int | None = None
    ll_seq_next: int | None = None
    delete_seq: str | None = None
    main_fields: dict[str, str] = field(default_factory=dict)
    sets: dict[str, list[dict[str, str]]] = field(default_factory=dict)


@dataclass(slots=True)
class ParsedListData:
    """Structured output parsed from OTCS ListData HTML (00_015 & Form_ListData.html)."""

    form_id: str
    form_name: str
    parent_folder_id: str
    layout_type: str  # "tabular" | "section_cards" | "empty"
    main_columns: list[str]
    set_names: list[str]
    records: list[ListDataRecord]
    max_seq: int
    export_data_url: str | None = None
    secure_request_token: str | None = None


@dataclass(slots=True)
class FormSubmitResponse:
    """Validated response metadata after POST func=form.dispatch (00_014)."""

    redirect_title: str
    redirect_action: str
    secure_request_token: str | None = None


def _clean_text(text: str | None) -> str:
    """Collapse internal whitespace and normalize &nbsp; cleanly."""
    if not text:
        return ""
    cleaned = text.replace("\xa0", " ").strip()
    return " ".join(cleaned.split())


_JS_UNESCAPE_RE = re.compile(r"\\u([0-9a-fA-F]{4})|\\([\\/'\"])")


def _extract_otvar_payload(html_text: str) -> dict[str, Any]:
    """Decode embedded OTvar JSON metadata from OTCS HTML."""
    m = _OTVAR_RE.search(html_text)
    if not m:
        return {}
    raw_js = m.group(1)

    def _unescape(match: re.Match[str]) -> str:
        if match.group(1) is not None:
            return chr(int(match.group(1), 16))
        ch = match.group(2)
        if ch in ("'", "/"):
            return ch
        return "\\" if ch == "\\" else match.group(0)

    normalized = _JS_UNESCAPE_RE.sub(_unescape, raw_js)
    try:
        payload = json.loads(normalized)
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _extract_otvar_node(html_text: str) -> dict[str, Any]:
    """Decode OTvar JSON node metadata (ID, name, parentID) when embedded in OTCS HTML."""
    payload = _extract_otvar_payload(html_text)
    node = payload.get("node")
    return node if isinstance(node, dict) else {}


def _extract_otvar_current_user(html_text: str) -> dict[str, str] | None:
    """Decode OTvar.currentUser into {'id': '<ID>', 'name': '<login>'} when present."""
    payload = _extract_otvar_payload(html_text)
    user = payload.get("currentUser")
    if not isinstance(user, dict):
        return None
    raw_id = user.get("ID") if user.get("ID") is not None else user.get("id")
    raw_login = user.get("login") or user.get("name") or ""
    uid = str(raw_id).strip() if raw_id is not None else ""
    uname = str(raw_login).strip()
    if not uid and not uname:
        return None
    return {"id": uid, "name": uname}


def _parse_ll_func_values(raw_val: str) -> dict[str, str]:
    """Extract key/value entries from OTCS Assocs string LL_FUNC_VALUES."""
    result: dict[str, str] = {}
    for key, raw in _LL_FUNC_KV_RE.findall(raw_val or ""):
        val = raw.strip()
        if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
            val = val[1:-1]
        result[key] = val
    return result


def _parse_oscript_date_value(raw_val: str, *, has_time: bool) -> str | None:
    """Convert OTCS D/YYYY/M/D:H:M:S (or ?) into ISO date/datetime string."""
    cleaned = (raw_val or "").strip()
    if not cleaned or cleaned == "?":
        return None
    m = _OSCRIPT_DATE_RE.match(cleaned)
    if not m:
        return cleaned
    year, month, day, hour, minute, second = (int(g) for g in m.groups())
    try:
        dt = datetime(year, month, day, hour, minute, second)
    except ValueError:
        return cleaned
    if has_time or hour != 0 or minute != 0 or second != 0:
        return dt.strftime("%Y-%m-%dT%H:%M:%S")
    return dt.strftime("%Y-%m-%d")


def format_date_parts(
    value: Any,
    *,
    field_name: str,
    prefix: str,
    has_time: bool,
    has_time_inputs: bool = True,
) -> dict[str, str]:
    """Convert caller date/datetime input into all OTCS hidden & visible date control fields."""
    if value is None or str(value).strip() in ("", "?"):
        cleared: dict[str, str] = {
            prefix: "?",
            f"{prefix}_dirtyFlag": "1",
            f"_datepicker_{prefix}": "",
        }
        if has_time:
            cleared[f"{prefix}_hour"] = "-1"
            cleared[f"{prefix}_minute"] = "-1"
            cleared[f"{prefix}_ampm"] = "-1"
            cleared[f"{prefix}_second"] = "0"
        elif has_time_inputs:
            cleared[f"{prefix}_second"] = "0"
        return cleared

    raw_str = str(value).strip()
    dt: datetime | None = None

    m_os = _OSCRIPT_DATE_RE.match(raw_str)
    if m_os:
        try:
            dt = datetime(*(int(g) for g in m_os.groups()))
        except ValueError as exc:
            raise ConfigValidationError(
                f"Invalid OTCS date for field '{field_name}': {value!r}"
            ) from exc
    else:
        for fmt in (
            "%Y-%m-%d",
            "%Y-%m-%d %H:%M",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%dT%H:%M",
            "%Y-%m-%dT%H:%M:%S",
            "%m/%d/%Y",
            "%m/%d/%Y %H:%M",
            "%m/%d/%Y %H:%M:%S",
            "%m/%d/%Y %I:%M %p",
            "%m/%d/%Y %I:%M:%S %p",
        ):
            try:
                dt = datetime.strptime(raw_str.rstrip("Z"), fmt)
                break
            except ValueError:
                continue

        if dt is None:
            m_mdy = _MM_DD_YYYY_RE.match(raw_str)
            if m_mdy:
                mm, dd, yy = int(m_mdy.group(1)), int(m_mdy.group(2)), int(m_mdy.group(3))
                if yy < 100:
                    yy += 2000
                hh = int(m_mdy.group(4) or 0)
                mi = int(m_mdy.group(5) or 0)
                ss = int(m_mdy.group(6) or 0)
                ampm = (m_mdy.group(7) or "").upper()
                if ampm == "PM" and hh < 12:
                    hh += 12
                elif ampm == "AM" and hh == 12:
                    hh = 0
                try:
                    dt = datetime(yy, mm, dd, hh, mi, ss)
                except ValueError as exc:
                    raise ConfigValidationError(
                        f"Invalid date value for field '{field_name}': {value!r}"
                    ) from exc

    if dt is None:
        raise ConfigValidationError(
            f"Unsupported date format for field '{field_name}': {value!r}. "
            "Use ISO 'YYYY-MM-DD', 'YYYY-MM-DDTHH:MM:SS', 'MM/DD/YYYY', or 'D/YYYY/M/D:H:M:S'."
        )

    hour24 = dt.hour if has_time else 0
    minute = dt.minute if has_time else 0
    second = dt.second if has_time else 0

    parts: dict[str, str] = {
        prefix: f"D/{dt.year}/{dt.month}/{dt.day}:{hour24}:{minute}:{second}",
        f"{prefix}_dirtyFlag": "1",
        f"_datepicker_{prefix}": f"{dt.month:02d}/{dt.day:02d}/{dt.year:04d}",
    }
    if has_time:
        parts[f"{prefix}_hour"] = str(hour24 % 12)
        parts[f"{prefix}_minute"] = str(minute)
        parts[f"{prefix}_ampm"] = "1" if hour24 < 12 else "2"
        parts[f"{prefix}_second"] = str(second)
    return parts


def _locate_edit_form_element(doc: HtmlElement) -> HtmlElement:
    """Locate <form name='myForm'> or fallback form carrying LL_FormData / form.dispatch."""
    form = find_form(doc, "myForm")
    if form is not None:
        return form
    for candidate in doc.xpath("//form"):
        hidden = extract_hidden_inputs(candidate)
        if "LL_FormData" in hidden or hidden.get("func", "").lower() == "form.dispatch":
            return candidate
    raise FormParseError(
        "Expected <form name='myForm'> or form.dispatch form not found in OTCS response: "
        + extract_error_summary(doc)
    )


def _extract_label_map(form: HtmlElement) -> dict[str, str]:
    """Collect explicit <label for='id'> -> text mappings across custom or standard forms."""
    labels: dict[str, str] = {}
    for lbl in form.xpath(".//label[@for]"):
        for_id = (lbl.get("for") or "").strip()
        txt = _clean_text(lbl.text_content()).rstrip(":").strip()
        if for_id and txt:
            labels[for_id] = txt
    return labels


def _resolve_control_label(
    primary_el: HtmlElement,
    *,
    fallback_name: str,
    td_label: str | None,
    label_for_map: dict[str, str],
) -> str:
    """Resolve human field name via 4-stage priority: cell/header -> <label for> -> title -> name."""
    if td_label:
        return td_label

    el_id = (primary_el.get("id") or "").strip()
    if el_id and el_id in label_for_map:
        return label_for_map[el_id]

    title = _clean_text(primary_el.get("title"))
    if title:
        m_int = _INT_TITLE_RE.search(title)
        if m_int:
            return m_int.group(1).strip()
        if title.lower() not in _GENERIC_CONTROL_TITLES:
            return title

    return fallback_name


def _extract_td_label_and_comment(label_td: HtmlElement) -> tuple[str, str]:
    """Extract OTCS root field label text (outside tooltip <img>) and tooltip comment."""
    comment = ""
    for img in label_td.xpath(".//img"):
        tip = _clean_text(img.get("title") or img.get("alt"))
        if tip:
            comment = tip
            break
    # Collect text nodes directly inside td (or non-img descendants such as <label>/<span>)
    raw_text = _clean_text("".join(label_td.itertext())).rstrip(":").strip()
    return raw_text, comment


def _inspect_cell_controls(
    container: HtmlElement,
    *,
    label_override: str | None,
    comment: str,
    label_for_map: dict[str, str],
    is_set_field: bool = False,
    set_id: str | None = None,
    set_name: str | None = None,
    row_index: int | None = None,
) -> list[FormControlField]:
    """Discover and normalize all editable OTCS form fields inside one cell/container."""
    inputs = container.xpath(".//input")
    selects = container.xpath(".//select")
    textareas = container.xpath(".//textarea")

    inputs_by_name: dict[str, HtmlElement] = {}
    for inp in inputs:
        name = (inp.get("name") or "").strip()
        if name and name not in inputs_by_name:
            inputs_by_name[name] = inp
    selects_by_name: dict[str, HtmlElement] = {
        (sel.get("name") or "").strip(): sel
        for sel in selects
        if (sel.get("name") or "").strip()
    }

    claimed: set[str] = set()
    discovered: list[FormControlField] = []

    # 1. Date / DateTime widgets (_datepicker_<prefix>)
    for inp in inputs:
        name = (inp.get("name") or "").strip()
        if not name.startswith("_datepicker_"):
            continue
        prefix = name[len("_datepicker_") :]
        if not prefix or prefix in claimed:
            continue

        hidden_date_el = inputs_by_name.get(prefix)
        raw_oscript = (hidden_date_el.get("value") or "?") if hidden_date_el is not None else "?"
        has_time = f"{prefix}_hour" in selects_by_name
        ctl_names = [
            k
            for k in (
                prefix,
                f"{prefix}_dirtyFlag",
                name,
                f"{prefix}_hour",
                f"{prefix}_minute",
                f"{prefix}_ampm",
                f"{prefix}_second",
            )
            if k in inputs_by_name or k in selects_by_name
        ]
        claimed.update(ctl_names)
        field_name = _resolve_control_label(
            inp,
            fallback_name=prefix,
            td_label=label_override,
            label_for_map=label_for_map,
        )
        parsed_date = _parse_oscript_date_value(raw_oscript, has_time=has_time)
        if parsed_date is None:
            vis_val = (inp.get("value") or "").strip()
            if vis_val:
                try:
                    parsed_dt = datetime.strptime(vis_val, "%m/%d/%Y")
                    parsed_date = parsed_dt.strftime("%Y-%m-%d")
                except ValueError:
                    parsed_date = vis_val

        discovered.append(
            FormControlField(
                field_id=prefix,
                field_name=field_name,
                field_type="datetime" if has_time else "date",
                field_value=parsed_date,
                raw_value=raw_oscript,
                is_set_field=is_set_field,
                set_id=set_id,
                set_name=set_name,
                row_index=row_index,
                comment=comment,
                has_time=has_time,
                control_names=ctl_names,
            )
        )

    # 2. User widgets (<prefix>_ID + <prefix>_SavedName + <prefix>_Name)
    user_prefixes: list[str] = []
    for name in inputs_by_name:
        if name.endswith("_ID"):
            prefix = name[:-3]
            if prefix and (
                f"{prefix}_SavedName" in inputs_by_name or f"{prefix}_Name" in inputs_by_name
            ):
                user_prefixes.append(prefix)

    for prefix in user_prefixes:
        if prefix in claimed:
            continue
        ctl_names = [
            f"{prefix}{suf}"
            for suf in _USER_SUFFIX_SET
            if f"{prefix}{suf}" in inputs_by_name
        ]
        claimed.update(ctl_names)
        id_val = (inputs_by_name[f"{prefix}_ID"].get("value") or "").strip()
        saved_el = inputs_by_name.get(f"{prefix}_SavedName")
        name_el = inputs_by_name.get(f"{prefix}_Name")
        saved_val = (saved_el.get("value") or "").strip() if saved_el is not None else ""
        disp_val = (name_el.get("value") or "").strip() if name_el is not None else ""
        effective_name = disp_val or saved_val
        user_val: dict[str, str] | None = (
            {"id": id_val, "name": effective_name} if (id_val or effective_name) else None
        )
        primary = name_el if name_el is not None else inputs_by_name[f"{prefix}_ID"]
        field_name = _resolve_control_label(
            primary,
            fallback_name=prefix,
            td_label=label_override,
            label_for_map=label_for_map,
        )
        discovered.append(
            FormControlField(
                field_id=prefix,
                field_name=field_name,
                field_type="user",
                field_value=user_val,
                raw_value=id_val or effective_name,
                is_set_field=is_set_field,
                set_id=set_id,
                set_name=set_name,
                row_index=row_index,
                comment=comment,
                control_names=ctl_names,
            )
        )

    # 3. Textarea (MultiLine)
    for ta in textareas:
        name = (ta.get("name") or "").strip()
        if not name or name in claimed:
            continue
        claimed.add(name)
        raw_val = ta.text or ""
        field_name = _resolve_control_label(
            ta,
            fallback_name=name,
            td_label=label_override,
            label_for_map=label_for_map,
        )
        discovered.append(
            FormControlField(
                field_id=name,
                field_name=field_name,
                field_type="textarea",
                field_value=raw_val,
                raw_value=raw_val,
                is_set_field=is_set_field,
                set_id=set_id,
                set_name=set_name,
                row_index=row_index,
                comment=comment,
                control_names=[name],
            )
        )

    # 4. Non-date Select (Popup / Dropdown)
    for sel in selects:
        name = (sel.get("name") or "").strip()
        if not name or name in claimed or name.endswith(("_hour", "_minute", "_ampm")):
            continue
        claimed.add(name)
        opts: list[dict[str, Any]] = []
        selected_val: str | None = None
        for opt in sel.xpath(".//option"):
            ov = opt.get("value")
            val = ov if ov is not None else _clean_text(opt.text_content())
            lbl = _clean_text(opt.text_content())
            is_sel = "selected" in opt.attrib
            if is_sel and selected_val is None:
                selected_val = val
            opts.append({"value": val, "label": lbl, "selected": is_sel})
        if selected_val is None and opts:
            selected_val = opts[0]["value"]
        field_name = _resolve_control_label(
            sel,
            fallback_name=name,
            td_label=label_override,
            label_for_map=label_for_map,
        )
        discovered.append(
            FormControlField(
                field_id=name,
                field_name=field_name,
                field_type="select",
                field_value=selected_val,
                raw_value=selected_val or "",
                is_set_field=is_set_field,
                set_id=set_id,
                set_name=set_name,
                row_index=row_index,
                comment=comment,
                options=opts,
                control_names=[name],
            )
        )

    # 5. Radio groups
    radio_groups: dict[str, list[HtmlElement]] = {}
    for inp in inputs:
        name = (inp.get("name") or "").strip()
        if not name or name in claimed:
            continue
        if (inp.get("type") or "").strip().lower() == "radio":
            radio_groups.setdefault(name, []).append(inp)

    for name, group in radio_groups.items():
        claimed.add(name)
        opts = []
        selected_val = None
        for r in group:
            val = r.get("value") or ""
            is_sel = "checked" in r.attrib
            if is_sel:
                selected_val = val
            opts.append({"value": val, "label": val, "selected": is_sel})
        field_name = _resolve_control_label(
            group[0],
            fallback_name=name,
            td_label=label_override,
            label_for_map=label_for_map,
        )
        discovered.append(
            FormControlField(
                field_id=name,
                field_name=field_name,
                field_type="radio",
                field_value=selected_val,
                raw_value=selected_val or "",
                is_set_field=is_set_field,
                set_id=set_id,
                set_name=set_name,
                row_index=row_index,
                comment=comment,
                options=opts,
                control_names=[name],
            )
        )

    # 6. Checkboxes, Integer, Text, and generic fallback inputs
    for inp in inputs:
        name = (inp.get("name") or "").strip()
        if not name or name in claimed or name in _SYSTEM_KEY_SET:
            continue
        if name.startswith(_GENERIC_BUTTON_PREFIXES):
            continue
        inp_type = (inp.get("type") or "text").strip().lower()
        if inp_type in ("button", "submit", "reset", "image"):
            continue
        claimed.add(name)

        field_name = _resolve_control_label(
            inp,
            fallback_name=name,
            td_label=label_override,
            label_for_map=label_for_map,
        )

        if inp_type == "checkbox":
            chk_val = inp.get("value") or "1"
            is_checked = "checked" in inp.attrib
            discovered.append(
                FormControlField(
                    field_id=name,
                    field_name=field_name,
                    field_type="checkbox",
                    field_value=is_checked,
                    raw_value=chk_val if is_checked else "",
                    is_set_field=is_set_field,
                    set_id=set_id,
                    set_name=set_name,
                    row_index=row_index,
                    comment=comment,
                    checked_value=chk_val,
                    control_names=[name],
                )
            )
            continue

        raw_val = inp.get("value") or ""
        pattern = inp.get("pattern") or ""
        title_lower = (inp.get("title") or "").lower()
        is_integer = (
            inp_type == "number"
            or pattern == "[-+]?[0-9]*[.,]?[0-9]+"
            or "must be an integer" in title_lower
        )

        max_len_raw = (inp.get("maxlength") or "").strip()
        max_len = int(max_len_raw) if max_len_raw.isdigit() else None

        if is_integer:
            parsed_int: int | str | None
            if raw_val.strip() == "":
                parsed_int = None
            else:
                try:
                    parsed_int = int(raw_val.strip())
                except ValueError:
                    parsed_int = raw_val
            discovered.append(
                FormControlField(
                    field_id=name,
                    field_name=field_name,
                    field_type="integer",
                    field_value=parsed_int,
                    raw_value=raw_val,
                    is_set_field=is_set_field,
                    set_id=set_id,
                    set_name=set_name,
                    row_index=row_index,
                    comment=comment,
                    max_length=max_len,
                    control_names=[name],
                )
            )
        elif inp_type in ("text", "search", "email", "url", "tel"):
            discovered.append(
                FormControlField(
                    field_id=name,
                    field_name=field_name,
                    field_type="text",
                    field_value=raw_val,
                    raw_value=raw_val,
                    is_set_field=is_set_field,
                    set_id=set_id,
                    set_name=set_name,
                    row_index=row_index,
                    comment=comment,
                    max_length=max_len,
                    control_names=[name],
                )
            )
        else:
            discovered.append(
                FormControlField(
                    field_id=name,
                    field_name=field_name,
                    field_type="custom",
                    field_value=raw_val,
                    raw_value=raw_val,
                    is_set_field=is_set_field,
                    set_id=set_id,
                    set_name=set_name,
                    row_index=row_index,
                    comment=comment,
                    control_names=[name],
                )
            )

    return discovered


def _find_preceding_set_header(set_table: HtmlElement) -> tuple[str, str]:
    """Locate the enclosing Set banner (<td class='browseBoxHeader'>) preceding a Set table."""
    for ancestor_tr in reversed(set_table.xpath("./ancestor::tr")):
        prev_trs = ancestor_tr.xpath("./preceding-sibling::tr")
        for prev_tr in reversed(prev_trs):
            hdrs = prev_tr.xpath(".//td[contains(concat(' ', @class, ' '), ' browseBoxHeader ')]")
            if hdrs:
                hdr = hdrs[0]
                name = _clean_text("".join(hdr.itertext()))
                comment = ""
                for img in hdr.xpath(".//img"):
                    tip = _clean_text(img.get("title") or img.get("alt"))
                    if tip:
                        comment = tip
                        break
                if name:
                    return name, comment
            # Stop searching past another browseListHeader table
            if prev_tr.xpath(".//tr[contains(concat(' ', @class, ' '), ' browseListHeader ')]"):
                break
    return "", ""


def _parse_set_table(
    set_table: HtmlElement,
    *,
    fallback_index: int,
    label_for_map: dict[str, str],
) -> FormSetSchema:
    """Parse one Set table container (header, columns, rows, add/delete row hooks)."""
    set_name, set_comment = _find_preceding_set_header(set_table)

    header_row = set_table.xpath(
        "./tr[contains(concat(' ', @class, ' '), ' browseListHeader ')] "
        "| ./tbody/tr[contains(concat(' ', @class, ' '), ' browseListHeader ')]"
    )[0]
    col_names: list[str] = []
    for td in header_row.xpath("./td[contains(concat(' ', @class, ' '), ' browseListHeaderName ')]"):
        col_text = _clean_text("".join(td.itertext()))
        if col_text.lower() == "row":
            continue
        col_names.append(col_text)

    data_rows = set_table.xpath(
        "./tr[starts-with(@class, 'browseRow')] | ./tbody/tr[starts-with(@class, 'browseRow')]"
    )

    add_row_prefix: str | None = None
    add_row_next_index: str | None = None
    parsed_rows: list[FormSetRow] = []

    for row_pos, tr in enumerate(data_rows, start=1):
        del_arg: str | None = None
        for link in tr.xpath(".//a[@onclick or @onClick]"):
            onclick = link.get("onclick") or link.get("onClick") or ""
            m_add = _ADD_ROW_RE.search(onclick)
            if m_add:
                add_row_prefix = m_add.group(1)
                add_row_next_index = m_add.group(2)
            m_del = _DEL_ROW_RE.search(onclick)
            if m_del:
                del_arg = m_del.group(1)

        value_cells = tr.xpath(
            "./td[contains(concat(' ', @class, ' '), ' browseItemName ')]"
        )
        if not value_cells:
            value_cells = [
                td
                for td in tr.xpath("./td")
                if "adddeletebox" not in (td.get("class") or "").lower()
                and td.xpath(".//input | .//select | .//textarea")
            ]
        row_fields: list[FormControlField] = []
        for col_pos, td in enumerate(value_cells):
            col_label = col_names[col_pos] if col_pos < len(col_names) else None
            cell_fields = _inspect_cell_controls(
                td,
                label_override=col_label,
                comment="",
                label_for_map=label_for_map,
                is_set_field=True,
                set_id=None,
                set_name=set_name or None,
                row_index=row_pos,
            )
            row_fields.extend(cell_fields)

        parsed_rows.append(
            FormSetRow(
                row_index=row_pos,
                fields=row_fields,
                del_row_arg=del_arg,
            )
        )

    # Derive Set prefix (_1_1_4) from addRowSubmit or child field IDs (_1_1_4_1_5_1)
    set_id = add_row_prefix or ""
    if not set_id:
        for r in parsed_rows:
            for item in r.fields:
                m_pref = _SET_PREFIX_FROM_CHILD_RE.match(item.field_id)
                if m_pref:
                    set_id = m_pref.group(1)
                    break
            if set_id:
                break
    if not set_id:
        set_id = f"set_{fallback_index}"

    effective_set_name = set_name or set_id
    for r in parsed_rows:
        for item in r.fields:
            item.set_id = set_id
            item.set_name = effective_set_name

    return FormSetSchema(
        set_id=set_id,
        set_name=effective_set_name,
        comment=set_comment,
        column_names=col_names,
        rows=parsed_rows,
        add_row_prefix=add_row_prefix,
        add_row_next_index=add_row_next_index,
    )


def _collect_initial_form_items(form: HtmlElement) -> list[tuple[str, str]]:
    """Collect ordered initial form POST pairs matching browser Form.SubmitForm behavior."""
    items: list[tuple[str, str]] = []
    for el in form.xpath(".//input | .//select | .//textarea"):
        name = (el.get("name") or "").strip()
        if not name or name.startswith(_GENERIC_BUTTON_PREFIXES):
            continue
        if el.tag == "input":
            inp_type = (el.get("type") or "text").strip().lower()
            if inp_type in ("button", "submit", "reset", "image"):
                continue
            if inp_type == "checkbox":
                if "checked" in el.attrib:
                    items.append((name, el.get("value") or "1"))
                continue
            if inp_type == "radio":
                if "checked" in el.attrib:
                    items.append((name, el.get("value") or ""))
                continue
            items.append((name, el.get("value") or ""))
        elif el.tag == "textarea":
            items.append((name, el.text or ""))
        elif el.tag == "select":
            opts = el.xpath(".//option")
            sel_val = ""
            for opt in opts:
                if "selected" in opt.attrib:
                    ov = opt.get("value")
                    sel_val = ov if ov is not None else _clean_text(opt.text_content())
                    break
            else:
                if opts:
                    ov = opts[0].get("value")
                    sel_val = ov if ov is not None else _clean_text(opts[0].text_content())
            items.append((name, sel_val))
    return items


@audit_function(
    "Parser.parse_edit_form_page",
    params_extractor=html_input_meta,
    response_extractor=lambda res: {
        "form_id": res.form_id,
        "form_name": res.form_name,
        "parent_folder_id": res.parent_folder_id,
        "ll_seq": res.ll_seq,
        "root_field_count": len(res.root_fields),
        "set_count": len(res.sets),
        "secure_request_token": res.secure_request_token,
    },
)
def parse_edit_form_page(html_text: str) -> ParsedEditForm:
    """Parse OTCS EditForm HTML dynamically for any Form (root fields, Sets, values, tokens)."""
    doc = parse_html(html_text)
    raise_if_otcs_error_page(doc, step="edit_form")

    form = _locate_edit_form_element(doc)
    hidden = extract_hidden_inputs(form)
    system_inputs = {k: hidden.get(k, "") for k in SYSTEM_FORM_CONTROL_KEYS if k in hidden}

    token = (hidden.get("secureRequestToken") or "").strip() or (
        extract_secure_request_token(doc, preferred_forms=(form.get("name") or "myForm",)) or ""
    )
    if not token:
        raise FormParseError("EditForm did not contain a secureRequestToken.")
    system_inputs["secureRequestToken"] = token

    if "LL_FormData" not in hidden:
        raise FormParseError("EditForm did not contain hidden LL_FormData state.")

    ll_fv = _parse_ll_func_values(hidden.get("LL_FUNC_VALUES", ""))
    otvar_node = _extract_otvar_node(html_text)
    current_user = _extract_otvar_current_user(html_text)

    form_id = str(otvar_node.get("ID") or ll_fv.get("nodeID") or "").strip()
    form_name = _clean_text(str(otvar_node.get("name") or ""))
    if not form_name:
        title_txt = _clean_text("".join(doc.xpath("//title/text()")))
        if title_txt.lower().startswith("edit "):
            form_name = title_txt[5:].strip()
    parent_folder_id = str(otvar_node.get("parentID") or "").strip()
    if not parent_folder_id and ll_fv.get("nextUrl"):
        qs = parse_qs(urlsplit(ll_fv["nextUrl"]).query)
        parent_folder_id = (qs.get("objId") or qs.get("objid") or [""])[0].strip()

    ll_seq_raw = ll_fv.get("LL_Seq", "").strip()
    ll_seq = int(ll_seq_raw) if ll_seq_raw.isdigit() else None

    label_for_map = _extract_label_map(form)

    # Pass 1: Discover all Set tables in document order
    set_tables = form.xpath(
        ".//table[./tr[contains(concat(' ', @class, ' '), ' browseListHeader ')] "
        "or ./tbody/tr[contains(concat(' ', @class, ' '), ' browseListHeader ')]]"
    )
    sets: list[FormSetSchema] = []
    claimed_controls: set[str] = set(_SYSTEM_KEY_SET)
    set_table_set = set(set_tables)

    for idx, tbl in enumerate(set_tables, start=1):
        parsed_set = _parse_set_table(tbl, fallback_index=idx, label_for_map=label_for_map)
        sets.append(parsed_set)
        for row in parsed_set.rows:
            for item in row.fields:
                claimed_controls.update(item.control_names)
                claimed_controls.add(item.field_id)

    # Pass 2: Discover root fields inside standard label/value <tr> rows outside Set tables
    root_fields: list[FormControlField] = []
    for tr in form.xpath(".//tr[not(contains(@class, 'horizontalCellDivider'))]"):
        if any(anc in set_table_set for anc in tr.xpath("./ancestor::table")):
            continue
        lbl_tds = tr.xpath("./td[contains(concat(' ', @class, ' '), ' label ')]")
        if not lbl_tds:
            continue
        lbl_td = lbl_tds[0]
        following_tds = lbl_td.xpath("./following-sibling::td")
        if not following_tds:
            continue
        val_td = following_tds[0]
        td_label, comment = _extract_td_label_and_comment(lbl_td)
        if not val_td.xpath(".//input | .//select | .//textarea"):
            continue
        cell_fields = _inspect_cell_controls(
            val_td,
            label_override=td_label or None,
            comment=comment,
            label_for_map=label_for_map,
            is_set_field=False,
        )
        for item in cell_fields:
            if item.field_id in claimed_controls:
                continue
            claimed_controls.update(item.control_names)
            claimed_controls.add(item.field_id)
            root_fields.append(item)

    # Pass 3: Fallback for custom form templates where controls sit outside standard td.label rows
    for el in form.xpath(".//input | .//select | .//textarea"):
        name = (el.get("name") or "").strip()
        if not name or name in claimed_controls or name.startswith(_GENERIC_BUTTON_PREFIXES):
            continue
        if el.tag == "input" and (el.get("type") or "").strip().lower() in (
            "button",
            "submit",
            "reset",
            "image",
        ):
            continue
        # Wrap parent container of unclaimed element
        parent_el = el.getparent()
        if parent_el is None:
            continue
        extra_fields = _inspect_cell_controls(
            parent_el,
            label_override=None,
            comment="",
            label_for_map=label_for_map,
            is_set_field=False,
        )
        for item in extra_fields:
            if item.field_id in claimed_controls:
                continue
            claimed_controls.update(item.control_names)
            claimed_controls.add(item.field_id)
            root_fields.append(item)

    return ParsedEditForm(
        form_id=form_id,
        form_name=form_name,
        parent_folder_id=parent_folder_id,
        template_id=ll_fv.get("LL_TemplateID", ""),
        template_version=ll_fv.get("LL_TemplateVersion", ""),
        ll_seq=ll_seq,
        secure_request_token=token,
        action_url=(form.get("action") or "").strip() or "/otcs/cs.exe",
        system_inputs=system_inputs,
        initial_post_items=_collect_initial_form_items(form),
        root_fields=root_fields,
        sets=sets,
        current_user=current_user,
    )


def _extract_action_href_params(td_or_el: HtmlElement, action_name: str) -> dict[str, str]:
    """Parse query parameters from the first matching Edit/Delete <a> link inside an element."""
    target = action_name.lower()
    for link in td_or_el.xpath(".//a[@href]"):
        href = link.get("href") or ""
        if f"objaction={target}" in href.lower() or _clean_text(link.text_content()).lower() == target:
            qs = parse_qs(urlsplit(href).query, keep_blank_values=True)
            return {k: v[0] for k, v in qs.items() if v}
    return {}


def _parse_list_data_section_cards(
    table: HtmlElement,
) -> tuple[list[str], list[str], list[ListDataRecord]]:
    """Parse OTCS section-card ListData layout (00_015: Record N:, Set:, Row M:)."""
    records: list[ListDataRecord] = []
    main_columns: list[str] = []
    set_names: list[str] = []

    current_record: ListDataRecord | None = None
    current_set: str | None = None
    current_set_row: dict[str, str] | None = None

    rows = table.xpath("./tr | ./tbody/tr")
    for tr in rows:
        tds = tr.xpath("./td")
        if not tds:
            continue

        sec_tds = tr.xpath("./td[contains(concat(' ', @class, ' '), ' listdatasectionlabel ')]")
        if sec_tds:
            sec_td = sec_tds[0]
            txt = _clean_text(sec_td.text_content())
            m_rec = _RECORD_HEADER_RE.search(txt)
            edit_qs = _extract_action_href_params(sec_td, "EditForm")
            del_qs = _extract_action_href_params(sec_td, "DeleteStored")
            rec_num = int(m_rec.group(1)) if m_rec else len(records) + 1
            ll_seq_raw = edit_qs.get("LL_seq") or del_qs.get("LL_Seq") or str(rec_num)
            prev_raw = edit_qs.get("LL_seqprev", "")
            next_raw = edit_qs.get("LL_seqnext", "")
            current_record = ListDataRecord(
                record_number=rec_num,
                ll_seq=int(ll_seq_raw) if ll_seq_raw.isdigit() else rec_num,
                ll_seq_prev=int(prev_raw) if prev_raw.isdigit() else None,
                ll_seq_next=int(next_raw) if next_raw.isdigit() else None,
                delete_seq=del_qs.get("LL_Seq"),
            )
            records.append(current_record)
            current_set = None
            current_set_row = None
            continue

        if current_record is None:
            continue

        if len(tds) == 1:
            td_classes = {c.lower() for c in (tds[0].get("class") or "").split()}
            if "label" in td_classes:
                txt = _clean_text(tds[0].text_content())
                if txt.lower().startswith("set:"):
                    set_name = txt[4:].strip()
                    current_set = set_name
                    current_set_row = None
                    if set_name and set_name not in set_names:
                        set_names.append(set_name)
                    current_record.sets.setdefault(set_name, [])
                    continue
                if _ROW_MARKER_RE.match(txt) and current_set:
                    current_set_row = {}
                    current_record.sets.setdefault(current_set, []).append(current_set_row)
                    continue

        val_tds = tr.xpath("./td[contains(concat(' ', @class, ' '), ' valueStatic ')]")
        lbl_tds = tr.xpath("./td[contains(concat(' ', @class, ' '), ' label ')]")
        if lbl_tds and val_tds:
            lbl_td = lbl_tds[0]
            val_td = val_tds[0]
            labels_el = lbl_td.xpath(".//label")
            col_name = (
                _clean_text(labels_el[0].text_content())
                if labels_el
                else _clean_text(lbl_td.text_content())
            )
            if not col_name:
                col_name = (val_td.get("id") or "").strip()
            val_text = _clean_text(val_td.text_content())

            if current_set is None:
                current_record.main_fields[col_name] = val_text
                if col_name and col_name not in main_columns:
                    main_columns.append(col_name)
            else:
                if current_set_row is None:
                    current_set_row = {}
                    current_record.sets.setdefault(current_set, []).append(current_set_row)
                current_set_row[col_name] = val_text

    return main_columns, set_names, records


def _parse_list_data_tabular(
    table: HtmlElement,
) -> tuple[list[str], list[ListDataRecord]]:
    """Parse OTCS horizontal tabular ListData layout (Form_ListData.html, forms without Sets)."""
    header_tr = table.xpath(
        "./tr[contains(concat(' ', @class, ' '), ' browseListHeader ')] "
        "| ./tbody/tr[contains(concat(' ', @class, ' '), ' browseListHeader ')]"
    )[0]
    header_cells = header_tr.xpath("./td | ./th")

    active_columns: list[tuple[int, str]] = []
    main_columns: list[str] = []
    edit_idx: int | None = None
    delete_idx: int | None = None

    for idx, cell in enumerate(header_cells):
        cls = (cell.get("class") or "").lower()
        if "celldivider" in cls:
            continue
        col_name = _clean_text(cell.text_content())
        if not col_name:
            continue
        lower_name = col_name.lower()
        if lower_name == "edit":
            edit_idx = idx
            continue
        if lower_name == "delete":
            delete_idx = idx
            continue
        active_columns.append((idx, col_name))
        main_columns.append(col_name)

    data_rows = table.xpath(
        "./tr[starts-with(@class, 'browseRow')] | ./tbody/tr[starts-with(@class, 'browseRow')]"
    )
    records: list[ListDataRecord] = []
    for rec_num, tr in enumerate(data_rows, start=1):
        cells = tr.xpath("./td")
        edit_qs = (
            _extract_action_href_params(cells[edit_idx], "EditForm")
            if edit_idx is not None and edit_idx < len(cells)
            else _extract_action_href_params(tr, "EditForm")
        )
        del_qs = (
            _extract_action_href_params(cells[delete_idx], "DeleteStored")
            if delete_idx is not None and delete_idx < len(cells)
            else _extract_action_href_params(tr, "DeleteStored")
        )
        ll_seq_raw = edit_qs.get("LL_seq") or del_qs.get("LL_Seq") or str(rec_num)
        prev_raw = edit_qs.get("LL_seqprev", "")
        next_raw = edit_qs.get("LL_seqnext", "")

        fields_dict: dict[str, str] = {}
        for idx, col_name in active_columns:
            if idx < len(cells):
                fields_dict[col_name] = _clean_text(cells[idx].text_content())
            else:
                fields_dict[col_name] = ""

        records.append(
            ListDataRecord(
                record_number=rec_num,
                ll_seq=int(ll_seq_raw) if ll_seq_raw.isdigit() else rec_num,
                ll_seq_prev=int(prev_raw) if prev_raw.isdigit() else None,
                ll_seq_next=int(next_raw) if next_raw.isdigit() else None,
                delete_seq=del_qs.get("LL_Seq"),
                main_fields=fields_dict,
            )
        )

    return main_columns, records


@audit_function(
    "Parser.parse_list_data_page",
    params_extractor=html_input_meta,
    response_extractor=lambda res: {
        "form_id": res.form_id,
        "form_name": res.form_name,
        "layout_type": res.layout_type,
        "total_records": len(res.records),
        "max_seq": res.max_seq,
    },
)
def parse_list_data_page(html_text: str) -> ParsedListData:
    """Parse OTCS ListData HTML dynamically across tabular (no-Set) & section-card (with-Set) forms."""
    doc = parse_html(html_text)
    raise_if_otcs_error_page(doc, step="list_data")

    otvar_node = _extract_otvar_node(html_text)
    form_id = str(otvar_node.get("ID") or "").strip()
    form_name = _clean_text(str(otvar_node.get("name") or ""))
    if not form_name:
        title_txt = _clean_text("".join(doc.xpath("//title/text()")))
        marker = "list data for form"
        if title_txt.lower().startswith(marker):
            form_name = title_txt[len(marker) :].strip()
    parent_folder_id = str(otvar_node.get("parentID") or "").strip()

    token = extract_secure_request_token(doc)
    list_form = find_form(doc, "ListDataActions")

    export_data_url: str | None = None
    if list_form is not None:
        for btn in list_form.xpath(".//input[contains(@onclick, 'DumpData') or contains(@onClick, 'DumpData')]"):
            onclick = btn.get("onclick") or btn.get("onClick") or ""
            m_url = re.search(r"openURL\(\s*'([^']+)'", onclick)
            if m_url:
                export_data_url = m_url.group(1).replace("\\x2f", "/").replace("\\x3f", "?").replace("\\x3d", "=").replace("\\x26", "&").replace("\\x2e", ".")
                break

    if list_form is None:
        return ParsedListData(
            form_id=form_id,
            form_name=form_name,
            parent_folder_id=parent_folder_id,
            layout_type="empty",
            main_columns=[],
            set_names=[],
            records=[],
            max_seq=0,
            export_data_url=export_data_url,
            secure_request_token=token,
        )

    section_tables = list_form.xpath(
        ".//table[.//td[contains(concat(' ', @class, ' '), ' listdatasectionlabel ')]]"
    )
    if section_tables:
        # Take the innermost table containing listdatasectionlabel direct rows
        target_tbl = section_tables[-1]
        main_columns, set_names, records = _parse_list_data_section_cards(target_tbl)
        layout_type = "section_cards"
    else:
        tabular_tables = list_form.xpath(
            ".//table[./tr[contains(concat(' ', @class, ' '), ' browseListHeader ')] "
            "| ./tbody/tr[contains(concat(' ', @class, ' '), ' browseListHeader ')]]"
        )
        if tabular_tables:
            main_columns, records = _parse_list_data_tabular(tabular_tables[-1])
            set_names = []
            layout_type = "tabular"
        else:
            main_columns, set_names, records = [], [], []
            layout_type = "empty"

    if not form_id:
        for link in list_form.xpath(".//a[@href]"):
            qs = parse_qs(urlsplit(link.get("href") or "").query)
            candidate_id = (qs.get("objId") or qs.get("objid") or [""])[0].strip()
            if candidate_id:
                form_id = candidate_id
                break

    max_seq = max((r.ll_seq for r in records if r.ll_seq is not None), default=0)
    return ParsedListData(
        form_id=form_id,
        form_name=form_name,
        parent_folder_id=parent_folder_id,
        layout_type=layout_type,
        main_columns=main_columns,
        set_names=set_names,
        records=records,
        max_seq=max_seq,
        export_data_url=export_data_url,
        secure_request_token=token,
    )


@audit_function(
    "Parser.parse_form_submit_response",
    params_extractor=html_input_meta,
    response_extractor=lambda res: {
        "redirect_title": res.redirect_title,
        "redirect_action": res.redirect_action,
        "secure_request_token": res.secure_request_token,
    },
)
def parse_form_submit_response(html_text: str) -> FormSubmitResponse:
    """Validate OTCS response after POST func=form.dispatch (00_014)."""
    doc = parse_html(html_text)
    raise_if_otcs_error_page(doc, step="submit_form_data")

    # If OTCS stayed on EditForm without advancing, inspect for inline validation messages
    if find_form(doc, "myForm") is not None and not find_form(doc, "BrowseViewFrm"):
        err_text = extract_error_summary(doc)
        raise FormParseError(
            f"OTCS remained on EditForm instead of saving record: {err_text}"
        )

    title = _clean_text("".join(doc.xpath("//title/text()")))
    m_action = re.search(r"var\s+reqAction\s*=\s*['\"]([^'\"]+)['\"]", html_text, re.IGNORECASE)
    redirect_action = m_action.group(1) if m_action else "browse"
    token = extract_secure_request_token(doc)

    return FormSubmitResponse(
        redirect_title=title,
        redirect_action=redirect_action,
        secure_request_token=token,
    )


def _coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on", "y"):
        return True
    if text in ("0", "false", "no", "off", "n", ""):
        return False
    raise ConfigValidationError(f"Invalid boolean value for checkbox field: {value!r}")


def _resolve_select_or_radio(item: FormControlField, raw_value: Any) -> str:
    if raw_value is None:
        return ""
    target = str(raw_value).strip()
    for opt in item.options:
        if opt["value"] == target or opt["label"].lower() == target.lower():
            return str(opt["value"])
    available = ", ".join(f"{o['value']!r}" for o in item.options)
    raise ConfigValidationError(
        f"Invalid option {raw_value!r} for field '{item.field_name}'. Available: {available}"
    )


def _coerce_user_parts(
    item: FormControlField,
    raw_value: Any,
    *,
    preserve_existing_pair: bool = False,
) -> tuple[str, str]:
    """Resolve user field input into (user_id, display_name) strings for OTCS _ID/_SavedName/_Name."""
    if raw_value is None or raw_value == "":
        return "", ""

    if isinstance(raw_value, dict):
        uid = raw_value.get("id")
        if uid is None:
            uid = raw_value.get("user_id")
        if uid is None:
            uid = raw_value.get("ID")
        uname = raw_value.get("name")
        if uname is None:
            uname = raw_value.get("user_name")
        if uname is None:
            uname = raw_value.get("SavedName")
        if uname is None:
            uname = raw_value.get("login")
        uid_s = str(uid).strip() if uid is not None else ""
        uname_s = str(uname).strip() if uname is not None else ""
        if not uid_s and not uname_s:
            return "", ""
        if not uid_s or not uname_s:
            raise ConfigValidationError(
                f"User field '{item.field_name}' dict must provide both 'id' and 'name' (got {raw_value!r})."
            )
        return uid_s, uname_s

    scalar = str(raw_value).strip()
    if preserve_existing_pair and isinstance(item.field_value, dict):
        existing_id = str(item.field_value.get("id", "")).strip()
        existing_name = str(item.field_value.get("name", "")).strip()
        if scalar == existing_id or scalar.lower() == existing_name.lower():
            return existing_id, existing_name

    if scalar.isdigit():
        return scalar, ""

    raise ConfigValidationError(
        f"User field '{item.field_name}' requires {{\"id\": \"<user_id>\", \"name\": \"<username>\"}} "
        f"(or numeric user ID); got {raw_value!r}."
    )


def _apply_field_value_to_map(
    post_map: dict[str, str],
    removed_keys: set[str],
    item: FormControlField,
    value: Any,
    *,
    preserve_existing_user_pair: bool = False,
) -> None:
    """Apply a user-supplied scalar/dict value onto OTCS form control keys for one FormControlField."""
    ftype = item.field_type
    if ftype in ("date", "datetime"):
        has_time_inputs = any(k.endswith("_second") for k in item.control_names)
        parts = format_date_parts(
            value,
            field_name=item.field_name,
            prefix=item.field_id,
            has_time=item.has_time,
            has_time_inputs=has_time_inputs,
        )
        for k, v in parts.items():
            post_map[k] = v
            removed_keys.discard(k)
        return

    if ftype == "user":
        uid, uname = _coerce_user_parts(
            item,
            value,
            preserve_existing_pair=preserve_existing_user_pair,
        )
        post_map[f"{item.field_id}_ID"] = uid
        post_map[f"{item.field_id}_SavedName"] = uname
        post_map[f"{item.field_id}_Name"] = uname
        for suf in _USER_SUFFIX_SET:
            removed_keys.discard(f"{item.field_id}{suf}")
        return

    if ftype == "checkbox":
        if _coerce_bool(value):
            post_map[item.field_id] = item.checked_value
            removed_keys.discard(item.field_id)
        else:
            post_map.pop(item.field_id, None)
            removed_keys.add(item.field_id)
        return

    if ftype == "integer":
        if value is None or str(value).strip() == "":
            post_map[item.field_id] = ""
        else:
            try:
                if isinstance(value, bool):
                    raise ValueError("bool is not integer")
                int_val = int(value) if isinstance(value, int) else int(str(value).strip())
            except ValueError as exc:
                raise ConfigValidationError(
                    f"Field '{item.field_name}' requires an integer value; got {value!r}."
                ) from exc
            post_map[item.field_id] = str(int_val)
        removed_keys.discard(item.field_id)
        return

    if ftype in ("select", "radio"):
        post_map[item.field_id] = _resolve_select_or_radio(item, value)
        removed_keys.discard(item.field_id)
        return

    # text / textarea / custom
    post_map[item.field_id] = "" if value is None else str(value)
    removed_keys.discard(item.field_id)


def _match_field(
    candidates: list[FormControlField],
    key: str,
) -> FormControlField | None:
    """Resolve a caller key by exact field_id, exact field_name, or unique case-insensitive name."""
    for c in candidates:
        if c.field_id == key:
            return c
    for c in candidates:
        if c.field_name == key:
            return c
    lowered = key.strip().lower()
    ci_matches = [c for c in candidates if c.field_name.lower() == lowered]
    if len(ci_matches) == 1:
        return ci_matches[0]
    return None


def _match_set(sets: list[FormSetSchema], key: str) -> FormSetSchema | None:
    for s in sets:
        if s.set_id == key or s.set_name == key:
            return s
    lowered = key.strip().lower()
    ci = [s for s in sets if s.set_name.lower() == lowered]
    return ci[0] if len(ci) == 1 else None


def split_fields_and_sets(
    parsed_form: ParsedEditForm,
    *,
    fields_data: dict[str, Any] | None = None,
    sets_data: dict[str, list[dict[str, Any]]] | None = None,
) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
    """Separate inline Set arrays supplied under fields_data cleanly from scalar root fields."""
    root_out: dict[str, Any] = {}
    sets_out: dict[str, list[dict[str, Any]]] = {
        k: list(v) for k, v in (sets_data or {}).items()
    }
    if fields_data:
        for raw_key, raw_val in fields_data.items():
            if isinstance(raw_val, list):
                matched_set = _match_set(parsed_form.sets, raw_key)
                if matched_set is not None:
                    sets_out.setdefault(matched_set.set_name, list(raw_val))
                    continue
            root_out[raw_key] = raw_val
    return root_out, sets_out


def build_form_dispatch_payload(
    parsed_form: ParsedEditForm,
    *,
    fields_data: dict[str, Any] | None = None,
    sets_data: dict[str, list[dict[str, Any]]] | None = None,
    preserve_existing_user_pair: bool = False,
) -> list[tuple[str, str]]:
    """Build ordered FormData POST tuples targeting func=form.dispatch for any ParsedEditForm."""
    post_map: dict[str, str] = {}
    ordered_keys: list[str] = []
    for k, v in parsed_form.initial_post_items:
        if k not in post_map:
            ordered_keys.append(k)
        post_map[k] = v

    # Ensure required system hidden controls remain intact
    for sys_k, sys_v in parsed_form.system_inputs.items():
        if sys_k not in post_map:
            ordered_keys.append(sys_k)
        post_map[sys_k] = sys_v
    post_map["func"] = "form.dispatch"

    removed_keys: set[str] = set()
    all_fields_flat = parsed_form.all_fields
    norm_fields, norm_sets = split_fields_and_sets(
        parsed_form,
        fields_data=fields_data,
        sets_data=sets_data,
    )

    for raw_key, raw_val in norm_fields.items():
        target = _match_field(parsed_form.root_fields, raw_key)
        if target is None:
            # Also allow direct raw field_id targeting a Set child cell if caller passed e.g. _1_1_4_1_5_1
            target = _match_field(all_fields_flat, raw_key)
        if target is None:
            available = [f"{f.field_name} ({f.field_id})" for f in parsed_form.root_fields]
            raise ConfigValidationError(
                f"Unknown field {raw_key!r} for form '{parsed_form.form_name}' "
                f"(id={parsed_form.form_id}). Available root fields: {available}"
            )
        _apply_field_value_to_map(
            post_map,
            removed_keys,
            target,
            raw_val,
            preserve_existing_user_pair=preserve_existing_user_pair,
        )

    for set_key, row_list in norm_sets.items():
        target_set = _match_set(parsed_form.sets, set_key)
        if target_set is None:
            available_sets = [f"{s.set_name} ({s.set_id})" for s in parsed_form.sets]
            raise ConfigValidationError(
                f"Unknown set {set_key!r} for form '{parsed_form.form_name}' "
                f"(id={parsed_form.form_id}). Available sets: {available_sets}"
            )
        if len(row_list) > len(target_set.rows):
            raise ConfigValidationError(
                f"Set '{target_set.set_name}' has {len(row_list)} row(s) in payload, "
                f"but EditForm currently only renders {len(target_set.rows)} row(s)."
            )
        for row_idx_zero, row_payload in enumerate(row_list):
            form_row = target_set.rows[row_idx_zero]
            for col_key, col_val in row_payload.items():
                col_target = _match_field(form_row.fields, col_key)
                if col_target is None:
                    available_cols = [f"{c.field_name} ({c.field_id})" for c in form_row.fields]
                    raise ConfigValidationError(
                        f"Unknown column {col_key!r} in set '{target_set.set_name}' "
                        f"(row {row_idx_zero + 1}). Available columns: {available_cols}"
                    )
                _apply_field_value_to_map(
                    post_map,
                    removed_keys,
                    col_target,
                    col_val,
                    preserve_existing_user_pair=preserve_existing_user_pair,
                )

    # Preserve document order first, then append any newly added keys (e.g., previously unchecked checkboxes)
    final_items: list[tuple[str, str]] = []
    emitted: set[str] = set()
    for k in ordered_keys:
        if k in removed_keys or k not in post_map or k in emitted:
            continue
        final_items.append((k, post_map[k]))
        emitted.add(k)
    for k, v in post_map.items():
        if k in removed_keys or k in emitted:
            continue
        final_items.append((k, v))
        emitted.add(k)
    return final_items


def build_attr_value_add_payload(
    parsed_form: ParsedEditForm,
    *,
    set_schema: FormSetSchema,
    next_url: str,
) -> list[tuple[str, str]]:
    """Build multipart FormData payload triggering func=form.AttrValueAdd for a Set."""
    if not set_schema.add_row_prefix or not set_schema.add_row_next_index:
        raise ConfigValidationError(
            f"Set '{set_schema.set_name}' does not support adding rows (fixed or at maximum rows)."
        )
    items = build_form_dispatch_payload(parsed_form)
    overrides = {
        "func": "form.AttrValueAdd",
        "LL_AttrFieldName": set_schema.add_row_prefix,
        "LL_AttrFieldIndex": set_schema.add_row_next_index,
        "LL_NextURL": next_url,
    }
    updated: list[tuple[str, str]] = []
    seen: set[str] = set()
    for k, v in items:
        seen.add(k)
        updated.append((k, overrides.get(k, v)))
    for k, v in overrides.items():
        if k not in seen:
            updated.append((k, v))
    return updated


def build_attr_value_delete_payload(
    parsed_form: ParsedEditForm,
    *,
    del_row_arg: str,
    next_url: str,
) -> list[tuple[str, str]]:
    """Build multipart FormData payload triggering func=form.AttrValueDelete for a Set row."""
    items = build_form_dispatch_payload(parsed_form)
    overrides = {
        "func": "form.AttrValueDelete",
        "LL_AttrFieldName": del_row_arg,
        "LL_NextURL": next_url,
    }
    updated: list[tuple[str, str]] = []
    seen: set[str] = set()
    for k, v in items:
        seen.add(k)
        updated.append((k, overrides.get(k, v)))
    for k, v in overrides.items():
        if k not in seen:
            updated.append((k, v))
    return updated


def _sample_value_for_field(item: FormControlField) -> Any:
    if item.field_type == "checkbox":
        return False
    if item.field_type == "user":
        return {"id": "1000", "name": "Admin"}
    if item.field_type == "datetime":
        return "2026-12-17T08:00:00"
    if item.field_type == "date":
        return "2026-12-17"
    if item.field_type == "integer":
        return 0
    if item.field_type in ("select", "radio") and item.options:
        return item.options[0]["value"]
    return ""


def build_sample_submit_payload(parsed_form: ParsedEditForm) -> dict[str, Any]:
    """Generate a dynamic Endpoint 3 sample submission skeleton matching this Form's fields."""
    sample_fields: dict[str, Any] = {
        item.field_name: _sample_value_for_field(item)
        for item in parsed_form.root_fields
    }

    sample_sets: dict[str, list[dict[str, Any]]] = {}
    for s in parsed_form.sets:
        if s.rows:
            sample_sets[s.set_name] = [
                {col.field_name: _sample_value_for_field(col) for col in s.rows[0].fields}
            ]

    payload: dict[str, Any] = {
        "form_id": parsed_form.form_id,
        "ll_seq": None,
        "fields": sample_fields,
    }
    if sample_sets:
        payload["sets"] = sample_sets
    return payload
