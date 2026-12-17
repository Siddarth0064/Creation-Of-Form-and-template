"""Pydantic request and response schemas for the FastAPI REST endpoints."""

from __future__ import annotations

from typing import Any, Literal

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
    FieldConfig,
    ParamConfig,
    SetConfig,
    TemplateConfig,
    interpolate_env_vars,
    normalize_env_backed_sections,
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

    connection: ConnectionConfig = Field(default_factory=ConnectionConfig.from_env)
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
    execution: ExecutionConfig = Field(default_factory=ExecutionConfig.from_env)
    options: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _expand_table_env_vars(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        payload = normalize_env_backed_sections(dict(data))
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


class SqlSchemaTemplateRequest(TemplateTableRequest):
    """Request schema for previewing SQL tables, fields, and read queries (SQLTableCreate=4)."""


def _normalize_policy(value: Any) -> Any:
    if isinstance(value, str) and value.strip().lower() == "sync":
        return "reuse"
    return value


class TablePublishConfig(BaseModel):
    """Relational SQL table publish/verify options for /template-form/create."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    sql_table_name: str = Field(
        ...,
        min_length=1,
        max_length=248,
        validation_alias=AliasChoices("sql_table_name", "table_name", "SQLTableName", "name"),
        description="Relational SQL table name mapped to the Form Template (e.g. demo4).",
    )
    verify: bool = True

    @model_validator(mode="before")
    @classmethod
    def _expand_env(cls, data: Any) -> Any:
        return interpolate_env_vars(dict(data)) if isinstance(data, dict) else data

    @field_validator("sql_table_name", mode="before")
    @classmethod
    def _clean_name(cls, value: Any) -> str:
        if value is None or not str(value).strip():
            raise ValueError("table.sql_table_name is required and must not be blank.")
        return str(value).strip()


class WebReportConfig(BaseModel):
    """Custom WebReport (objType=30303) options for /template-form/create."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    name: str = Field(
        ...,
        min_length=1,
        max_length=248,
        validation_alias=AliasChoices("name", "webreport_name", "view_name"),
        description="Name of the Custom WebReport View created inside the Form Template.",
    )
    comment: str = ""
    reportview_list: str = "BlankReport"
    on_exists: Literal["reuse", "skip", "error"] = "reuse"

    @model_validator(mode="before")
    @classmethod
    def _expand_env(cls, data: Any) -> Any:
        return interpolate_env_vars(dict(data)) if isinstance(data, dict) else data

    @field_validator("on_exists", mode="before")
    @classmethod
    def _norm_exists(cls, value: Any) -> Any:
        return _normalize_policy(value)

    @field_validator("name", mode="before")
    @classmethod
    def _clean_name(cls, value: Any) -> str:
        if value is None or not str(value).strip():
            raise ValueError("webreport.name is required and must not be blank.")
        return str(value).strip()


