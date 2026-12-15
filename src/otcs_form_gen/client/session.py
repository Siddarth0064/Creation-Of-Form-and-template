"""OTCS HTTP session wrapper with multipart FormData, token tracking, retries, and debug dumps."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
import re

import httpx
from tenacity import Retrying, retry_if_exception_type, stop_after_attempt, wait_exponential

from otcs_form_gen.client.auth import authenticate_otds, fetch_secure_request_token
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
        self.execution = execution or ExecutionConfig()
        self._client = httpx.Client(
            verify=connection.verify_ssl,
            timeout=connection.timeout_seconds,
            follow_redirects=True,
            transport=transport,
        )
        self.otds_ticket: str | None = None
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
        self.otds_ticket = authenticate_otds(self._client, self.connection)
        self._client.headers["otdsTicket"] = self.otds_ticket
        self.latest_token = fetch_secure_request_token(
            self._client, self.connection, self.otds_ticket
        )
        return self.latest_token

    def refresh_request_token(self) -> str:
        """Explicitly refresh secureRequestToken via ll.GetRequestToken (re-authenticating if needed)."""
        if not self.otds_ticket:
            return self.authenticate()
        try:
            self.latest_token = fetch_secure_request_token(
                self._client, self.connection, self.otds_ticket
            )
            return self.latest_token
        except Exception:
            return self.authenticate()

    def get_page(self, params: dict[str, str], *, step_name: str) -> str:
        """Send an HTTP GET request to cs.exe with query parameters and return validated HTML."""
        response = self._request_with_retry(
            "GET",
            step_name=step_name,
            params=params,
        )
        return self._validate_html_response(response, step_name=step_name)

    def post_form(
        self,
        fields: dict[str, str] | Iterable[tuple[str, str]],
        *,
        step_name: str,
    ) -> str:
        """Send an HTTP POST multipart/form-data request to cs.exe (matching JS FormData)."""
        items = list(fields.items()) if isinstance(fields, dict) else list(fields)
        files = [(k, (None, str(v))) for k, v in items]
        response = self._request_with_retry(
            "POST",
            step_name=step_name,
            files=files,
        )
        return self._validate_html_response(response, step_name=step_name)

    def _request_with_retry(
        self,
        method: str,
        *,
        step_name: str,
        params: dict[str, str] | None = None,
        files: list[tuple[str, tuple[None, str]]] | None = None,
    ) -> httpx.Response:
        retrying = Retrying(
            stop=stop_after_attempt(self.execution.retry_attempts),
            wait=wait_exponential(multiplier=0.5, min=0.5, max=4.0),
            retry=retry_if_exception_type(_TransientHttpError),
            reraise=True,
        )
        try:
            for attempt in retrying:
                with attempt:
                    try:
                        resp = self._client.request(
                            method,
                            self.connection.otcs_url,
                            params=params,
                            files=files,
                        )
                    except httpx.HTTPError as exc:
                        raise _TransientHttpError(str(exc)) from exc
                    if resp.status_code >= 500 or resp.status_code in (429, 408):
                        raise _TransientHttpError(
                            f"HTTP {resp.status_code} from {self.connection.otcs_url}"
                        )
                    return resp
        except _TransientHttpError as exc:
            raise OtcsServerError(
                f"Network/server error after {self.execution.retry_attempts} attempts: {exc}",
                step=step_name,
            ) from exc
        raise AssertionError("Unreachable retry state")

    def _validate_html_response(self, response: httpx.Response, *, step_name: str) -> str:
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

        return text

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
