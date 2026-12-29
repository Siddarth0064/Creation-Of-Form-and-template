"""Pharmaceutical-grade single-file execution audit trail (GxP / ALCOA+).

Captures end-to-end execution metadata, timestamps (UTC & local ISO-8601),
qualified function names, redacted input parameters, sanitized responses,
per-step timings, execution summary table, and a verifiable SHA-256 footer.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, fields, is_dataclass
from datetime import datetime, timezone
from functools import wraps
import hashlib
import hmac
import inspect
import json
import os
from pathlib import Path
import platform
import re
import secrets
import socket
import threading
import time
import traceback
from typing import Any, TypeVar
import uuid

from pydantic import BaseModel, SecretStr

from otcs_form_gen import __version__

F = TypeVar("F", bound=Callable[..., Any])

_ACTIVE_AUDIT_LOGGER: ContextVar[AuditLogger | None] = ContextVar(
    "otcs_form_gen_audit_logger",
    default=None,
)

_PASSWORD_KEYS = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "secret",
        "client_secret",
        "api_key",
        "apikey",
        "otcs_password",
    }
)

_TOKEN_KEYS = frozenset(
    {
        "otdsticket",
        "otds_ticket",
        "otcsticket",
        "otcs_ticket",
        "ticket",
        "securerequesttoken",
        "secure_request_token",
        "token",
        "cookie",
        "set_cookie",
        "authorization",
        "x_csrf_token",
    }
)

_DIVIDER = "-" * 80
_BANNER = "=" * 80
_SEAL_HEADER = "INTEGRITY SEAL (SHA-256)"


def _format_timestamps(dt_utc: datetime | None = None) -> tuple[str, str]:
    """Return (utc_iso8601, local_iso8601) strings with millisecond precision."""
    utc_dt = dt_utc or datetime.now(timezone.utc)
    if utc_dt.tzinfo is None:
        utc_dt = utc_dt.replace(tzinfo=timezone.utc)
    local_dt = utc_dt.astimezone()
    utc_str = utc_dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc_dt.microsecond // 1000:03d}Z"
    offset = local_dt.strftime("%z")
    if len(offset) == 5:
        offset = f"{offset[:3]}:{offset[3:]}"
    local_str = (
        local_dt.strftime("%Y-%m-%dT%H:%M:%S.")
        + f"{local_dt.microsecond // 1000:03d}{offset}"
    )
    return utc_str, local_str


def _norm_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", key.strip().lower()).strip("_")


def _mask_token(value: str, salt: bytes) -> str:
    if not value:
        return value
    digest = hmac.new(salt, value.encode("utf-8", errors="replace"), hashlib.sha256).hexdigest()[:8]
    return f"<REDACTED_TOKEN#{digest}>"


def _summarize_large_text(text: str) -> str:
    lowered = text[:512].lower()
    is_html = "<html" in lowered or "<!doctype" in lowered or "<form" in lowered
    if is_html or len(text) > 4000:
        digest = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:12]
        kind = "HTML" if is_html else "TEXT"
        return f"<{kind} omitted: {len(text)} chars, sha256={digest}>"
    return text


def sanitize_for_audit(
    value: Any,
    *,
    key_hint: str | None = None,
    _salt: bytes = b"otcs-audit-default-salt",
    _depth: int = 0,
) -> Any:
    """Recursively sanitize parameters and responses for safe GxP audit logging."""
    if _depth > 12:
        return "<MAX_DEPTH_REACHED>"

    if isinstance(value, SecretStr):
        return "***REDACTED***"

    if key_hint is not None and not isinstance(value, bool):
        nk = _norm_key(key_hint)
        if nk in _PASSWORD_KEYS or "password" in nk or "secret" in nk:
            return "***REDACTED***" if value not in (None, "") else value
        if (
            nk in _TOKEN_KEYS
            or nk.endswith("_token")
            or nk.endswith("_ticket")
        ):
            if value in (None, ""):
                return value
            return _mask_token(str(value), _salt)

    if value is None or isinstance(value, (bool, int, float)):
        return value

    if isinstance(value, Path):
        return str(value)

    if isinstance(value, str):
        return _summarize_large_text(value)

    if isinstance(value, bytes):
        digest = hashlib.sha256(value).hexdigest()[:12]
        return f"<BYTES: {len(value)} bytes, sha256={digest}>"

    if isinstance(value, BaseModel):
        data = value.model_dump(mode="python")
        # Re-read raw SecretStr fields explicitly in case subclasses kept secrets
        for field_name in type(value).model_fields:
            raw_attr = getattr(value, field_name, None)
            if isinstance(raw_attr, SecretStr):
                data[field_name] = "***REDACTED***"
        return sanitize_for_audit(data, _salt=_salt, _depth=_depth + 1)

    if is_dataclass(value) and not isinstance(value, type):
        dc_dict = {f.name: getattr(value, f.name) for f in fields(value)}
        return sanitize_for_audit(dc_dict, _salt=_salt, _depth=_depth + 1)

    if isinstance(value, dict):
        return {
            str(k): sanitize_for_audit(v, key_hint=str(k), _salt=_salt, _depth=_depth + 1)
            for k, v in value.items()
        }

    if isinstance(value, (list, tuple, set)):
        seq = list(value)
        # Treat list of 2-item key/value tuples (e.g. HTTP FormData pairs) cleanly as a keyed mapping
        if seq and all(isinstance(el, tuple) and len(el) == 2 and isinstance(el[0], str) for el in seq):
            form_map: dict[str, Any] = {}
            for k, v in seq:
                sanitized_val = sanitize_for_audit(v, key_hint=k, _salt=_salt, _depth=_depth + 1)
                if k in form_map:
                    existing = form_map[k]
                    if isinstance(existing, list):
                        existing.append(sanitized_val)
                    else:
                        form_map[k] = [existing, sanitized_val]
                else:
                    form_map[k] = sanitized_val
            return form_map
        return [sanitize_for_audit(item, _salt=_salt, _depth=_depth + 1) for item in seq]

    return str(value)


def _format_json_block(data: Any, *, indent_spaces: int = 2) -> str:
    rendered = json.dumps(data, indent=2, default=str, ensure_ascii=False)
    prefix = " " * indent_spaces
    lines = rendered.splitlines()
    if len(lines) == 1:
        return rendered
    return "\n".join([lines[0], *(prefix + line for line in lines[1:])])


@dataclass(slots=True)
class AuditStepSummary:
    """Single compact summary row recorded for the Section 3 execution table."""

    seq: int
    timestamp_utc: str
    function_name: str
    label: str
    status: str
    duration_ms: float
    summary: str = ""


class AuditSpan:
    """Mutable handle passed into `with audit.trace(...)` blocks to attach outputs."""

    def __init__(self, logger: AuditLogger, seq: int, label: str, qualified_fn: str) -> None:
        self._logger = logger
        self.seq = seq
        self.label = label
        self.qualified_fn = qualified_fn
        self.response: Any = None
        self.has_response = False
        self.summary_note: str = ""

    def set_response(self, response: Any, *, summary: str | None = None) -> None:
        """Attach sanitized return/response payload (and optional one-line summary)."""
        self.response = response
        self.has_response = True
        if summary is not None:
            self.summary_note = summary

    def set_summary(self, summary: str) -> None:
        """Attach a short human-readable outcome summary for Section 3."""
        self.summary_note = summary


class AuditLogger:
    """Thread-safe streaming writer producing one GxP/ALCOA+ `.log` file per execution run."""

    def __init__(
        self,
        *,
        audit_dir: str | Path,
        operation: str,
        target_name: str = "template",
        parent_folder_id: str | None = None,
        actor: str = "unknown",
        source_ip: str | None = None,
        otds_endpoint: str = "",
        otcs_endpoint: str = "",
        execution_policy: dict[str, Any] | None = None,
        sanitized_input: Any = None,
    ) -> None:
        self.run_id = str(uuid.uuid4())
        self._salt = secrets.token_bytes(16)
        self.operation = operation
        self.target_name = target_name
        self.actor = actor
        self.source_ip = source_ip
        self.start_utc = datetime.now(timezone.utc)
        self._start_mono = time.monotonic()

        out_dir = Path(audit_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        safe_op = re.sub(r"[^A-Za-z0-9._-]+", "_", operation).strip("_") or "op"
        safe_target = re.sub(r"[^A-Za-z0-9._-]+", "_", target_name).strip("_") or "run"
        stamp = self.start_utc.astimezone().strftime("%Y%m%d_%H%M%S")
        self.log_path = out_dir / f"{stamp}_{safe_op}_{safe_target}_{self.run_id[:8]}.log"

        self._lock = threading.Lock()
        self._seq_counter = 0
        self._steps: list[AuditStepSummary] = []
        self._hasher = hashlib.sha256()
        self._finalized = False
        self._fp = self.log_path.open("w", encoding="utf-8", newline="\n")

        self._write_header(
            parent_folder_id=parent_folder_id,
            otds_endpoint=otds_endpoint,
            otcs_endpoint=otcs_endpoint,
            execution_policy=execution_policy or {},
            sanitized_input=sanitized_input,
        )

    @property
    def log_file(self) -> str:
        """Resolved string path to the single audit trail log file."""
        return str(self.log_path)

    def sanitize(self, value: Any, *, key_hint: str | None = None) -> Any:
        """Sanitize arbitrary objects using this run's token HMAC salt."""
        return sanitize_for_audit(value, key_hint=key_hint, _salt=self._salt)

    def _write_chunk(self, text: str) -> None:
        self._fp.write(text)
        self._hasher.update(text.encode("utf-8"))

    def _write_header(
        self,
        *,
        parent_folder_id: str | None,
        otds_endpoint: str,
        otcs_endpoint: str,
        execution_policy: dict[str, Any],
        sanitized_input: Any,
    ) -> None:
        start_utc_str, start_local_str = _format_timestamps(self.start_utc)
        actor_line = (
            f"{self.actor} (source={self.source_ip})" if self.source_ip else self.actor
        )
        policy_str = " | ".join(
            f"{k}={json.dumps(v)}" for k, v in execution_policy.items()
        )
        host_info = (
            f"{socket.gethostname()} | PID={os.getpid()} | Python={platform.python_version()}"
        )
        target_desc = (
            f"{self.target_name} (parent_folder_id={parent_folder_id})"
            if parent_folder_id
            else self.target_name
        )

        lines = [
            _BANNER,
            "OTCS FORM TEMPLATE GENERATOR — PRODUCTION AUDIT TRAIL (GxP / ALCOA+)",
            _BANNER,
            f"Audit Run ID      : {self.run_id}",
            f"Application       : otcs-form-gen v{__version__}",
            f"Operation / Route : {self.operation}",
            f"Started (UTC)     : {start_utc_str}",
            f"Started (Local)   : {start_local_str}",
            f"Operator / Actor  : {actor_line}",
            f"OTDS Endpoint     : {otds_endpoint or 'N/A'}",
            f"OTCS Endpoint     : {otcs_endpoint or 'N/A'}",
            f"Target Resource   : {target_desc}",
            f"Execution Policy  : {policy_str or 'default'}",
            f"Host / Process    : {host_info}",
            _DIVIDER,
            "SECTION 1: SANITIZED INPUT CONFIGURATION / PARAMS",
            _DIVIDER,
            json.dumps(self.sanitize(sanitized_input), indent=2, default=str, ensure_ascii=False),
            "",
            _DIVIDER,
            "SECTION 2: END-TO-END FUNCTION & API EXECUTION TRACE",
            _DIVIDER,
            "",
        ]
        with self._lock:
            self._write_chunk("\n".join(lines))
            self._fp.flush()

    @contextmanager
    def trace(
        self,
        label: str,
        qualified_fn: str,
        params: Any = None,
    ) -> Iterator[AuditSpan]:
        """Trace a function or step cleanly with START/END timestamps, params, response, and status."""
        with self._lock:
            self._seq_counter += 1
            seq = self._seq_counter
            start_utc_s, start_local_s = _format_timestamps()
            sanitized_params = self.sanitize(params) if params is not None else {}
            start_block = [
                f"[SEQ {seq:03d}] {start_utc_s} ({start_local_s}) | START -> {label}",
                f"  Function : {qualified_fn}",
                f"  Params   : {_format_json_block(sanitized_params)}",
                "",
            ]
            self._write_chunk("\n".join(start_block))
            self._fp.flush()

        span = AuditSpan(self, seq, label, qualified_fn)
        t0 = time.perf_counter()
        err: BaseException | None = None
        try:
            yield span
        except BaseException as exc:
            err = exc
            raise
        finally:
            duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            end_utc_s, end_local_s = _format_timestamps()
            status = "FAILED" if err is not None else "SUCCESS"

            if err is not None:
                outcome_key = "Error   "
                outcome_val = self.sanitize(
                    {
                        "error_type": type(err).__name__,
                        "detail": str(err),
                        "step": getattr(err, "step", None),
                        "status_code": getattr(err, "status_code", None),
                    }
                )
                summary = span.summary_note or f"{type(err).__name__}: {str(err)[:120]}"
            else:
                outcome_key = "Response"
                outcome_val = (
                    self.sanitize(span.response)
                    if span.has_response
                    else {"status": "ok"}
                )
                summary = span.summary_note or _derive_summary(outcome_val)

            end_block = [
                f"[SEQ {seq:03d}] {end_utc_s} ({end_local_s}) | END   -> {label} | STATUS={status} | DURATION={duration_ms:.2f} ms",
                f"  {outcome_key} : {_format_json_block(outcome_val)}",
                "",
            ]
            with self._lock:
                self._steps.append(
                    AuditStepSummary(
                        seq=seq,
                        timestamp_utc=start_utc_s,
                        function_name=qualified_fn,
                        label=label,
                        status=status,
                        duration_ms=duration_ms,
                        summary=summary,
                    )
                )
                self._write_chunk("\n".join(end_block))
                self._fp.flush()

    def finalize(
        self,
        *,
        status: str,
        result_payload: Any = None,
        error: BaseException | None = None,
    ) -> None:
        """Write Section 3 Summary Table, Section 4 Final Outcome, and SHA-256 Integrity Seal."""
        with self._lock:
            if self._finalized:
                return
            self._finalized = True

            end_utc = datetime.now(timezone.utc)
            end_utc_s, end_local_s = _format_timestamps(end_utc)
            total_s = round(time.monotonic() - self._start_mono, 3)
            total_ms = round(total_s * 1000.0, 2)
            succeeded = sum(1 for s in self._steps if s.status == "SUCCESS")
            failed = sum(1 for s in self._steps if s.status == "FAILED")

            summary_lines = [
                _DIVIDER,
                "SECTION 3: EXECUTION STEP SUMMARY TABLE",
                _DIVIDER,
                "Seq | Timestamp (UTC)          | Function                                                   | Status  | Duration(ms) | Summary",
            ]
            for s in sorted(self._steps, key=lambda row: row.seq):
                fn_col = s.function_name
                if len(fn_col) > 58:
                    fn_col = "..." + fn_col[-55:]
                summary_lines.append(
                    f"{s.seq:03d} | {s.timestamp_utc:24s} | {fn_col:58s} | {s.status:7s} | {s.duration_ms:12.2f} | {s.summary}"
                )

            final_lines = [
                "",
                _DIVIDER,
                "SECTION 4: FINAL EXECUTION RESPONSE / OUTCOME",
                _DIVIDER,
                f"Completed (UTC)   : {end_utc_s}",
                f"Completed (Local) : {end_local_s}",
                f"Final Status      : {status}",
                f"Total Duration    : {total_s:.3f} s ({total_ms:.2f} ms)",
                f"Total Steps       : {len(self._steps)} (Succeeded: {succeeded}, Failed: {failed})",
            ]

            if error is not None:
                tb_lines = traceback.format_exception(type(error), error, error.__traceback__)
                final_lines.append("Error Details     :")
                final_lines.append(
                    json.dumps(
                        self.sanitize(
                            {
                                "error_type": type(error).__name__,
                                "message": str(error),
                                "step": getattr(error, "step", None),
                                "status_code": getattr(error, "status_code", None),
                                "debug_file": getattr(error, "debug_file", None),
                                "traceback": "".join(tb_lines[-6:]),
                            }
                        ),
                        indent=2,
                        default=str,
                        ensure_ascii=False,
                    )
                )
            else:
                final_lines.append("Result Payload    :")
                final_lines.append(
                    json.dumps(
                        self.sanitize(result_payload),
                        indent=2,
                        default=str,
                        ensure_ascii=False,
                    )
                )

            final_lines.append("")
            self._write_chunk("\n".join([*summary_lines, *final_lines]))
            content_digest = self._hasher.hexdigest()

            seal_lines = [
                _BANNER,
                _SEAL_HEADER,
                _BANNER,
                f"Content SHA-256   : {content_digest}",
                "END OF AUDIT LOG",
                _BANNER,
                "",
            ]
            # Integrity seal itself is appended outside the digest body
            self._fp.write("\n".join(seal_lines))
            self._fp.flush()
            self._fp.close()