class FormObjectConfig(BaseModel):
    """OTCS Form (objType=223) creation options for /template-form/create."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    name: str = Field(
        ...,
        min_length=1,
        max_length=248,
        validation_alias=AliasChoices("name", "form_name"),
        description="Name of the created Form object linked to the template and WebReport.",
    )
    comment: str = ""
    parent_folder_id: str | None = Field(
        default=None,
        description="Folder ID where the Form is created (defaults to template.parent_folder_id).",
    )
    storage_mechanism: str = "0"
    submit_mechanism: str = "1"
    on_exists: Literal["reuse", "skip", "error"] = "reuse"

    @model_validator(mode="before")
    @classmethod
    def _expand_env(cls, data: Any) -> Any:
        return interpolate_env_vars(dict(data)) if isinstance(data, dict) else data

    @field_validator("on_exists", mode="before")
    @classmethod
    def _norm_exists(cls, value: Any) -> Any:
        return _normalize_policy(value)

    @field_validator("parent_folder_id", mode="before")
    @classmethod
    def _coerce_folder_id(cls, value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @field_validator("name", mode="before")
    @classmethod
    def _clean_name(cls, value: Any) -> str:
        if value is None or not str(value).strip():
            raise ValueError("form.name is required and must not be blank.")
        return str(value).strip()


class TemplateFormCreateRequest(BaseModel):
    """Root param schema driving end-to-end Template, Table, WebReport, and Form creation."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    connection: ConnectionConfig = Field(default_factory=ConnectionConfig.from_env)
    template: TemplateConfig
    fields: list[FieldConfig | SetConfig] = Field(default_factory=list)
    sets: list[SetConfig] = Field(default_factory=list)
    table: TablePublishConfig
    webreport: WebReportConfig
    form: FormObjectConfig
    execution: ExecutionConfig = Field(default_factory=ExecutionConfig.from_env)

    @model_validator(mode="before")
    @classmethod
    def _normalize_pipeline_input(cls, data: Any) -> Any:
        """Promote convenience flat keys (sql_table_name, webreport_name, form_name) and inline sets."""
        if not isinstance(data, dict):
            return data
        payload = ParamConfig._route_inline_sets(dict(data))

        if "table" not in payload:
            for flat_key in ("sql_table_name", "table_name", "SQLTableName"):
                if flat_key in payload:
                    payload["table"] = {"sql_table_name": payload.pop(flat_key)}
                    break
        if "webreport" not in payload:
            for flat_key in ("webreport_name", "view_name"):
                if flat_key in payload:
                    payload["webreport"] = {"name": payload.pop(flat_key)}
                    break
        if "form" not in payload and "form_name" in payload:
            payload["form"] = {"name": payload.pop("form_name")}
        return payload

    def to_param_config(self) -> ParamConfig:
        """Build the underlying ParamConfig used for Phases 1-4 (Template + Fields + Sets)."""
        return ParamConfig(
            connection=self.connection,
            template=self.template,
            fields=self.fields,
            sets=self.sets,
            execution=self.execution,
        )


class CreateViewRequest(BaseModel):
    """Request schema for the planned Endpoint 3 (create form view)."""

    model_config = ConfigDict(extra="forbid")

    connection: ConnectionConfig = Field(default_factory=ConnectionConfig.from_env)
    template_obj_id: str | None = None
    template_name: str | None = None
    parent_folder_id: str | None = None
    view_name: str = Field(..., min_length=1, max_length=248)
    options: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _normalize_view_env(cls, data: Any) -> Any:
        if isinstance(data, dict):
            payload = dict(data)
            if payload.get("connection") is None:
                payload["connection"] = {}
            return payload
        return data


class PlannedEndpointResponse(BaseModel):
    """Structured response returned by scaffolded future endpoints."""

    status: str = "planned"
    endpoint: str
    detail: str


