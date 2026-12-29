"""Pydantic request and response schemas for the FastAPI REST endpoints."""

from __future__ import annotations

import os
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

    @field_validator("storage_mechanism", "submit_mechanism", mode="before")
    @classmethod
    def _coerce_mechanism_str(cls, value: Any) -> str:
        if isinstance(value, bool):
            raise ValueError("Form mechanism value must be an integer/string code, not boolean.")
        if value is None:
            raise ValueError("Form mechanism value must not be null.")
        text = str(value).strip()
        if not text:
            raise ValueError("Form mechanism value must not be blank.")
        return text

    @field_validator("name", mode="before")
    @classmethod
    def _clean_name(cls, value: Any) -> str:
        if value is None or not str(value).strip():
            raise ValueError("form.name is required and must not be blank.")
        return str(value).strip()


class V2TablePublishConfig(BaseModel):
    """Optional relational SQL table settings for /api/v2/template-form/create (omit with submit_mechanism=3 for BlobData)."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    sql_table_name: str | None = Field(
        default=None,
        max_length=248,
        validation_alias=AliasChoices("sql_table_name", "table_name", "SQLTableName", "name"),
        description="Optional relational SQL table name. When omitted/blank, caller must set form.submit_mechanism='3' (BlobData).",
    )
    verify: bool = True
    validate_unique: bool = Field(
        default=True,
        validation_alias=AliasChoices("validate_unique", "validate_before_create"),
        description="Validate via OTCS WebReport /output before folder creation that sql_table_name does not already exist.",
    )
    verify_table_webreport_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "verify_table_webreport_id",
            "verify_webreport_id",
            "validate_webreport_id",
        ),
        description="OTCS WebReport ID used to verify table existence (defaults to OTCS_VERIFY_TABLE_WEBR_ID in .env).",
    )

    @classmethod
    def from_env(cls) -> V2TablePublishConfig:
        return cls.model_validate({})

    @model_validator(mode="before")
    @classmethod
    def _apply_env_when_table_present(cls, data: Any) -> Any:
        if data is None:
            raw: dict[str, Any] = {}
        elif isinstance(data, dict):
            raw = interpolate_env_vars(dict(data))
        else:
            return data

        tbl_val = ""
        for alias in ("sql_table_name", "table_name", "SQLTableName", "name"):
            if alias in raw and raw[alias] is not None:
                candidate = str(raw[alias]).strip()
                if candidate:
                    tbl_val = candidate
                    break

        validate_flag = raw.get("validate_unique")
        if validate_flag is None:
            validate_flag = raw.get("validate_before_create")
        if isinstance(validate_flag, str):
            should_validate = validate_flag.strip().lower() not in ("false", "0", "no", "off")
        elif validate_flag is None:
            should_validate = True
        else:
            should_validate = bool(validate_flag)

        if tbl_val and should_validate:
            raw = _resolve_env_field(
                raw,
                field_key="verify_table_webreport_id",
                aliases=(
                    "verify_table_webreport_id",
                    "verify_webreport_id",
                    "validate_webreport_id",
                ),
                env_name="OTCS_VERIFY_TABLE_WEBR_ID",
                required_label="table.verify_table_webreport_id",
            )
        return raw

    @field_validator("sql_table_name", "verify_table_webreport_id", mode="before")
    @classmethod
    def _clean_optional_str(cls, value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None


def _promote_base_pipeline_keys(payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize inline sets and promote common flat convenience keys shared by v1 and v2 pipelines."""
    normalized = ParamConfig._route_inline_sets(dict(payload))
    if "table" not in normalized:
        for flat_key in ("sql_table_name", "table_name", "SQLTableName"):
            if flat_key in normalized:
                normalized["table"] = {"sql_table_name": normalized.pop(flat_key)}
                break
    if "webreport" not in normalized:
        for flat_key in ("webreport_name", "view_name"):
            if flat_key in normalized:
                normalized["webreport"] = {"name": normalized.pop(flat_key)}
                break
    if "form" not in normalized and "form_name" in normalized:
        normalized["form"] = {"name": normalized.pop("form_name")}
    return normalized


def _resolve_env_field(
    payload: dict[str, Any],
    *,
    field_key: str,
    aliases: tuple[str, ...],
    env_name: str,
    required_label: str,
    default_fallback: str | None = None,
) -> dict[str, Any]:
    """Populate a single section field from .env when omitted/blank, then interpolate ${VARS}."""
    expanded = interpolate_env_vars(dict(payload))
    has_val = any(
        alias in expanded and expanded[alias] is not None and str(expanded[alias]).strip() != ""
        for alias in aliases
    )
    if not has_val:
        env_val = os.environ.get(env_name, "").strip()
        if env_val:
            expanded[field_key] = env_val
        elif default_fallback is not None:
            expanded[field_key] = default_fallback
        else:
            raise ValueError(
                f"{required_label} is required: set {env_name} in .env or pass '{field_key}'."
            )
    return expanded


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
        return _promote_base_pipeline_keys(data)

    def to_param_config(self) -> ParamConfig:
        """Build the underlying ParamConfig used for Phases 1-4 (Template + Fields + Sets)."""
        return ParamConfig(
            connection=self.connection,
            template=self.template,
            fields=self.fields,
            sets=self.sets,
            execution=self.execution,
        )