def _derive_summary(outcome: Any) -> str:
    if isinstance(outcome, list):
        return f"items={len(outcome)}"
    if isinstance(outcome, dict):
        # Flatten wrapped result objects (e.g. table_result / webreport_result / form_result)
        target: dict[str, Any] = outcome
        for wrapper_key in (
            "table_result",
            "webreport_result",
            "form_result",
            "folder_result",
            "copy_result",
            "document_result",
        ):
            wrapped = outcome.get(wrapper_key)
            if isinstance(wrapped, dict):
                target = wrapped
                break

        pieces: list[str] = []
        for k in (
            "status",
            "http_status",
            "step_name",
            "created_folder_id",
            "attachments_folder_id",
            "template_obj_id",
            "obj_id",
            "webreport_obj_id",
            "form_obj_id",
            "submit_mechanism",
            "copied_webreport_id",
            "config_file_id",
            "master_form_id",
            "master_record_submitted",
            "istablepresent",
            "node_id",
            "form_id",
            "ll_seq",
            "max_seq",
            "total_records",
            "table_count",
            "sql_table_name",
            "found",
            "data_id",
            "row_count",
            "attribute_count",
            "field_count",
            "root_field_count",
            "set_count",
            "item_count",
            "cache_id",
            "attr_id",
            "index_path",
            "aft_id",
            "verified",
            "published",
        ):
            if k in target and target[k] is not None:
                pieces.append(f"{k}={target[k]}")
        if not pieces:
            if "validated_types" in outcome:
                return f"validated_types={len(outcome['validated_types'])}"
            if "comparison" in outcome and isinstance(outcome["comparison"], dict):
                cmp = outcome["comparison"]
                return (
                    f"matched={cmp.get('matched_existing_count', 0)}, "
                    f"missing={cmp.get('missing_to_create_count', 0)}"
                )
            if "attrcreate2_payload" in outcome and isinstance(outcome["attrcreate2_payload"], dict):
                pl = outcome["attrcreate2_payload"]
                return f"attr={pl.get('AttrDisplayName', '')}, keys={len(pl)}"
            if "field_keys" in outcome:
                return f"field_keys={len(outcome['field_keys'])}"
            if "ll_form_view_options" in outcome:
                return f"ll_form_view_options={len(outcome['ll_form_view_options'])}"
            if "reportview_options" in outcome:
                return f"reportview_options={len(outcome['reportview_options'])}"
            if "latest_token" in outcome:
                return f"latest_token={outcome['latest_token']}"
        if pieces:
            return ", ".join(pieces[:5])
    return ""


