"""API route handlers for the end-to-end /template-form/create pipeline."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response

from otcs_form_gen.api.routes.templates import execute_api_with_audit, get_orchestrator
from otcs_form_gen.api.schemas import (
    TemplateFormCreateRequest,
    TemplateFormCreateV2Request,
)
from otcs_form_gen.engine import TemplateOrchestrator, pre_flight_validate

router = APIRouter(tags=["Template & Form Pipeline"])


def _run_pipeline(
    *,
    payload: TemplateFormCreateRequest,
    request: Request,
    response: Response,
    endpoint_fn_name: str,
    dry_run: bool | None,
    debug_html: bool | None,
    verify_table: bool | None,
    audit_log: bool | None,
    orchestrator: TemplateOrchestrator,
) -> dict[str, object]:
    if dry_run is not None:
        payload.execution.dry_run = dry_run
    if debug_html is not None:
        payload.execution.save_debug_html = debug_html
    if audit_log is not None:
        payload.execution.audit_log = audit_log
    run_verify_table = payload.table.verify if verify_table is None else verify_table

    def _call():
        param = payload.to_param_config()
        pre_flight_validate(param)
        return orchestrator.create_template_form_end_to_end(
            param,
            sql_table_name=payload.table.sql_table_name,
            verify_table=run_verify_table,
            webreport_name=payload.webreport.name,
            webreport_comment=payload.webreport.comment,
            reportview_list=payload.webreport.reportview_list,
            webreport_on_exists=payload.webreport.on_exists,
            form_name=payload.form.name,
            form_comment=payload.form.comment,
            form_parent_folder_id=payload.form.parent_folder_id,
            storage_mechanism=payload.form.storage_mechanism,
            submit_mechanism=payload.form.submit_mechanism,
            form_on_exists=payload.form.on_exists,
        )

    return execute_api_with_audit(
        request=request,
        response=response,
        connection=payload.connection,
        exec_cfg=payload.execution,
        endpoint_fn_name=endpoint_fn_name,
        target_name=payload.template.name,
        parent_folder_id=payload.template.parent_folder_id,
        sanitized_input=payload,
        trace_params={
            "query_overrides": {
                "dry_run": dry_run,
                "debug_html": debug_html,
                "verify_table": verify_table,
                "audit_log": audit_log,
            },
            "template_name": payload.template.name,
            "parent_folder_id": payload.template.parent_folder_id,
            "sql_table_name": payload.table.sql_table_name,
            "webreport_name": payload.webreport.name,
            "form_name": payload.form.name,
        },
        call_fn=_call,
    )


@router.post(
    "/api/v1/template-form/create",
    summary="End-to-end Create Template, Fields, SQL Table, WebReport View & Form",
)
def create_template_form_v1_endpoint(
    payload: TemplateFormCreateRequest,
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
    verify_table: bool | None = Query(
        default=None,
        description="Override table.verify to run SQL schema verification after publishing.",
    ),
    audit_log: bool | None = Query(
        default=None,
        description="Override execution.audit_log to enable or disable the GxP audit log file.",
    ),
    orchestrator: TemplateOrchestrator = Depends(get_orchestrator),
) -> dict[str, object]:
    """End-to-end OTCS automation returning Template ID, WebReport ID, Form ID & Template View."""
    return _run_pipeline(
        payload=payload,
        request=request,
        response=response,
        endpoint_fn_name="template_form.create_template_form_v1_endpoint",
        dry_run=dry_run,
        debug_html=debug_html,
        verify_table=verify_table,
        audit_log=audit_log,
        orchestrator=orchestrator,
    )


@router.post(
    "/template-form/create",
    summary="End-to-end Create Template, Fields, SQL Table, WebReport View & Form (Root Alias)",
)
def create_template_form_alias_endpoint(
    payload: TemplateFormCreateRequest,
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
    verify_table: bool | None = Query(
        default=None,
        description="Override table.verify to run SQL schema verification after publishing.",
    ),
    audit_log: bool | None = Query(
        default=None,
        description="Override execution.audit_log to enable or disable the GxP audit log file.",
    ),
    orchestrator: TemplateOrchestrator = Depends(get_orchestrator),
) -> dict[str, object]:
    """Alias route for POST /api/v1/template-form/create."""
    return _run_pipeline(
        payload=payload,
        request=request,
        response=response,
        endpoint_fn_name="template_form.create_template_form_alias_endpoint",
        dry_run=dry_run,
        debug_html=debug_html,
        verify_table=verify_table,
        audit_log=audit_log,
        orchestrator=orchestrator,
    )


@router.post(
    "/api/v2/template-form/create",
    summary="End-to-end v2: Folder, Template, Fields, SQL Table, WebReport View, Form, Copy Dashboard, Config File & Master Record",
)
def create_template_form_v2_endpoint(
    payload: TemplateFormCreateV2Request,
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
    verify_table: bool | None = Query(
        default=None,
        description="Override table.verify to run SQL schema verification after publishing.",
    ),
    audit_log: bool | None = Query(
        default=None,
        description="Override execution.audit_log to enable or disable the GxP audit log file.",
    ),
    orchestrator: TemplateOrchestrator = Depends(get_orchestrator),
) -> dict[str, object]:
    """Execute 12-step v2 pipeline returning Step 8 WebReport ID and created resource IDs."""
    if dry_run is not None:
        payload.execution.dry_run = dry_run
    if debug_html is not None:
        payload.execution.save_debug_html = debug_html
    if audit_log is not None:
        payload.execution.audit_log = audit_log

    effective_sql_table = payload.table.sql_table_name if payload.table else None
    default_verify = payload.table.verify if (payload.table and effective_sql_table) else False
    run_verify_table = default_verify if verify_table is None else verify_table

    resolved_folder_name = payload.folder.name or payload.template.name
    root_parent_folder_id = payload.folder.parent_id

    def _build_scoped_param(created_folder_id: str):
        effective_tpl_folder = payload.template.parent_folder_id or created_folder_id
        param = payload.to_param_config(parent_folder_id=effective_tpl_folder)
        pre_flight_validate(param)
        return param

    def _call():
        return orchestrator.create_template_form_v2_end_to_end(
            connection=payload.connection,
            execution=payload.execution,
            root_parent_folder_id=root_parent_folder_id,
            folder_name=resolved_folder_name,
            folder_on_exists=payload.folder.on_exists,
            validate_folder_unique=payload.folder.validate_unique,
            attachments_folder_name=payload.attachments_folder.name,
            attachments_folder_on_exists=payload.attachments_folder.on_exists,
            create_attachments_folder=payload.attachments_folder.enabled,
            template_param_builder=_build_scoped_param,
            sql_table_name=effective_sql_table,
            verify_table=run_verify_table,
            validate_table_unique=(payload.table.validate_unique if payload.table else False),
            verify_table_webreport_id=(
                payload.table.verify_table_webreport_id if payload.table else None
            ),
            webreport_name=payload.webreport.name,
            webreport_comment=payload.webreport.comment,
            reportview_list=payload.webreport.reportview_list,
            webreport_on_exists=payload.webreport.on_exists,
            form_name=payload.form.name,
            form_comment=payload.form.comment,
            form_parent_folder_id=payload.form.parent_folder_id,
            storage_mechanism=payload.form.storage_mechanism,
            submit_mechanism=payload.form.submit_mechanism,
            form_on_exists=payload.form.on_exists,
            copy_webreport_original_id=payload.copy_webreport.original_id,
            copy_webreport_name=payload.copy_webreport.name,
            copy_webreport_on_exists=payload.copy_webreport.on_exists,
            config_filename=payload.config_file.filename,
            config_on_exists=payload.config_file.on_exists,
            config_extra_data=payload.config_file.extra_data,
            master_form_id=payload.master_record.form_id,
            master_ll_seq=payload.master_record.ll_seq,
            master_is_active=payload.master_record.is_active,
            master_populate_modified_on_create=payload.master_record.populate_modified_on_create,
            master_fields_overrides=payload.master_record.fields,
        )

    return execute_api_with_audit(
        request=request,
        response=response,
        connection=payload.connection,
        exec_cfg=payload.execution,
        endpoint_fn_name="template_form.create_template_form_v2_endpoint",
        target_name=resolved_folder_name,
        parent_folder_id=root_parent_folder_id,
        sanitized_input=payload,
        trace_params={
            "query_overrides": {
                "dry_run": dry_run,
                "debug_html": debug_html,
                "verify_table": verify_table,
                "audit_log": audit_log,
            },
            "root_parent_folder_id": root_parent_folder_id,
            "folder_name": resolved_folder_name,
            "validate_folder_unique": payload.folder.validate_unique,
            "attachments_folder_name": payload.attachments_folder.name,
            "template_name": payload.template.name,
            "sql_table_name": effective_sql_table or "BlobData",
            "validate_table_unique": payload.table.validate_unique if (payload.table and effective_sql_table) else False,
            "submit_mechanism": payload.form.submit_mechanism,
            "webreport_name": payload.webreport.name,
            "form_name": payload.form.name,
            "copy_webreport_original_id": payload.copy_webreport.original_id,
            "config_filename": payload.config_file.filename,
            "master_form_id": payload.master_record.form_id,
        },
        call_fn=_call,
    )
