"""OTDS authentication and OTCS session/token bootstrap (Steps 1 & 2)."""

from __future__ import annotations

import httpx

from otcs_form_gen.audit import get_current_audit_logger
from otcs_form_gen.client.exceptions import AuthError
from otcs_form_gen.config.models import ConnectionConfig


def _authenticate_otds_impl(
    http_client: httpx.Client,
    connection: ConnectionConfig,
) -> tuple[str, int]:
    """Perform OTDS REST credential POST and return (ticket, http_status)."""
    payload = {
        "userName": connection.username,
        "password": connection.password.get_secret_value(),
    }
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    try:
        response = http_client.post(
            connection.otds_auth_url,
            json=payload,
            headers=headers,
        )
    except httpx.HTTPError as exc:
        raise AuthError(f"Failed connecting to OTDS endpoint {connection.otds_auth_url}: {exc}") from exc

    if response.status_code >= 400:
        detail = response.text[:300]
        if response.status_code == 401 or "INVALID_CREDENTIALS" in detail:
            raise AuthError(
                f"OTDS rejected credentials for user '{connection.username}' at "
                f"{connection.otds_auth_url} (HTTP {response.status_code}: {detail}). "
                "Verify OTCS_USERNAME/OTCS_PASSWORD in .env or connection settings, and "
                "check in OTDS Admin whether this account was temporarily locked out after "
                "repeated failed login attempts."
            )
        raise AuthError(
            f"OTDS authentication failed with HTTP {response.status_code}: {detail}"
        )

    try:
        data = response.json()
    except ValueError as exc:
        raise AuthError(
            f"OTDS authentication returned non-JSON response: {response.text[:300]}"
        ) from exc

    failure_reason = data.get("failureReason")
    if failure_reason:
        raise AuthError(f"OTDS rejected credentials: {failure_reason}")

    if data.get("continuation"):
        raise AuthError(
            f"OTDS requires interactive continuation ({data.get('continuationContext')}), "
            "which is unsupported in automated mode."
        )

    ticket = data.get("ticket")
    if not ticket or not isinstance(ticket, str):
        raise AuthError("OTDS response did not include a valid 'ticket'.")

    return ticket, response.status_code


def authenticate_otds(
    http_client: httpx.Client,
    connection: ConnectionConfig,
) -> str:
    """Authenticate against OTDS REST endpoint (01_OTDS_Auth) and return otdsTicket."""
    audit = get_current_audit_logger()
    if audit is None:
        ticket, _ = _authenticate_otds_impl(http_client, connection)
        return ticket

    with audit.trace(
        "Auth.authenticate_otds",
        "otcs_form_gen.client.auth.authenticate_otds",
        {
            "url": connection.otds_auth_url,
            "userName": connection.username,
            "password": connection.password,
        },
    ) as span:
        ticket, status_code = _authenticate_otds_impl(http_client, connection)
        span.set_response(
            {"http_status": status_code, "ticket": ticket},
            summary=f"http_status={status_code}, authenticated={connection.username}",
        )
        return ticket


def _fetch_secure_request_token_impl(
    http_client: httpx.Client,
    connection: ConnectionConfig,
    otds_ticket: str,
) -> tuple[str, int]:
    """POST ll.GetRequestToken and return (secureRequestToken, http_status)."""
    headers = {"otdsticket": otds_ticket}
    files = [("func", (None, "ll.GetRequestToken"))]
    try:
        response = http_client.post(
            connection.otcs_url,
            headers=headers,
            files=files,
        )
    except httpx.HTTPError as exc:
        raise AuthError(
            f"Failed requesting OTCS secureRequestToken from {connection.otcs_url}: {exc}"
        ) from exc

    if response.status_code >= 400:
        raise AuthError(
            f"OTCS GetRequestToken failed with HTTP {response.status_code}: {response.text[:300]}"
        )

    try:
        data = response.json()
    except ValueError as exc:
        raise AuthError(
            f"OTCS GetRequestToken returned non-JSON response: {response.text[:300]}"
        ) from exc

    if not data.get("ok"):
        err_msg = data.get("errMsg") or "Unknown error"
        raise AuthError(f"OTCS GetRequestToken returned ok=false: {err_msg}")

    token = data.get("token")
    if not token or not isinstance(token, str):
        raise AuthError("OTCS GetRequestToken response did not contain a 'token'.")

    return token, response.status_code


