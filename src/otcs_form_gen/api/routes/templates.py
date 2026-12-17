"""API route handlers for OTCS Form Template lifecycle endpoints."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal, TypeVar

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse

from otcs_form_gen.api.schemas import (
    CreateViewRequest,
    PlannedEndpointResponse,
    PublishTemplateRequest,
    SqlSchemaTemplateRequest,
    VerifyTemplateRequest,
)
from otcs_form_gen.audit import audit_session, record_audit_final_outcome
from otcs_form_gen.config.models import ConnectionConfig, ExecutionConfig, ParamConfig
from otcs_form_gen.engine import TemplateOrchestrator, pre_flight_validate

router = APIRouter(prefix="/api/v1/templates", tags=["Templates"])

_T = TypeVar("_T")


def get_orchestrator() -> TemplateOrchestrator:
    """Dependency provider returning a TemplateOrchestrator instance."""
    return TemplateOrchestrator()


def execute_api_with_audit(
    *,
    request: Request,
    response: Response,
    connection: ConnectionConfig,
    exec_cfg: ExecutionConfig,
    endpoint_fn_name: str,
    target_name: str,
    parent_folder_id: str | None = None,
    sanitized_input: Any = None,
    trace_params: dict[str, Any] | None = None,
    call_fn: Callable[[], _T],
) -> dict[str, object]:
    """Execute an API route inside a single correlated GxP audit log session."""
    policy = {
        "dry_run": exec_cfg.dry_run,
        "strict_types": exec_cfg.strict_types,
        "verify_after_commit": exec_cfg.verify_after_commit,
        "retry_attempts": exec_cfg.retry_attempts,
        "save_debug_html": exec_cfg.save_debug_html,
        "audit_log": exec_cfg.audit_log,
    }
    client_ip = request.client.host if request.client else None
    operation = f"{request.method} {request.url.path}"
    qualified = f"otcs_form_gen.api.routes.{endpoint_fn_name}"

    with audit_session(
        enabled=exec_cfg.audit_log,
        audit_dir=exec_cfg.audit_dir,
        operation=operation,
        target_name=target_name,
        parent_folder_id=parent_folder_id,
        actor=connection.username,
        source_ip=client_ip,
        otds_endpoint=connection.otds_auth_url,
        otcs_endpoint=connection.otcs_url,
        execution_policy=policy,
        sanitized_input=sanitized_input,
    ) as audit:
        if audit is None:
            result = call_fn()
            return result.to_dict()  # type: ignore[attr-defined]

        with audit.trace(f"API.{endpoint_fn_name}", qualified, trace_params or {}) as span:
            result = call_fn()
            record_audit_final_outcome(audit, result)
            span.set_response(result)
            response.headers["X-Audit-Run-Id"] = audit.run_id
            response.headers["X-Audit-Log-File"] = audit.log_file
            return result.to_dict()  # type: ignore[attr-defined]


@router.post("/create", summary="Create or sync Form Template, fields, and sets")
def create_template_endpoint(
    payload: ParamConfig,
    request: Request,
    response: Response,
    dry_run: bool | None = Query(
        default=None,
        description="Override execution.dry_run without modifying the JSON body.",
    ),
    debug_html: bool | None = Query(
        default=None,
        description="Override execution.save_debug_html to dump step HTML snapshots.",
    ),
    audit_log: bool | None = Query(
        default=None,
        description="Override execution.audit_log to enable or disable the GxP audit log file.",
    ),
    on_exists: Literal["reuse", "sync", "skip", "error"] | None = Query(
        default=None,
        description="Override template.on_exists policy ('reuse'/'sync', 'skip', 'error').",
    ),
    orchestrator: TemplateOrchestrator = Depends(get_orchestrator),
) -> dict[str, object]:
    """Endpoint 1 (Active): Dynamically create or sync an OTCS Form Template and its fields/sets."""
    if dry_run is not None:
        payload.execution.dry_run = dry_run
    if debug_html is not None:
        payload.execution.save_debug_html = debug_html
    if audit_log is not None:
        payload.execution.audit_log = audit_log
    if on_exists is not None:
        normalized = "reuse" if on_exists == "sync" else on_exists
        payload.template.on_exists = normalized  # type: ignore[assignment]

    def _call():
        pre_flight_validate(payload)
        return orchestrator.run(payload)

    return execute_api_with_audit(
        request=request,
        response=response,
        connection=payload.connection,
        exec_cfg=payload.execution,
        endpoint_fn_name="templates.create_template_endpoint",
        target_name=payload.template.name,
        parent_folder_id=payload.template.parent_folder_id,
        sanitized_input=payload,
        trace_params={
            "query_overrides": {
                "dry_run": dry_run,
                "debug_html": debug_html,
                "audit_log": audit_log,
                "on_exists": on_exists,
            },
            "template_name": payload.template.name,
            "parent_folder_id": payload.template.parent_folder_id,
        },
        call_fn=_call,
    )


@router.post(
    "/publish",
    summary="Publish Form Template relational table (and verify schema)",
)
def publish_template_endpoint(
    payload: PublishTemplateRequest,
    request: Request,
    response: Response,
    debug_html: bool | None = Query(
        default=None,
        description="Override execution.save_debug_html to dump step HTML snapshots.",
    ),
    audit_log: bool | None = Query(
        default=None,
        description="Override execution.audit_log to enable or disable the GxP audit log file.",
    ),
    verify: bool | None = Query(
        default=None,
        description="Override payload.verify (defaults to true) to run post-publish schema verification.",
    ),
    orchestrator: TemplateOrchestrator = Depends(get_orchestrator),
) -> dict[str, object]:
    """Endpoint 2a (Active): Publish Form Template table (SQLTableCreate=1) and verify schema (SQLTableCreate=3)."""
    if debug_html is not None:
        payload.execution.save_debug_html = debug_html
    if audit_log is not None:
        payload.execution.audit_log = audit_log
    run_verify = payload.verify if verify is None else verify
    target = payload.template_name or payload.template_obj_id or payload.sql_table_name

    return execute_api_with_audit(
        request=request,
        response=response,
        connection=payload.connection,
        exec_cfg=payload.execution,
        endpoint_fn_name="templates.publish_template_endpoint",
        target_name=target,
        parent_folder_id=payload.parent_folder_id,
        sanitized_input=payload,
        trace_params={
            "query_overrides": {"debug_html": debug_html, "audit_log": audit_log, "verify": verify},
            "template_obj_id": payload.template_obj_id,
            "template_name": payload.template_name,
            "sql_table_name": payload.sql_table_name,
            "verify": run_verify,
        },
        call_fn=lambda: orchestrator.publish_template(
            payload.connection,
            sql_table_name=payload.sql_table_name,
            template_obj_id=payload.template_obj_id,
            template_name=payload.template_name,
            parent_folder_id=payload.parent_folder_id,
            verify=run_verify,
            execution=payload.execution,
        ),
    )


@router.post(
    "/verify",
    summary="Verify Form Template relational table schema",
)
def verify_template_endpoint(
    payload: VerifyTemplateRequest,
    request: Request,
    response: Response,
    debug_html: bool | None = Query(
        default=None,
        description="Override execution.save_debug_html to dump step HTML snapshots.",
    ),
    audit_log: bool | None = Query(
        default=None,
        description="Override execution.audit_log to enable or disable the GxP audit log file.",
    ),
    orchestrator: TemplateOrchestrator = Depends(get_orchestrator),
) -> dict[str, object]:
    """Endpoint 2b (Active): Verify Form Template relational schema (SQLTableCreate=3)."""
    if debug_html is not None:
        payload.execution.save_debug_html = debug_html
    if audit_log is not None:
        payload.execution.audit_log = audit_log
    target = payload.template_name or payload.template_obj_id or payload.sql_table_name

    return execute_api_with_audit(
        request=request,
        response=response,
        connection=payload.connection,
        exec_cfg=payload.execution,
        endpoint_fn_name="templates.verify_template_endpoint",
        target_name=target,
        parent_folder_id=payload.parent_folder_id,
        sanitized_input=payload,
        trace_params={
            "query_overrides": {"debug_html": debug_html, "audit_log": audit_log},
            "template_obj_id": payload.template_obj_id,
            "template_name": payload.template_name,
            "sql_table_name": payload.sql_table_name,
        },
        call_fn=lambda: orchestrator.verify_template_schema(
            payload.connection,
            sql_table_name=payload.sql_table_name,
            template_obj_id=payload.template_obj_id,
            template_name=payload.template_name,
            parent_folder_id=payload.parent_folder_id,
            execution=payload.execution,
        ),
    )


@router.post(
    "/sql",
    summary="Get Form Template SQL tables, fields, and read SELECT queries (SQLTableCreate=4)",
)
def template_sql_schema_endpoint(
    payload: SqlSchemaTemplateRequest,
    request: Request,
    response: Response,
    debug_html: bool | None = Query(
        default=None,
        description="Override execution.save_debug_html to dump step HTML snapshots.",
    ),
    audit_log: bool | None = Query(
        default=None,
        description="Override execution.audit_log to enable or disable the GxP audit log file.",
    ),
    orchestrator: TemplateOrchestrator = Depends(get_orchestrator),
) -> dict[str, object]:
    """Authenticate via OTDS + GetRequestToken and return SQL tables, fields & SELECT queries (00_02_1)."""
    if debug_html is not None:
        payload.execution.save_debug_html = debug_html
    if audit_log is not None:
        payload.execution.audit_log = audit_log
    target = payload.template_name or payload.template_obj_id or payload.sql_table_name

    return execute_api_with_audit(
        request=request,
        response=response,
        connection=payload.connection,
        exec_cfg=payload.execution,
        endpoint_fn_name="templates.template_sql_schema_endpoint",
        target_name=target,
        parent_folder_id=payload.parent_folder_id,
        sanitized_input=payload,
        trace_params={
            "query_overrides": {"debug_html": debug_html, "audit_log": audit_log},
            "template_obj_id": payload.template_obj_id,
            "template_name": payload.template_name,
            "sql_table_name": payload.sql_table_name,
        },
        call_fn=lambda: orchestrator.get_template_sql_schema(
            payload.connection,
            sql_table_name=payload.sql_table_name,
            template_obj_id=payload.template_obj_id,
            template_name=payload.template_name,
            parent_folder_id=payload.parent_folder_id,
            execution=payload.execution,
        ),
    )


@router.post(
    "/views/create",
    status_code=501,
    response_model=PlannedEndpointResponse,
    summary="Create Form Template View (Planned)",
)
def create_view_endpoint(payload: CreateViewRequest) -> JSONResponse:
    """Endpoint 3 (Planned): Scaffolded route for creating an OTCS Form View."""
    _ = payload
    body = PlannedEndpointResponse(
        endpoint="create_view",
        detail="Endpoint '/api/v1/templates/views/create' is planned for a future release.",
    )
    return JSONResponse(status_code=501, content=body.model_dump())