class FolderCreateConfig(BaseModel):
    """Step 2 folder creation settings (00_016) with OTCS_ROOT_PARENT_FOLDER_ID .env fallback."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    name: str | None = Field(
        default=None,
        max_length=248,
        description="Name of the folder created under parent_id (defaults to template.name).",
    )
    parent_id: str = Field(
        ...,
        min_length=1,
        validation_alias=AliasChoices(
            "parent_id", "parentId", "root_parent_folder_id", "root_id"
        ),
        description="Parent folder ID (defaults to OTCS_ROOT_PARENT_FOLDER_ID from .env).",
    )
    on_exists: Literal["reuse", "error"] = "reuse"
    validate_unique: bool = Field(
        default=True,
        validation_alias=AliasChoices("validate_unique", "validate_before_create"),
        description="Verify via /api/v1/validation/nodes/names that folder does not exist before creation.",
    )

    @classmethod
    def from_env(cls) -> FolderCreateConfig:
        return cls.model_validate({})

    @model_validator(mode="before")
    @classmethod
    def _apply_env_and_expand(cls, data: Any) -> Any:
        if data is None:
            raw: dict[str, Any] = {}
        elif isinstance(data, dict):
            raw = dict(data)
        else:
            return data
        return _resolve_env_field(
            raw,
            field_key="parent_id",
            aliases=("parent_id", "parentId", "root_parent_folder_id", "root_id"),
            env_name="OTCS_ROOT_PARENT_FOLDER_ID",
            required_label="folder.parent_id",
        )

    @field_validator("on_exists", mode="before")
    @classmethod
    def _norm_exists(cls, value: Any) -> Any:
        return _normalize_policy(value)

    @field_validator("parent_id", mode="before")
    @classmethod
    def _clean_parent_id(cls, value: Any) -> str:
        text = str(value).strip() if value is not None else ""
        if not text:
            raise ValueError("folder.parent_id must not be blank.")
        return text

    @field_validator("name", mode="before")
    @classmethod
    def _clean_folder_name(cls, value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None


class CopyWebReportConfig(BaseModel):
    """Step 10 Dashboard WebReport copy settings (00_017) with .env fallback."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    original_id: str = Field(
        ...,
        min_length=1,
        validation_alias=AliasChoices(
            "original_id",
            "originalId",
            "dashboard_webreport_original_id",
            "dashboard_id",
            "webreport_id",
        ),
        description="Source Dashboard WebReport node ID (defaults to OTCS_DASHBOARD_WEBR_ORIGINAL_ID).",
    )
    name: str | None = Field(
        default=None,
        max_length=248,
        description="Optional renamed title for the copied WebReport inside the created folder.",
    )
    on_exists: Literal["reuse", "error"] = "reuse"
    validate_unique: bool = Field(
        default=True,
        validation_alias=AliasChoices("validate_unique", "validate_before_create"),
        description="Verify via /api/v1/validation/nodes/names that folder does not exist before creation.",
    )

    @classmethod
    def from_env(cls) -> CopyWebReportConfig:
        return cls.model_validate({})

    @model_validator(mode="before")
    @classmethod
    def _apply_env_and_expand(cls, data: Any) -> Any:
        if data is None:
            raw: dict[str, Any] = {}
        elif isinstance(data, dict):
            raw = dict(data)
        else:
            return data
        return _resolve_env_field(
            raw,
            field_key="original_id",
            aliases=(
                "original_id",
                "originalId",
                "dashboard_webreport_original_id",
                "dashboard_id",
                "webreport_id",
            ),
            env_name="OTCS_DASHBOARD_WEBR_ORIGINAL_ID",
            required_label="copy_webreport.original_id",
        )

    @field_validator("on_exists", mode="before")
    @classmethod
    def _norm_exists(cls, value: Any) -> Any:
        return _normalize_policy(value)

    @field_validator("original_id", mode="before")
    @classmethod
    def _clean_original_id(cls, value: Any) -> str:
        text = str(value).strip() if value is not None else ""
        if not text:
            raise ValueError("copy_webreport.original_id must not be blank.")
        return text

    @field_validator("name", mode="before")
    @classmethod
    def _clean_copy_name(cls, value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None


class ConfigDocumentConfig(BaseModel):
    """Step 11 JSON configuration text file upload settings (00_018) inside created folder."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    filename: str = Field(
        default="configuration.txt",
        min_length=1,
        max_length=248,
        validation_alias=AliasChoices("filename", "name", "config_filename"),
        description="Document name uploaded to OTCS (defaults to OTCS_CONFIG_FILENAME or configuration.txt).",
    )
    on_exists: Literal["update_version", "reuse", "error"] = "update_version"
    extra_data: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def from_env(cls) -> ConfigDocumentConfig:
        return cls.model_validate({})

    @model_validator(mode="before")
    @classmethod
    def _apply_env_and_expand(cls, data: Any) -> Any:
        if data is None:
            raw: dict[str, Any] = {}
        elif isinstance(data, dict):
            raw = dict(data)
        else:
            return data
        return _resolve_env_field(
            raw,
            field_key="filename",
            aliases=("filename", "name", "config_filename"),
            env_name="OTCS_CONFIG_FILENAME",
            required_label="config_file.filename",
            default_fallback="configuration.txt",
        )

    @field_validator("extra_data", mode="before")
    @classmethod
    def _none_extra_to_dict(cls, value: Any) -> Any:
        return {} if value is None else value

    @field_validator("filename", mode="before")
    @classmethod
    def _clean_filename(cls, value: Any) -> str:
        text = str(value).strip() if value is not None else ""
        return text or "configuration.txt"


class MasterRecordConfig(BaseModel):
    """Step 12 Master Form submission options (OTCS_MASTER_FORM_ID, scsfb_form_master)."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    form_id: str = Field(
        ...,
        min_length=1,
        validation_alias=AliasChoices("form_id", "formId", "master_form_id"),
        description="Master Form node ID (objType=223, defaults to OTCS_MASTER_FORM_ID from .env).",
    )
    ll_seq: int | None = Field(
        default=None,
        ge=1,
        validation_alias=AliasChoices("ll_seq", "LL_seq", "LL_Seq", "seq"),
        description="Optional record sequence when updating an existing Master Form row.",
    )
    is_active: str | bool = "true"
    populate_modified_on_create: bool = False
    fields: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def from_env(cls) -> MasterRecordConfig:
        return cls.model_validate({})

    @model_validator(mode="before")
    @classmethod
    def _apply_env_and_expand(cls, data: Any) -> Any:
        if data is None:
            raw: dict[str, Any] = {}
        elif isinstance(data, dict):
            raw = dict(data)
        else:
            return data
        return _resolve_env_field(
            raw,
            field_key="form_id",
            aliases=("form_id", "formId", "master_form_id"),
            env_name="OTCS_MASTER_FORM_ID",
            required_label="master_record.form_id",
        )

    @field_validator("form_id", mode="before")
    @classmethod
    def _clean_form_id(cls, value: Any) -> str:
        text = str(value).strip() if value is not None else ""
        if not text:
            raise ValueError("master_record.form_id must not be blank.")
        return text

    @field_validator("fields", mode="before")
    @classmethod
    def _none_fields_to_dict(cls, value: Any) -> Any:
        return {} if value is None else value