def get_current_audit_logger() -> AuditLogger | None:
    """Return the active run's AuditLogger bound to the current execution context."""
    return _ACTIVE_AUDIT_LOGGER.get()


def resolve_audit_dir(configured_dir: str) -> Path:
    """Resolve effective audit directory, honoring OTCS_AUDIT_DIR when default path is unchanged."""
    env_override = os.environ.get("OTCS_AUDIT_DIR", "").strip()
    if env_override and configured_dir == "logs/audit":
        return Path(env_override)
    return Path(configured_dir)


def _attach_audit_error_metadata(exc: BaseException, audit: AuditLogger) -> None:
    try:
        setattr(exc, "_audit_run_id", audit.run_id)
        setattr(exc, "_audit_log_file", audit.log_file)
    except Exception:
        pass


@contextmanager
def audit_session(
    *,
    enabled: bool,
    audit_dir: str,
    operation: str,
    target_name: str,
    parent_folder_id: str | None = None,
    actor: str = "unknown",
    source_ip: str | None = None,
    otds_endpoint: str = "",
    otcs_endpoint: str = "",
    execution_policy: dict[str, Any] | None = None,
    sanitized_input: Any = None,
) -> Iterator[AuditLogger | None]:
    """Ensure exactly one AuditLogger is active for the duration of an execution run."""
    existing = _ACTIVE_AUDIT_LOGGER.get()
    if existing is not None:
        yield existing
        return

    if not enabled:
        yield None
        return

    logger = AuditLogger(
        audit_dir=resolve_audit_dir(audit_dir),
        operation=operation,
        target_name=target_name,
        parent_folder_id=parent_folder_id,
        actor=actor,
        source_ip=source_ip,
        otds_endpoint=otds_endpoint,
        otcs_endpoint=otcs_endpoint,
        execution_policy=execution_policy,
        sanitized_input=sanitized_input,
    )
    token = _ACTIVE_AUDIT_LOGGER.set(logger)
    final_result: list[Any] = [None]
    final_status = "COMPLETED"
    caught_exc: BaseException | None = None

    # Allow callers to attach final payload via context attribute on logger
    logger._final_payload_ref = final_result  # type: ignore[attr-defined]
    logger._final_status_ref = [final_status]  # type: ignore[attr-defined]

    try:
        yield logger
    except BaseException as exc:
        caught_exc = exc
        _attach_audit_error_metadata(exc, logger)
        raise
    finally:
        try:
            if caught_exc is not None:
                logger.finalize(status="FAILED", error=caught_exc)
            else:
                payload = getattr(logger, "_final_payload_ref", [None])[0]
                status_val = getattr(logger, "_final_status_ref", ["COMPLETED"])[0]
                logger.finalize(status=status_val, result_payload=payload)
        finally:
            _ACTIVE_AUDIT_LOGGER.reset(token)


