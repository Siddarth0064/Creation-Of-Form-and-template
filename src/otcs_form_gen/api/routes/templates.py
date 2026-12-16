"""API route handlers for OTCS Form Template lifecycle endpoints."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from otcs_form_gen.api.schemas import (
    CreateViewRequest,
    PlannedEndpointResponse,
    PublishTemplateRequest,
    VerifyTemplateRequest,
)
from otcs_form_gen.config.models import ParamConfig
from otcs_form_gen.engine import TemplateOrchestrator, pre_flight_validate

router = APIRouter(prefix="/api/v1/templates", tags=["Templates"])


def get_orchestrator() -> TemplateOrchestrator:
    """Dependency provider returning a TemplateOrchestrator instance."""
    return TemplateOrchestrator()


@router.post("/create", summary="Create or sync Form Template, fields, and sets")
def create_template_endpoint(
    payload: ParamConfig,
    dry_run: bool | None = Query(
        default=None,
        description="Override execution.dry_run without modifying the JSON body.",
    ),
    debug_html: bool | None = Query(
        default=None,
        description="Override execution.save_debug_html to dump step HTML snapshots.",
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
    if on_exists is not None:
        normalized = "reuse" if on_exists == "sync" else on_exists
        payload.template.on_exists = normalized  # type: ignore[assignment]

    pre_flight_validate(payload)
    result = orchestrator.run(payload)
    return result.to_dict()


@router.post(
    "/publish",
    summary="Publish Form Template relational table (and verify schema)",
)
def publish_template_endpoint(
    payload: PublishTemplateRequest,
    debug_html: bool | None = Query(
        default=None,
        description="Override execution.save_debug_html to dump step HTML snapshots.",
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
    run_verify = payload.verify if verify is None else verify

    result = orchestrator.publish_template(
        payload.connection,
        sql_table_name=payload.sql_table_name,
        template_obj_id=payload.template_obj_id,
        template_name=payload.template_name,
        parent_folder_id=payload.parent_folder_id,
        verify=run_verify,
        execution=payload.execution,
    )
    return result.to_dict()


@router.post(
    "/verify",
    summary="Verify Form Template relational table schema",
)
def verify_template_endpoint(
    payload: VerifyTemplateRequest,
    debug_html: bool | None = Query(
        default=None,
        description="Override execution.save_debug_html to dump step HTML snapshots.",
    ),
    orchestrator: TemplateOrchestrator = Depends(get_orchestrator),
) -> dict[str, object]:
    """Endpoint 2b (Active): Verify Form Template relational schema (SQLTableCreate=3)."""
    if debug_html is not None:
        payload.execution.save_debug_html = debug_html

    result = orchestrator.verify_template_schema(
        payload.connection,
        sql_table_name=payload.sql_table_name,
        template_obj_id=payload.template_obj_id,
        template_name=payload.template_name,
        parent_folder_id=payload.parent_folder_id,
        execution=payload.execution,
    )
    return result.to_dict()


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
