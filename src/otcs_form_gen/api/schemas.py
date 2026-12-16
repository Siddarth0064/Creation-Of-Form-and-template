"""Pydantic request and response schemas for the FastAPI REST endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from otcs_form_gen.config.models import ConnectionConfig


class HealthResponse(BaseModel):
    """Health check and runtime capability summary."""

    status: str = "ok"
    version: str
    active_field_types: list[str]
    planned_endpoints: list[str]


class PublishTemplateRequest(BaseModel):
    """Request schema for the planned Endpoint 2 (publish template)."""

    model_config = ConfigDict(extra="forbid")

    connection: ConnectionConfig
    template_obj_id: str | None = None
    template_name: str | None = None
    parent_folder_id: str | None = None
    options: dict[str, Any] = Field(default_factory=dict)


class CreateViewRequest(BaseModel):
    """Request schema for the planned Endpoint 3 (create form view)."""

    model_config = ConfigDict(extra="forbid")

    connection: ConnectionConfig
    template_obj_id: str | None = None
    template_name: str | None = None
    parent_folder_id: str | None = None
    view_name: str = Field(..., min_length=1, max_length=248)
    options: dict[str, Any] = Field(default_factory=dict)


class PlannedEndpointResponse(BaseModel):
    """Structured response returned by scaffolded future endpoints."""

    status: str = "planned"
    endpoint: str
    detail: str
