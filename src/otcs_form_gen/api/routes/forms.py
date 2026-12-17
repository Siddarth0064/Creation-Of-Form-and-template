"""API route handlers for dynamic OTCS Form Data CRUD endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response

from otcs_form_gen.api.routes.templates import execute_api_with_audit, get_orchestrator
from otcs_form_gen.api.schemas import (
    EditFormRecordRequest,
    FormTargetRequest,
    GetFormFieldsRequest,
    ListFormDataRequest,
    SubmitFormRecordRequest,
)
from otcs_form_gen.engine import TemplateOrchestrator

router = APIRouter(prefix="/api/v1/forms", tags=["Forms"])


def _apply_query_overrides(
    payload: FormTargetRequest,
    *,
    debug_html: bool | None,
    audit_log: bool | None,
    dry_run: bool | None = None,
) -> None:
    if debug_html is not None:
        payload.execution.save_debug_html = debug_html
    if audit_log is not None:
        payload.execution.audit_log = audit_log
    if dry_run is not None:
        payload.execution.dry_run = dry_run


@router.post(
    "/fields",
    summary="Get dynamic Form fields details (field_id : field_name including Set fields)",
)
def get_form_fields_endpoint(
    payload: GetFormFieldsRequest,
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
    """Authenticate via OTDS + GetRequestToken and extract dynamic Form field_id : field_name map."""
    _apply_query_overrides(payload, debug_html=debug_html, audit_log=audit_log)
    target = payload.form_name or f"form_{payload.form_id}"

    return execute_api_with_audit(
        request=request,
        response=response,
        connection=payload.connection,
        exec_cfg=payload.execution,
        endpoint_fn_name="forms.get_form_fields_endpoint",
        target_name=target,
        parent_folder_id=payload.parent_folder_id,
        sanitized_input=payload,
        trace_params={
            "query_overrides": {"debug_html": debug_html, "audit_log": audit_log},
            "form_id": payload.form_id,
            "form_name": payload.form_name,
            "parent_folder_id": payload.parent_folder_id,
        },
        call_fn=lambda: orchestrator.get_form_fields(
            payload.connection,
            form_id=payload.form_id,
            form_name=payload.form_name,
            parent_folder_id=payload.parent_folder_id,
            execution=payload.execution,
        ),
    )


@router.post(
    "/edit",
    summary="Edit specific Form record (field_id, field_name, saved field_value including Sets)",
)
def edit_form_record_endpoint(
    payload: EditFormRecordRequest,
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
    """Authenticate via OTDS + GetRequestToken and fetch saved values for LL_seq (00_013)."""
    _apply_query_overrides(payload, debug_html=debug_html, audit_log=audit_log)
    target = payload.form_name or f"form_{payload.form_id}"

    return execute_api_with_audit(
        request=request,
        response=response,
        connection=payload.connection,
        exec_cfg=payload.execution,
        endpoint_fn_name="forms.edit_form_record_endpoint",
        target_name=target,
        parent_folder_id=payload.parent_folder_id,
        sanitized_input=payload,
        trace_params={
            "query_overrides": {"debug_html": debug_html, "audit_log": audit_log},
            "form_id": payload.form_id,
            "form_name": payload.form_name,
            "parent_folder_id": payload.parent_folder_id,
            "ll_seq": payload.ll_seq,
        },
        call_fn=lambda: orchestrator.edit_form_record(
            payload.connection,
            ll_seq=payload.ll_seq,
            form_id=payload.form_id,
            form_name=payload.form_name,
            parent_folder_id=payload.parent_folder_id,
            execution=payload.execution,
        ),
    )


@router.post(
    "/submit",
    summary="Submit Form record dynamically (Insert new or Update existing LL_seq)",
)
def submit_form_record_endpoint(
    payload: SubmitFormRecordRequest,
    request: Request,
    response: Response,
    dry_run: bool | None = Query(
        default=None,
        description="Override execution.dry_run to validate payload without submitting to OTCS.",
    ),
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
    """Execute Flow 1/2 -> optional AttrValueAdd/Delete -> Flow 3 (form.dispatch) and return status."""
    _apply_query_overrides(
        payload,
        debug_html=debug_html,
        audit_log=audit_log,
        dry_run=dry_run,
    )
    target = payload.form_name or f"form_{payload.form_id}"

    return execute_api_with_audit(
        request=request,
        response=response,
        connection=payload.connection,
        exec_cfg=payload.execution,
        endpoint_fn_name="forms.submit_form_record_endpoint",
        target_name=target,
        parent_folder_id=payload.parent_folder_id,
        sanitized_input=payload,
        trace_params={
            "query_overrides": {
                "dry_run": dry_run,
                "debug_html": debug_html,
                "audit_log": audit_log,
            },
            "form_id": payload.form_id,
            "form_name": payload.form_name,
            "parent_folder_id": payload.parent_folder_id,
            "ll_seq": payload.ll_seq,
            "field_keys": list(payload.fields.keys()),
            "set_keys": list(payload.sets.keys()),
        },
        call_fn=lambda: orchestrator.submit_form_record(
            payload.connection,
            form_id=payload.form_id,
            form_name=payload.form_name,
            parent_folder_id=payload.parent_folder_id,
            ll_seq=payload.ll_seq,
            fields_data=payload.fields,
            sets_data=payload.sets,
            replace_set_rows=payload.replace_set_rows,
            execution=payload.execution,
        ),
    )


@router.post(
    "/list-data",
    summary="List saved Form records (max_seq and main field IDs, names & values without Sets)",
)
def list_form_data_endpoint(
    payload: ListFormDataRequest,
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
    """Authenticate via OTDS + GetRequestToken and parse ListData + main field IDs cleanly."""
    _apply_query_overrides(payload, debug_html=debug_html, audit_log=audit_log)
    target = payload.form_name or f"form_{payload.form_id}"

    return execute_api_with_audit(
        request=request,
        response=response,
        connection=payload.connection,
        exec_cfg=payload.execution,
        endpoint_fn_name="forms.list_form_data_endpoint",
        target_name=target,
        parent_folder_id=payload.parent_folder_id,
        sanitized_input=payload,
        trace_params={
            "query_overrides": {"debug_html": debug_html, "audit_log": audit_log},
            "form_id": payload.form_id,
            "form_name": payload.form_name,
            "parent_folder_id": payload.parent_folder_id,
        },
        call_fn=lambda: orchestrator.list_form_data(
            payload.connection,
            form_id=payload.form_id,
            form_name=payload.form_name,
            parent_folder_id=payload.parent_folder_id,
            execution=payload.execution,
        ),
    )