def fetch_secure_request_token(
    http_client: httpx.Client,
    connection: ConnectionConfig,
    otds_ticket: str,
) -> str:
    """Call func=ll.GetRequestToken (02_Secure_token) to establish cookies and get token."""
    audit = get_current_audit_logger()
    if audit is None:
        token, _ = _fetch_secure_request_token_impl(http_client, connection, otds_ticket)
        return token

    with audit.trace(
        "Auth.fetch_secure_request_token",
        "otcs_form_gen.client.auth.fetch_secure_request_token",
        {
            "url": connection.otcs_url,
            "func": "ll.GetRequestToken",
            "otdsticket": otds_ticket,
        },
    ) as span:
        token, status_code = _fetch_secure_request_token_impl(
            http_client, connection, otds_ticket
        )
        span.set_response(
            {"http_status": status_code, "ok": True, "token": token},
            summary=f"http_status={status_code}, ok=True",
        )
        return token


def _authenticate_otcs_rest_impl(
    http_client: httpx.Client,
    connection: ConnectionConfig,
) -> tuple[str, int]:
    """POST username/password FormData to OTCS /api/v1/auth and return (ticket, status_code)."""
    auth_url = connection.otcs_rest_auth_url
    files = [
        ("username", (None, connection.username)),
        ("password", (None, connection.password.get_secret_value())),
    ]
    try:
        response = http_client.post(auth_url, files=files)
    except httpx.HTTPError as exc:
        raise AuthError(
            f"Failed connecting to OTCS REST auth endpoint {auth_url}: {exc}"
        ) from exc

    if response.status_code >= 400:
        detail = response.text[:300]
        if response.status_code == 401:
            raise AuthError(
                f"OTCS REST /api/v1/auth rejected credentials for user '{connection.username}' "
                f"at {auth_url} (HTTP 401: {detail})."
            )
        raise AuthError(
            f"OTCS REST authentication failed with HTTP {response.status_code}: {detail}"
        )

    try:
        data = response.json()
    except ValueError as exc:
        raise AuthError(
            f"OTCS REST /api/v1/auth returned non-JSON response: {response.text[:300]}"
        ) from exc

    if isinstance(data, dict) and data.get("error"):
        raise AuthError(f"OTCS REST /api/v1/auth error: {data.get('error')}")

    ticket = data.get("ticket") if isinstance(data, dict) else None
    if not ticket or not isinstance(ticket, str):
        raise AuthError("OTCS REST /api/v1/auth response did not include a valid 'ticket'.")

    return ticket, response.status_code


def authenticate_otcs_rest(
    http_client: httpx.Client,
    connection: ConnectionConfig,
) -> str:
    """Authenticate against OTCS REST API (00_010_Get_OTCS_Ticket: /api/v1/auth) and return OTCSTicket."""
    audit = get_current_audit_logger()
    if audit is None:
        ticket, _ = _authenticate_otcs_rest_impl(http_client, connection)
        return ticket

    with audit.trace(
        "Auth.authenticate_otcs_rest",
        "otcs_form_gen.client.auth.authenticate_otcs_rest",
        {
            "url": connection.otcs_rest_auth_url,
            "username": connection.username,
            "password": connection.password,
        },
    ) as span:
        ticket, status_code = _authenticate_otcs_rest_impl(http_client, connection)
        span.set_response(
            {"http_status": status_code, "otcsticket": ticket},
            summary=f"http_status={status_code}, authenticated={connection.username}",
        )
        return ticket
