"""OTDS authentication and OTCS session/token bootstrap (Steps 1 & 2)."""

from __future__ import annotations

import httpx

from otcs_form_gen.client.exceptions import AuthError
from otcs_form_gen.config.models import ConnectionConfig


def authenticate_otds(
    http_client: httpx.Client,
    connection: ConnectionConfig,
) -> str:
    """Authenticate against OTDS REST endpoint (01_OTDS_Auth) and return otdsTicket."""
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

    return ticket


def fetch_secure_request_token(
    http_client: httpx.Client,
    connection: ConnectionConfig,
    otds_ticket: str,
) -> str:
    """Call func=ll.GetRequestToken (02_Secure_token) to establish cookies and get token."""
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

    return token
