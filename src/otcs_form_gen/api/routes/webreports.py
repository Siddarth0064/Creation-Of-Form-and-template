"""API route handlers for OTCS WebReport operations (Add Version, etc.)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response

from otcs_form_gen.api.routes.templates import execute_api_with_audit, get_orchestrator
from otcs_form_gen.api.schemas import AddWebReportVersionRequest
from otcs_form_gen.engine import TemplateOrchestrator

router = APIRouter(prefix="/api/v1/webreports", tags=["WebReports"])


@router.post(
    "/versions/add",
    summary="Add a new HTML/CSS/JS version to an OTCS WebReport",
)
def add_webreport_version_endpoint(
    payload: AddWebReportVersionRequest,
    request: Request,
    response: Response,
    debug_html: bool | None = Query(
        default=None,
        description="Override execution.save_debug_html to save REST step response snapshots.",
    ),
    audit_log: bool | None = Query(
        default=None,
        description="Override execution.audit_log to enable or disable the GxP audit log file.",
    ),
    orchestrator: TemplateOrchestrator = Depends(get_orchestrator),
) -> dict[str, object]:
    """Authenticate via /api/v1/auth (00_010) and add HTML/CSS/JS version to WebReport (00_011)."""
    if debug_html is not None:
        payload.execution.save_debug_html = debug_html
    if audit_log is not None:
        payload.execution.audit_log = audit_log

    return execute_api_with_audit(
        request=request,
        response=response,
        connection=payload.connection,
        exec_cfg=payload.execution,
        endpoint_fn_name="webreports.add_webreport_version_endpoint",
        target_name=f"webreport_{payload.webreport_id}",
        sanitized_input={
            "webreport_id": payload.webreport_id,
            "filename": payload.filename,
            "html_bytes": len(payload.html_code.encode("utf-8")),
            "execution": payload.execution,
        },
        trace_params={
            "query_overrides": {"debug_html": debug_html, "audit_log": audit_log},
            "webreport_id": payload.webreport_id,
            "filename": payload.filename,
            "html_bytes": len(payload.html_code.encode("utf-8")),
        },
        call_fn=lambda: orchestrator.add_webreport_version(
            payload.connection,
            webreport_id=payload.webreport_id,
            html_code=payload.html_code,
            filename=payload.filename,
            execution=payload.execution,
        ),
    )
