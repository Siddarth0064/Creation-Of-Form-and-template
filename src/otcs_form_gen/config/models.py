"""Pydantic models and validation rules for the dynamic param configuration."""

from __future__ import annotations

import os
import re
from typing import Any, Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)

_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-?([^}]*))?\}")

_PLACEHOLDER_SECRETS = frozenset(
    {
        "change_me",
        "changeme",
        "your_password_here",
        "your_username_here",
        "<password>",
        "<username>",
    }
)

_TYPE_ALIASES: dict[str, str] = {
    "text": "text_field",
    "text_field": "text_field",
    "textarea": "text_multiline",
    "text_area": "text_multiline",
    "text_multiline": "text_multiline",
    "multiline": "text_multiline",
    "multiline_text": "text_multiline",
    "date": "date_field",
    "date_field": "date_field",
    "int": "integer_field",
    "integer": "integer_field",
    "integer_field": "integer_field",
    "user": "user_field",
    "user_field": "user_field",
    "userfield": "user_field",
    "set": "set",
}

_COMMON_FIELD_KEYS = frozenset(
    {
        "type",
        "name",
        "label",
        "comment",
        "required",
        "show_in_search",
        "fixed_rows",
        "max_rows",
        "num_rows",
        "order_after",
        "options",
        "fields",
    }
)


_CONNECTION_ENV_DEFAULTS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("otds_domain", "OTDS_DOMAIN", ("otds_domain", "otdsdomain")),
    ("otcs_domain", "OTCS_DOMAIN", ("otcs_domain", "otcsdomain")),
    ("scheme", "OTCS_SCHEME", ("scheme",)),
    ("cs_path", "OTCS_CS_PATH", ("cs_path",)),
    ("otds_auth_path", "OTDS_AUTH_PATH", ("otds_auth_path",)),
    ("username", "OTCS_USERNAME", ("username",)),
    ("password", "OTCS_PASSWORD", ("password",)),
    ("verify_ssl", "OTCS_VERIFY_SSL", ("verify_ssl",)),
    ("timeout_seconds", "OTCS_TIMEOUT_SECONDS", ("timeout_seconds",)),
)

_EXECUTION_ENV_DEFAULTS: tuple[tuple[str, str], ...] = (
    ("dry_run", "OTCS_DRY_RUN"),
    ("strict_types", "OTCS_STRICT_TYPES"),
    ("verify_after_commit", "OTCS_VERIFY_AFTER_COMMIT"),
    ("retry_attempts", "OTCS_RETRY_ATTEMPTS"),
    ("save_debug_html", "OTCS_SAVE_DEBUG_HTML"),
    ("debug_dir", "OTCS_DEBUG_DIR"),
    ("audit_log", "OTCS_AUDIT_LOG"),
    ("audit_dir", "OTCS_AUDIT_DIR"),
)


def normalize_env_backed_sections(payload: dict[str, Any]) -> dict[str, Any]:
    """Ensure omitted or null connection/execution blocks validate from environment variables."""
    if payload.get("connection") is None:
        payload["connection"] = {}
    if payload.get("execution") is None:
        payload["execution"] = {}
    return payload


def interpolate_env_vars(value: Any) -> Any:
    """Recursively expand ${VAR}, ${VAR:default}, and ${VAR:-default} in strings."""
    if isinstance(value, str):
        def _replace(match: re.Match[str]) -> str:
            var_name = match.group(1)
            default_val = match.group(2)
            env_val = os.environ.get(var_name)
            if env_val is not None:
                return env_val
            if default_val is not None:
                return default_val
            raise ValueError(
                f"Environment variable '{var_name}' is not set and no default was provided."
            )

        return _ENV_PATTERN.sub(_replace, value)
    if isinstance(value, list):
        return [interpolate_env_vars(item) for item in value]
    if isinstance(value, dict):
        return {k: interpolate_env_vars(v) for k, v in value.items()}
    return value


def normalize_type_name(raw_type: str) -> str:
    """Normalize field type names and accept common shorthand aliases."""
    cleaned = raw_type.strip().lower().replace(" ", "_").replace("-", "_")
    return _TYPE_ALIASES.get(cleaned, cleaned)


