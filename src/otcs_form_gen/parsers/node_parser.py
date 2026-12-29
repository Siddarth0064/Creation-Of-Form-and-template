"""Parsers for OTCS REST v2 node operations (00_016 folder, 00_017 copy, 00_018 config document)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from typing import Any

from otcs_form_gen.audit import audit_function
from otcs_form_gen.client.exceptions import AuthError, FormParseError, OtcsServerError, TemplateNotFoundError


@dataclass(slots=True)
class V2NodeResponse:
    """Normalized node metadata returned by POST /otcs/cs.exe/api/v2/nodes."""

    node_id: str
    name: str
    parent_id: str
    node_type: int | None
    type_name: str
    mime_type: str | None
    size: int | None
    raw_properties: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        """Serialize node response cleanly for pipeline step outputs."""
        return asdict(self)


def is_duplicate_node_error(exc: Exception) -> bool:
    """Return True if an OtcsServerError indicates a duplicate node name in the target parent."""
    if not isinstance(exc, OtcsServerError):
        return False
    msg = str(exc).lower()
    return (
        "already exists" in msg
        or "same name" in msg
        or "duplicate name" in msg
        or "name already" in msg
    )


def _extract_error_message(data: Any, fallback: str) -> str:
    if isinstance(data, dict):
        for key in ("error", "errMsg", "errorDetail", "message"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        err_dict = data.get("errorDetails")
        if isinstance(err_dict, dict):
            for key in ("message", "error"):
                val = err_dict.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
    return fallback[:300]


def _decode_v2_json(
    json_text: str,
    *,
    status_code: int,
    step: str,
) -> dict[str, Any]:
    """Decode REST v2 JSON and map HTTP 401/404/4xx/5xx or error envelopes consistently."""
    try:
        data = json.loads(json_text) if json_text and json_text.strip() else {}
    except ValueError as exc:
        if status_code >= 400:
            raise OtcsServerError(
                f"OTCS REST v2 {step} failed (HTTP {status_code}): {json_text[:300]}",
                step=step,
                status_code=status_code,
            ) from exc
        raise FormParseError(
            f"OTCS REST v2 {step} returned non-JSON response: {json_text[:300]}"
        ) from exc

    if status_code == 401:
        raise AuthError(
            f"OTCS REST v2 rejected OTCSTicket during '{step}' (HTTP 401: "
            f"{_extract_error_message(data, json_text)})."
        )
    if status_code == 404:
        raise TemplateNotFoundError(
            f"Target OTCS resource was not found during '{step}' (HTTP 404: "
            f"{_extract_error_message(data, json_text)})."
        )
    if status_code >= 400:
        raise OtcsServerError(
            f"OTCS REST v2 '{step}' failed (HTTP {status_code}): "
            f"{_extract_error_message(data, json_text)}",
            step=step,
            status_code=status_code,
        )
    if not isinstance(data, dict):
        raise FormParseError(
            f"Expected JSON object from OTCS REST v2 '{step}', got {type(data).__name__}."
        )
    if data.get("error"):
        raise OtcsServerError(
            f"OTCS REST v2 '{step}' returned error: {_extract_error_message(data, json_text)}",
            step=step,
            status_code=status_code,
        )
    return data


def _extract_properties_dict(entry: Any) -> dict[str, Any] | None:
    """Support OTCS REST v2 envelopes ({results.data.properties}, {data.properties}, or flat dict)."""
    if not isinstance(entry, dict):
        return None
    if isinstance(entry.get("results"), dict):
        res = entry["results"]
        if isinstance(res.get("data"), dict) and isinstance(res["data"].get("properties"), dict):
            return res["data"]["properties"]
        if isinstance(res.get("properties"), dict):
            return res["properties"]
    if isinstance(entry.get("data"), dict) and isinstance(entry["data"].get("properties"), dict):
        return entry["data"]["properties"]
    if isinstance(entry.get("properties"), dict):
        return entry["properties"]
    if "id" in entry:
        return entry
    return None


def _coerce_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


@audit_function(
    "Parser.parse_v2_node_response",
    params_extractor=lambda json_text, *, status_code=200, step="v2_nodes": {
        "status_code": status_code,
        "step": step,
        "json_bytes": len(json_text or ""),
    },
    response_extractor=lambda res: res,
)
def parse_v2_node_response(
    json_text: str,
    *,
    status_code: int = 200,
    step: str = "v2_nodes",
) -> V2NodeResponse:
    """Parse POST /otcs/cs.exe/api/v2/nodes JSON across folder, copy, and document responses."""
    data = _decode_v2_json(json_text, status_code=status_code, step=step)
    props = _extract_properties_dict(data)
    if not props or props.get("id") is None:
        raise FormParseError(
            f"OTCS REST v2 '{step}' response did not contain node properties.id: {data!r}"
        )

    return V2NodeResponse(
        node_id=str(props["id"]).strip(),
        name=str(props.get("name") or "").strip(),
        parent_id="" if props.get("parent_id") is None else str(props.get("parent_id")).strip(),
        node_type=_coerce_int(props.get("type")),
        type_name=str(props.get("type_name") or "").strip(),
        mime_type=props.get("mime_type") if isinstance(props.get("mime_type"), str) else None,
        size=_coerce_int(props.get("size")),
        raw_properties=dict(props),
    )


@audit_function(
    "Parser.parse_v2_node_children_find_id",
    params_extractor=lambda json_text, *, target_name, expected_type=None, status_code=200: {
        "target_name": target_name,
        "expected_type": expected_type,
        "status_code": status_code,
        "json_bytes": len(json_text or ""),
    },
    response_extractor=lambda res: {"found_node_id": res},
)
def parse_v2_node_children_find_id(
    json_text: str,
    *,
    target_name: str,
    expected_type: int | None = None,
    status_code: int = 200,
) -> str | None:
    """Find matching child node ID by exact name (and optional OTCS type) from /api/v2/nodes/{id}/nodes."""
    data = _decode_v2_json(json_text, status_code=status_code, step="v2_list_children")
    items = data.get("results")
    if not isinstance(items, list):
        return None
    cleaned_target = target_name.strip()
    for item in items:
        props = _extract_properties_dict(item)
        if not props or props.get("id") is None:
            continue
        item_name = str(props.get("name") or "").strip()
        if item_name != cleaned_target:
            continue
        if expected_type is not None and _coerce_int(props.get("type")) != expected_type:
            continue
        return str(props["id"]).strip()
    return None


@audit_function(
    "Parser.parse_validate_node_names_response",
    params_extractor=lambda json_text, *, status_code=200, step="10_validate_folder_name": {
        "status_code": status_code,
        "step": step,
        "json_bytes": len(json_text or ""),
    },
    response_extractor=lambda res: {"match_count": len(res), "matches": res},
)
def parse_validate_node_names_response(
    json_text: str,
    *,
    status_code: int = 200,
    step: str = "10_validate_folder_name",
) -> list[dict[str, str]]:
    """Parse POST /api/v1/validation/nodes/names response returning matched node dicts."""
    data = _decode_v2_json(json_text, status_code=status_code, step=step)
    raw_results = data.get("results")
    if raw_results is None:
        raise FormParseError(
            f"OTCS REST '{step}' response did not contain 'results': {data!r}"
        )
    if not isinstance(raw_results, list):
        raise FormParseError(
            f"OTCS REST '{step}' expected list for 'results', got {type(raw_results).__name__}."
        )
    matches: list[dict[str, str]] = []
    for entry in raw_results:
        if not isinstance(entry, dict):
            continue
        matches.append(
            {
                "id": "" if entry.get("id") is None else str(entry["id"]).strip(),
                "name": str(entry.get("name") or "").strip(),
            }
        )
    return matches


@audit_function(
    "Parser.parse_verify_table_name_response",
    params_extractor=lambda json_text, *, status_code=200, step="10_2_verify_table_name": {
        "status_code": status_code,
        "step": step,
        "json_bytes": len(json_text or ""),
    },
    response_extractor=lambda res: {"istablepresent": res},
)
def parse_verify_table_name_response(
    json_text: str,
    *,
    status_code: int = 200,
    step: str = "10_2_verify_table_name",
) -> bool:
    """Parse POST /api/v1/nodes/{wr_id}/output WebReport response and return istablepresent."""
    outer = _decode_v2_json(json_text, status_code=status_code, step=step)
    raw_data = outer.get("data")
    if raw_data is None:
        raise FormParseError(
            f"OTCS WebReport '{step}' response did not contain 'data': {outer!r}"
        )
    rows: Any = raw_data
    if isinstance(raw_data, str):
        try:
            rows = json.loads(raw_data)
        except ValueError as exc:
            raise FormParseError(
                f"OTCS WebReport '{step}' returned invalid JSON in 'data': {raw_data[:300]}"
            ) from exc
    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list) or not rows:
        raise FormParseError(
            f"OTCS WebReport '{step}' 'data' did not contain result rows: {rows!r}"
        )
    first = rows[0]
    if not isinstance(first, dict):
        raise FormParseError(
            f"OTCS WebReport '{step}' first row is not an object: {first!r}"
        )
    val: Any = None
    found_key = False
    for k, v in first.items():
        if str(k).strip().lower() == "istablepresent":
            val = v
            found_key = True
            break
    if not found_key:
        raise FormParseError(
            f"OTCS WebReport '{step}' row did not include 'istablepresent': {first!r}"
        )
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return val != 0
    return str(val).strip().lower() in ("true", "1", "yes", "y")
