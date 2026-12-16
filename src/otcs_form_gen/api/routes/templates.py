"""API route handlers for OTCS Form Template lifecycle endpoints."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from otcs_form_gen.api.schemas import (
    CreateViewRequest,
    PlannedEndpointResponse,
    PublishTemplateRequest,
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
    status_code=501,
    response_model=PlannedEndpointResponse,
    summary="Publish Form Template (Planned)",
)
def publish_template_endpoint(payload: PublishTemplateRequest) -> JSONResponse:
    """Endpoint 2 (Planned): Scaffolded route for publishing an OTCS Form Template."""
    _ = payload
    body = PlannedEndpointResponse(
        endpoint="publish_template",
        detail="Endpoint '/api/v1/templates/publish' is planned for a future release.",
    )
    return JSONResponse(status_code=501, content=body.model_dump())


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
