"""FastAPI application factory and exception mappings for Postman / REST integrations."""

from __future__ import annotations

from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from otcs_form_gen import __version__
from otcs_form_gen.api.routes import (
    forms_router,
    template_form_router,
    templates_router,
    webreports_router,
)
from otcs_form_gen.api.schemas import HealthResponse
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
from otcs_form_gen.fields import FieldRegistry


def _register_exception_handlers(app: FastAPI) -> None:
    """Map domain exceptions cleanly to HTTP status codes and JSON error responses."""
    status_map: tuple[tuple[type[OtcsFormGenError], int, str], ...] = (
        (UnsupportedFieldTypeError, 422, "unsupported_field_type"),
        (ConfigValidationError, 422, "config_validation_error"),
        (SessionExpiredError, 401, "session_expired"),
        (AuthError, 401, "authentication_failed"),
        (TemplateExistsError, 409, "template_already_exists"),
        (TemplateNotFoundError, 404, "template_not_found"),
        (FormParseError, 502, "otcs_parse_error"),
        (OtcsServerError, 502, "otcs_server_error"),
    )

    for exc_cls, status_code, error_code in status_map:
        def _make_handler(code: int, err_key: str):
            async def _handler(_request: Request, exc: OtcsFormGenError) -> JSONResponse:
                body: dict[str, object] = {"error": err_key, "detail": str(exc)}
                headers: dict[str, str] = {}
                run_id = getattr(exc, "_audit_run_id", None)
                log_file = getattr(exc, "_audit_log_file", None)
                if run_id:
                    body["audit_run_id"] = run_id
                    headers["X-Audit-Run-Id"] = str(run_id)
                if log_file:
                    body["audit_log_file"] = log_file
                    headers["X-Audit-Log-File"] = str(log_file)
                return JSONResponse(
                    status_code=code,
                    content=body,
                    headers=headers,
                )

            return _handler

        app.add_exception_handler(exc_cls, _make_handler(status_code, error_code))


def create_app() -> FastAPI:
    """Create and configure the FastAPI application with .env loading and routes."""
    if not load_dotenv(override=False):
        repo_env = Path(__file__).resolve().parents[3] / ".env"
        if repo_env.is_file():
            load_dotenv(dotenv_path=repo_env, override=False)

    app = FastAPI(
        title="OTCS Dynamic Form Template & Field Generator API",
        version=__version__,
        description=(
            "REST API exposing dynamic OTCS Form Template creation/sync "
            "(Endpoint 1), template publishing and schema verification "
            "(Endpoint 2), and planned view endpoint (Endpoint 3)."
        ),
    )
    _register_exception_handlers(app)
    app.include_router(templates_router)
    app.include_router(template_form_router)
    app.include_router(webreports_router)
    app.include_router(forms_router)

    @app.get("/health", response_model=HealthResponse, tags=["System"])
    def health_check() -> HealthResponse:
        """Return service status, version, active field types, and planned endpoints."""
        return HealthResponse(
            version=__version__,
            active_field_types=sorted(FieldRegistry.active_handlers()),
            active_endpoints=[
                "POST /api/v1/templates/create",
                "POST /api/v1/templates/publish",
                "POST /api/v1/templates/verify",
                "POST /api/v1/templates/sql",
                "POST /api/v1/template-form/create",
                "POST /template-form/create",
                "POST /api/v2/template-form/create",
                "POST /api/v1/webreports/versions/add",
                "POST /api/v1/forms/fields",
                "POST /api/v1/forms/edit",
                "POST /api/v1/forms/submit",
                "POST /api/v1/forms/list-data",
            ],
            planned_endpoints=[
                "POST /api/v1/templates/views/create",
            ],
        )

    return app


app = create_app()
