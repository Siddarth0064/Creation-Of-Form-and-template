"""Domain exceptions for dynamic OTCS Form Template generation."""

from __future__ import annotations


class OtcsFormGenError(Exception):
    """Base exception for all package errors."""


class ConfigValidationError(OtcsFormGenError):
    """Raised when param JSON validation or pre-flight checks fail."""


class UnsupportedFieldTypeError(ConfigValidationError):
    """Raised when a configured field type has no active handler."""


class AuthError(OtcsFormGenError):
    """Raised when OTDS or OTCS session authentication fails."""


class SessionExpiredError(AuthError):
    """Raised when OTCS returns a login challenge mid-workflow."""


class TemplateExistsError(OtcsFormGenError):
    """Raised when a Form Template with the target name already exists and on_exists='error'."""


class TemplateNotFoundError(OtcsFormGenError):
    """Raised when a created or target Form Template cannot be found in browse results."""


class FormParseError(OtcsFormGenError):
    """Raised when an expected OTCS HTML form or JSON block cannot be parsed."""


class OtcsServerError(OtcsFormGenError):
    """Raised when OTCS returns an error status or server-side error page."""

    def __init__(
        self,
        message: str,
        *,
        step: str = "",
        status_code: int | None = None,
        debug_file: str | None = None,
    ) -> None:
        self.step = step
        self.status_code = status_code
        self.debug_file = debug_file
        details = [message]
        if step:
            details.append(f"step={step}")
        if status_code is not None:
            details.append(f"status={status_code}")
        if debug_file:
            details.append(f"snapshot={debug_file}")
        super().__init__(" | ".join(details))