class AddWebReportVersionRequest(BaseModel):
    """Request schema for adding a new HTML/CSS/JS version to an OTCS WebReport."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    connection: ConnectionConfig = Field(default_factory=ConnectionConfig.from_env)
    webreport_id: str = Field(
        ...,
        min_length=1,
        max_length=64,
        validation_alias=AliasChoices("webreport_id", "webreportId", "obj_id", "objID", "id"),
        description="Target OTCS WebReport object ID (e.g. 13753).",
    )
    html_code: str = Field(
        ...,
        min_length=1,
        validation_alias=AliasChoices("html_code", "html", "code", "content", "webreport_code"),
        description="HTML/CSS/JS source code uploaded as the new WebReport version.",
    )
    filename: str = Field(
        default="webreport_view.html",
        min_length=1,
        max_length=248,
        description="Filename sent in multipart FormData 'file' upload.",
    )
    execution: ExecutionConfig = Field(default_factory=ExecutionConfig.from_env)

    @model_validator(mode="before")
    @classmethod
    def _normalize_sections(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        payload = normalize_env_backed_sections(dict(data))
        for key in ("webreport_id", "webreportId", "obj_id", "objID", "id"):
            if key in payload and payload[key] is not None:
                payload[key] = interpolate_env_vars(payload[key])
        return payload

    @field_validator("webreport_id", mode="before")
    @classmethod
    def _clean_webreport_id(cls, value: Any) -> str:
        if value is None:
            raise ValueError("webreport_id is required and must not be blank.")
        text = str(value).strip()
        if not text:
            raise ValueError("webreport_id must not be blank.")
        return text

    @field_validator("html_code")
    @classmethod
    def _validate_non_blank_html(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("html_code must not be empty or whitespace only.")
        return value

    @field_validator("filename", mode="before")
    @classmethod
    def _clean_filename(cls, value: Any) -> str:
        if value is None:
            return "webreport_view.html"
        text = str(value).strip()
        return text or "webreport_view.html"


class FormTargetRequest(BaseModel):
    """Shared common payload base identifying any OTCS Form (by form_id or form_name+folder)."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    connection: ConnectionConfig = Field(default_factory=ConnectionConfig.from_env)
    form_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices("form_id", "formId", "obj_id", "objid", "objID", "id"),
        description="Target OTCS Form object ID (objType=223, e.g. 14681 or 15054).",
    )
    form_name: str | None = Field(
        default=None,
        description="Form name inside parent_folder_id when form_id is omitted.",
    )
    parent_folder_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices("parent_folder_id", "parentFolderId", "folder_id"),
        description="Optional parent folder ID (auto-resolved from OTvar if omitted).",
    )
    execution: ExecutionConfig = Field(default_factory=ExecutionConfig.from_env)

    @model_validator(mode="before")
    @classmethod
    def _normalize_form_target(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        payload = normalize_env_backed_sections(dict(data))
        for key in (
            "form_id",
            "formId",
            "obj_id",
            "objid",
            "objID",
            "id",
            "form_name",
            "parent_folder_id",
            "parentFolderId",
            "folder_id",
        ):
            if key in payload and payload[key] is not None:
                payload[key] = interpolate_env_vars(payload[key])
        return payload

    @field_validator("form_id", "parent_folder_id", mode="before")
    @classmethod
    def _coerce_optional_id_str(cls, value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @field_validator("form_name", mode="before")
    @classmethod
    def _clean_form_name(cls, value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @model_validator(mode="after")
    def _validate_target_identifier(self) -> FormTargetRequest:
        if not self.form_id and not (self.form_name and self.parent_folder_id):
            raise ValueError(
                "Provide either 'form_id' or both 'form_name' and 'parent_folder_id'."
            )
        return self


class GetFormFieldsRequest(FormTargetRequest):
    """Request payload for Endpoint 1: GET Form fields schema dynamically (00_012 / 00_012_01)."""


class EditFormRecordRequest(FormTargetRequest):
    """Request payload for Endpoint 2: Fetch saved record field IDs, names & values (00_013)."""

    ll_seq: int = Field(
        ...,
        ge=1,
        validation_alias=AliasChoices("ll_seq", "LL_seq", "LL_Seq", "seq", "record_seq"),
        description="1-based stored record sequence number (LL_seq) inside the Form.",
    )


class SubmitFormRecordRequest(FormTargetRequest):
    """Common payload for Endpoint 3: Insert new record (ll_seq=null) or Update existing (ll_seq>=1)."""

    ll_seq: int | None = Field(
        default=None,
        ge=1,
        validation_alias=AliasChoices("ll_seq", "LL_seq", "LL_Seq", "seq", "record_seq"),
        description="Omit or null to insert a new record; provide LL_seq >= 1 to update an existing record.",
    )
    fields: dict[str, Any] = Field(
        default_factory=dict,
        validation_alias=AliasChoices("fields", "data", "values"),
        description="Dynamic map of root field_name (or field_id) -> submitted value.",
    )
    sets: dict[str, list[dict[str, Any]]] = Field(
        default_factory=dict,
        description="Dynamic map of Set name (or Set prefix) -> list of row dicts.",
    )
    replace_set_rows: bool = Field(
        default=True,
        description="When updating an existing record with a shorter sets array, trim trailing rows if removable.",
    )

    @field_validator("fields", "sets", mode="before")
    @classmethod
    def _none_to_empty_dict(cls, value: Any) -> Any:
        return {} if value is None else value


class ListFormDataRequest(FormTargetRequest):
    """Request payload for Endpoint 4: List saved records (max_seq & main fields without Sets)."""
