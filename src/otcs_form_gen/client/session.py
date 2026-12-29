"""OTCS HTTP session wrapper with multipart FormData, token tracking, retries, and debug dumps."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
import re

from typing import Any

import httpx
from tenacity import Retrying, retry_if_exception_type, stop_after_attempt, wait_exponential

from otcs_form_gen.audit import get_current_audit_logger
from otcs_form_gen.client.auth import (
    authenticate_otcs_rest,
    authenticate_otds,
    fetch_secure_request_token,
)
from otcs_form_gen.client.exceptions import OtcsServerError, SessionExpiredError
from otcs_form_gen.config.models import ConnectionConfig, ExecutionConfig


class _TransientHttpError(Exception):
    """Internal marker exception for retryable HTTP/network failures."""


class OtcsSession:
    """Stateful OTCS cs.exe HTTP session tracking otdsTicket, cookies, and secureRequestToken."""

    def __init__(
        self,
        connection: ConnectionConfig,
        execution: ExecutionConfig | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.connection = connection
        self.execution = execution or ExecutionConfig.from_env()
        self._client = httpx.Client(
            verify=connection.verify_ssl,
            timeout=connection.timeout_seconds,
            follow_redirects=True,
            transport=transport,
        )
        self.otds_ticket: str | None = None
        self.otcs_rest_ticket: str | None = None
        self.latest_token: str | None = None
        self._step_counter = 0

    def __enter__(self) -> OtcsSession:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._client.close()

    def authenticate(self) -> str:
        """Execute Steps 1 & 2: OTDS auth + ll.GetRequestToken, returning initial secureRequestToken."""
        audit = get_current_audit_logger()
        if audit is None:
            self.otds_ticket = authenticate_otds(self._client, self.connection)
            self._client.headers["otdsTicket"] = self.otds_ticket
            self.latest_token = fetch_secure_request_token(
                self._client, self.connection, self.otds_ticket
            )
            return self.latest_token

        with audit.trace(
            "Session.authenticate",
            "otcs_form_gen.client.session.OtcsSession.authenticate",
            {
                "otds_auth_url": self.connection.otds_auth_url,
                "otcs_url": self.connection.otcs_url,
                "username": self.connection.username,
            },
        ) as span:
            self.otds_ticket = authenticate_otds(self._client, self.connection)
            self._client.headers["otdsTicket"] = self.otds_ticket
            self.latest_token = fetch_secure_request_token(
                self._client, self.connection, self.otds_ticket
            )
            span.set_response(
                {
                    "otds_ticket": self.otds_ticket,
                    "secure_request_token": self.latest_token,
                }
            )
            return self.latest_token

    def authenticate_rest(self) -> str:
        """Authenticate against OTCS REST v1 (/api/v1/auth) and store OTCSTicket."""
        audit = get_current_audit_logger()
        if audit is None:
            self.otcs_rest_ticket = authenticate_otcs_rest(self._client, self.connection)
            return self.otcs_rest_ticket

        with audit.trace(
            "Session.authenticate_rest",
            "otcs_form_gen.client.session.OtcsSession.authenticate_rest",
            {
                "otcs_rest_auth_url": self.connection.otcs_rest_auth_url,
                "username": self.connection.username,
            },
        ) as span:
            self.otcs_rest_ticket = authenticate_otcs_rest(self._client, self.connection)
            span.set_response({"otcsticket": self.otcs_rest_ticket})
            return self.otcs_rest_ticket

    def refresh_request_token(self) -> str:
        """Explicitly refresh secureRequestToken via ll.GetRequestToken (re-authenticating if needed)."""
        audit = get_current_audit_logger()

        def _do_refresh() -> str:
            if not self.otds_ticket:
                return self.authenticate()
            try:
                self.latest_token = fetch_secure_request_token(
                    self._client, self.connection, self.otds_ticket
                )
                return self.latest_token
            except Exception:
                return self.authenticate()

        if audit is None:
            return _do_refresh()

        with audit.trace(
            "Session.refresh_request_token",
            "otcs_form_gen.client.session.OtcsSession.refresh_request_token",
            {"has_otds_ticket": bool(self.otds_ticket)},
        ) as span:
            tok = _do_refresh()
            span.set_response({"secure_request_token": tok})
            return tok

    def get_page(self, params: dict[str, str], *, step_name: str) -> str:
        """Send an HTTP GET request to cs.exe with query parameters and return validated HTML."""
        return self._execute_http_step(
            "GET",
            step_name=step_name,
            qualified_fn="otcs_form_gen.client.session.OtcsSession.get_page",
            params=params,
        )

    def post_form(
        self,
        fields: dict[str, str] | Iterable[tuple[str, str]],
        *,
        step_name: str,
    ) -> str:
        """Send an HTTP POST multipart/form-data request to cs.exe (matching JS FormData)."""
        items = list(fields.items()) if isinstance(fields, dict) else list(fields)
        files = [(k, (None, str(v))) for k, v in items]
        return self._execute_http_step(
            "POST",
            step_name=step_name,
            qualified_fn="otcs_form_gen.client.session.OtcsSession.post_form",
            files=files,
            raw_fields=items,
        )

    def _execute_http_step(
        self,
        method: str,
        *,
        step_name: str,
        qualified_fn: str,
        params: dict[str, str] | None = None,
        files: list[tuple[str, tuple[None, str]]] | None = None,
        raw_fields: list[tuple[str, str]] | None = None,
    ) -> str:
        audit = get_current_audit_logger()
        if audit is None:
            response, _ = self._request_with_retry(
                method, step_name=step_name, params=params, files=files
            )
            html_text, _ = self._validate_html_response(response, step_name=step_name)
            return html_text

        trace_params: dict[str, object] = {
            "method": method,
            "url": self.connection.otcs_url,
            "step_name": step_name,
        }
        if params is not None:
            trace_params["query_params"] = params
        if raw_fields is not None:
            trace_params["form_fields"] = raw_fields

        with audit.trace(f"HTTP.{method}({step_name})", qualified_fn, trace_params) as span:
            response, attempts = self._request_with_retry(
                method, step_name=step_name, params=params, files=files
            )
            html_text, debug_file = self._validate_html_response(
                response, step_name=step_name
            )
            span.set_response(
                {
                    "http_status": response.status_code,
                    "attempts": attempts,
                    "response_bytes": len(html_text.encode("utf-8", errors="replace")),
                    "debug_html_file": debug_file,
                    "step_name": step_name,
                },
                summary=f"http_status={response.status_code}, bytes={len(html_text)}, attempts={attempts}",
            )
            return html_text

    def post_rest_multipart(
        self,
        url: str,
        *,
        step_name: str,
        headers: dict[str, str] | None = None,
        files: list[tuple[str, Any]],
        audit_payload: dict[str, Any] | None = None,
    ) -> tuple[str, int]:
        """Send an HTTP POST multipart/form-data request to an OTCS REST endpoint with retries."""
        return self._execute_rest_step(
            "POST",
            url,
            step_name=step_name,
            qualified_fn="otcs_form_gen.client.session.OtcsSession.post_rest_multipart",
            headers=headers,
            files=files,
            audit_payload=audit_payload,
        )

    def post_rest_form(
        self,
        url: str,
        *,
        step_name: str,
        headers: dict[str, str] | None = None,
        data: dict[str, Any],
        audit_payload: dict[str, Any] | None = None,
    ) -> tuple[str, int]:
        """Send an HTTP POST application/x-www-form-urlencoded request to OTCS REST with retries."""
        return self._execute_rest_step(
            "POST",
            url,
            step_name=step_name,
            qualified_fn="otcs_form_gen.client.session.OtcsSession.post_rest_form",
            headers=headers,
            data=data,
            audit_payload=audit_payload,
        )

    def get_rest_json(
        self,
        url: str,
        *,
        step_name: str,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
    ) -> tuple[str, int]:
        """Send an HTTP GET JSON request to an OTCS REST endpoint with retries and audit tracing."""
        return self._execute_rest_step(
            "GET",
            url,
            step_name=step_name,
            qualified_fn="otcs_form_gen.client.session.OtcsSession.get_rest_json",
            headers=headers,
            params=params,
            audit_payload={"query_params": params} if params else None,
        )

    def _execute_rest_step(
        self,
        method: str,
        url: str,
        *,
        step_name: str,
        qualified_fn: str,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        data: dict[str, Any] | None = None,
        files: list[tuple[str, Any]] | None = None,
        audit_payload: dict[str, Any] | None = None,
    ) -> tuple[str, int]:
        """Execute an OTCS REST v1/v2 request cleanly isolating OTCSTicket from cs.exe otdsTicket."""
        saved_otds = None
        if headers and any(k.lower() == "otcsticket" for k in headers):
            saved_otds = self._client.headers.pop("otdsTicket", None)

        def _invoke() -> tuple[httpx.Response, int]:
            return self._request_with_retry(
                method,
                step_name=step_name,
                url=url,
                headers=headers,
                params=params,
                data=data,
                files=files,
            )

        try:
            audit = get_current_audit_logger()
            if audit is None:
                resp, _ = _invoke()
                self._maybe_dump_debug(step_name, resp.text)
                return resp.text, resp.status_code

            trace_params: dict[str, object] = {
                "method": method,
                "url": url,
                "step_name": step_name,
                "headers": headers or {},
                "payload": audit_payload if audit_payload is not None else {},
            }
            with audit.trace(
                f"HTTP.{method}({step_name})",
                qualified_fn,
                trace_params,
            ) as span:
                resp, attempts = _invoke()
                text = resp.text
                debug_file = self._maybe_dump_debug(step_name, text)
                span.set_response(
                    {
                        "http_status": resp.status_code,
                        "attempts": attempts,
                        "response_bytes": len(text.encode("utf-8", errors="replace")),
                        "debug_html_file": debug_file,
                        "step_name": step_name,
                    },
                    summary=f"http_status={resp.status_code}, bytes={len(text)}, attempts={attempts}",
                )
                return text, resp.status_code
        finally:
            if saved_otds is not None:
                self._client.headers["otdsTicket"] = saved_otds

    def _request_with_retry(
        self,
        method: str,
        *,
        step_name: str,
        url: str | None = None,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        data: dict[str, Any] | None = None,
        files: list[tuple[Any, Any]] | None = None,
    ) -> tuple[httpx.Response, int]:
        target_url = url or self.connection.otcs_url
        retrying = Retrying(
            stop=stop_after_attempt(self.execution.retry_attempts),
            wait=wait_exponential(multiplier=0.5, min=0.5, max=4.0),
            retry=retry_if_exception_type(_TransientHttpError),
            reraise=True,
        )
        attempts = 0
        try:
            for attempt in retrying:
                with attempt:
                    attempts = attempt.retry_state.attempt_number
                    try:
                        resp = self._client.request(
                            method,
                            target_url,
                            headers=headers,
                            params=params,
                            data=data,
                            files=files,
                        )
                    except httpx.HTTPError as exc:
                        raise _TransientHttpError(str(exc)) from exc
                    if resp.status_code >= 500 or resp.status_code in (429, 408):
                        raise _TransientHttpError(
                            f"HTTP {resp.status_code} from {target_url}"
                        )
                    return resp, attempts
        except _TransientHttpError as exc:
            raise OtcsServerError(
                f"Network/server error after {self.execution.retry_attempts} attempts: {exc}",
                step=step_name,
            ) from exc
        raise AssertionError("Unreachable retry state")

    def _validate_html_response(
        self, response: httpx.Response, *, step_name: str
    ) -> tuple[str, str | None]:
        text = response.text
        debug_file = self._maybe_dump_debug(step_name, text)

        if response.status_code >= 400:
            raise OtcsServerError(
                f"OTCS returned HTTP {response.status_code}",
                step=step_name,
                status_code=response.status_code,
                debug_file=debug_file,
            )

        lowered = text.lower()
        if (
            "name=\"loginform\"" in lowered
            or "name='loginform'" in lowered
            or "func=ll.login" in lowered
        ):
            raise SessionExpiredError(
                f"OTCS session expired or unauthenticated during step '{step_name}'."
            )

        return text, debug_file

    def _maybe_dump_debug(self, step_name: str, html_text: str) -> str | None:
        if not self.execution.save_debug_html:
            return None
        self._step_counter += 1
        safe_step = re.sub(r"[^A-Za-z0-9._-]+", "_", step_name).strip("_") or "step"
        out_dir = Path(self.execution.debug_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = out_dir / f"{self._step_counter:03d}_{safe_step}_{stamp}.html"
        out_path.write_text(html_text, encoding="utf-8")
        return str(out_path)