class ConnectionConfig(BaseModel):
    """OTDS and OTCS connection settings."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    otds_domain: str = Field(
        ...,
        validation_alias=AliasChoices("otds_domain", "otdsdomain"),
        description="OTDS host:port (or full URL) for credential authentication.",
    )
    otcs_domain: str = Field(
        ...,
        validation_alias=AliasChoices("otcs_domain", "otcsdomain"),
        description="OTCS host[:port] (or full URL) hosting cs.exe.",
    )
    scheme: Literal["http", "https"] = "http"
    cs_path: str = "/otcs/cs.exe"
    otds_auth_path: str = "/otdsws/rest/authentication/credentials"
    username: str = Field(..., min_length=1)
    password: SecretStr = Field(...)
    verify_ssl: bool = True
    timeout_seconds: float = Field(default=30.0, gt=0)

    @classmethod
    def from_env(cls) -> ConnectionConfig:
        """Build ConnectionConfig resolving fields dynamically from environment / .env variables."""
        return cls.model_validate({})

    @model_validator(mode="before")
    @classmethod
    def _normalize_urls_and_env(cls, data: Any) -> Any:
        if data is None:
            resolved: dict[str, Any] = {}
        elif not isinstance(data, dict):
            return data
        else:
            resolved = interpolate_env_vars(dict(data))

        # Populate any omitted/null keys dynamically from .env / environment variables
        for target_key, env_name, aliases in _CONNECTION_ENV_DEFAULTS:
            if target_key == "scheme":
                continue  # Apply OTCS_SCHEME only if domain prefix didn't dictate http/https
            if not any(alias in resolved and resolved[alias] is not None for alias in aliases):
                env_val = os.environ.get(env_name)
                if env_val is not None and env_val.strip() != "":
                    resolved[target_key] = env_val.strip()

        for key in ("otds_domain", "otdsdomain", "otcs_domain", "otcsdomain"):
            if key in resolved and isinstance(resolved[key], str):
                raw = resolved[key].strip().rstrip("/")
                if raw.startswith("https://"):
                    if "scheme" not in resolved or resolved["scheme"] is None:
                        resolved["scheme"] = "https"
                    raw = raw[len("https://") :]
                elif raw.startswith("http://"):
                    if "scheme" not in resolved or resolved["scheme"] is None:
                        resolved["scheme"] = "http"
                    raw = raw[len("http://") :]
                resolved[key] = raw

        if "scheme" not in resolved or resolved["scheme"] is None:
            env_scheme = os.environ.get("OTCS_SCHEME")
            if env_scheme is not None and env_scheme.strip() != "":
                resolved["scheme"] = env_scheme.strip().lower()

        if "cs_path" in resolved and isinstance(resolved["cs_path"], str):
            path = resolved["cs_path"].strip()
            if not path.startswith("/"):
                path = "/" + path
            resolved["cs_path"] = path
        if "otds_auth_path" in resolved and isinstance(resolved["otds_auth_path"], str):
            path = resolved["otds_auth_path"].strip()
            if not path.startswith("/"):
                path = "/" + path
            resolved["otds_auth_path"] = path
        return resolved

    @field_validator("password")
    @classmethod
    def _validate_non_empty_password(cls, value: SecretStr) -> SecretStr:
        secret = value.get_secret_value()
        if not secret:
            raise ValueError("connection.password must not be empty.")
        if secret.strip().lower() in _PLACEHOLDER_SECRETS:
            raise ValueError(
                f"connection.password is still set to placeholder '{secret}'. "
                "Update OTCS_PASSWORD in .env or connection.password in your param JSON."
            )
        return value

    @property
    def otds_auth_url(self) -> str:
        """Full OTDS credential authentication endpoint URL."""
        return f"{self.scheme}://{self.otds_domain}{self.otds_auth_path}"

    @property
    def otcs_url(self) -> str:
        """Full OTCS cs.exe endpoint URL."""
        return f"{self.scheme}://{self.otcs_domain}{self.cs_path}"

    @property
    def otcs_rest_auth_url(self) -> str:
        """Full OTCS REST v1 authentication URL (/api/v1/auth)."""
        return f"{self.otcs_url.rstrip('/')}/api/v1/auth"

    def otcs_node_versions_url(self, node_id: str) -> str:
        """Build OTCS REST v1 node versions URL (/api/v1/nodes/{node_id}/versions)."""
        return f"{self.otcs_url.rstrip('/')}/api/v1/nodes/{str(node_id).strip()}/versions"

    @property
    def otcs_v2_nodes_url(self) -> str:
        """Full OTCS REST v2 nodes URL (/api/v2/nodes) for folder, copy, and document calls."""
        return f"{self.otcs_url.rstrip('/')}/api/v2/nodes"

    def otcs_v2_node_children_url(self, node_id: str) -> str:
        """Build OTCS REST v2 node children lookup URL (/api/v2/nodes/{node_id}/nodes)."""
        return f"{self.otcs_v2_nodes_url}/{str(node_id).strip()}/nodes"

    @property
    def otcs_v1_validate_names_url(self) -> str:
        """Full OTCS REST v1 node-name validation URL (/api/v1/validation/nodes/names)."""
        return f"{self.otcs_url.rstrip('/')}/api/v1/validation/nodes/names"

    def otcs_node_output_url(self, node_id: str) -> str:
        """Build OTCS REST v1 WebReport output URL (/api/v1/nodes/{node_id}/output)."""
        return f"{self.otcs_url.rstrip('/')}/api/v1/nodes/{str(node_id).strip()}/output"


class TemplateConfig(BaseModel):
    """Target Form Template metadata and creation policy."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    name: str = Field(..., min_length=1, max_length=248)
    comment: str = ""
    parent_folder_id: str = Field(..., min_length=1)
    ctt_id: str | None = None
    ctt_path: str | None = None
    template_type: str | None = None
    auto_discover_create_defaults: bool = True
    on_exists: Literal["error", "skip", "reuse"] = "reuse"

    @field_validator("on_exists", mode="before")
    @classmethod
    def _normalize_on_exists(cls, value: Any) -> Any:
        if isinstance(value, str) and value.strip().lower() == "sync":
            return "reuse"
        return value

    @field_validator("parent_folder_id", "ctt_id", mode="before")
    @classmethod
    def _coerce_id_str(cls, value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        if not text:
            return None
        return text

    @field_validator("name", "comment", mode="before")
    @classmethod
    def _clean_text(cls, value: Any) -> str:
        if value is None:
            return ""
        return str(value).strip()

    @model_validator(mode="before")
    @classmethod
    def _expand_env(cls, data: Any) -> Any:
        return interpolate_env_vars(data) if isinstance(data, dict) else data


class BaseAttributeConfig(BaseModel):
    """Common attributes shared by all OTCS Form Template fields and sets."""

    model_config = ConfigDict(extra="forbid")

    type: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1, max_length=248)
    label: str | dict[str, Any] | None = None
    comment: str = ""
    required: bool = False
    show_in_search: bool = True
    fixed_rows: bool = True
    max_rows: int = Field(default=1, ge=1, le=50)
    num_rows: int = Field(default=1, ge=1, le=50)
    order_after: str | None = None
    options: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _normalize_attribute_input(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        payload = interpolate_env_vars(dict(data))

        if "type" in payload and isinstance(payload["type"], str):
            payload["type"] = normalize_type_name(payload["type"])

        if "label" not in payload and "labels" in payload:
            payload["label"] = payload.pop("labels")

        # Normalize legacy flat keys (e.g. length, format, valid_values) into options
        options = dict(payload.get("options") or {})
        for key in list(payload.keys()):
            if key not in _COMMON_FIELD_KEYS:
                options.setdefault(key, payload.pop(key))
        payload["options"] = options

        # If fixed_rows wasn't explicitly passed and max_rows != num_rows, unlock rows automatically
        if "fixed_rows" not in payload:
            max_r = payload.get("max_rows", 1)
            num_r = payload.get("num_rows", 1)
            if max_r != num_r:
                payload["fixed_rows"] = False

        if payload.get("comment") is None:
            payload["comment"] = ""
        return payload

    @field_validator("label", mode="before")
    @classmethod
    def _clean_label(cls, value: Any) -> str | dict[str, Any] | None:
        if value is None:
            return None
        if isinstance(value, bool):
            raise ValueError("Attribute 'label' must be a string or mapping, not boolean.")
        if isinstance(value, dict):
            cleaned: dict[str, Any] = {}
            for k, v in value.items():
                key_s = str(k).strip()
                if key_s:
                    cleaned[key_s] = v.strip() if isinstance(v, str) else v
            return cleaned or None
        text = str(value).strip()
        return text or None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Attribute name must not be blank.")
        return cleaned

    @model_validator(mode="after")
    def _validate_row_constraints(self) -> BaseAttributeConfig:
        if self.num_rows > self.max_rows:
            raise ValueError(
                f"Attribute '{self.name}': num_rows ({self.num_rows}) cannot exceed "
                f"max_rows ({self.max_rows})."
            )
        if self.fixed_rows and self.num_rows != self.max_rows:
            raise ValueError(
                f"Attribute '{self.name}': fixed_rows=True requires num_rows ({self.num_rows}) "
                f"to equal max_rows ({self.max_rows})."
            )
        return self


class FieldConfig(BaseAttributeConfig):
    """Leaf field configuration (text_field, date_field, or future scalar/popup types)."""


class SetConfig(BaseAttributeConfig):
    """Set container configuration holding nested child fields/sets."""

    type: Literal["set"] = "set"
    fields: list[FieldConfig | SetConfig] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _ensure_set_type(cls, data: Any) -> Any:
        if isinstance(data, dict):
            payload = dict(data)
            payload.setdefault("type", "set")
            return super()._normalize_attribute_input(payload)
        return data

    @model_validator(mode="after")
    def _validate_child_names_unique(self) -> SetConfig:
        seen: set[str] = set()
        for child in self.fields:
            key = child.name.lower()
            if key in seen:
                raise ValueError(
                    f"Duplicate attribute name '{child.name}' inside set '{self.name}'."
                )
            seen.add(key)
        return self


SetConfig.model_rebuild()


class ExecutionConfig(BaseModel):
    """Runtime execution, validation, retry, and diagnostic settings."""

    model_config = ConfigDict(extra="forbid")

    dry_run: bool = False
    strict_types: bool = True
    verify_after_commit: bool = True
    retry_attempts: int = Field(default=3, ge=1, le=10)
    save_debug_html: bool = False
    debug_dir: str = "logs/debug_html"
    audit_log: bool = True
    audit_dir: str = "logs/audit"

    @classmethod
    def from_env(cls) -> ExecutionConfig:
        """Build ExecutionConfig resolving omitted fields dynamically from environment / .env."""
        return cls.model_validate({})

    @model_validator(mode="before")
    @classmethod
    def _apply_execution_env(cls, data: Any) -> Any:
        if data is None:
            resolved: dict[str, Any] = {}
        elif not isinstance(data, dict):
            return data
        else:
            resolved = interpolate_env_vars(dict(data))

        for field_name, env_name in _EXECUTION_ENV_DEFAULTS:
            if field_name not in resolved or resolved[field_name] is None:
                env_val = os.environ.get(env_name)
                if env_val is not None and env_val.strip() != "":
                    resolved[field_name] = env_val.strip()
        return resolved


class ParamConfig(BaseModel):
    """Root param JSON model driving dynamic Form Template and field creation."""

    model_config = ConfigDict(extra="forbid")

    connection: ConnectionConfig = Field(default_factory=ConnectionConfig.from_env)
    template: TemplateConfig
    fields: list[FieldConfig | SetConfig] = Field(default_factory=list)
    sets: list[SetConfig] = Field(default_factory=list)
    execution: ExecutionConfig = Field(default_factory=ExecutionConfig.from_env)

    @model_validator(mode="before")
    @classmethod
    def _route_inline_sets(cls, data: Any) -> Any:
        """Ensure inline items with type='set' inside fields[] are parsed as SetConfig."""
        if not isinstance(data, dict):
            return data
        payload = normalize_env_backed_sections(dict(data))
        raw_fields = payload.get("fields")
        if isinstance(raw_fields, list):
            normalized_fields = []
            for item in raw_fields:
                if isinstance(item, dict) and normalize_type_name(str(item.get("type", ""))) == "set":
                    normalized_fields.append({"type": "set", **item})
                else:
                    normalized_fields.append(item)
            payload["fields"] = normalized_fields
        return payload

    @model_validator(mode="after")
    def _validate_root_uniqueness_and_non_empty(self) -> ParamConfig:
        seen: set[str] = set()
        for item in self.iter_root_items():
            key = item.name.lower()
            if key in seen:
                raise ValueError(f"Duplicate top-level attribute/set name '{item.name}'.")
            seen.add(key)
        return self

    def iter_root_items(self) -> list[FieldConfig | SetConfig]:
        """Return ordered root attributes: inline fields/sets followed by top-level sets."""
        return [*self.fields, *self.sets]

    def collect_all_types(self) -> list[str]:
        """Return deduplicated list of all attribute type keys declared in the param."""
        found: list[str] = []

        def _walk(items: list[FieldConfig | SetConfig]) -> None:
            for item in items:
                if item.type not in found:
                    found.append(item.type)
                if isinstance(item, SetConfig):
                    _walk(item.fields)

        _walk(self.iter_root_items())
        return found