def record_audit_final_outcome(
    audit: AuditLogger | None,
    result_obj: Any,
) -> None:
    """Populate audit_run_id / audit_log_file on a result dataclass and stage final summary."""
    if audit is None:
        return
    if hasattr(result_obj, "audit_run_id"):
        setattr(result_obj, "audit_run_id", audit.run_id)
    if hasattr(result_obj, "audit_log_file"):
        setattr(result_obj, "audit_log_file", audit.log_file)

    payload = (
        result_obj.to_dict()
        if hasattr(result_obj, "to_dict")
        else result_obj
    )
    status_text = str(getattr(result_obj, "status", "COMPLETED")).upper()
    if hasattr(audit, "_final_payload_ref"):
        audit._final_payload_ref[0] = payload  # type: ignore[attr-defined]
    if hasattr(audit, "_final_status_ref"):
        audit._final_status_ref[0] = status_text  # type: ignore[attr-defined]


def html_input_meta(html_text: str, **kwargs: Any) -> dict[str, Any]:
    """Summarize raw HTML input without dumping multi-KB markup into the audit trail."""
    digest = hashlib.sha256(html_text.encode("utf-8", errors="replace")).hexdigest()[:12]
    meta: dict[str, Any] = {"html_bytes": len(html_text), "html_sha256": digest}
    if kwargs:
        meta.update(kwargs)
    return meta


def audit_function(
    label: str | None = None,
    *,
    qualified_name: str | None = None,
    params_extractor: Callable[..., Any] | None = None,
    response_extractor: Callable[[Any], Any] | None = None,
) -> Callable[[F], F]:
    """Decorator tracing function calls into the active AuditLogger with near-zero idle overhead."""

    def _decorator(func: F) -> F:
        qname = qualified_name or f"{func.__module__}.{func.__qualname__}"
        step_label = label or func.__qualname__
        sig = inspect.signature(func)

        @wraps(func)
        def _wrapper(*args: Any, **kwargs: Any) -> Any:
            audit = _ACTIVE_AUDIT_LOGGER.get()
            if audit is None:
                return func(*args, **kwargs)

            if params_extractor is not None:
                captured_params = params_extractor(*args, **kwargs)
            else:
                bound = sig.bind_partial(*args, **kwargs)
                captured_params = {
                    k: v for k, v in bound.arguments.items() if k != "self"
                }

            with audit.trace(step_label, qname, captured_params) as span:
                result = func(*args, **kwargs)
                if response_extractor is not None:
                    span.set_response(response_extractor(result))
                else:
                    span.set_response(result)
                return result

        return _wrapper  # type: ignore[return-value]

    return _decorator
