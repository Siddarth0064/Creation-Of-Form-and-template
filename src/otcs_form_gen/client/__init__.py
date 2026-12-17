"""OTDS/OTCS HTTP client and exceptions."""

from otcs_form_gen.client.auth import (
    authenticate_otcs_rest,
    authenticate_otds,
    fetch_secure_request_token,
)
from otcs_form_gen.client.exceptions import (
    AuthError,
    ConfigValidationError,
    FormParseError,
    OtcsFormGenError,
    OtcsServerError,
    SessionExpiredError,
    TemplateExistsError,
    TemplateNotFoundError,
    UnsupportedFieldTypeError,
)
from otcs_form_gen.client.session import OtcsSession

__all__ = [
    "AuthError",
    "ConfigValidationError",
    "FormParseError",
    "OtcsFormGenError",
    "OtcsServerError",
    "OtcsSession",
    "SessionExpiredError",
    "TemplateExistsError",
    "TemplateNotFoundError",
    "UnsupportedFieldTypeError",
    "authenticate_otcs_rest",
    "authenticate_otds",
    "fetch_secure_request_token",
]
