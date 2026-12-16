"""Pydantic request and response schemas for the FastAPI REST endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from otcs_form_gen.config.models import (
    ConnectionConfig,
    ExecutionConfig,
    interpolate_env_vars,
)


class HealthResponse(BaseModel):
    """Health check and runtime capability summary."""

    status: str = "ok"
    version: str
    active_field_types: list[str]
    active_endpoints: list[str] = Field(default_factory=list)
    planned_endpoints: list[str]


class TemplateTableRequest(BaseModel):
    """Shared request schema for template relational table publish and verify operations."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    connection: ConnectionConfig
    template_obj_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices("template_obj_id", "obj_id", "objID"),
        description="OTCS object ID of the target Form Template.",
    )
    template_name: str | None = Field(
        default=None,
        description="Template name to look up in parent_folder_id when template_obj_id is omitted.",
    )
    parent_folder_id: str | None = Field(
        default=None,
        description="Parent folder ID containing template_name (and used for nextURL navigation).",
    )
    sql_table_name: str = Field(
        ...,
        min_length=1,
        max_length=248,
        validation_alias=AliasChoices("sql_table_name", "table_name", "SQLTableName"),
        description="Relational SQL table name mapped to the Form Template (e.g. demo4).",
    )
    execution: ExecutionConfig = Field(default_factory=ExecutionConfig)
    options: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _expand_table_env_vars(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        payload = dict(data)
        for key in (
            "template_obj_id",
            "obj_id",
            "objID",
            "template_name",
            "parent_folder_id",
            "sql_table_name",
            "table_name",
            "SQLTableName",
        ):
            if key in payload and payload[key] is not None:
                payload[key] = interpolate_env_vars(payload[key])
        return payload

    @field_validator("template_obj_id", "parent_folder_id", mode="before")
    @classmethod
    def _coerce_optional_id_str(cls, value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @field_validator("template_name", mode="before")
    @classmethod
    def _clean_optional_text(cls, value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @field_validator("sql_table_name", mode="before")
    @classmethod
    def _clean_sql_table_name(cls, value: Any) -> str:
        if value is None:
            raise ValueError("sql_table_name is required and must not be blank.")
        text = str(value).strip()
        if not text:
            raise ValueError("sql_table_name must not be blank.")
        return text

    @model_validator(mode="after")
    def _validate_target_identifier(self) -> TemplateTableRequest:
        if not self.template_obj_id and not (self.template_name and self.parent_folder_id):
            raise ValueError(
                "Provide either 'template_obj_id' or both 'template_name' and 'parent_folder_id'."
            )
        return self


class PublishTemplateRequest(TemplateTableRequest):
    """Request schema for Endpoint 2a (publish Form Template table and optionally verify schema)."""

    verify: bool = True


class VerifyTemplateRequest(TemplateTableRequest):
    """Request schema for Endpoint 2b (verify Form Template relational SQL schema)."""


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