class AttachmentsFolderConfig(BaseModel):
    """Step 2b Attachments subfolder creation settings inside the Step 2 created folder."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    enabled: bool = True
    name: str = Field(
        default="Attachments",
        min_length=1,
        max_length=248,
        validation_alias=AliasChoices("name", "attachments_folder_name", "folder_name"),
        description="Subfolder created inside the Step 2 folder (defaults to OTCS_ATTACHMENTS_FOLDER_NAME or 'Attachments').",
    )
    on_exists: Literal["reuse", "error"] = "reuse"

    @classmethod
    def from_env(cls) -> AttachmentsFolderConfig:
        return cls.model_validate({})

    @model_validator(mode="before")
    @classmethod
    def _apply_env_and_expand(cls, data: Any) -> Any:
        if data is None:
            raw: dict[str, Any] = {}
        elif isinstance(data, dict):
            raw = dict(data)
        else:
            return data
        return _resolve_env_field(
            raw,
            field_key="name",
            aliases=("name", "attachments_folder_name", "folder_name"),
            env_name="OTCS_ATTACHMENTS_FOLDER_NAME",
            required_label="attachments_folder.name",
            default_fallback="Attachments",
        )

    @field_validator("on_exists", mode="before")
    @classmethod
    def _norm_exists(cls, value: Any) -> Any:
        return _normalize_policy(value)

    @field_validator("name", mode="before")
    @classmethod
    def _clean_att_name(cls, value: Any) -> str:
        text = str(value).strip() if value is not None else ""
        return text or "Attachments"


class V2TemplateConfig(TemplateConfig):
    """V2 Template metadata where parent_folder_id is optional (filled by Step 2 folder)."""

    parent_folder_id: str | None = None


class TemplateFormCreateV2Request(BaseModel):
    """Root schema for POST /api/v2/template-form/create with pre-validation, folder, Attachments, Copy, Config & Master."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    connection: ConnectionConfig = Field(default_factory=ConnectionConfig.from_env)
    folder: FolderCreateConfig = Field(default_factory=FolderCreateConfig.from_env)
    attachments_folder: AttachmentsFolderConfig = Field(
        default_factory=AttachmentsFolderConfig.from_env
    )
    template: V2TemplateConfig
    fields: list[FieldConfig | SetConfig] = Field(default_factory=list)
    sets: list[SetConfig] = Field(default_factory=list)
    table: V2TablePublishConfig | None = Field(default_factory=V2TablePublishConfig.from_env)
    webreport: WebReportConfig
    form: FormObjectConfig
    copy_webreport: CopyWebReportConfig = Field(default_factory=CopyWebReportConfig.from_env)
    config_file: ConfigDocumentConfig = Field(default_factory=ConfigDocumentConfig.from_env)
    master_record: MasterRecordConfig = Field(default_factory=MasterRecordConfig.from_env)
    execution: ExecutionConfig = Field(default_factory=ExecutionConfig.from_env)

    @model_validator(mode="before")
    @classmethod
    def _normalize_v2_input(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        payload = _promote_base_pipeline_keys(data)

        for section in (
            "folder",
            "attachments_folder",
            "table",
            "copy_webreport",
            "config_file",
            "master_record",
        ):
            if payload.get(section) is None:
                payload[section] = {}

        if "folder_name" in payload:
            folder_blk = dict(payload.get("folder") or {})
            folder_blk.setdefault("name", payload.pop("folder_name"))
            payload["folder"] = folder_blk
        if "root_parent_folder_id" in payload:
            folder_blk = dict(payload.get("folder") or {})
            folder_blk.setdefault("parent_id", payload.pop("root_parent_folder_id"))
            payload["folder"] = folder_blk
        if "attachments_folder_name" in payload:
            att_blk = dict(payload.get("attachments_folder") or {})
            att_blk.setdefault("name", payload.pop("attachments_folder_name"))
            payload["attachments_folder"] = att_blk
        if "verify_table_webreport_id" in payload:
            tbl_blk = dict(payload.get("table") or {})
            tbl_blk.setdefault(
                "verify_table_webreport_id", payload.pop("verify_table_webreport_id")
            )
            payload["table"] = tbl_blk
        if "dashboard_webreport_original_id" in payload:
            copy_blk = dict(payload.get("copy_webreport") or {})
            copy_blk.setdefault(
                "original_id", payload.pop("dashboard_webreport_original_id")
            )
            payload["copy_webreport"] = copy_blk
        if "config_filename" in payload:
            cfg_blk = dict(payload.get("config_file") or {})
            cfg_blk.setdefault("filename", payload.pop("config_filename"))
            payload["config_file"] = cfg_blk
        if "master_form_id" in payload:
            mr_blk = dict(payload.get("master_record") or {})
            mr_blk.setdefault("form_id", payload.pop("master_form_id"))
            payload["master_record"] = mr_blk
        return payload

    @model_validator(mode="after")
    def _default_folder_name_and_validate_storage_mode(self) -> TemplateFormCreateV2Request:
        if not self.folder.name:
            self.folder.name = self.template.name
        has_sql_table = bool(self.table and self.table.sql_table_name)
        submit_mech = str(self.form.submit_mechanism).strip()
        if not has_sql_table and submit_mech != "3":
            raise ValueError(
                f"form.submit_mechanism='3' (BlobData) is required when table.sql_table_name "
                f"is not provided; got submit_mechanism={submit_mech!r}. Provide "
                "'table.sql_table_name' or set 'form.submit_mechanism' to '3'."
            )
        if has_sql_table and submit_mech == "3":
            raise ValueError(
                "table.sql_table_name cannot be provided when form.submit_mechanism='3' (BlobData). "
                "Omit 'table.sql_table_name' for BlobData or use 'form.submit_mechanism': '1'."
            )
        return self

    def to_param_config(self, *, parent_folder_id: str) -> ParamConfig:
        """Build a concrete ParamConfig scoped to the folder created in Step 2."""
        tpl = TemplateConfig(
            name=self.template.name,
            comment=self.template.comment,
            parent_folder_id=parent_folder_id,
            ctt_id=self.template.ctt_id,
            ctt_path=self.template.ctt_path,
            template_type=self.template.template_type,
            auto_discover_create_defaults=self.template.auto_discover_create_defaults,
            on_exists=self.template.on_exists,
        )
        return ParamConfig(
            connection=self.connection,
            template=tpl,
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
