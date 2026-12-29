"""End-to-end orchestration engine for dynamic OTCS Form Template & field creation."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import re
import time
from typing import Any, TypeVar
from urllib.parse import quote

TResult = TypeVar("TResult")

import httpx

from otcs_form_gen.audit import (
    audit_function,
    audit_session,
    get_current_audit_logger,
    record_audit_final_outcome,
    sanitize_for_audit,
)
from otcs_form_gen.client.exceptions import (
    AuthError,
    ConfigValidationError,
    FormParseError,
    OtcsServerError,
    TemplateExistsError,
    TemplateNotFoundError,
)
from otcs_form_gen.client.session import OtcsSession
from otcs_form_gen.config.models import (
    BaseAttributeConfig,
    ConnectionConfig,
    ExecutionConfig,
    FieldConfig,
    ParamConfig,
    SetConfig,
)
from otcs_form_gen.fields import FieldRegistry
from otcs_form_gen.parsers import (
    BrowsePageData,
    BrowseRow,
    CreateTemplateDefaults,
    FormControlField,
    FormSetSchema,
    ParsedEditForm,
    ParsedPainterForm,
    SqlOutputResponse,
    V2NodeResponse,
    VerifyTableResponse,
    build_attr_value_add_payload,
    build_attr_value_delete_payload,
    build_form_dispatch_payload,
    build_sample_submit_payload,
    extract_secure_request_token,
    find_row_by_name_and_type,
    find_template_row,
    is_duplicate_node_error,
    parse_browse_page,
    parse_create_attr_form,
    parse_create_form_step2,
    parse_create_template_form,
    parse_create_webreport_form,
    parse_edit_form_page,
    parse_form_submit_response,
    parse_functions_menu_for_form,
    parse_html,
    parse_list_data_page,
    parse_list_views_page,
    parse_painter_form,
    parse_publish_table_response,
    parse_sql_output_response,
    parse_v2_node_children_find_id,
    parse_v2_node_response,
    parse_validate_node_names_response,
    parse_verify_table_name_response,
    parse_verify_table_response,
    parse_add_webreport_version_response,
    split_fields_and_sets,
)


@dataclass(slots=True)
class AttributeExecutionItem:
    """Outcome record for a single created or skipped attribute/set."""

    name: str
    type_key: str
    attr_type_code: int
    parent_id: str
    status: str
    cache_id: str | None = None
    assigned_set_parent_id: str | None = None
    attr_id: str | None = None
    index: int | None = None
    sub_index: int | None = None
    index_path: str | None = None


@dataclass(slots=True)
class ExecutionResult:
    """Structured summary returned after an orchestrator run."""

    status: str
    template_name: str
    parent_folder_id: str
    template_obj_id: str | None = None
    template_ver_num: str = "0"
    dry_run: bool = False
    verified: bool = False
    duration_seconds: float = 0.0
    attributes: list[AttributeExecutionItem] = field(default_factory=list)
    existing_template_fields: list[dict[str, Any]] = field(default_factory=list)
    comparison: dict[str, Any] | None = None
    audit_run_id: str | None = None
    audit_log_file: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Convert result into a JSON-serializable dictionary."""
        return asdict(self)


@dataclass(slots=True)
class TableOperationResult:
    """Structured summary returned after publishing or verifying a template SQL table."""

    status: str
    template_obj_id: str
    sql_table_name: str
    template_name: str | None = None
    parent_folder_id: str | None = None
    published: bool = False
    verified: bool = False
    verify_status: str = ""
    verify_message: str = ""
    duration_seconds: float = 0.0
    audit_run_id: str | None = None
    audit_log_file: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Convert table operation result into a JSON-serializable dictionary."""
        return asdict(self)


@dataclass(slots=True)
class WebReportOperationResult:
    """Structured summary returned after creating or reusing a Custom WebReport View."""

    status: str
    template_obj_id: str
    webreport_name: str
    webreport_obj_id: str | None = None
    template_name: str | None = None
    reportview_list: str = "BlankReport"
    dry_run: bool = False
    duration_seconds: float = 0.0
    audit_run_id: str | None = None
    audit_log_file: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Convert WebReport operation result into a JSON-serializable dictionary."""
        return asdict(self)


@dataclass(slots=True)
class FormOperationResult:
    """Structured summary returned after creating or reusing an OTCS Form (objType=223)."""

    status: str
    template_obj_id: str
    form_name: str
    parent_folder_id: str
    form_obj_id: str | None = None
    webreport_name: str | None = None
    template_name: str | None = None
    storage_mechanism: str = "0"
    submit_mechanism: str = "1"
    dry_run: bool = False
    duration_seconds: float = 0.0
    audit_run_id: str | None = None
    audit_log_file: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Convert Form operation result into a JSON-serializable dictionary."""
        return asdict(self)


@dataclass(slots=True)
class TemplateFormExecutionResult:
    """Structured end-to-end summary returning all IDs and full Template View details."""

    status: str
    template_obj_id: str | None
    template_name: str
    parent_folder_id: str
    webreport_obj_id: str | None
    webreport_name: str
    form_obj_id: str | None
    form_name: str
    sql_table_name: str
    table_published: bool = False
    table_verified: bool = False
    dry_run: bool = False
    template_view: dict[str, Any] = field(default_factory=dict)
    steps: dict[str, Any] = field(default_factory=dict)
    duration_seconds: float = 0.0
    audit_run_id: str | None = None
    audit_log_file: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Convert end-to-end execution result into a JSON-serializable dictionary."""
        return asdict(self)


@dataclass(slots=True)
class NodeOperationResult:
    """Structured outcome for REST v2 node creation, copying, and document upload."""

    status: str
    node_id: str | None
    name: str
    parent_id: str
    node_type: int | None = None
    type_name: str = ""
    original_id: str | None = None
    dry_run: bool = False
    duration_seconds: float = 0.0
    audit_run_id: str | None = None
    audit_log_file: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Convert node operation result into a JSON-serializable dictionary."""
        return asdict(self)


@dataclass(slots=True)
class TemplateFormV2ExecutionResult:
    """Structured v2 end-to-end summary returning Step 8 WebReport ID, Folder, Attachments, Copy, Config & Master details."""

    status: str
    webreport_obj_id: str | None
    webreport_name: str
    created_folder_id: str | None
    created_folder_name: str
    root_parent_folder_id: str
    template_obj_id: str | None
    template_name: str
    form_obj_id: str | None
    form_name: str
    sql_table_name: str
    attachments_folder_id: str | None = None
    attachments_folder_name: str | None = None
    submit_mechanism: str = "1"
    table_published: bool = False
    table_verified: bool = False
    copied_webreport_id: str | None = None
    copied_webreport_name: str | None = None
    config_file_id: str | None = None
    config_file_name: str | None = None
    master_form_id: str | None = None
    master_record_submitted: bool = False
    master_record_message: str | None = None
    dry_run: bool = False
    message: str = ""
    template_view: dict[str, Any] = field(default_factory=dict)
    steps: dict[str, Any] = field(default_factory=dict)
    duration_seconds: float = 0.0
    audit_run_id: str | None = None
    audit_log_file: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Convert v2 end-to-end execution result into a JSON-serializable dictionary."""
        return asdict(self)


@dataclass(slots=True)
class RestTicketResult:
    """Structured outcome returned by standalone OTCS REST ticket authentication (00_010)."""

    status: str
    otcs_rest_auth_url: str
    username: str
    otcs_ticket: str
    duration_seconds: float = 0.0
    audit_run_id: str | None = None
    audit_log_file: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Convert REST ticket result into a JSON-serializable dictionary."""
        return asdict(self)


@dataclass(slots=True)
class WebReportVersionResult:
    """Structured response returned after uploading a new HTML/CSS/JS version to a WebReport."""

    status: str
    webreport_id: str
    version: int
    version_number: int
    message: str
    filename: str = "webreport_view.html"
    content_bytes: int = 0
    content_sha256: str = ""
    duration_seconds: float = 0.0
    audit_run_id: str | None = None
    audit_log_file: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Convert WebReport version result into a JSON-serializable dictionary."""
        return asdict(self)


@dataclass(slots=True)
class FormFieldsSchemaResult:
    """Endpoint 1 result: dynamic field_id -> field_name map and field metadata (incl. Sets)."""

    status: str
    form_id: str
    form_name: str
    parent_folder_id: str
    template_id: str
    template_version: str
    field_count: int
    set_count: int
    field_map: dict[str, str] = field(default_factory=dict)
    fields: list[dict[str, Any]] = field(default_factory=list)
    sets: list[dict[str, Any]] = field(default_factory=list)
    sample_submit_payload: dict[str, Any] = field(default_factory=dict)
    duration_seconds: float = 0.0
    audit_run_id: str | None = None
    audit_log_file: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Convert form fields schema result into a JSON-serializable dictionary."""
        return asdict(self)


@dataclass(slots=True)
class FormRecordDetailResult:
    """Endpoint 2 result: saved field_id, field_name, and field_value entries (incl. Sets)."""

    status: str
    form_id: str
    form_name: str
    parent_folder_id: str
    template_id: str
    template_version: str
    ll_seq: int
    field_count: int
    fields: list[dict[str, Any]] = field(default_factory=list)
    sets: list[dict[str, Any]] = field(default_factory=list)
    duration_seconds: float = 0.0
    audit_run_id: str | None = None
    audit_log_file: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Convert form edit record detail into a JSON-serializable dictionary."""
        return asdict(self)


@dataclass(slots=True)
class FormSubmitExecutionResult:
    """Endpoint 3 result: Form record create/update confirmation and metrics."""

    status: str
    mode: str
    form_id: str
    form_name: str
    parent_folder_id: str
    ll_seq: int | None
    message: str
    submitted_fields_count: int = 0
    submitted_set_rows: dict[str, int] = field(default_factory=dict)
    dry_run: bool = False
    redirect_title: str = ""
    duration_seconds: float = 0.0
    audit_run_id: str | None = None
    audit_log_file: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Convert form submit result into a JSON-serializable dictionary."""
        return asdict(self)


@dataclass(slots=True)
class FormListDataResult:
    """Endpoint 4 result: max_seq and stored records with main field IDs, names, values (no Sets)."""

    status: str
    form_id: str
    form_name: str
    parent_folder_id: str
    layout_type: str
    total_records: int
    max_seq: int
    main_field_map: dict[str, str] = field(default_factory=dict)
    records: list[dict[str, Any]] = field(default_factory=list)
    duration_seconds: float = 0.0
    audit_run_id: str | None = None
    audit_log_file: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Convert form list-data result into a JSON-serializable dictionary."""
        return asdict(self)


@dataclass(slots=True)
class TemplateSqlSchemaResult:
    """Structured SQL tables, fields, and dynamic read queries returned for SQLTableCreate=4."""

    status: str
    template_obj_id: str
    sql_table_name: str
    template_name: str | None = None
    parent_folder_id: str | None = None
    status_heading: str = ""
    table_count: int = 0
    tables: list[dict[str, Any]] = field(default_factory=list)
    main_table: dict[str, Any] | None = None
    set_tables: list[dict[str, Any]] = field(default_factory=list)
    combined_read_query: str = ""
    raw_sql: str = ""
    duration_seconds: float = 0.0
    audit_run_id: str | None = None
    audit_log_file: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Convert template SQL schema result into a JSON-serializable dictionary."""
        return asdict(self)


@audit_function(
    "Orchestrator.pre_flight_validate",
    params_extractor=lambda param: {
        "template_name": param.template.name,
        "parent_folder_id": param.template.parent_folder_id,
        "root_item_count": len(param.iter_root_items()),
        "strict_types": param.execution.strict_types,
    },
    response_extractor=lambda types: {"validated_types": types},
)
def pre_flight_validate(param: ParamConfig) -> list[str]:
    """Validate all configured field/set types and options prior to any network call."""
    validated_types: list[str] = []

    def _walk(items: list[BaseAttributeConfig | SetConfig]) -> None:
        for item in items:
            if param.execution.strict_types or FieldRegistry.is_supported(item.type):
                handler = FieldRegistry.get(item.type)
                handler.validate_options(item)
                if item.type not in validated_types:
                    validated_types.append(item.type)
            if isinstance(item, SetConfig):
                _walk(item.fields)

    _walk(param.iter_root_items())
    return validated_types


class TemplateOrchestrator:
    """Executes the OTDS -> OTCS Form Template -> View/Diff -> per-field (x.1->x.2->x.3) workflow."""

    def __init__(self, *, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport

    @staticmethod
    def _audit_ctx(
        *,
        connection: ConnectionConfig,
        exec_cfg: ExecutionConfig,
        operation: str,
        target_name: str,
        parent_folder_id: str | None = None,
        sanitized_input: Any = None,
    ):
        policy = {
            "dry_run": exec_cfg.dry_run,
            "strict_types": exec_cfg.strict_types,
            "verify_after_commit": exec_cfg.verify_after_commit,
            "retry_attempts": exec_cfg.retry_attempts,
            "save_debug_html": exec_cfg.save_debug_html,
            "audit_log": exec_cfg.audit_log,
        }
        return audit_session(
            enabled=exec_cfg.audit_log,
            audit_dir=exec_cfg.audit_dir,
            operation=operation,
            target_name=target_name,
            parent_folder_id=parent_folder_id,
            actor=connection.username,
            otds_endpoint=connection.otds_auth_url,
            otcs_endpoint=connection.otcs_url,
            execution_policy=policy,
            sanitized_input=sanitized_input,
        )

    def _run_with_audit(
        self,
        *,
        connection: ConnectionConfig,
        exec_cfg: ExecutionConfig,
        operation: str,
        qualified_fn: str,
        target_name: str,
        parent_folder_id: str | None = None,
        sanitized_input: Any = None,
        trace_params: dict[str, Any] | None = None,
        fn: Callable[[], TResult],
    ) -> TResult:
        """Execute fn inside a unified GxP audit session when execution.audit_log is enabled."""
        with self._audit_ctx(
            connection=connection,
            exec_cfg=exec_cfg,
            operation=operation,
            target_name=target_name,
            parent_folder_id=parent_folder_id,
            sanitized_input=sanitized_input,
        ) as audit:
            if audit is None:
                return fn()
            with audit.trace(operation, qualified_fn, trace_params or {}) as span:
                res = fn()
                record_audit_final_outcome(audit, res)
                span.set_response(res)
                return res

    def run(self, param: ParamConfig) -> ExecutionResult:
        """Run pre-flight checks and execute dynamic Form Template & field creation/sync."""

        def _exec() -> ExecutionResult:
            start = time.monotonic()
            pre_flight_validate(param)
            with OtcsSession(
                param.connection,
                param.execution,
                transport=self._transport,
            ) as session:
                # Steps 1 & 2: OTDS Auth + ll.GetRequestToken
                latest_token = session.authenticate()
                result, _, _ = self._run_template_sync_in_session(
                    session=session,
                    param=param,
                    latest_token=latest_token,
                    start_time=start,
                )
                return result

        return self._run_with_audit(
            connection=param.connection,
            exec_cfg=param.execution,
            operation="Orchestrator.run",
            qualified_fn="otcs_form_gen.engine.orchestrator.TemplateOrchestrator.run",
            target_name=param.template.name,
            parent_folder_id=param.template.parent_folder_id,
            sanitized_input=param,
            trace_params={
                "template_name": param.template.name,
                "parent_folder_id": param.template.parent_folder_id,
                "on_exists": param.template.on_exists,
                "dry_run": param.execution.dry_run,
            },
            fn=_exec,
        )

    @audit_function(
        "Orchestrator._run_template_sync_in_session",
        params_extractor=lambda self, *, session, param, latest_token, start_time: {
            "template_name": param.template.name,
            "parent_folder_id": param.template.parent_folder_id,
            "on_exists": param.template.on_exists,
            "dry_run": param.execution.dry_run,
            "latest_token": latest_token,
        },
        response_extractor=lambda res: {
            "status": res[0].status,
            "template_obj_id": res[0].template_obj_id,
            "verified": res[0].verified,
            "attribute_count": len(res[0].attributes),
            "latest_token": res[1],
        },
    )
    def _run_template_sync_in_session(
        self,
        *,
        session: OtcsSession,
        param: ParamConfig,
        latest_token: str,
        start_time: float,
    ) -> tuple[ExecutionResult, str, ParsedPainterForm | None]:
        """Execute template pre-check/creation/sync inside an open OtcsSession."""
        # Check whether target template already exists in parent folder
        existing_row, browse_token = self._find_template_in_folder(
            session,
            param.template.parent_folder_id,
            param.template.name,
            step_name="precheck_parent_folder",
        )
        if browse_token:
            latest_token = browse_token

        # Handle existing Form Template policy BEFORE mutations
        if existing_row is not None:
            if param.template.on_exists == "error":
                raise TemplateExistsError(
                    f"Form Template '{param.template.name}' already exists in folder "
                    f"{param.template.parent_folder_id} (objId={existing_row.data_id})."
                )
            if param.template.on_exists == "skip":
                return (
                    ExecutionResult(
                        status="would_skip" if param.execution.dry_run else "skipped",
                        template_name=param.template.name,
                        parent_folder_id=param.template.parent_folder_id,
                        template_obj_id=existing_row.data_id,
                        template_ver_num=existing_row.version_num,
                        dry_run=param.execution.dry_run,
                        duration_seconds=round(time.monotonic() - start_time, 3),
                    ),
                    latest_token,
                    None,
                )

            # View Template (03.2_View_Templates): get full structure + latest token
            obj_id = existing_row.data_id
            ver_num = existing_row.version_num
            existing_painter = self._view_template(
                session, param, obj_id, step_name="03.2_view_template"
            )
            latest_token = existing_painter.secure_request_token
            existing_structure = existing_painter.to_structure_summary()
            comparison, diff_items = self._compare_param_with_existing(
                param.iter_root_items(),
                existing_painter,
                dry_run=param.execution.dry_run,
            )

            if param.execution.dry_run:
                return (
                    ExecutionResult(
                        status=(
                            "would_reuse" if comparison["new_fields_present"] else "up_to_date"
                        ),
                        template_name=param.template.name,
                        parent_folder_id=param.template.parent_folder_id,
                        template_obj_id=obj_id,
                        template_ver_num=ver_num,
                        dry_run=True,
                        duration_seconds=round(time.monotonic() - start_time, 3),
                        attributes=diff_items,
                        existing_template_fields=existing_structure,
                        comparison=comparison,
                    ),
                    latest_token,
                    existing_painter,
                )

            # If no new fields or sets are needed, skip field creation completely
            if not comparison["new_fields_present"]:
                return (
                    ExecutionResult(
                        status="up_to_date",
                        template_name=param.template.name,
                        parent_folder_id=param.template.parent_folder_id,
                        template_obj_id=obj_id,
                        template_ver_num=ver_num,
                        verified=True,
                        duration_seconds=round(time.monotonic() - start_time, 3),
                        attributes=diff_items,
                        existing_template_fields=existing_structure,
                        comparison=comparison,
                    ),
                    latest_token,
                    existing_painter,
                )

            template_status = "reused"
        else:
            if param.execution.dry_run:
                return (
                    ExecutionResult(
                        status="would_create",
                        template_name=param.template.name,
                        parent_folder_id=param.template.parent_folder_id,
                        dry_run=True,
                        duration_seconds=round(time.monotonic() - start_time, 3),
                    ),
                    latest_token,
                    None,
                )

            # Step 3: Create Form Template (03_Creation_Form)
            latest_token = self._create_template(
                session,
                param,
                latest_token=latest_token,
            )
            # Step 4: Read Created Form Template ID (04_Read_Created_Form)
            created_row, browse_token = self._find_template_in_folder(
                session,
                param.template.parent_folder_id,
                param.template.name,
                step_name="04_read_created_template",
            )
            if created_row is None:
                raise TemplateNotFoundError(
                    f"Created Form Template '{param.template.name}' was not found in "
                    f"folder {param.template.parent_folder_id}."
                )
            obj_id = created_row.data_id
            ver_num = created_row.version_num
            latest_token = browse_token or session.refresh_request_token()
            existing_painter = None
            existing_structure = []
            comparison = None
            template_status = "created"

        known_parent_ids = (
            set(existing_painter.parent_menu_ids) if existing_painter else {"1"}
        )
        attr_results: list[AttributeExecutionItem] = []

        # Step 5: Execute x.1 -> x.2 -> x.3 ONLY for missing fields/sets
        latest_token = self._process_items(
            session=session,
            param=param,
            items=param.iter_root_items(),
            obj_id=obj_id,
            ver_num=ver_num,
            attr_parent_id="1",
            latest_token=latest_token,
            known_parent_ids=known_parent_ids,
            existing_painter=existing_painter,
            results=attr_results,
        )

        # Step 6: Optional post-commit verification
        verified = False
        final_painter: ParsedPainterForm | None = None
        if param.execution.verify_after_commit and param.iter_root_items():
            final_painter = self._view_template(
                session, param, obj_id, step_name="verify_after_commit"
            )
            missing = [
                item.name
                for item in attr_results
                if not final_painter.has_attribute(item.name, parent_id=item.parent_id)
            ]
            if missing:
                raise OtcsServerError(
                    f"Post-commit verification failed; missing attributes on template {obj_id}: {missing}",
                    step="verify_after_commit",
                )
            verified = True
            if final_painter.secure_request_token:
                latest_token = final_painter.secure_request_token
            self._sync_indices_from_painter(attr_results, final_painter)

        return (
            ExecutionResult(
                status=template_status,
                template_name=param.template.name,
                parent_folder_id=param.template.parent_folder_id,
                template_obj_id=obj_id,
                template_ver_num=ver_num,
                verified=verified,
                duration_seconds=round(time.monotonic() - start_time, 3),
                attributes=attr_results,
                existing_template_fields=existing_structure,
                comparison=comparison,
            ),
            latest_token,
            final_painter,
        )

    @audit_function(
        "Orchestrator._view_template",
        params_extractor=lambda self, session, param, obj_id, *, step_name: {
            "obj_id": obj_id,
            "step_name": step_name,
            "template_name": param.template.name,
        },
        response_extractor=lambda res: {
            "cache_id": res.cache_id,
            "attribute_count": len(res.attributes),
            "secure_request_token": res.secure_request_token,
        },
    )
    def _view_template(
        self,
        session: OtcsSession,
        param: ParamConfig,
        obj_id: str,
        *,
        step_name: str,
    ) -> ParsedPainterForm:
        """Call 03.2_View_Templates (editformtemplate) and return parsed structure + token."""
        cs_path = param.connection.cs_path
        next_url = (
            f"{cs_path}?func=ll&objId={param.template.parent_folder_id}"
            f"&objAction=browse&viewType=1"
        )
        html = session.get_page(
            {
                "func": "ll",
                "objid": obj_id,
                "objAction": "editformtemplate",
                "nexturl": next_url,
            },
            step_name=step_name,
        )
        return parse_painter_form(html)

    @audit_function(
        "Orchestrator._compare_param_with_existing",
        params_extractor=lambda self, items, existing_painter, *, dry_run: {
            "configured_root_items": [item.name for item in items],
            "existing_count": len(existing_painter.attributes),
            "dry_run": dry_run,
        },
        response_extractor=lambda res: {
            "comparison": res[0],
            "planned_count": len(res[1]),
        },
    )
    def _compare_param_with_existing(
        self,
        items: list[BaseAttributeConfig | SetConfig],
        existing_painter: ParsedPainterForm,
        *,
        dry_run: bool,
    ) -> tuple[dict[str, Any], list[AttributeExecutionItem]]:
        """Compare configured param fields/sets against the live template structure."""
        matched_existing: list[dict[str, Any]] = []
        missing_to_create: list[dict[str, Any]] = []
        planned_items: list[AttributeExecutionItem] = []

        def _walk(
            node_items: list[BaseAttributeConfig | SetConfig],
            parent_id: str,
            *,
            inside_new_set: bool = False,
            root_index: int | None = None,
            parent_index_path: str = "",
        ) -> None:
            for pos, item in enumerate(node_items, start=1):
                if parent_id == "1":
                    item_idx = pos
                    item_sub_idx: int | None = None
                    item_path = str(pos)
                else:
                    item_idx = root_index if root_index is not None else pos
                    item_sub_idx = pos
                    item_path = f"{parent_index_path}.{pos}" if parent_index_path else str(pos)

                handler = FieldRegistry.get(item.type)
                existing_attr = (
                    None
                    if inside_new_set
                    else existing_painter.get_attribute(item.name, parent_id=parent_id)
                )

                if existing_attr is not None:
                    assigned_pid = None
                    if isinstance(item, SetConfig):
                        assigned_pid = (
                            existing_attr.set_parent_id
                            or existing_painter.resolve_set_parent_id(item.name)
                        )
                        if item.fields and not assigned_pid:
                            raise FormParseError(
                                f"Existing Set '{item.name}' found, but its AttrParentID could not be resolved."
                            )

                    eff_idx = existing_attr.index if existing_attr.index is not None else item_idx
                    eff_sub_idx = (
                        existing_attr.sub_index
                        if existing_attr.sub_index is not None
                        else item_sub_idx
                    )
                    eff_path = existing_attr.index_path or item_path
                    matched_existing.append(
                        {
                            "name": item.name,
                            "type": item.type,
                            "parent_id": parent_id,
                            "attr_id": existing_attr.attr_id,
                            "index": eff_idx,
                            "sub_index": eff_sub_idx,
                            "index_path": eff_path,
                            "type_label": existing_attr.type_label,
                            "rows_info": existing_attr.rows_info,
                            "required": existing_attr.required,
                            "details": existing_attr.details,
                        }
                    )
                    planned_items.append(
                        AttributeExecutionItem(
                            name=item.name,
                            type_key=item.type,
                            attr_type_code=handler.attr_type_code,
                            parent_id=parent_id,
                            status="would_skip_existing" if dry_run else "skipped_existing",
                            assigned_set_parent_id=assigned_pid,
                            attr_id=existing_attr.attr_id,
                            index=eff_idx,
                            sub_index=eff_sub_idx,
                            index_path=eff_path,
                        )
                    )
                    if isinstance(item, SetConfig) and item.fields and assigned_pid:
                        _walk(
                            item.fields,
                            assigned_pid,
                            inside_new_set=False,
                            root_index=eff_idx,
                            parent_index_path=eff_path,
                        )
                else:
                    missing_to_create.append(
                        {
                            "name": item.name,
                            "type": item.type,
                            "parent_id": parent_id,
                            "index": item_idx,
                            "sub_index": item_sub_idx,
                            "index_path": item_path,
                        }
                    )
                    planned_items.append(
                        AttributeExecutionItem(
                            name=item.name,
                            type_key=item.type,
                            attr_type_code=handler.attr_type_code,
                            parent_id=parent_id,
                            status="would_create" if dry_run else "pending",
                            index=item_idx,
                            sub_index=item_sub_idx,
                            index_path=item_path,
                        )
                    )
                    if isinstance(item, SetConfig) and item.fields:
                        _walk(
                            item.fields,
                            f"<new_set:{item.name}>",
                            inside_new_set=True,
                            root_index=item_idx,
                            parent_index_path=item_path,
                        )

        _walk(items, "1")
        comparison = {
            "new_fields_present": bool(missing_to_create),
            "existing_count": len(existing_painter.attributes),
            "matched_existing_count": len(matched_existing),
            "missing_to_create_count": len(missing_to_create),
            "matched_existing": matched_existing,
            "missing_to_create": missing_to_create,
        }
        return comparison, planned_items

    def _browse_folder_page(
        self,
        session: OtcsSession,
        folder_id: str,
        *,
        page: int | None = None,
        step_name: str,
    ) -> BrowsePageData:
        params = {
            "func": "ll",
            "objid": folder_id,
            "objAction": "browse",
            "sort": "name",
            "viewType": "1",
        }
        if page is not None and page > 1:
            params["page"] = str(page)
        html = session.get_page(params, step_name=step_name)
        return parse_browse_page(html)

    @audit_function(
        "Orchestrator._find_row_in_folder",
        params_extractor=lambda self, session, folder_id, item_name, *, obj_type, type_name=None, step_name: {
            "folder_id": folder_id,
            "item_name": item_name,
            "obj_type": obj_type,
            "type_name": type_name,
            "step_name": step_name,
        },
        response_extractor=lambda res: {
            "found": res[0] is not None,
            "data_id": res[0].data_id if res[0] else None,
            "folder_name": res[2],
            "latest_token": res[1],
        },
    )
    def _find_row_in_folder(
        self,
        session: OtcsSession,
        folder_id: str,
        item_name: str,
        *,
        obj_type: str,
        type_name: str | None = None,
        step_name: str,
    ) -> tuple[BrowseRow | None, str | None, str]:
        first_page = self._browse_folder_page(session, folder_id, step_name=step_name)
        latest_token = first_page.secure_request_token
        folder_name = first_page.folder_name
        row = find_row_by_name_and_type(
            first_page.rows,
            item_name,
            obj_type=obj_type,
            type_name=type_name,
        )
        if row is not None or first_page.total_pages <= 1:
            return row, latest_token, folder_name

        for page_num in range(2, first_page.total_pages + 1):
            next_page = self._browse_folder_page(
                session,
                folder_id,
                page=page_num,
                step_name=f"{step_name}_page_{page_num}",
            )
            latest_token = next_page.secure_request_token or latest_token
            folder_name = folder_name or next_page.folder_name
            row = find_row_by_name_and_type(
                next_page.rows,
                item_name,
                obj_type=obj_type,
                type_name=type_name,
            )
            if row is not None:
                return row, latest_token, folder_name
        return None, latest_token, folder_name

    def _find_template_in_folder(
        self,
        session: OtcsSession,
        folder_id: str,
        template_name: str,
        *,
        step_name: str,
    ) -> tuple[BrowseRow | None, str | None]:
        row, latest_token, _ = self._find_row_in_folder(
            session,
            folder_id,
            template_name,
            obj_type="230",
            type_name="Form Template",
            step_name=step_name,
        )
        return row, latest_token

    @audit_function(
        "Orchestrator._create_template",
        params_extractor=lambda self, session, param, *, latest_token: {
            "template_name": param.template.name,
            "parent_folder_id": param.template.parent_folder_id,
            "auto_discover_create_defaults": param.template.auto_discover_create_defaults,
            "latest_token": latest_token,
        },
        response_extractor=lambda tok: {"latest_token": tok},
    )
    def _create_template(
        self,
        session: OtcsSession,
        param: ParamConfig,
        *,
        latest_token: str,
    ) -> str:
        tpl = param.template
        cs_path = param.connection.cs_path
        defaults = CreateTemplateDefaults(form_fields={}, secure_request_token=None)

        if tpl.auto_discover_create_defaults and (
            tpl.ctt_path is None or tpl.template_type is None
        ):
            create_page_html = session.get_page(
                {
                    "func": "ll",
                    "objType": "230",
                    "objAction": "create",
                    "parentId": tpl.parent_folder_id,
                },
                step_name="03a_fetch_create_template_defaults",
            )
            defaults = parse_create_template_form(create_page_html)
            if defaults.secure_request_token:
                latest_token = defaults.secure_request_token

        df = defaults.form_fields
        browse_next_url = (
            f"{cs_path}?func=ll&objid={tpl.parent_folder_id}&objAction=browse&sort=name&viewType=1"
        )
        payload: dict[str, str] = {
            "func": df.get("func", "ll"),
            "objType": df.get("objType", "230"),
            "objAction": "create2",
            "parentId": tpl.parent_folder_id,
            "noApplet": df.get("noApplet", "false"),
            "secureRequestToken": latest_token,
            "nextURL": browse_next_url,
            "name": tpl.name,
            "comment": tpl.comment,
            "InheritRequired": df.get("InheritRequired", "0"),
            "CREATE_Required": df.get("CREATE_Required", "1"),
            "CREATE_Edited": df.get("CREATE_Edited", "0"),
            "CREATE_ChangeCacheID": df.get("CREATE_ChangeCacheID", ""),
            "CREATE_CacheID": df.get("CREATE_CacheID", "0"),
            "CREATE_VerNum": df.get("CREATE_VerNum", "0"),
            "CREATE_CatNames": df.get("CREATE_CatNames", ""),
            "CatNamesList": df.get("CatNamesList", "{}"),
            "CTT_ID": tpl.ctt_id or df.get("CTT_ID") or tpl.parent_folder_id,
            "CTT_PathSaved": (
                tpl.ctt_path if tpl.ctt_path is not None else df.get("CTT_PathSaved", "")
            ),
            "CTT_Path": tpl.ctt_path if tpl.ctt_path is not None else df.get("CTT_Path", ""),
        }
        template_type = tpl.template_type if tpl.template_type is not None else df.get("templatetype")
        if template_type is not None:
            payload["templatetype"] = template_type

        resp_html = session.post_form(payload, step_name="03_create_template")
        resp_doc = parse_html(resp_html)
        next_token = extract_secure_request_token(resp_doc)
        return next_token or latest_token

    @audit_function(
        "Orchestrator._process_items",
        params_extractor=lambda self, *, session, param, items, obj_id, ver_num, attr_parent_id, latest_token, known_parent_ids, existing_painter, results, root_index=None, parent_index_path="": {
            "obj_id": obj_id,
            "attr_parent_id": attr_parent_id,
            "items": [{"name": i.name, "type": i.type} for i in items],
            "root_index": root_index,
            "parent_index_path": parent_index_path,
            "latest_token": latest_token,
        },
        response_extractor=lambda tok: {"latest_token": tok},
    )
    def _process_items(
        self,
        *,
        session: OtcsSession,
        param: ParamConfig,
        items: list[BaseAttributeConfig | SetConfig],
        obj_id: str,
        ver_num: str,
        attr_parent_id: str,
        latest_token: str,
        known_parent_ids: set[str],
        existing_painter: ParsedPainterForm | None,
        results: list[AttributeExecutionItem],
        root_index: int | None = None,
        parent_index_path: str = "",
    ) -> str:
        cs_path = param.connection.cs_path
        parent_folder_id = param.template.parent_folder_id
        browse_next_url = (
            f"{cs_path}?func=ll&objid={parent_folder_id}&objAction=browse&sort=name"
        )
        edit_next_url = (
            f"{cs_path}?func=ll&objId={obj_id}&objAction=editformtemplate"
            f"&nexturl={quote(browse_next_url, safe='')}"
        )

        for pos, item in enumerate(items, start=1):
            if attr_parent_id == "1":
                item_idx = pos
                item_sub_idx: int | None = None
                item_path = str(pos)
            else:
                item_idx = root_index if root_index is not None else pos
                item_sub_idx = pos
                item_path = f"{parent_index_path}.{pos}" if parent_index_path else str(pos)

            handler = FieldRegistry.get(item.type)

            # Skip already-present attributes during 'reuse' mode (scoped by parent_id)
            existing_attr = (
                existing_painter.get_attribute(item.name, parent_id=attr_parent_id)
                if existing_painter is not None
                else None
            )
            if existing_attr is not None:
                assigned_set_pid: str | None = None
                if isinstance(item, SetConfig):
                    assigned_set_pid = (
                        existing_attr.set_parent_id
                        or existing_painter.resolve_set_parent_id(item.name)
                    )
                eff_idx = existing_attr.index if existing_attr.index is not None else item_idx
                eff_sub_idx = (
                    existing_attr.sub_index if existing_attr.sub_index is not None else item_sub_idx
                )
                eff_path = existing_attr.index_path or item_path
                results.append(
                    AttributeExecutionItem(
                        name=item.name,
                        type_key=item.type,
                        attr_type_code=handler.attr_type_code,
                        parent_id=attr_parent_id,
                        status="skipped_existing",
                        assigned_set_parent_id=assigned_set_pid,
                        attr_id=existing_attr.attr_id,
                        index=eff_idx,
                        sub_index=eff_sub_idx,
                        index_path=eff_path,
                    )
                )
                if isinstance(item, SetConfig) and item.fields:
                    if not assigned_set_pid:
                        raise FormParseError(
                            f"Existing Set '{item.name}' found, but its AttrParentID could not be resolved."
                        )
                    latest_token = self._process_items(
                        session=session,
                        param=param,
                        items=item.fields,
                        obj_id=obj_id,
                        ver_num=ver_num,
                        attr_parent_id=assigned_set_pid,
                        latest_token=latest_token,
                        known_parent_ids=known_parent_ids,
                        existing_painter=existing_painter,
                        results=results,
                        root_index=eff_idx,
                        parent_index_path=eff_path,
                    )
                continue

            # Step x.1: Create attribute form (AttrCreate)
            attr_create_payload = {
                "func": "ll",
                "objId": obj_id,
                "VerNum": ver_num,
                "objAction": "AttrCreate",
                "CacheID": "0",
                "nextURL": edit_next_url,
                "readOnly": "false",
                "AttrID": "",
                "AttrType": str(handler.attr_type_code),
                "AttrParentID": attr_parent_id,
                "AttrFieldName": "",
                "AttrFieldIndex": "",
                "secureRequestToken": latest_token,
            }
            step1_html = session.post_form(
                attr_create_payload,
                step_name=f"x1_create_{item.name}",
            )
            create_form = parse_create_attr_form(step1_html)

            # Step x.2: Add attribute (attrcreate2) using x.1's CacheID & secureRequestToken
            attr_add_payload = handler.build_attrcreate2_payload(
                item,
                create_form,
                next_url=browse_next_url,
            )
            step2_html = session.post_form(
                attr_add_payload,
                step_name=f"x2_add_{item.name}",
            )
            painter = parse_painter_form(step2_html)
            created_attr = painter.get_attribute(item.name, parent_id=attr_parent_id)
            if created_attr is None:
                raise OtcsServerError(
                    f"Attribute '{item.name}' was not present in PainterForm after attrcreate2.",
                    step=f"x2_add_{item.name}",
                )

            assigned_set_pid = None
            if isinstance(item, SetConfig):
                assigned_set_pid = created_attr.set_parent_id or painter.resolve_set_parent_id(
                    item.name, previous_parent_ids=known_parent_ids
                )
                known_parent_ids.update(painter.parent_menu_ids)
                if item.fields and not assigned_set_pid:
                    raise FormParseError(
                        f"Created Set '{item.name}' in PainterForm, but could not discover its AttrParentID."
                    )

            # Step x.3: Submit template change (EditTemplate2) using x.2's CacheID & token
            submit_payload = dict(painter.control_inputs)
            submit_payload["objAction"] = "EditTemplate2"
            submit_payload["CacheID"] = painter.cache_id
            submit_payload["secureRequestToken"] = painter.secure_request_token
            step3_html = session.post_form(
                submit_payload,
                step_name=f"x3_submit_{item.name}",
            )
            step3_doc = parse_html(step3_html)
            latest_token = (
                extract_secure_request_token(step3_doc) or session.refresh_request_token()
            )

            results.append(
                AttributeExecutionItem(
                    name=item.name,
                    type_key=item.type,
                    attr_type_code=handler.attr_type_code,
                    parent_id=attr_parent_id,
                    status="created",
                    cache_id=painter.cache_id,
                    assigned_set_parent_id=assigned_set_pid,
                    attr_id=created_attr.attr_id,
                    index=item_idx,
                    sub_index=item_sub_idx,
                    index_path=item_path,
                )
            )

            if isinstance(item, SetConfig) and item.fields and assigned_set_pid:
                # Newly created Set has no existing children in existing_painter
                latest_token = self._process_items(
                    session=session,
                    param=param,
                    items=item.fields,
                    obj_id=obj_id,
                    ver_num=ver_num,
                    attr_parent_id=assigned_set_pid,
                    latest_token=latest_token,
                    known_parent_ids=known_parent_ids,
                    existing_painter=None,
                    results=results,
                    root_index=item_idx,
                    parent_index_path=item_path,
                )

        return latest_token

    @staticmethod
    def _sync_indices_from_painter(
        results: list[AttributeExecutionItem],
        painter: ParsedPainterForm,
    ) -> None:
        """Update attr_id, index, sub_index, and index_path from live PainterForm order."""
        audit = get_current_audit_logger()

        def _sync() -> None:
            for item in results:
                live_attr = painter.get_attribute(item.name, parent_id=item.parent_id)
                if live_attr is None:
                    continue
                item.attr_id = live_attr.attr_id
                if live_attr.index is not None:
                    item.index = live_attr.index
                item.sub_index = live_attr.sub_index
                if live_attr.index_path:
                    item.index_path = live_attr.index_path

        if audit is None:
            _sync()
            return

        with audit.trace(
            "Orchestrator._sync_indices_from_painter",
            "otcs_form_gen.engine.orchestrator.TemplateOrchestrator._sync_indices_from_painter",
            {"attribute_count": len(results), "painter_attributes": len(painter.attributes)},
        ) as span:
            _sync()
            span.set_response(
                [
                    {
                        "name": a.name,
                        "attr_id": a.attr_id,
                        "parent_id": a.parent_id,
                        "index": a.index,
                        "sub_index": a.sub_index,
                        "index_path": a.index_path,
                    }
                    for a in results
                ]
            )

    def _verify_template(
        self,
        session: OtcsSession,
        param: ParamConfig,
        obj_id: str,
        results: list[AttributeExecutionItem],
    ) -> bool:
        painter = self._view_template(
            session, param, obj_id, step_name="verify_after_commit"
        )
        missing = [
            item.name
            for item in results
            if not painter.has_attribute(item.name, parent_id=item.parent_id)
        ]
        if missing:
            raise OtcsServerError(
                f"Post-commit verification failed; missing attributes on template {obj_id}: {missing}",
                step="verify_after_commit",
            )
        return True

    def publish_template(
        self,
        connection: ConnectionConfig,
        *,
        sql_table_name: str,
        template_obj_id: str | None = None,
        template_name: str | None = None,
        parent_folder_id: str | None = None,
        verify: bool = True,
        execution: ExecutionConfig | None = None,
    ) -> TableOperationResult:
        """Execute 1. authenticate_otds -> 2. fetch_secure_request_token -> 3. Publish -> 4. Verify."""
        exec_cfg = execution or ExecutionConfig.from_env()
        target = template_name or template_obj_id or sql_table_name

        def _exec() -> TableOperationResult:
            start = time.monotonic()
            with OtcsSession(connection, exec_cfg, transport=self._transport) as session:
                # Steps 1 & 2: OTDS auth + GetRequestToken
                latest_token = session.authenticate()
                obj_id, resolved_name, latest_token = self._resolve_table_target_template(
                    session,
                    template_obj_id=template_obj_id,
                    template_name=template_name,
                    parent_folder_id=parent_folder_id,
                    latest_token=latest_token,
                )
                result, _ = self._publish_and_verify_in_session(
                    session=session,
                    connection=connection,
                    obj_id=obj_id,
                    resolved_name=resolved_name,
                    parent_folder_id=parent_folder_id,
                    sql_table_name=sql_table_name,
                    latest_token=latest_token,
                    verify=verify,
                    start_time=start,
                )
                return result

        params_summary = {
            "sql_table_name": sql_table_name,
            "template_obj_id": template_obj_id,
            "template_name": template_name,
            "parent_folder_id": parent_folder_id,
            "verify": verify,
        }
        return self._run_with_audit(
            connection=connection,
            exec_cfg=exec_cfg,
            operation="Orchestrator.publish_template",
            qualified_fn="otcs_form_gen.engine.orchestrator.TemplateOrchestrator.publish_template",
            target_name=target,
            parent_folder_id=parent_folder_id,
            sanitized_input={"connection": connection, **params_summary, "execution": exec_cfg},
            trace_params=params_summary,
            fn=_exec,
        )

    @audit_function(
        "Orchestrator._publish_and_verify_in_session",
        params_extractor=lambda self, *, session, connection, obj_id, resolved_name, parent_folder_id, sql_table_name, latest_token, verify, start_time: {
            "obj_id": obj_id,
            "template_name": resolved_name,
            "parent_folder_id": parent_folder_id,
            "sql_table_name": sql_table_name,
            "verify": verify,
            "latest_token": latest_token,
        },
        response_extractor=lambda res: {"table_result": res[0], "latest_token": res[1]},
    )
    def _publish_and_verify_in_session(
        self,
        *,
        session: OtcsSession,
        connection: ConnectionConfig,
        obj_id: str,
        resolved_name: str | None,
        parent_folder_id: str | None,
        sql_table_name: str,
        latest_token: str,
        verify: bool,
        start_time: float,
    ) -> tuple[TableOperationResult, str]:
        """Publish SQL table (SQLTableCreate=1) and optionally verify (SQLTableCreate=3)."""
        publish_payload = self._build_create_table2_payload(
            connection=connection,
            obj_id=obj_id,
            parent_folder_id=parent_folder_id,
            sql_table_name=sql_table_name,
            sql_table_create="1",
            secure_request_token=latest_token,
        )
        publish_html = session.post_form(
            publish_payload, step_name="00_01_publish_template"
        )
        publish_res = parse_publish_table_response(publish_html)
        latest_token = (
            publish_res.secure_request_token or session.refresh_request_token()
        )

        if verify:
            verify_res = self._execute_verify_table(
                session=session,
                connection=connection,
                obj_id=obj_id,
                parent_folder_id=parent_folder_id,
                sql_table_name=sql_table_name,
                secure_request_token=latest_token,
            )
            latest_token = (
                verify_res.secure_request_token or session.refresh_request_token()
            )
            status = (
                "published_and_verified"
                if verify_res.verified
                else "publish_verification_failed"
            )
            return (
                TableOperationResult(
                    status=status,
                    template_obj_id=obj_id,
                    template_name=resolved_name,
                    parent_folder_id=parent_folder_id,
                    sql_table_name=sql_table_name,
                    published=True,
                    verified=verify_res.verified,
                    verify_status=verify_res.status_heading,
                    verify_message=verify_res.message,
                    duration_seconds=round(time.monotonic() - start_time, 3),
                ),
                latest_token,
            )

        return (
            TableOperationResult(
                status="published",
                template_obj_id=obj_id,
                template_name=resolved_name,
                parent_folder_id=parent_folder_id,
                sql_table_name=sql_table_name,
                published=True,
                verified=False,
                verify_status=publish_res.status_heading,
                verify_message=publish_res.message,
                duration_seconds=round(time.monotonic() - start_time, 3),
            ),
            latest_token,
        )

    def create_webreport_view(
        self,
        connection: ConnectionConfig,
        *,
        webreport_name: str,
        template_obj_id: str | None = None,
        template_name: str | None = None,
        parent_folder_id: str | None = None,
        comment: str = "",
        reportview_list: str = "BlankReport",
        on_exists: str = "reuse",
        execution: ExecutionConfig | None = None,
    ) -> WebReportOperationResult:
        """Standalone operation: create or reuse a Custom WebReport View (objType=30303) inside a Form Template."""
        exec_cfg = execution or ExecutionConfig.from_env()

        def _exec() -> WebReportOperationResult:
            start = time.monotonic()
            with OtcsSession(connection, exec_cfg, transport=self._transport) as session:
                latest_token = session.authenticate()
                obj_id, resolved_name, latest_token = self._resolve_table_target_template(
                    session,
                    template_obj_id=template_obj_id,
                    template_name=template_name,
                    parent_folder_id=parent_folder_id,
                    latest_token=latest_token,
                )
                res, _ = self._create_webreport_view_in_session(
                    session=session,
                    connection=connection,
                    obj_id=obj_id,
                    template_name=resolved_name,
                    parent_folder_id=parent_folder_id,
                    webreport_name=webreport_name,
                    comment=comment,
                    reportview_list=reportview_list,
                    on_exists=on_exists,
                    latest_token=latest_token,
                    start_time=start,
                )
                return res

        params_summary = {
            "webreport_name": webreport_name,
            "template_obj_id": template_obj_id,
            "template_name": template_name,
            "parent_folder_id": parent_folder_id,
            "reportview_list": reportview_list,
            "on_exists": on_exists,
        }
        return self._run_with_audit(
            connection=connection,
            exec_cfg=exec_cfg,
            operation="Orchestrator.create_webreport_view",
            qualified_fn="otcs_form_gen.engine.orchestrator.TemplateOrchestrator.create_webreport_view",
            target_name=webreport_name,
            parent_folder_id=parent_folder_id,
            sanitized_input={"connection": connection, **params_summary, "execution": exec_cfg},
            trace_params=params_summary,
            fn=_exec,
        )

    def create_form(
        self,
        connection: ConnectionConfig,
        *,
        form_name: str,
        template_obj_id: str | None = None,
        template_name: str | None = None,
        template_parent_folder_id: str | None = None,
        form_parent_folder_id: str | None = None,
        webreport_name: str | None = None,
        comment: str = "",
        storage_mechanism: str = "0",
        submit_mechanism: str = "1",
        on_exists: str = "reuse",
        execution: ExecutionConfig | None = None,
    ) -> FormOperationResult:
        """Standalone operation: create or reuse an OTCS Form (objType=223) from a Form Template."""
        exec_cfg = execution or ExecutionConfig.from_env()
        lookup_folder = template_parent_folder_id or form_parent_folder_id

        def _exec() -> FormOperationResult:
            start = time.monotonic()
            with OtcsSession(connection, exec_cfg, transport=self._transport) as session:
                latest_token = session.authenticate()
                obj_id, resolved_name, latest_token = self._resolve_table_target_template(
                    session,
                    template_obj_id=template_obj_id,
                    template_name=template_name,
                    parent_folder_id=lookup_folder,
                    latest_token=latest_token,
                )
                res, _ = self._create_form_in_session(
                    session=session,
                    connection=connection,
                    obj_id=obj_id,
                    template_name=resolved_name,
                    template_parent_folder_id=lookup_folder,
                    form_parent_folder_id=form_parent_folder_id,
                    form_name=form_name,
                    webreport_name=webreport_name,
                    comment=comment,
                    storage_mechanism=storage_mechanism,
                    submit_mechanism=submit_mechanism,
                    on_exists=on_exists,
                    latest_token=latest_token,
                    start_time=start,
                )
                return res

        params_summary = {
            "form_name": form_name,
            "template_obj_id": template_obj_id,
            "template_name": template_name,
            "template_parent_folder_id": template_parent_folder_id,
            "form_parent_folder_id": form_parent_folder_id,
            "webreport_name": webreport_name,
            "storage_mechanism": storage_mechanism,
            "submit_mechanism": submit_mechanism,
            "on_exists": on_exists,
        }
        return self._run_with_audit(
            connection=connection,
            exec_cfg=exec_cfg,
            operation="Orchestrator.create_form",
            qualified_fn="otcs_form_gen.engine.orchestrator.TemplateOrchestrator.create_form",
            target_name=form_name,
            parent_folder_id=lookup_folder,
            sanitized_input={"connection": connection, **params_summary, "execution": exec_cfg},
            trace_params=params_summary,
            fn=_exec,
        )

    def create_template_form_end_to_end(
        self,
        param: ParamConfig,
        *,
        sql_table_name: str,
        verify_table: bool = True,
        webreport_name: str,
        webreport_comment: str = "",
        reportview_list: str = "BlankReport",
        webreport_on_exists: str = "reuse",
        form_name: str,
        form_comment: str = "",
        form_parent_folder_id: str | None = None,
        storage_mechanism: str = "0",
        submit_mechanism: str = "1",
        form_on_exists: str = "reuse",
    ) -> TemplateFormExecutionResult:
        """Execute full 8-phase flow: Auth -> Token -> Template -> Fields -> SQL Table -> Verify -> WebReport -> Form."""
        target_form_folder = form_parent_folder_id or param.template.parent_folder_id

        def _exec() -> TemplateFormExecutionResult:
            start = time.monotonic()
            pre_flight_validate(param)

            with OtcsSession(
                param.connection,
                param.execution,
                transport=self._transport,
            ) as session:
                # Phases 1 & 2: OTDS auth + fetch_secure_request_token
                latest_token = session.authenticate()

                # Phases 3 & 4: Create/Sync Form Template & Fields/Sets
                tpl_res, latest_token, painter_snapshot = self._run_template_sync_in_session(
                    session=session,
                    param=param,
                    latest_token=latest_token,
                    start_time=start,
                )

                if param.execution.dry_run:
                    template_view = (
                        {
                            "template_obj_id": tpl_res.template_obj_id,
                            "template_name": param.template.name,
                            "field_count": len(tpl_res.existing_template_fields),
                            "fields": tpl_res.existing_template_fields,
                        }
                        if tpl_res.existing_template_fields
                        else {}
                    )
                    return TemplateFormExecutionResult(
                        status="would_execute",
                        template_obj_id=tpl_res.template_obj_id,
                        template_name=param.template.name,
                        parent_folder_id=param.template.parent_folder_id,
                        webreport_obj_id=None,
                        webreport_name=webreport_name,
                        form_obj_id=None,
                        form_name=form_name,
                        sql_table_name=sql_table_name,
                        table_published=False,
                        table_verified=False,
                        dry_run=True,
                        template_view=template_view,
                        steps={"template": tpl_res.to_dict()},
                        duration_seconds=round(time.monotonic() - start, 3),
                    )

                obj_id = tpl_res.template_obj_id
                if not obj_id:
                    raise TemplateNotFoundError(
                        f"Form Template '{param.template.name}' did not yield a template_obj_id."
                    )

                # Capture full Template View (all fields, types, IDs) via 03.2_View_Templates if not already fetched
                if painter_snapshot is None:
                    painter_snapshot = self._view_template(
                        session, param, obj_id, step_name="03.2_view_template_full"
                    )
                    if painter_snapshot.secure_request_token:
                        latest_token = painter_snapshot.secure_request_token
                    self._sync_indices_from_painter(tpl_res.attributes, painter_snapshot)

                template_view: dict[str, Any] = {
                    "template_obj_id": obj_id,
                    "template_name": param.template.name,
                    "field_count": len(painter_snapshot.attributes),
                    "fields": painter_snapshot.to_structure_summary(),
                }

                # Phases 5 & 6: Publish SQL table & Verify Template Schema
                table_start = time.monotonic()
                table_res, latest_token = self._publish_and_verify_in_session(
                    session=session,
                    connection=param.connection,
                    obj_id=obj_id,
                    resolved_name=param.template.name,
                    parent_folder_id=param.template.parent_folder_id,
                    sql_table_name=sql_table_name,
                    latest_token=latest_token,
                    verify=verify_table,
                    start_time=table_start,
                )

                # Phase 7: Create / Reuse WebReport View inside Template
                wr_start = time.monotonic()
                wr_res, latest_token = self._create_webreport_view_in_session(
                    session=session,
                    connection=param.connection,
                    obj_id=obj_id,
                    template_name=param.template.name,
                    parent_folder_id=param.template.parent_folder_id,
                    webreport_name=webreport_name,
                    comment=webreport_comment,
                    reportview_list=reportview_list,
                    on_exists=webreport_on_exists,
                    latest_token=latest_token,
                    start_time=wr_start,
                )

                # Phase 8: Create / Reuse Form linked to Template & WebReport
                form_start = time.monotonic()
                form_res, _ = self._create_form_in_session(
                    session=session,
                    connection=param.connection,
                    obj_id=obj_id,
                    template_name=param.template.name,
                    template_parent_folder_id=param.template.parent_folder_id,
                    form_parent_folder_id=target_form_folder,
                    form_name=form_name,
                    webreport_name=wr_res.webreport_name,
                    comment=form_comment,
                    storage_mechanism=storage_mechanism,
                    submit_mechanism=submit_mechanism,
                    on_exists=form_on_exists,
                    latest_token=latest_token,
                    start_time=form_start,
                )

                return TemplateFormExecutionResult(
                    status="completed",
                    template_obj_id=obj_id,
                    template_name=param.template.name,
                    parent_folder_id=param.template.parent_folder_id,
                    webreport_obj_id=wr_res.webreport_obj_id,
                    webreport_name=wr_res.webreport_name,
                    form_obj_id=form_res.form_obj_id,
                    form_name=form_res.form_name,
                    sql_table_name=sql_table_name,
                    table_published=table_res.published,
                    table_verified=table_res.verified,
                    dry_run=False,
                    template_view=template_view,
                    steps={
                        "template": tpl_res.to_dict(),
                        "table": table_res.to_dict(),
                        "webreport": wr_res.to_dict(),
                        "form": form_res.to_dict(),
                    },
                    duration_seconds=round(time.monotonic() - start, 3),
                )

        pipeline_params = {
            "template_name": param.template.name,
            "parent_folder_id": param.template.parent_folder_id,
            "sql_table_name": sql_table_name,
            "verify_table": verify_table,
            "webreport_name": webreport_name,
            "form_name": form_name,
            "form_parent_folder_id": target_form_folder,
            "dry_run": param.execution.dry_run,
        }
        return self._run_with_audit(
            connection=param.connection,
            exec_cfg=param.execution,
            operation="Orchestrator.create_template_form_end_to_end",
            qualified_fn="otcs_form_gen.engine.orchestrator.TemplateOrchestrator.create_template_form_end_to_end",
            target_name=param.template.name,
            parent_folder_id=param.template.parent_folder_id,
            sanitized_input={
                "param": param,
                "table": {"sql_table_name": sql_table_name, "verify": verify_table},
                "webreport": {
                    "name": webreport_name,
                    "comment": webreport_comment,
                    "reportview_list": reportview_list,
                    "on_exists": webreport_on_exists,
                },
                "form": {
                    "name": form_name,
                    "comment": form_comment,
                    "parent_folder_id": target_form_folder,
                    "storage_mechanism": storage_mechanism,
                    "submit_mechanism": submit_mechanism,
                    "on_exists": form_on_exists,
                },
            },
            trace_params=pipeline_params,
            fn=_exec,
        )

    def create_template_form_v2_end_to_end(
        self,
        *,
        connection: ConnectionConfig,
        execution: ExecutionConfig,
        root_parent_folder_id: str,
        folder_name: str,
        folder_on_exists: str = "reuse",
        validate_folder_unique: bool = True,
        attachments_folder_name: str = "Attachments",
        attachments_folder_on_exists: str = "reuse",
        create_attachments_folder: bool = True,
        template_param_builder: Callable[[str], ParamConfig],
        sql_table_name: str | None = None,
        verify_table: bool = True,
        validate_table_unique: bool = True,
        verify_table_webreport_id: str | None = None,
        webreport_name: str,
        webreport_comment: str = "",
        reportview_list: str = "BlankReport",
        webreport_on_exists: str = "reuse",
        form_name: str,
        form_comment: str = "",
        form_parent_folder_id: str | None = None,
        storage_mechanism: str = "0",
        submit_mechanism: str = "1",
        form_on_exists: str = "reuse",
        copy_webreport_original_id: str,
        copy_webreport_name: str | None = None,
        copy_webreport_on_exists: str = "reuse",
        config_filename: str = "configuration.txt",
        config_on_exists: str = "update_version",
        config_extra_data: dict[str, Any] | None = None,
        master_form_id: str,
        master_ll_seq: int | None = None,
        master_is_active: str | bool = "true",
        master_populate_modified_on_create: bool = False,
        master_fields_overrides: dict[str, Any] | None = None,
    ) -> TemplateFormV2ExecutionResult:
        """Execute end-to-end v2 provisioning with pre-validation, optional SQL/BlobData, Attachments & config labels."""
        has_custom_sql_table = bool(sql_table_name and sql_table_name.strip())
        clean_submit_mech = str(submit_mechanism).strip()
        if not has_custom_sql_table and clean_submit_mech != "3":
            raise ConfigValidationError(
                f"form.submit_mechanism='3' (BlobData) is required when table.sql_table_name "
                f"is not provided; got submit_mechanism={clean_submit_mech!r}. Provide "
                "'sql_table_name' or pass submit_mechanism='3'."
            )
        if has_custom_sql_table and clean_submit_mech == "3":
            raise ConfigValidationError(
                "table.sql_table_name cannot be provided when form.submit_mechanism='3' (BlobData). "
                "Omit 'sql_table_name' for BlobData or use submit_mechanism='1'."
            )
        clean_verify_wr_id = (verify_table_webreport_id or "").strip() or None
        if has_custom_sql_table and validate_table_unique and not clean_verify_wr_id:
            raise ConfigValidationError(
                "verify_table_webreport_id (OTCS_VERIFY_TABLE_WEBR_ID) is required when "
                "sql_table_name is provided and validate_table_unique=True."
            )

        effective_sql_table = sql_table_name.strip() if has_custom_sql_table else "BlobData"
        storage_mode = "relational_table" if has_custom_sql_table else "blob_data"
        template_preview_param = template_param_builder(root_parent_folder_id)

        def _exec() -> TemplateFormV2ExecutionResult:
            start = time.monotonic()
            pre_flight_validate(template_preview_param)

            if execution.dry_run:
                planned_msg = (
                    f"Dry-run validated v2 pipeline ({storage_mode}, submit_mechanism={clean_submit_mech}) "
                    f"for folder '{folder_name}' under parent {root_parent_folder_id}; zero OTCS mutations executed."
                )
                return TemplateFormV2ExecutionResult(
                    status="would_execute",
                    webreport_obj_id=None,
                    webreport_name=webreport_name,
                    created_folder_id=None,
                    created_folder_name=folder_name,
                    root_parent_folder_id=root_parent_folder_id,
                    template_obj_id=None,
                    template_name=template_preview_param.template.name,
                    form_obj_id=None,
                    form_name=form_name,
                    sql_table_name=effective_sql_table,
                    attachments_folder_id=None,
                    attachments_folder_name=attachments_folder_name if create_attachments_folder else None,
                    submit_mechanism=clean_submit_mech,
                    table_published=False,
                    table_verified=False,
                    copied_webreport_id=None,
                    copied_webreport_name=copy_webreport_name,
                    config_file_id=None,
                    config_file_name=config_filename,
                    master_form_id=master_form_id,
                    master_record_submitted=False,
                    master_record_message=None,
                    dry_run=True,
                    message=planned_msg,
                    template_view={},
                    steps={
                        "folder_validation": (
                            {
                                "status": "would_validate",
                                "parent_id": root_parent_folder_id,
                                "folder_name": folder_name,
                            }
                            if validate_folder_unique
                            else {"status": "skipped", "validate_unique": False}
                        ),
                        "table_validation": (
                            {
                                "status": "would_validate",
                                "sql_table_name": effective_sql_table,
                                "webreport_id": clean_verify_wr_id,
                            }
                            if (has_custom_sql_table and validate_table_unique)
                            else {
                                "status": "skipped_no_table_name" if not has_custom_sql_table else "skipped",
                                "sql_table_name": effective_sql_table,
                            }
                        ),
                        "folder": {
                            "status": "would_create",
                            "parent_id": root_parent_folder_id,
                            "name": folder_name,
                            "on_exists": folder_on_exists,
                        },
                        "attachments_folder": (
                            {
                                "status": "would_create",
                                "name": attachments_folder_name,
                                "on_exists": attachments_folder_on_exists,
                            }
                            if create_attachments_folder
                            else {"status": "skipped", "enabled": False}
                        ),
                        "template": {
                            "status": "would_create",
                            "template_name": template_preview_param.template.name,
                            "attribute_count": len(template_preview_param.fields)
                            + sum(len(s.fields) for s in template_preview_param.sets),
                        },
                        "table": (
                            {
                                "status": "would_publish",
                                "sql_table_name": effective_sql_table,
                                "verify": verify_table,
                            }
                            if has_custom_sql_table
                            else {
                                "status": "skipped_blob_storage",
                                "sql_table_name": "BlobData",
                                "storage_mode": "blob_data",
                                "submit_mechanism": clean_submit_mech,
                            }
                        ),
                        "webreport": {
                            "status": "would_create",
                            "name": webreport_name,
                        },
                        "form": {
                            "status": "would_create",
                            "name": form_name,
                            "submit_mechanism": clean_submit_mech,
                        },
                        "copy_webreport": {
                            "status": "would_copy",
                            "original_id": copy_webreport_original_id,
                            "name": copy_webreport_name,
                        },
                        "config_file": {
                            "status": "would_upload",
                            "filename": config_filename,
                        },
                        "master_record": {
                            "status": "would_submit",
                            "master_form_id": master_form_id,
                            "ll_seq": master_ll_seq,
                        },
                    },
                    duration_seconds=round(time.monotonic() - start, 3),
                )

            with OtcsSession(
                connection,
                execution,
                transport=self._transport,
            ) as session:
                # Step 1: OTCS REST Ticket (00_010)
                otcs_ticket = session.authenticate_rest()

                # Step 1b: Pre-validate root package folder name before creating anything (10_validate_folder_name)
                if validate_folder_unique:
                    folder_matches, otcs_ticket = self._validate_node_names_in_session(
                        session=session,
                        connection=connection,
                        otcs_ticket=otcs_ticket,
                        parent_id=root_parent_folder_id,
                        names=[folder_name],
                        step_name="10_validate_folder_name",
                    )
                    if folder_matches:
                        first_match = folder_matches[0]
                        raise TemplateExistsError(
                            f"Folder '{folder_name}' already exists under root parent folder "
                            f"{root_parent_folder_id} (existing_id={first_match.get('id')})."
                        )
                    folder_validation_step: dict[str, Any] = {
                        "status": "not_present",
                        "parent_id": root_parent_folder_id,
                        "folder_name": folder_name,
                        "validated": True,
                    }
                else:
                    folder_validation_step = {
                        "status": "skipped",
                        "parent_id": root_parent_folder_id,
                        "folder_name": folder_name,
                        "validated": False,
                    }

                # Step 1c: Pre-validate SQL table name when table.sql_table_name is provided (10_2_verify_table_name)
                if has_custom_sql_table and validate_table_unique and clean_verify_wr_id:
                    table_present, otcs_ticket = self._validate_table_name_in_session(
                        session=session,
                        connection=connection,
                        otcs_ticket=otcs_ticket,
                        verify_webreport_id=clean_verify_wr_id,
                        sql_table_name=effective_sql_table,
                        step_name="10_2_verify_table_name",
                    )
                    if table_present:
                        raise TemplateExistsError(
                            f"SQL table '{effective_sql_table}' already exists in OTCS "
                            f"(verified via WebReport {clean_verify_wr_id})."
                        )
                    table_validation_step: dict[str, Any] = {
                        "status": "not_present",
                        "sql_table_name": effective_sql_table,
                        "webreport_id": clean_verify_wr_id,
                        "istablepresent": False,
                        "validated": True,
                    }
                else:
                    table_validation_step = {
                        "status": (
                            "skipped_no_table_name"
                            if not has_custom_sql_table
                            else "skipped"
                        ),
                        "sql_table_name": effective_sql_table,
                        "validated": False,
                    }

                # Step 2: Create Folder inside OTCS_ROOT_PARENT_FOLDER_ID (00_016)
                folder_start = time.monotonic()
                folder_res, otcs_ticket = self._create_folder_in_session(
                    session=session,
                    connection=connection,
                    otcs_ticket=otcs_ticket,
                    parent_id=root_parent_folder_id,
                    folder_name=folder_name,
                    on_exists=folder_on_exists,
                    start_time=folder_start,
                )
                created_folder_id = folder_res.node_id
                if not created_folder_id:
                    raise TemplateNotFoundError(
                        f"Created folder '{folder_name}' did not yield a node_id."
                    )

                # Step 2b: Create 'Attachments' subfolder inside created_folder_id
                attachments_res: NodeOperationResult | None = None
                if create_attachments_folder:
                    att_start = time.monotonic()
                    attachments_res, otcs_ticket = self._create_folder_in_session(
                        session=session,
                        connection=connection,
                        otcs_ticket=otcs_ticket,
                        parent_id=created_folder_id,
                        folder_name=attachments_folder_name,
                        on_exists=attachments_folder_on_exists,
                        create_step_name="00_016_create_attachments_folder",
                        find_step_name="00_016b_find_existing_attachments_folder",
                        start_time=att_start,
                    )

                # Step 3: OTDS Auth -> _authenticate_otds_impl -> authenticate_otds -> _fetch_secure_request_token_impl
                latest_token = session.authenticate()

                # Scope template (& form when not overridden) to newly created folder
                scoped_param = template_param_builder(created_folder_id)
                target_form_folder = form_parent_folder_id or created_folder_id

                # Steps 4 & 5: Create/Sync Form Template & Fields/Sets inside created folder
                tpl_res, latest_token, painter_snapshot = self._run_template_sync_in_session(
                    session=session,
                    param=scoped_param,
                    latest_token=latest_token,
                    start_time=start,
                )
                obj_id = tpl_res.template_obj_id
                if not obj_id:
                    raise TemplateNotFoundError(
                        f"Form Template '{scoped_param.template.name}' did not yield a template_obj_id."
                    )

                if painter_snapshot is None:
                    painter_snapshot = self._view_template(
                        session, scoped_param, obj_id, step_name="03.2_view_template_full"
                    )
                    if painter_snapshot.secure_request_token:
                        latest_token = painter_snapshot.secure_request_token
                    self._sync_indices_from_painter(tpl_res.attributes, painter_snapshot)

                template_view: dict[str, Any] = {
                    "template_obj_id": obj_id,
                    "template_name": scoped_param.template.name,
                    "field_count": len(painter_snapshot.attributes),
                    "fields": painter_snapshot.to_structure_summary(),
                }

                # Steps 6 & 7: Publish SQL table & Verify & Preview if sql_table_name is provided; else BlobData
                sql_res: SqlOutputResponse | None = None
                if has_custom_sql_table:
                    table_start = time.monotonic()
                    table_res, latest_token = self._publish_and_verify_in_session(
                        session=session,
                        connection=connection,
                        obj_id=obj_id,
                        resolved_name=scoped_param.template.name,
                        parent_folder_id=created_folder_id,
                        sql_table_name=effective_sql_table,
                        latest_token=latest_token,
                        verify=verify_table,
                        start_time=table_start,
                    )

                    sql_res = self._execute_preview_sql(
                        session=session,
                        connection=connection,
                        obj_id=obj_id,
                        parent_folder_id=created_folder_id,
                        sql_table_name=effective_sql_table,
                        secure_request_token=latest_token,
                    )
                    latest_token = (
                        sql_res.secure_request_token
                        or latest_token
                        or session.refresh_request_token()
                    )
                    serialized_tables = [t.to_dict() for t in sql_res.tables]
                    main_tbl_entry = next(
                        (t for t in serialized_tables if t.get("table_type") == "main"),
                        serialized_tables[0] if serialized_tables else None,
                    )
                    main_table_name = (
                        str(main_tbl_entry.get("table_name") or "").strip()
                        if isinstance(main_tbl_entry, dict)
                        else ""
                    ) or effective_sql_table
                    table_step_dict: dict[str, Any] = {
                        **table_res.to_dict(),
                        "storage_mode": "relational_table",
                        "table_count": len(serialized_tables),
                        "all_tables": [t.get("table_name") for t in serialized_tables],
                    }
                else:
                    main_table_name = "BlobData"
                    table_res = TableOperationResult(
                        status="skipped_blob_storage",
                        template_obj_id=obj_id,
                        template_name=scoped_param.template.name,
                        parent_folder_id=created_folder_id,
                        sql_table_name="BlobData",
                        published=False,
                        verified=False,
                        verify_status="Skipped (BlobData Content Server default storage)",
                        verify_message=(
                            "No sql_table_name provided; Form created with submit_mechanism='3' (BlobData)."
                        ),
                        duration_seconds=0.0,
                    )
                    table_step_dict = {
                        **table_res.to_dict(),
                        "storage_mode": "blob_data",
                        "table_count": 1,
                        "all_tables": ["BlobData"],
                    }

                # Step 8: Create/Reuse Custom Screen WebReport View inside Template
                wr_start = time.monotonic()
                wr_res, latest_token = self._create_webreport_view_in_session(
                    session=session,
                    connection=connection,
                    obj_id=obj_id,
                    template_name=scoped_param.template.name,
                    parent_folder_id=created_folder_id,
                    webreport_name=webreport_name,
                    comment=webreport_comment,
                    reportview_list=reportview_list,
                    on_exists=webreport_on_exists,
                    latest_token=latest_token,
                    start_time=wr_start,
                )
                if not wr_res.webreport_obj_id:
                    raise TemplateNotFoundError(
                        f"WebReport '{webreport_name}' did not yield a webreport_obj_id."
                    )

                # Step 9: Create/Reuse Form linked to Template inside created folder
                form_start = time.monotonic()
                form_res, latest_token = self._create_form_in_session(
                    session=session,
                    connection=connection,
                    obj_id=obj_id,
                    template_name=scoped_param.template.name,
                    template_parent_folder_id=created_folder_id,
                    form_parent_folder_id=target_form_folder,
                    form_name=form_name,
                    webreport_name=wr_res.webreport_name,
                    comment=form_comment,
                    storage_mechanism=storage_mechanism,
                    submit_mechanism=clean_submit_mech,
                    on_exists=form_on_exists,
                    latest_token=latest_token,
                    start_time=form_start,
                )
                if not form_res.form_obj_id:
                    raise TemplateNotFoundError(
                        f"Form '{form_name}' did not yield a form_obj_id."
                    )

                # Step 10: Copy Dashboard WebReport into created folder (00_017)
                copy_start = time.monotonic()
                copy_res, otcs_ticket = self._copy_node_in_session(
                    session=session,
                    connection=connection,
                    otcs_ticket=otcs_ticket,
                    original_id=copy_webreport_original_id,
                    parent_id=created_folder_id,
                    target_name=copy_webreport_name,
                    expected_type=30303,
                    on_exists=copy_webreport_on_exists,
                    start_time=copy_start,
                )
                if not copy_res.node_id:
                    raise TemplateNotFoundError(
                        f"Copied Dashboard WebReport (original_id={copy_webreport_original_id}) "
                        f"did not yield a node_id."
                    )

                # Step 11: Build & upload JSON configuration text file into created folder (00_018)
                config_start = time.monotonic()
                config_payload = self._build_v2_config_document_payload(
                    root_parent_folder_id=root_parent_folder_id,
                    created_folder_id=created_folder_id,
                    created_folder_name=folder_res.name or folder_name,
                    attachments_res=attachments_res,
                    template_obj_id=obj_id,
                    template_name=scoped_param.template.name,
                    form_obj_id=form_res.form_obj_id,
                    form_name=form_res.form_name,
                    webreport_view_id=wr_res.webreport_obj_id,
                    webreport_view_name=wr_res.webreport_name,
                    dashboard_id=copy_res.node_id,
                    dashboard_name=copy_res.name,
                    main_table_name=main_table_name,
                    storage_mode=storage_mode,
                    submit_mechanism=clean_submit_mech,
                    table_published=table_res.published,
                    table_verified=table_res.verified,
                    sql_res=sql_res,
                    painter_snapshot=painter_snapshot,
                    attr_items=tpl_res.attributes,
                    scoped_param=scoped_param,
                    extra_data=config_extra_data,
                )
                config_json_text = json.dumps(config_payload, indent=2, ensure_ascii=False)
                config_res, otcs_ticket = self._upload_document_in_session(
                    session=session,
                    connection=connection,
                    otcs_ticket=otcs_ticket,
                    parent_id=created_folder_id,
                    filename=config_filename,
                    content_text=config_json_text,
                    content_type="text/plain",
                    on_exists=config_on_exists,
                    start_time=config_start,
                )
                if not config_res.node_id:
                    raise TemplateNotFoundError(
                        f"Uploaded configuration file '{config_filename}' did not yield a node_id."
                    )

                # Step 12: Load Master Form (EditForm) & submit record dynamically
                master_start = time.monotonic()
                master_parsed = self._fetch_edit_form(
                    session,
                    connection,
                    form_id=master_form_id,
                    parent_folder_id=None,
                    ll_seq=master_ll_seq,
                    step_name="00_019_load_master_form",
                )
                master_fields = self._build_master_form_fields(
                    master_parsed=master_parsed,
                    connection=connection,
                    root_parent_folder_id=root_parent_folder_id,
                    created_folder_id=created_folder_id,
                    attachments_folder_id=attachments_res.node_id if attachments_res else None,
                    template_obj_id=obj_id,
                    template_name=scoped_param.template.name,
                    form_obj_id=form_res.form_obj_id,
                    form_name=form_res.form_name,
                    webreport_obj_id=wr_res.webreport_obj_id,
                    webreport_name=wr_res.webreport_name,
                    config_file_id=config_res.node_id,
                    copied_webreport_id=copy_res.node_id,
                    main_table_name=main_table_name,
                    field_count=len(painter_snapshot.attributes),
                    painter_snapshot=painter_snapshot,
                    master_ll_seq=master_ll_seq,
                    master_is_active=master_is_active,
                    populate_modified_on_create=master_populate_modified_on_create,
                    master_fields_overrides=master_fields_overrides,
                    start_time=start,
                )
                master_res = self._submit_loaded_form_record(
                    session=session,
                    connection=connection,
                    parsed=master_parsed,
                    form_id=master_form_id,
                    parent_folder_id=master_parsed.parent_folder_id or None,
                    ll_seq=master_ll_seq,
                    fields_data=master_fields,
                    sets_data=None,
                    replace_set_rows=False,
                    dry_run=False,
                    submit_step_name="00_020_submit_master_form",
                    start_time=master_start,
                )

                att_id = attachments_res.node_id if attachments_res else None
                att_name = (attachments_res.name or attachments_folder_name) if attachments_res else None
                summary_msg = (
                    f"V2 pipeline completed ({storage_mode}, submit_mechanism={clean_submit_mech}): "
                    f"created WebReport view ID={wr_res.webreport_obj_id} "
                    f"in folder ID={created_folder_id}, attachments folder ID={att_id}, "
                    f"template ID={obj_id}, form ID={form_res.form_obj_id}, "
                    f"dashboard copy ID={copy_res.node_id}, config file ID={config_res.node_id}, "
                    f"master form ID={master_form_id} ({master_res.status})."
                )
                return TemplateFormV2ExecutionResult(
                    status="completed",
                    webreport_obj_id=wr_res.webreport_obj_id,
                    webreport_name=wr_res.webreport_name,
                    created_folder_id=created_folder_id,
                    created_folder_name=folder_res.name or folder_name,
                    root_parent_folder_id=root_parent_folder_id,
                    template_obj_id=obj_id,
                    template_name=scoped_param.template.name,
                    form_obj_id=form_res.form_obj_id,
                    form_name=form_res.form_name,
                    sql_table_name=main_table_name,
                    attachments_folder_id=att_id,
                    attachments_folder_name=att_name,
                    submit_mechanism=clean_submit_mech,
                    table_published=table_res.published,
                    table_verified=table_res.verified,
                    copied_webreport_id=copy_res.node_id,
                    copied_webreport_name=copy_res.name,
                    config_file_id=config_res.node_id,
                    config_file_name=config_res.name or config_filename,
                    master_form_id=master_form_id,
                    master_record_submitted=True,
                    master_record_message=master_res.message,
                    dry_run=False,
                    message=summary_msg,
                    template_view=template_view,
                    steps={
                        "folder_validation": folder_validation_step,
                        "table_validation": table_validation_step,
                        "folder": folder_res.to_dict(),
                        "attachments_folder": (
                            attachments_res.to_dict()
                            if attachments_res is not None
                            else {"status": "skipped", "enabled": False}
                        ),
                        "template": tpl_res.to_dict(),
                        "table": table_step_dict,
                        "webreport": wr_res.to_dict(),
                        "form": form_res.to_dict(),
                        "copy_webreport": copy_res.to_dict(),
                        "config_file": config_res.to_dict(),
                        "master_record": master_res.to_dict(),
                    },
                    duration_seconds=round(time.monotonic() - start, 3),
                )

        pipeline_params = {
            "root_parent_folder_id": root_parent_folder_id,
            "folder_name": folder_name,
            "validate_folder_unique": validate_folder_unique,
            "attachments_folder_name": attachments_folder_name if create_attachments_folder else None,
            "template_name": template_preview_param.template.name,
            "sql_table_name": effective_sql_table,
            "storage_mode": storage_mode,
            "submit_mechanism": clean_submit_mech,
            "validate_table_unique": validate_table_unique if has_custom_sql_table else False,
            "verify_table": verify_table if has_custom_sql_table else False,
            "webreport_name": webreport_name,
            "form_name": form_name,
            "copy_webreport_original_id": copy_webreport_original_id,
            "config_filename": config_filename,
            "master_form_id": master_form_id,
            "dry_run": execution.dry_run,
        }
        return self._run_with_audit(
            connection=connection,
            exec_cfg=execution,
            operation="Orchestrator.create_template_form_v2_end_to_end",
            qualified_fn="otcs_form_gen.engine.orchestrator.TemplateOrchestrator.create_template_form_v2_end_to_end",
            target_name=folder_name,
            parent_folder_id=root_parent_folder_id,
            sanitized_input={
                "param": template_preview_param,
                "folder": {
                    "parent_id": root_parent_folder_id,
                    "name": folder_name,
                    "on_exists": folder_on_exists,
                    "validate_unique": validate_folder_unique,
                },
                "attachments_folder": {
                    "enabled": create_attachments_folder,
                    "name": attachments_folder_name,
                    "on_exists": attachments_folder_on_exists,
                },
                "table": {
                    "sql_table_name": sql_table_name,
                    "storage_mode": storage_mode,
                    "verify": verify_table if has_custom_sql_table else False,
                    "validate_unique": validate_table_unique if has_custom_sql_table else False,
                    "verify_table_webreport_id": clean_verify_wr_id,
                },
                "webreport": {
                    "name": webreport_name,
                    "comment": webreport_comment,
                    "reportview_list": reportview_list,
                    "on_exists": webreport_on_exists,
                },
                "form": {
                    "name": form_name,
                    "comment": form_comment,
                    "parent_folder_id": form_parent_folder_id,
                    "storage_mechanism": storage_mechanism,
                    "submit_mechanism": clean_submit_mech,
                    "on_exists": form_on_exists,
                },
                "copy_webreport": {
                    "original_id": copy_webreport_original_id,
                    "name": copy_webreport_name,
                    "on_exists": copy_webreport_on_exists,
                },
                "config_file": {
                    "filename": config_filename,
                    "on_exists": config_on_exists,
                },
                "master_record": {
                    "form_id": master_form_id,
                    "ll_seq": master_ll_seq,
                    "is_active": master_is_active,
                    "populate_modified_on_create": master_populate_modified_on_create,
                },
            },
            trace_params=pipeline_params,
            fn=_exec,
        )

    @staticmethod
    def _rest_with_ticket_refresh(
        session: OtcsSession,
        otcs_ticket: str,
        call_fn: Callable[[str], TResult],
    ) -> tuple[TResult, str]:
        """Run an OTCS REST v2 operation and refresh OTCSTicket once on HTTP 401/AuthError."""
        try:
            return call_fn(otcs_ticket), otcs_ticket
        except AuthError:
            refreshed = session.authenticate_rest()
            return call_fn(refreshed), refreshed

    def _find_v2_child_node_id(
        self,
        session: OtcsSession,
        connection: ConnectionConfig,
        *,
        otcs_ticket: str,
        parent_id: str,
        target_name: str,
        expected_type: int | None = None,
        step_name: str = "v2_list_children",
    ) -> tuple[str | None, str]:
        url = connection.otcs_v2_node_children_url(parent_id)
        params: dict[str, str] = {"limit": "100", "where_name": target_name}
        if expected_type is not None:
            params["where_type"] = str(expected_type)

        def _call(ticket: str) -> str | None:
            body, status_code = session.get_rest_json(
                url,
                step_name=step_name,
                headers={"OTCSTicket": ticket, "Accept": "application/json"},
                params=params,
            )
            return parse_v2_node_children_find_id(
                body,
                target_name=target_name,
                expected_type=expected_type,
                status_code=status_code,
            )

        return self._rest_with_ticket_refresh(session, otcs_ticket, _call)

    def _resolve_copy_target_name(
        self,
        session: OtcsSession,
        connection: ConnectionConfig,
        *,
        otcs_ticket: str,
        original_id: str,
        target_name: str | None,
        dup_exc: Exception,
    ) -> tuple[str, str]:
        if target_name:
            return target_name, otcs_ticket
        match = re.search(r"name\s+['\"]([^'\"]+)['\"]", str(dup_exc), re.IGNORECASE)
        if match and match.group(1).strip():
            return match.group(1).strip(), otcs_ticket
        url = f"{connection.otcs_v2_nodes_url}/{quote(str(original_id), safe='')}"

        def _call(ticket: str) -> str:
            body, status_code = session.get_rest_json(
                url,
                step_name="00_017b_get_original_node",
                headers={"OTCSTicket": ticket, "Accept": "application/json"},
            )
            return parse_v2_node_response(
                body,
                status_code=status_code,
                step="00_017b_get_original_node",
            ).name

        return self._rest_with_ticket_refresh(session, otcs_ticket, _call)

    @audit_function(
        "Orchestrator._validate_node_names_in_session",
        params_extractor=lambda self, *, session, connection, otcs_ticket, parent_id, names, step_name="10_validate_folder_name": {
            "parent_id": parent_id,
            "names": list(names),
            "step_name": step_name,
            "otcsticket": otcs_ticket,
        },
        response_extractor=lambda res: {"matches": res[0]},
    )
    def _validate_node_names_in_session(
        self,
        *,
        session: OtcsSession,
        connection: ConnectionConfig,
        otcs_ticket: str,
        parent_id: str,
        names: list[str],
        step_name: str = "10_validate_folder_name",
    ) -> tuple[list[dict[str, str]], str]:
        """Step 1b: Validate whether node names already exist under parent_id (/api/v1/validation/nodes/names)."""
        validate_url = connection.otcs_v1_validate_names_url
        parent_val: int | str = int(parent_id) if str(parent_id).strip().isdigit() else str(parent_id).strip()
        clean_names = [str(n).strip() for n in names if str(n).strip()]
        body_json = json.dumps({"parent_id": parent_val, "names": clean_names})

        def _call(ticket: str) -> list[dict[str, str]]:
            resp_text, status_code = session.post_rest_form(
                validate_url,
                step_name=step_name,
                headers={"OTCSTicket": ticket, "Accept": "application/json"},
                data={"body": body_json},
                audit_payload={"parent_id": parent_val, "names": clean_names},
            )
            return parse_validate_node_names_response(
                resp_text, status_code=status_code, step=step_name
            )

        return self._rest_with_ticket_refresh(session, otcs_ticket, _call)

    @audit_function(
        "Orchestrator._validate_table_name_in_session",
        params_extractor=lambda self, *, session, connection, otcs_ticket, verify_webreport_id, sql_table_name, step_name="10_2_verify_table_name": {
            "verify_webreport_id": verify_webreport_id,
            "sql_table_name": sql_table_name,
            "step_name": step_name,
            "otcsticket": otcs_ticket,
        },
        response_extractor=lambda res: {"istablepresent": res[0]},
    )
    def _validate_table_name_in_session(
        self,
        *,
        session: OtcsSession,
        connection: ConnectionConfig,
        otcs_ticket: str,
        verify_webreport_id: str,
        sql_table_name: str,
        step_name: str = "10_2_verify_table_name",
    ) -> tuple[bool, str]:
        """Step 1c: Verify via WebReport /output whether sql_table_name already exists in OTCS."""
        output_url = connection.otcs_node_output_url(verify_webreport_id)
        clean_tbl = str(sql_table_name).strip()

        def _call(ticket: str) -> bool:
            resp_text, status_code = session.post_rest_form(
                output_url,
                step_name=step_name,
                headers={"OTCSTicket": ticket, "Accept": "application/json"},
                data={"tableName": clean_tbl},
                audit_payload={
                    "verify_webreport_id": verify_webreport_id,
                    "tableName": clean_tbl,
                },
            )
            return parse_verify_table_name_response(
                resp_text, status_code=status_code, step=step_name
            )

        return self._rest_with_ticket_refresh(session, otcs_ticket, _call)

    @audit_function(
        "Orchestrator._create_folder_in_session",
        params_extractor=lambda self, *, session, connection, otcs_ticket, parent_id, folder_name, on_exists, create_step_name="00_016_create_folder", find_step_name="00_016b_find_existing_folder", start_time=0.0: {
            "parent_id": parent_id,
            "folder_name": folder_name,
            "on_exists": on_exists,
            "create_step_name": create_step_name,
            "otcsticket": otcs_ticket,
        },
        response_extractor=lambda res: {"folder_result": res[0]},
    )
    def _create_folder_in_session(
        self,
        *,
        session: OtcsSession,
        connection: ConnectionConfig,
        otcs_ticket: str,
        parent_id: str,
        folder_name: str,
        on_exists: str,
        create_step_name: str = "00_016_create_folder",
        find_step_name: str = "00_016b_find_existing_folder",
        start_time: float = 0.0,
    ) -> tuple[NodeOperationResult, str]:
        """Step 2 / 2b (00_016): Create an OTCS Folder (type=0) inside parent_id via POST /api/v2/nodes."""
        nodes_url = connection.otcs_v2_nodes_url
        files = [
            ("type", (None, "0")),
            ("parent_id", (None, parent_id)),
            ("name", (None, folder_name)),
        ]

        def _call(ticket: str) -> V2NodeResponse:
            resp_text, status_code = session.post_rest_multipart(
                nodes_url,
                step_name=create_step_name,
                headers={"OTCSTicket": ticket, "Accept": "application/json"},
                files=files,
                audit_payload={"type": "0", "parent_id": parent_id, "name": folder_name},
            )
            return parse_v2_node_response(
                resp_text, status_code=status_code, step=create_step_name
            )

        try:
            parsed, latest_ticket = self._rest_with_ticket_refresh(
                session, otcs_ticket, _call
            )
            return (
                NodeOperationResult(
                    status="created",
                    node_id=parsed.node_id,
                    name=parsed.name or folder_name,
                    parent_id=parsed.parent_id or parent_id,
                    node_type=parsed.node_type if parsed.node_type is not None else 0,
                    type_name=parsed.type_name or "Folder",
                    duration_seconds=round(time.monotonic() - start_time, 3),
                ),
                latest_ticket,
            )
        except OtcsServerError as exc:
            if not is_duplicate_node_error(exc):
                raise
            if on_exists == "error":
                raise TemplateExistsError(
                    f"Folder '{folder_name}' already exists under parent {parent_id}."
                ) from exc
            existing_id, latest_ticket = self._find_v2_child_node_id(
                session,
                connection,
                otcs_ticket=otcs_ticket,
                parent_id=parent_id,
                target_name=folder_name,
                expected_type=0,
                step_name=find_step_name,
            )
            if not existing_id:
                raise TemplateNotFoundError(
                    f"Folder '{folder_name}' reportedly exists under {parent_id} "
                    f"but could not be found in children listing."
                ) from exc
            return (
                NodeOperationResult(
                    status="reused",
                    node_id=existing_id,
                    name=folder_name,
                    parent_id=parent_id,
                    node_type=0,
                    type_name="Folder",
                    duration_seconds=round(time.monotonic() - start_time, 3),
                ),
                latest_ticket,
            )

    @audit_function(
        "Orchestrator._copy_node_in_session",
        params_extractor=lambda self, *, session, connection, otcs_ticket, original_id, parent_id, target_name=None, expected_type=None, on_exists="reuse", start_time=0.0: {
            "original_id": original_id,
            "parent_id": parent_id,
            "target_name": target_name,
            "expected_type": expected_type,
            "on_exists": on_exists,
            "otcsticket": otcs_ticket,
        },
        response_extractor=lambda res: {"copy_result": res[0]},
    )
    def _copy_node_in_session(
        self,
        *,
        session: OtcsSession,
        connection: ConnectionConfig,
        otcs_ticket: str,
        original_id: str,
        parent_id: str,
        target_name: str | None = None,
        expected_type: int | None = None,
        on_exists: str = "reuse",
        start_time: float = 0.0,
    ) -> tuple[NodeOperationResult, str]:
        """Step 10 (00_017): Copy an OTCS node (e.g. Dashboard WebReport) into parent_id."""
        nodes_url = connection.otcs_v2_nodes_url
        files: list[tuple[str, Any]] = [
            ("original_id", (None, original_id)),
            ("parent_id", (None, parent_id)),
        ]
        audit_payload: dict[str, Any] = {"original_id": original_id, "parent_id": parent_id}
        if target_name:
            files.append(("name", (None, target_name)))
            audit_payload["name"] = target_name

        def _call(ticket: str) -> V2NodeResponse:
            resp_text, status_code = session.post_rest_multipart(
                nodes_url,
                step_name="00_017_copy_dashboard_webreport",
                headers={"OTCSTicket": ticket, "Accept": "application/json"},
                files=files,
                audit_payload=audit_payload,
            )
            return parse_v2_node_response(
                resp_text,
                status_code=status_code,
                step="00_017_copy_dashboard_webreport",
            )

        try:
            parsed, latest_ticket = self._rest_with_ticket_refresh(
                session, otcs_ticket, _call
            )
            return (
                NodeOperationResult(
                    status="copied",
                    node_id=parsed.node_id,
                    name=parsed.name or target_name or "",
                    parent_id=parsed.parent_id or parent_id,
                    node_type=parsed.node_type,
                    type_name=parsed.type_name or "WebReport",
                    original_id=original_id,
                    duration_seconds=round(time.monotonic() - start_time, 3),
                ),
                latest_ticket,
            )
        except OtcsServerError as exc:
            if not is_duplicate_node_error(exc):
                raise
            if on_exists == "error":
                raise TemplateExistsError(
                    f"Node copy from original_id={original_id} already exists in folder {parent_id}."
                ) from exc
            resolved_name, latest_ticket = self._resolve_copy_target_name(
                session,
                connection,
                otcs_ticket=otcs_ticket,
                original_id=original_id,
                target_name=target_name,
                dup_exc=exc,
            )
            existing_id, latest_ticket = self._find_v2_child_node_id(
                session,
                connection,
                otcs_ticket=latest_ticket,
                parent_id=parent_id,
                target_name=resolved_name,
                expected_type=expected_type,
                step_name="00_017c_find_copied_node",
            )
            if not existing_id:
                raise TemplateNotFoundError(
                    f"Copied node '{resolved_name}' reportedly exists in folder {parent_id} "
                    f"but could not be found in children listing."
                ) from exc
            return (
                NodeOperationResult(
                    status="reused",
                    node_id=existing_id,
                    name=resolved_name,
                    parent_id=parent_id,
                    node_type=expected_type,
                    type_name="WebReport",
                    original_id=original_id,
                    duration_seconds=round(time.monotonic() - start_time, 3),
                ),
                latest_ticket,
            )

    @audit_function(
        "Orchestrator._upload_document_in_session",
        params_extractor=lambda self, *, session, connection, otcs_ticket, parent_id, filename, content_text, content_type="text/plain", on_exists="update_version", start_time=0.0: {
            "parent_id": parent_id,
            "filename": filename,
            "content_type": content_type,
            "content_bytes": len((content_text or "").encode("utf-8")),
            "content_sha256": hashlib.sha256((content_text or "").encode("utf-8")).hexdigest()[:12],
            "on_exists": on_exists,
            "otcsticket": otcs_ticket,
        },
        response_extractor=lambda res: {"document_result": res[0]},
    )
    def _upload_document_in_session(
        self,
        *,
        session: OtcsSession,
        connection: ConnectionConfig,
        otcs_ticket: str,
        parent_id: str,
        filename: str,
        content_text: str,
        content_type: str = "text/plain",
        on_exists: str = "update_version",
        start_time: float = 0.0,
    ) -> tuple[NodeOperationResult, str]:
        """Step 11 (00_018): Upload a text/JSON document (type=144) into parent_id via POST /api/v2/nodes."""
        content_bytes = content_text.encode("utf-8")
        content_sha256 = hashlib.sha256(content_bytes).hexdigest()[:12]
        nodes_url = connection.otcs_v2_nodes_url
        files = [
            ("type", (None, "144")),
            ("parent_id", (None, parent_id)),
            ("name", (None, filename)),
            ("file", (filename, content_bytes, content_type)),
        ]

        def _call(ticket: str) -> V2NodeResponse:
            resp_text, status_code = session.post_rest_multipart(
                nodes_url,
                step_name="00_018_create_config_text_file",
                headers={"OTCSTicket": ticket, "Accept": "application/json"},
                files=files,
                audit_payload={
                    "type": "144",
                    "parent_id": parent_id,
                    "name": filename,
                    "content_type": content_type,
                    "content_bytes": len(content_bytes),
                    "content_sha256": content_sha256,
                },
            )
            return parse_v2_node_response(
                resp_text,
                status_code=status_code,
                step="00_018_create_config_text_file",
            )

        try:
            parsed, latest_ticket = self._rest_with_ticket_refresh(
                session, otcs_ticket, _call
            )
            return (
                NodeOperationResult(
                    status="created",
                    node_id=parsed.node_id,
                    name=parsed.name or filename,
                    parent_id=parsed.parent_id or parent_id,
                    node_type=parsed.node_type if parsed.node_type is not None else 144,
                    type_name=parsed.type_name or "Document",
                    duration_seconds=round(time.monotonic() - start_time, 3),
                ),
                latest_ticket,
            )
        except OtcsServerError as exc:
            if not is_duplicate_node_error(exc):
                raise
            if on_exists == "error":
                raise TemplateExistsError(
                    f"Document '{filename}' already exists in folder {parent_id}."
                ) from exc
            existing_id, latest_ticket = self._find_v2_child_node_id(
                session,
                connection,
                otcs_ticket=otcs_ticket,
                parent_id=parent_id,
                target_name=filename,
                expected_type=144,
                step_name="00_018b_find_existing_config_file",
            )
            if not existing_id:
                raise TemplateNotFoundError(
                    f"Document '{filename}' reportedly exists in folder {parent_id} "
                    f"but could not be found in children listing."
                ) from exc
            if on_exists == "reuse":
                return (
                    NodeOperationResult(
                        status="reused",
                        node_id=existing_id,
                        name=filename,
                        parent_id=parent_id,
                        node_type=144,
                        type_name="Document",
                        duration_seconds=round(time.monotonic() - start_time, 3),
                    ),
                    latest_ticket,
                )

            versions_url = connection.otcs_node_versions_url(existing_id)
            ver_files = [("file", (filename, content_bytes, content_type))]

            def _ver_call(ticket: str) -> Any:
                ver_text, ver_status = session.post_rest_multipart(
                    versions_url,
                    step_name="00_018c_update_config_text_version",
                    headers={"OTCSTicket": ticket, "Accept": "application/json"},
                    files=ver_files,
                    audit_payload={
                        "node_id": existing_id,
                        "filename": filename,
                        "content_type": content_type,
                        "content_bytes": len(content_bytes),
                        "content_sha256": content_sha256,
                    },
                )
                return parse_add_webreport_version_response(
                    ver_text, status_code=ver_status, expected_id=existing_id
                )

            _, latest_ticket = self._rest_with_ticket_refresh(
                session, latest_ticket, _ver_call
            )
            return (
                NodeOperationResult(
                    status="version_updated",
                    node_id=existing_id,
                    name=filename,
                    parent_id=parent_id,
                    node_type=144,
                    type_name="Document",
                    duration_seconds=round(time.monotonic() - start_time, 3),
                ),
                latest_ticket,
            )

    @staticmethod
    def _extract_label_lookup(
        scoped_param: ParamConfig | None,
    ) -> tuple[dict[tuple[str | None, str], Any], dict[str, Any]]:
        """Recursively map attribute/set names (scoped by parent Set name) to optional config labels."""
        scoped_map: dict[tuple[str | None, str], Any] = {}
        flat_candidates: dict[str, list[Any]] = {}
        if scoped_param is None:
            return scoped_map, {}

        def _walk(items: list[FieldConfig | SetConfig], parent_set_name: str | None) -> None:
            parent_key = parent_set_name.strip().lower() if parent_set_name else None
            for item in items:
                item_key = item.name.strip().lower()
                if item.label is not None:
                    scoped_map[(parent_key, item_key)] = item.label
                    flat_candidates.setdefault(item_key, []).append(item.label)
                if isinstance(item, SetConfig) and item.fields:
                    _walk(item.fields, item.name)

        _walk(scoped_param.iter_root_items(), None)
        unique_flat = {
            k: vals[0] for k, vals in flat_candidates.items() if len(vals) == 1
        }
        return scoped_map, unique_flat

    @classmethod
    def _build_v2_config_document_payload(
        cls,
        *,
        root_parent_folder_id: str,
        created_folder_id: str,
        created_folder_name: str,
        attachments_res: NodeOperationResult | None = None,
        template_obj_id: str,
        template_name: str,
        form_obj_id: str,
        form_name: str,
        webreport_view_id: str,
        webreport_view_name: str,
        dashboard_id: str,
        dashboard_name: str,
        main_table_name: str,
        storage_mode: str = "relational_table",
        submit_mechanism: str = "1",
        table_published: bool,
        table_verified: bool,
        sql_res: SqlOutputResponse | None,
        painter_snapshot: ParsedPainterForm,
        attr_items: list[AttributeExecutionItem],
        scoped_param: ParamConfig | None = None,
        extra_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build sanitized JSON configuration artifact without credentials or tokens."""
        by_attr_id: dict[str, AttributeExecutionItem] = {}
        by_parent_name: dict[tuple[str, str], AttributeExecutionItem] = {}
        for item in attr_items:
            if item.attr_id:
                by_attr_id[item.attr_id] = item
            by_parent_name[(item.parent_id, item.name.lower())] = item

        def _match_exec_item(attr: Any) -> AttributeExecutionItem | None:
            if attr.attr_id in by_attr_id:
                return by_attr_id[attr.attr_id]
            return by_parent_name.get((attr.parent_id, attr.name.lower()))

        scoped_labels, unique_flat_labels = cls._extract_label_lookup(scoped_param)
        set_ids = {attr.attr_id for attr in painter_snapshot.attributes if attr.is_set}
        set_name_by_id = {
            attr.attr_id: attr.name.strip().lower()
            for attr in painter_snapshot.attributes
            if attr.is_set
        }

        def _lookup_label(attr: Any, owner_set_id: str | None) -> Any:
            name_lower = attr.name.strip().lower()
            parent_set_name = set_name_by_id.get(owner_set_id) if owner_set_id else None
            if (parent_set_name, name_lower) in scoped_labels:
                return scoped_labels[(parent_set_name, name_lower)]
            if owner_set_id is None and (None, name_lower) in scoped_labels:
                return scoped_labels[(None, name_lower)]
            return unique_flat_labels.get(name_lower)

        root_fields_info: list[dict[str, Any]] = []
        sets_by_parent: dict[str, dict[str, Any]] = {}
        set_child_fields: dict[str, list[dict[str, Any]]] = {}
        enriched_all: list[dict[str, Any]] = []

        for attr in painter_snapshot.attributes:
            matched = _match_exec_item(attr)
            is_child_attr = (
                not attr.is_set
                and (attr.set_parent_id is not None or attr.parent_id in set_ids or attr.parent_id != "1")
            )
            owner_set_id = (attr.set_parent_id or attr.parent_id) if is_child_attr else None
            entry: dict[str, Any] = {
                "attr_id": attr.attr_id,
                "name": attr.name,
                "label": _lookup_label(attr, owner_set_id),
                "parent_id": attr.parent_id,
                "is_set": attr.is_set,
                "set_parent_id": attr.set_parent_id,
                "type_label": attr.type_label,
                "type_key": matched.type_key if matched else None,
                "attr_type_code": matched.attr_type_code if matched else None,
                "cache_id": matched.cache_id if matched else None,
                "rows_info": attr.rows_info,
                "required": attr.required,
                "details": attr.details,
                "index": attr.index,
                "sub_index": attr.sub_index,
                "index_path": attr.index_path,
            }
            enriched_all.append(entry)
            if attr.is_set:
                set_entry = dict(entry)
                set_entry["fields"] = []
                sets_by_parent[attr.attr_id] = set_entry
            elif is_child_attr and owner_set_id is not None:
                set_child_fields.setdefault(owner_set_id, []).append(entry)
            else:
                root_fields_info.append(entry)

        sets_info: list[dict[str, Any]] = []
        for set_id, set_entry in sets_by_parent.items():
            set_entry["fields"] = set_child_fields.pop(set_id, [])
            sets_info.append(set_entry)
        for orphan_set_id, orphan_fields in set_child_fields.items():
            sets_info.append({"attr_id": orphan_set_id, "fields": orphan_fields})

        if sql_res is None:
            raw_tables = [
                {
                    "table_name": main_table_name,
                    "table_type": "blob_default",
                    "fields": [],
                    "columns": [],
                    "select_query": None,
                }
            ]
        else:
            raw_tables = [t.to_dict() for t in sql_res.tables]
            if not raw_tables:
                raw_tables = [
                    {
                        "table_name": main_table_name,
                        "table_type": "main",
                        "fields": [],
                        "columns": [],
                        "select_sql": f"SELECT * FROM {main_table_name}",
                    }
                ]

        attachments_block = (
            {
                "folder_id": attachments_res.node_id,
                "name": attachments_res.name,
                "parent_id": attachments_res.parent_id,
                "type": attachments_res.node_type if attachments_res.node_type is not None else 0,
                "type_name": attachments_res.type_name or "Folder",
                "status": attachments_res.status,
            }
            if attachments_res is not None
            else None
        )

        payload: dict[str, Any] = {
            "schema_version": "2.0",
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "parent_id": root_parent_folder_id,
            "folder_id": created_folder_id,
            "folder_name": created_folder_name,
            "attachments_folder_id": attachments_res.node_id if attachments_res else None,
            "attachments_folder_name": attachments_res.name if attachments_res else None,
            "attachments_folder": attachments_block,
            "template_id": template_obj_id,
            "template_name": template_name,
            "form_id": form_obj_id,
            "form_name": form_name,
            "webreport_view_id": webreport_view_id,
            "webreport_view_name": webreport_view_name,
            "dashboard_id": dashboard_id,
            "dashboard_name": dashboard_name,
            "tables": {
                "storage_mode": storage_mode,
                "custom_table_created": storage_mode == "relational_table",
                "submit_mechanism": submit_mechanism,
                "main_table_name": main_table_name,
                "table_published": table_published,
                "table_verified": table_verified,
                "table_count": len(raw_tables),
                "table_names": [
                    str(t.get("table_name")) for t in raw_tables if t.get("table_name")
                ],
                "all_tables": raw_tables,
            },
            "template_info": {
                "template_obj_id": template_obj_id,
                "template_name": template_name,
                "field_count": len(enriched_all),
                "root_fields": root_fields_info,
                "sets": sets_info,
                "all_attributes": enriched_all,
            },
        }
        if extra_data:
            payload["metadata"] = sanitize_for_audit(extra_data)
        return payload

    @staticmethod
    def _build_master_form_fields(
        *,
        master_parsed: ParsedEditForm,
        connection: ConnectionConfig,
        root_parent_folder_id: str,
        created_folder_id: str,
        attachments_folder_id: str | None = None,
        template_obj_id: str,
        template_name: str,
        form_obj_id: str,
        form_name: str,
        webreport_obj_id: str,
        webreport_name: str,
        config_file_id: str,
        copied_webreport_id: str,
        main_table_name: str,
        field_count: int,
        painter_snapshot: ParsedPainterForm,
        master_ll_seq: int | None,
        master_is_active: str | bool,
        populate_modified_on_create: bool,
        master_fields_overrides: dict[str, Any] | None,
        start_time: float,
    ) -> dict[str, Any]:
        """Adapt runtime IDs and user/timestamp values dynamically to the Master Form's live schema."""
        user_info = master_parsed.current_user or {}
        raw_uid = str(user_info.get("id") or "").strip()
        raw_uname = str(user_info.get("name") or connection.username or "").strip()
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

        def _adapt_user(ctrl: FormControlField) -> Any:
            if ctrl.field_type == "user":
                if raw_uid and raw_uname:
                    return {"id": raw_uid, "name": raw_uname}
                if raw_uid.isdigit():
                    return raw_uid
                return None
            if ctrl.field_type == "integer":
                return int(raw_uid) if raw_uid.isdigit() else None
            return raw_uid or raw_uname or None

        def _adapt_active(ctrl: FormControlField, value: str | bool) -> Any:
            if ctrl.field_type == "checkbox":
                if isinstance(value, bool):
                    return value
                return str(value).strip().lower() in ("1", "true", "yes", "on", "y")
            if isinstance(value, bool):
                return "true" if value else "false"
            return str(value)

        def _adapt_timestamp(ctrl: FormControlField) -> Any:
            return now_str

        field_summary_names = ", ".join(a.name for a in painter_snapshot.attributes)
        include_modified = master_ll_seq is not None or populate_modified_on_create

        scalar_candidates: dict[str, Any] = {
            # scsfb_form_master (master_form_Audit_tem_info.json) primary column names
            "root_id": root_parent_folder_id,
            "folder_id": created_folder_id,
            "template_id": template_obj_id,
            "form_id": form_obj_id,
            "custom_view_wrid": webreport_obj_id,
            "config_text_fileid": config_file_id,
            "dashboard_wrid": copied_webreport_id,
            "main_template_tblname": main_table_name,
            # Alternate / legacy master form column aliases
            "parent_folder_id": created_folder_id,
            "attachments_folder_id": attachments_folder_id,
            "attachment_folder_id": attachments_folder_id,
            "form_template_id": template_obj_id,
            "form_template_name": template_name,
            "form_name": form_name,
            "form_view_id": webreport_obj_id,
            "form_view_name": webreport_name,
            "webreport_id": webreport_obj_id,
            "webreport_name": webreport_name,
            "dashboard_id": copied_webreport_id,
            "config_file_id": config_file_id,
            "sql_table_name": main_table_name,
            "total_fields_created": field_count,
            "time_taken_to_create": round(time.monotonic() - start_time, 3),
            "fields": field_summary_names,
        }

        fields_data: dict[str, Any] = {}
        for ctrl in master_parsed.root_fields:
            key_lower = ctrl.field_name.strip().lower()
            if key_lower == "is_active":
                fields_data[ctrl.field_name] = _adapt_active(ctrl, master_is_active)
            elif key_lower == "created_by":
                adapted = _adapt_user(ctrl)
                if adapted is not None:
                    fields_data[ctrl.field_name] = adapted
            elif key_lower == "created_on":
                fields_data[ctrl.field_name] = _adapt_timestamp(ctrl)
            elif key_lower == "modified_by":
                if include_modified:
                    adapted = _adapt_user(ctrl)
                    if adapted is not None:
                        fields_data[ctrl.field_name] = adapted
            elif key_lower in ("updated_on", "modified_on"):
                if include_modified:
                    fields_data[ctrl.field_name] = _adapt_timestamp(ctrl)
            elif key_lower in scalar_candidates:
                val = scalar_candidates[key_lower]
                if ctrl.field_type == "integer" and not isinstance(val, int):
                    text_val = str(val).strip()
                    if text_val.isdigit():
                        fields_data[ctrl.field_name] = int(text_val)
                else:
                    fields_data[ctrl.field_name] = val

        if master_fields_overrides:
            ctrl_by_id = {c.field_id: c for c in master_parsed.root_fields}
            ctrl_by_name = {c.field_name: c for c in master_parsed.root_fields}
            ctrl_by_lower = {c.field_name.lower(): c for c in master_parsed.root_fields}
            for ov_key, ov_val in master_fields_overrides.items():
                matched_ctrl = (
                    ctrl_by_id.get(ov_key)
                    or ctrl_by_name.get(ov_key)
                    or ctrl_by_lower.get(str(ov_key).strip().lower())
                )
                if matched_ctrl is not None:
                    if matched_ctrl.field_name.lower() == "is_active":
                        fields_data[matched_ctrl.field_name] = _adapt_active(
                            matched_ctrl,
                            ov_val if isinstance(ov_val, (bool, str)) else str(ov_val),
                        )
                    else:
                        fields_data[matched_ctrl.field_name] = ov_val
                else:
                    # Pass unknown key through so split_fields_and_sets fails explicitly
                    fields_data[ov_key] = ov_val

        return fields_data

    @audit_function(
        "Orchestrator._create_webreport_view_in_session",
        params_extractor=lambda self, *, session, connection, obj_id, template_name, parent_folder_id, webreport_name, comment, reportview_list, on_exists, latest_token, start_time: {
            "obj_id": obj_id,
            "template_name": template_name,
            "parent_folder_id": parent_folder_id,
            "webreport_name": webreport_name,
            "reportview_list": reportview_list,
            "on_exists": on_exists,
            "latest_token": latest_token,
        },
        response_extractor=lambda res: {"webreport_result": res[0], "latest_token": res[1]},
    )
    def _create_webreport_view_in_session(
        self,
        *,
        session: OtcsSession,
        connection: ConnectionConfig,
        obj_id: str,
        template_name: str | None,
        parent_folder_id: str | None,
        webreport_name: str,
        comment: str,
        reportview_list: str,
        on_exists: str,
        latest_token: str,
        start_time: float,
    ) -> tuple[WebReportOperationResult, str]:
        """Execute Steps 7a-7c (00_04 listviews -> 00_05 open create -> 00_06 submit WebReport)."""
        cs_path = connection.cs_path
        if parent_folder_id:
            browse_next_url = (
                f"{cs_path}?func=ll&objId={parent_folder_id}&objAction=browse&viewType=1"
            )
            submit_next_url = (
                f"{cs_path}?func=ll&objid={parent_folder_id}&objAction=browse&sort=name"
            )
        else:
            browse_next_url = (
                f"{cs_path}?func=ll&objid={obj_id}&objAction=listviews&sort=name"
            )
            submit_next_url = browse_next_url

        # 7a (00_04): List Custom Views inside Form Template
        list_html = session.get_page(
            {
                "func": "ll",
                "objid": obj_id,
                "objAction": "listviews",
                "sort": "name",
                "nexturl": browse_next_url,
            },
            step_name="00_04_list_custom_views",
        )
        list_views = parse_list_views_page(list_html)
        if list_views.secure_request_token:
            latest_token = list_views.secure_request_token

        resolved_tpl_name = template_name or ""
        if not resolved_tpl_name and ":" in list_views.template_title:
            resolved_tpl_name = list_views.template_title.split(":", 1)[1].strip()

        existing = list_views.find_view(webreport_name)
        if existing is not None:
            if on_exists == "error":
                raise TemplateExistsError(
                    f"WebReport '{webreport_name}' already exists in template {obj_id} "
                    f"(objId={existing.obj_id})."
                )
            return (
                WebReportOperationResult(
                    status="reused_existing" if on_exists == "reuse" else "skipped",
                    template_obj_id=obj_id,
                    template_name=resolved_tpl_name or None,
                    webreport_obj_id=existing.obj_id,
                    webreport_name=existing.name,
                    reportview_list=reportview_list,
                    duration_seconds=round(time.monotonic() - start_time, 3),
                ),
                latest_token,
            )

        # 7b (00_05): Open WebReport (objType=30303) Create Form
        open_html = session.get_page(
            {
                "func": "ll",
                "objType": "30303",
                "objAction": "create",
                "parentId": obj_id,
                "nextURL": browse_next_url,
            },
            step_name="00_05_open_create_webreport",
        )
        wr_form = parse_create_webreport_form(open_html)
        wr_token = wr_form.secure_request_token or latest_token

        selected_rv = reportview_list
        rv_select = wr_form.selects.get("reportviewList")
        if rv_select is not None and rv_select.options:
            resolved_rv = rv_select.find_by_text_or_value(reportview_list)
            if resolved_rv is not None:
                selected_rv = resolved_rv

        payload = dict(wr_form.form_fields)
        payload.update(
            {
                "func": "ll",
                "objType": "30303",
                "objAction": "create2",
                "parentId": obj_id,
                "noApplet": payload.get("noApplet", "false") or "false",
                "secureRequestToken": wr_token,
                "nextURL": submit_next_url,
                "name_en": webreport_name,
                "comment_en": comment,
                "name": webreport_name,
                "comment": comment,
                "createLiveReport": payload.get("createLiveReport", "false") or "false",
                "reportview-type": payload.get("reportview-type", "all") or "all",
                "versionFile": "(binary)",
                "reportviewList": selected_rv,
                "versionLiveReport": "(binary)",
                "InheritRequired": payload.get("InheritRequired", "0") or "0",
                "CREATE_Required": payload.get("CREATE_Required", "1") or "1",
                "CREATE_Edited": payload.get("CREATE_Edited", "0") or "0",
                "CREATE_CacheID": payload.get("CREATE_CacheID", "0") or "0",
                "CREATE_VerNum": payload.get("CREATE_VerNum", "0") or "0",
                "CatNamesList": payload.get("CatNamesList", "{}") or "{}",
                "CTT_ID": obj_id,
                "CTT_PathSaved": resolved_tpl_name or obj_id,
                "CTT_Path": resolved_tpl_name or obj_id,
            }
        )

        # 7c (00_06): Submit WebReport creation and resolve new WebReport ID
        submit_html = session.post_form(payload, step_name="00_06_submit_webreport")
        created_view = None
        next_token = None
        try:
            post_views = parse_list_views_page(submit_html)
            created_view = post_views.find_view(webreport_name)
            next_token = post_views.secure_request_token
        except FormParseError:
            post_views = None

        if created_view is None:
            verify_views_html = session.get_page(
                {
                    "func": "ll",
                    "objid": obj_id,
                    "objAction": "listviews",
                    "sort": "name",
                    "nexturl": browse_next_url,
                },
                step_name="00_06b_read_created_webreport",
            )
            post_views = parse_list_views_page(verify_views_html)
            created_view = post_views.find_view(webreport_name)
            next_token = post_views.secure_request_token or next_token

        if created_view is None:
            raise TemplateNotFoundError(
                f"Created WebReport '{webreport_name}' was not found in template {obj_id} listviews."
            )

        latest_token = next_token or session.refresh_request_token()
        return (
            WebReportOperationResult(
                status="created",
                template_obj_id=obj_id,
                template_name=resolved_tpl_name or None,
                webreport_obj_id=created_view.obj_id,
                webreport_name=created_view.name,
                reportview_list=selected_rv,
                duration_seconds=round(time.monotonic() - start_time, 3),
            ),
            latest_token,
        )

    @audit_function(
        "Orchestrator._create_form_in_session",
        params_extractor=lambda self, *, session, connection, obj_id, template_name, template_parent_folder_id, form_parent_folder_id, form_name, webreport_name, comment, storage_mechanism, submit_mechanism, on_exists, latest_token, start_time: {
            "obj_id": obj_id,
            "template_name": template_name,
            "template_parent_folder_id": template_parent_folder_id,
            "form_parent_folder_id": form_parent_folder_id,
            "form_name": form_name,
            "webreport_name": webreport_name,
            "storage_mechanism": storage_mechanism,
            "submit_mechanism": submit_mechanism,
            "on_exists": on_exists,
            "latest_token": latest_token,
        },
        response_extractor=lambda res: {"form_result": res[0], "latest_token": res[1]},
    )
    def _create_form_in_session(
        self,
        *,
        session: OtcsSession,
        connection: ConnectionConfig,
        obj_id: str,
        template_name: str | None,
        template_parent_folder_id: str | None,
        form_parent_folder_id: str | None,
        form_name: str,
        webreport_name: str | None,
        comment: str,
        storage_mechanism: str,
        submit_mechanism: str,
        on_exists: str,
        latest_token: str,
        start_time: float,
    ) -> tuple[FormOperationResult, str]:
        """Execute Steps 8a-8d (00_07 menu -> 00_08 token -> 00_09_01 create -> 00_09_02 create2)."""
        cs_path = connection.cs_path
        target_folder_id = form_parent_folder_id or template_parent_folder_id

        browse_folder_name = ""
        if target_folder_id:
            existing_form, browse_tok, browse_folder_name = self._find_row_in_folder(
                session,
                target_folder_id,
                form_name,
                obj_type="223",
                type_name="Form",
                step_name="precheck_form_folder",
            )
            if browse_tok:
                latest_token = browse_tok
            if existing_form is not None:
                if on_exists == "error":
                    raise TemplateExistsError(
                        f"Form '{form_name}' already exists in folder {target_folder_id} "
                        f"(objId={existing_form.data_id})."
                    )
                return (
                    FormOperationResult(
                        status="reused_existing" if on_exists == "reuse" else "skipped",
                        template_obj_id=obj_id,
                        template_name=template_name,
                        form_obj_id=existing_form.data_id,
                        form_name=existing_form.name,
                        parent_folder_id=target_folder_id,
                        webreport_name=webreport_name,
                        storage_mechanism=storage_mechanism,
                        submit_mechanism=submit_mechanism,
                        duration_seconds=round(time.monotonic() - start_time, 3),
                    ),
                    latest_token,
                )

        # 8a (00_07): Template Functions Menu to discover AFT_ID, AFT_PATH & parentid
        ref_folder = target_folder_id or obj_id
        menu_next_url = (
            f"{cs_path}?func=ll&objId={ref_folder}&objAction=browse&viewType=1"
        )
        menu_html = session.get_page(
            {
                "func": "ll",
                "objid": obj_id,
                "objAction": "functionsmenu2",
                "targetDiv": obj_id,
                "nexturl": menu_next_url,
            },
            step_name="00_07_functions_menu_for_form",
        )
        menu_links = parse_functions_menu_for_form(menu_html)

        effective_folder_id = target_folder_id or menu_links.parent_id or obj_id
        effective_folder_name = browse_folder_name or menu_links.folder_name or effective_folder_id
        template_browse_url = (
            f"{cs_path}?func=ll&objid={obj_id}&objAction=browse&sort=name"
        )
        folder_browse_url = (
            f"{cs_path}?func=ll&objid={effective_folder_id}&objAction=browse&sort=name"
        )

        # 8b (00_08): Fetch fresh CreateForm token before posting Make Form Step 1
        make_form_html = session.get_page(
            {
                "func": "ll",
                "objid": obj_id,
                "objAction": "create",
                "sort": "name",
                "nexturl": menu_next_url,
            },
            step_name="00_08_make_form_token",
        )
        try:
            tok_defaults = parse_create_webreport_form(make_form_html)
            step1_token = tok_defaults.secure_request_token or latest_token
        except FormParseError:
            step1_token = (
                extract_secure_request_token(parse_html(make_form_html)) or latest_token
            )

        # 8c (00_09_01): Post Form Step 1 (objType=223, objAction=create) -> LL_FormView & fresh token
        step1_payload = {
            "func": "ll",
            "objType": "223",
            "objAction": "create",
            "parentId": obj_id,
            "nextURL": template_browse_url,
            "preDone": "Done",
            "secureRequestToken": step1_token,
            "AFT_ID": menu_links.aft_id,
            "AFT_PathSaved": menu_links.aft_path,
            "AFT_Path": menu_links.aft_path,
            "LL_StorageMech": storage_mechanism,
            "LL_SubmitMech": submit_mechanism,
        }
        step1_html = session.post_form(step1_payload, step_name="00_09_01_submit_form_step1")
        step2 = parse_create_form_step2(step1_html)

        form_view_sel = step2.selects.get("LL_FormView")
        resolved_form_view = webreport_name or "?"
        if form_view_sel is not None:
            if webreport_name:
                found_opt = form_view_sel.find_by_text_or_value(webreport_name)
                if found_opt is None:
                    available = ", ".join(o.value for o in form_view_sel.options)
                    raise ConfigValidationError(
                        f"WebReport view '{webreport_name}' not listed in LL_FormView options ({available})."
                    )
                resolved_form_view = found_opt
            elif form_view_sel.selected_value is not None:
                resolved_form_view = form_view_sel.selected_value

        # 8d (00_09_02): Submit Form Step 2 (objType=223, objAction=create2) with Step 8c's token
        step2_payload = dict(step2.form_fields)
        step2_payload.update(
            {
                "func": "ll",
                "objType": "223",
                "objAction": "create2",
                "parentId": effective_folder_id,
                "noApplet": step2_payload.get("noApplet", "false") or "false",
                "secureRequestToken": step2.secure_request_token,
                "nextURL": folder_browse_url,
                "name_en": form_name,
                "comment_en": comment,
                "name": form_name,
                "comment": comment,
                "AFT_ID": menu_links.aft_id,
                "LL_StorageMech": storage_mechanism or step2_payload.get("LL_StorageMech", "0"),
                "LL_SubmitMech": submit_mechanism or step2_payload.get("LL_SubmitMech", "1"),
                "LL_FormView": resolved_form_view,
                "InheritRequired": step2_payload.get("InheritRequired", "0") or "0",
                "CREATE_Required": step2_payload.get("CREATE_Required", "1") or "1",
                "CREATE_Edited": step2_payload.get("CREATE_Edited", "0") or "0",
                "CREATE_CacheID": step2_payload.get("CREATE_CacheID", "0") or "0",
                "CREATE_VerNum": step2_payload.get("CREATE_VerNum", "0") or "0",
                "CatNamesList": step2_payload.get("CatNamesList", "{}") or "{}",
                "CTT_ID": effective_folder_id,
                "CTT_PathSaved": effective_folder_name,
                "CTT_Path": effective_folder_name,
            }
        )
        step2_html = session.post_form(step2_payload, step_name="00_09_02_submit_form_step2")

        created_row: BrowseRow | None = None
        next_token: str | None = None
        try:
            browse_after = parse_browse_page(step2_html)
            created_row = find_row_by_name_and_type(
                browse_after.rows,
                form_name,
                obj_type="223",
                type_name="Form",
            )
            next_token = browse_after.secure_request_token
        except FormParseError:
            next_token = extract_secure_request_token(parse_html(step2_html))

        if created_row is None:
            created_row, browse_tok, _ = self._find_row_in_folder(
                session,
                effective_folder_id,
                form_name,
                obj_type="223",
                type_name="Form",
                step_name="00_09_02b_read_created_form",
            )
            next_token = browse_tok or next_token

        if created_row is None:
            raise TemplateNotFoundError(
                f"Created Form '{form_name}' was not found in folder {effective_folder_id}."
            )

        latest_token = next_token or session.refresh_request_token()
        return (
            FormOperationResult(
                status="created",
                template_obj_id=obj_id,
                template_name=template_name,
                form_obj_id=created_row.data_id,
                form_name=created_row.name,
                parent_folder_id=effective_folder_id,
                webreport_name=webreport_name,
                storage_mechanism=storage_mechanism,
                submit_mechanism=submit_mechanism,
                duration_seconds=round(time.monotonic() - start_time, 3),
            ),
            latest_token,
        )

    def verify_template_schema(
        self,
        connection: ConnectionConfig,
        *,
        sql_table_name: str,
        template_obj_id: str | None = None,
        template_name: str | None = None,
        parent_folder_id: str | None = None,
        execution: ExecutionConfig | None = None,
    ) -> TableOperationResult:
        """Execute 1. authenticate_otds -> 2. fetch_secure_request_token -> 3. Verify (SQLTableCreate=3)."""
        exec_cfg = execution or ExecutionConfig.from_env()
        target = template_name or template_obj_id or sql_table_name

        def _exec() -> TableOperationResult:
            start = time.monotonic()
            with OtcsSession(connection, exec_cfg, transport=self._transport) as session:
                # Steps 1 & 2: OTDS auth + GetRequestToken
                latest_token = session.authenticate()
                obj_id, resolved_name, latest_token = self._resolve_table_target_template(
                    session,
                    template_obj_id=template_obj_id,
                    template_name=template_name,
                    parent_folder_id=parent_folder_id,
                    latest_token=latest_token,
                )

                # Step 3: Verify Template Schema (CreateTable2, SQLTableCreate=3)
                verify_res = self._execute_verify_table(
                    session=session,
                    connection=connection,
                    obj_id=obj_id,
                    parent_folder_id=parent_folder_id,
                    sql_table_name=sql_table_name,
                    secure_request_token=latest_token,
                )
                return TableOperationResult(
                    status="verified" if verify_res.verified else "not_verified",
                    template_obj_id=obj_id,
                    template_name=resolved_name,
                    parent_folder_id=parent_folder_id,
                    sql_table_name=sql_table_name,
                    published=False,
                    verified=verify_res.verified,
                    verify_status=verify_res.status_heading,
                    verify_message=verify_res.message,
                    duration_seconds=round(time.monotonic() - start, 3),
                )

        params_summary = {
            "sql_table_name": sql_table_name,
            "template_obj_id": template_obj_id,
            "template_name": template_name,
            "parent_folder_id": parent_folder_id,
        }
        return self._run_with_audit(
            connection=connection,
            exec_cfg=exec_cfg,
            operation="Orchestrator.verify_template_schema",
            qualified_fn="otcs_form_gen.engine.orchestrator.TemplateOrchestrator.verify_template_schema",
            target_name=target,
            parent_folder_id=parent_folder_id,
            sanitized_input={"connection": connection, **params_summary, "execution": exec_cfg},
            trace_params=params_summary,
            fn=_exec,
        )

    def _resolve_table_target_template(
        self,
        session: OtcsSession,
        *,
        template_obj_id: str | None,
        template_name: str | None,
        parent_folder_id: str | None,
        latest_token: str,
    ) -> tuple[str, str | None, str]:
        if template_obj_id:
            return template_obj_id, template_name, latest_token
        if not template_name or not parent_folder_id:
            raise ValueError(
                "Either template_obj_id or both template_name and parent_folder_id must be provided."
            )
        row, browse_token = self._find_template_in_folder(
            session,
            parent_folder_id,
            template_name,
            step_name="resolve_template_for_table_op",
        )
        if row is None:
            raise TemplateNotFoundError(
                f"Form Template '{template_name}' was not found in folder {parent_folder_id}."
            )
        return row.data_id, row.name, (browse_token or latest_token)

    def _build_create_table2_payload(
        self,
        *,
        connection: ConnectionConfig,
        obj_id: str,
        parent_folder_id: str | None,
        sql_table_name: str,
        sql_table_create: str,
        secure_request_token: str,
    ) -> dict[str, str]:
        cs_path = connection.cs_path
        if parent_folder_id:
            raw_next_url = (
                f"{cs_path}?func=ll&objId={parent_folder_id}&objAction=browse&viewType=1"
            )
        else:
            raw_next_url = f"{cs_path}?func=ll&objId={obj_id}&objAction=CreateTable"
        return {
            "func": "ll",
            "objID": obj_id,
            "objAction": "CreateTable2",
            "nextURL": quote(raw_next_url, safe=""),
            "secureRequestToken": secure_request_token,
            "SQLTableName": sql_table_name,
            "SQLTableCreate": sql_table_create,
        }

    @audit_function(
        "Orchestrator._execute_verify_table",
        params_extractor=lambda self, *, session, connection, obj_id, parent_folder_id, sql_table_name, secure_request_token: {
            "obj_id": obj_id,
            "parent_folder_id": parent_folder_id,
            "sql_table_name": sql_table_name,
            "secure_request_token": secure_request_token,
        },
        response_extractor=lambda res: res,
    )
    def _execute_verify_table(
        self,
        *,
        session: OtcsSession,
        connection: ConnectionConfig,
        obj_id: str,
        parent_folder_id: str | None,
        sql_table_name: str,
        secure_request_token: str,
    ) -> VerifyTableResponse:
        verify_payload = self._build_create_table2_payload(
            connection=connection,
            obj_id=obj_id,
            parent_folder_id=parent_folder_id,
            sql_table_name=sql_table_name,
            sql_table_create="3",
            secure_request_token=secure_request_token,
        )
        verify_html = session.post_form(
            verify_payload, step_name="00_02_verify_template"
        )
        return parse_verify_table_response(verify_html)

    @audit_function(
        "Orchestrator._execute_preview_sql",
        params_extractor=lambda self, *, session, connection, obj_id, parent_folder_id, sql_table_name, secure_request_token: {
            "obj_id": obj_id,
            "parent_folder_id": parent_folder_id,
            "sql_table_name": sql_table_name,
            "sql_table_create": "4",
            "secure_request_token": secure_request_token,
        },
        response_extractor=lambda res: res,
    )
    def _execute_preview_sql(
        self,
        *,
        session: OtcsSession,
        connection: ConnectionConfig,
        obj_id: str,
        parent_folder_id: str | None,
        sql_table_name: str,
        secure_request_token: str,
    ) -> SqlOutputResponse:
        sql_payload = self._build_create_table2_payload(
            connection=connection,
            obj_id=obj_id,
            parent_folder_id=parent_folder_id,
            sql_table_name=sql_table_name,
            sql_table_create="4",
            secure_request_token=secure_request_token,
        )
        sql_html = session.post_form(
            sql_payload, step_name="00_02_1_sql_output_template"
        )
        return parse_sql_output_response(sql_html, sql_table_name=sql_table_name)

    def get_template_sql_schema(
        self,
        connection: ConnectionConfig,
        *,
        sql_table_name: str,
        template_obj_id: str | None = None,
        template_name: str | None = None,
        parent_folder_id: str | None = None,
        execution: ExecutionConfig | None = None,
    ) -> TemplateSqlSchemaResult:
        """Execute OTDS auth -> token -> CreateTable2 (SQLTableCreate=4) and build SQL read queries."""
        exec_cfg = execution or ExecutionConfig.from_env()
        target = template_name or template_obj_id or sql_table_name

        def _exec() -> TemplateSqlSchemaResult:
            start = time.monotonic()
            with OtcsSession(connection, exec_cfg, transport=self._transport) as session:
                latest_token = session.authenticate()
                obj_id, resolved_name, latest_token = self._resolve_table_target_template(
                    session,
                    template_obj_id=template_obj_id,
                    template_name=template_name,
                    parent_folder_id=parent_folder_id,
                    latest_token=latest_token,
                )
                sql_res = self._execute_preview_sql(
                    session=session,
                    connection=connection,
                    obj_id=obj_id,
                    parent_folder_id=parent_folder_id,
                    sql_table_name=sql_table_name,
                    secure_request_token=latest_token,
                )
                serialized_tables = [t.to_dict() for t in sql_res.tables]
                main_tbl = next(
                    (t for t in serialized_tables if t.get("table_type") == "main"),
                    serialized_tables[0] if serialized_tables else None,
                )
                set_tbls = [
                    t for t in serialized_tables if t.get("table_type") == "set"
                ]
                return TemplateSqlSchemaResult(
                    status="ok",
                    template_obj_id=obj_id,
                    sql_table_name=sql_table_name,
                    template_name=resolved_name,
                    parent_folder_id=parent_folder_id,
                    status_heading=sql_res.status_heading,
                    table_count=len(serialized_tables),
                    tables=serialized_tables,
                    main_table=main_tbl,
                    set_tables=set_tbls,
                    combined_read_query=sql_res.combined_read_query,
                    raw_sql=sql_res.raw_sql,
                    duration_seconds=round(time.monotonic() - start, 3),
                )

        params_summary = {
            "sql_table_name": sql_table_name,
            "template_obj_id": template_obj_id,
            "template_name": template_name,
            "parent_folder_id": parent_folder_id,
        }
        return self._run_with_audit(
            connection=connection,
            exec_cfg=exec_cfg,
            operation="Orchestrator.get_template_sql_schema",
            qualified_fn="otcs_form_gen.engine.orchestrator.TemplateOrchestrator.get_template_sql_schema",
            target_name=target,
            parent_folder_id=parent_folder_id,
            sanitized_input={"connection": connection, **params_summary, "execution": exec_cfg},
            trace_params=params_summary,
            fn=_exec,
        )

    def get_otcs_rest_ticket(
        self,
        connection: ConnectionConfig,
        *,
        execution: ExecutionConfig | None = None,
    ) -> RestTicketResult:
        """Standalone operation (00_010): obtain OTCS REST OTCSTicket via POST /api/v1/auth."""
        exec_cfg = execution or ExecutionConfig.from_env()

        def _exec() -> RestTicketResult:
            start = time.monotonic()
            with OtcsSession(connection, exec_cfg, transport=self._transport) as session:
                ticket = session.authenticate_rest()
                return RestTicketResult(
                    status="authenticated",
                    otcs_rest_auth_url=connection.otcs_rest_auth_url,
                    username=connection.username,
                    otcs_ticket=ticket,
                    duration_seconds=round(time.monotonic() - start, 3),
                )

        return self._run_with_audit(
            connection=connection,
            exec_cfg=exec_cfg,
            operation="Orchestrator.get_otcs_rest_ticket",
            qualified_fn="otcs_form_gen.engine.orchestrator.TemplateOrchestrator.get_otcs_rest_ticket",
            target_name=connection.username,
            sanitized_input={"connection": connection, "execution": exec_cfg},
            trace_params={
                "otcs_rest_auth_url": connection.otcs_rest_auth_url,
                "username": connection.username,
            },
            fn=_exec,
        )

    @audit_function(
        "Orchestrator._add_webreport_version_in_session",
        params_extractor=lambda self, *, session, connection, otcs_ticket, webreport_id, html_code, filename, start_time: {
            "webreport_id": webreport_id,
            "filename": filename,
            "content_bytes": len(html_code.encode("utf-8")),
            "content_sha256": hashlib.sha256(html_code.encode("utf-8")).hexdigest()[:12],
            "otcsticket": otcs_ticket,
        },
        response_extractor=lambda res: res,
    )
    def _add_webreport_version_in_session(
        self,
        *,
        session: OtcsSession,
        connection: ConnectionConfig,
        otcs_ticket: str,
        webreport_id: str,
        html_code: str,
        filename: str,
        start_time: float,
    ) -> WebReportVersionResult:
        """Execute Step 00_011: POST /api/v1/nodes/{webreport_id}/versions with HTML/CSS/JS file."""
        content_bytes = html_code.encode("utf-8")
        content_sha256 = hashlib.sha256(content_bytes).hexdigest()
        versions_url = connection.otcs_node_versions_url(webreport_id)

        headers = {
            "OTCSTicket": otcs_ticket,
            "Accept": "application/json",
        }
        files = [
            ("file", (filename, content_bytes, "text/html; charset=utf-8")),
        ]
        resp_text, status_code = session.post_rest_multipart(
            versions_url,
            step_name="00_011_add_webreport_version",
            headers=headers,
            files=files,
            audit_payload={
                "field": "file",
                "filename": filename,
                "content_type": "text/html; charset=utf-8",
                "content_bytes": len(content_bytes),
                "content_sha256": content_sha256[:12],
            },
        )
        parsed = parse_add_webreport_version_response(
            resp_text,
            status_code=status_code,
            expected_id=webreport_id,
        )
        return WebReportVersionResult(
            status="version_added",
            webreport_id=parsed.webreport_id,
            version=parsed.version_number,
            version_number=parsed.version_number,
            message=parsed.message,
            filename=filename,
            content_bytes=len(content_bytes),
            content_sha256=content_sha256,
            duration_seconds=round(time.monotonic() - start_time, 3),
        )

    def add_webreport_version(
        self,
        connection: ConnectionConfig,
        *,
        webreport_id: str,
        html_code: str,
        filename: str = "webreport_view.html",
        execution: ExecutionConfig | None = None,
    ) -> WebReportVersionResult:
        """Execute 1. authenticate_otcs_rest (00_010) -> 2. Add WebReport version (00_011)."""
        exec_cfg = execution or ExecutionConfig.from_env()
        content_bytes_len = len(html_code.encode("utf-8"))
        content_sha_short = hashlib.sha256(html_code.encode("utf-8")).hexdigest()[:12]

        def _exec() -> WebReportVersionResult:
            start = time.monotonic()
            with OtcsSession(connection, exec_cfg, transport=self._transport) as session:
                # Step 1 (00_010): Get OTCSTicket via POST /api/v1/auth
                otcs_ticket = session.authenticate_rest()
                # Step 2 (00_011): Upload HTML/CSS/JS version via POST /api/v1/nodes/{id}/versions
                return self._add_webreport_version_in_session(
                    session=session,
                    connection=connection,
                    otcs_ticket=otcs_ticket,
                    webreport_id=webreport_id,
                    html_code=html_code,
                    filename=filename,
                    start_time=start,
                )

        return self._run_with_audit(
            connection=connection,
            exec_cfg=exec_cfg,
            operation="Orchestrator.add_webreport_version",
            qualified_fn="otcs_form_gen.engine.orchestrator.TemplateOrchestrator.add_webreport_version",
            target_name=f"webreport_{webreport_id}",
            sanitized_input={
                "connection": connection,
                "webreport_id": webreport_id,
                "filename": filename,
                "content_bytes": content_bytes_len,
                "content_sha256": content_sha_short,
                "execution": exec_cfg,
            },
            trace_params={
                "webreport_id": webreport_id,
                "filename": filename,
                "content_bytes": content_bytes_len,
                "content_sha256": content_sha_short,
            },
            fn=_exec,
        )

    def _resolve_target_form(
        self,
        session: OtcsSession,
        *,
        form_id: str | None,
        form_name: str | None,
        parent_folder_id: str | None,
        latest_token: str,
    ) -> tuple[str, str | None, str | None, str]:
        """Resolve Form objId dynamically from explicit form_id or (form_name + parent_folder_id)."""
        if form_id:
            return form_id, form_name, parent_folder_id, latest_token
        if not form_name or not parent_folder_id:
            raise ValueError(
                "Either form_id or both form_name and parent_folder_id must be provided."
            )
        row, browse_tok, _ = self._find_row_in_folder(
            session,
            parent_folder_id,
            form_name,
            obj_type="223",
            type_name="Form",
            step_name="resolve_target_form",
        )
        if row is None:
            raise TemplateNotFoundError(
                f"Form '{form_name}' was not found in folder {parent_folder_id}."
            )
        return row.data_id, row.name, parent_folder_id, (browse_tok or latest_token)

    @staticmethod
    def _build_form_next_url(
        connection: ConnectionConfig,
        *,
        folder_id: str | None,
        form_id: str,
    ) -> str:
        """Build valid cs.exe nexturl: browse parent folder when known, else ListData on Form."""
        clean_folder = (folder_id or "").strip()
        clean_form = form_id.strip()
        if clean_folder and clean_folder != clean_form:
            return f"{connection.cs_path}?func=ll&objId={clean_folder}&objAction=browse&viewType=1"
        return f"{connection.cs_path}?func=ll&objId={clean_form}&objAction=ListData"

    def _fetch_edit_form(
        self,
        session: OtcsSession,
        connection: ConnectionConfig,
        *,
        form_id: str,
        parent_folder_id: str | None,
        ll_seq: int | None = None,
        step_name: str = "00_012_get_form_fields",
    ) -> ParsedEditForm:
        """GET cs.exe?func=ll&objid=...&objAction=EditForm (&LL_seq=...) and parse dynamically."""
        params: dict[str, str] = {
            "func": "ll",
            "objid": form_id,
            "objAction": "EditForm",
            "nexturl": self._build_form_next_url(
                connection, folder_id=parent_folder_id, form_id=form_id
            ),
        }
        if ll_seq is not None:
            params["LL_seq"] = str(ll_seq)
        html_text = session.get_page(params, step_name=step_name)
        parsed = parse_edit_form_page(html_text)
        if ll_seq is not None and parsed.ll_seq is None:
            raise TemplateNotFoundError(
                f"Form record LL_seq={ll_seq} was not loaded for form {form_id}."
            )
        return parsed

    @staticmethod
    def _serialize_set_values(parsed: ParsedEditForm) -> list[dict[str, Any]]:
        """Format Set rows with field_id, field_name, and field_value for Endpoint 2."""
        return [
            {
                "set_id": s.set_id,
                "set_name": s.set_name,
                "row_count": len(s.rows),
                "rows": [
                    {
                        "row_index": r.row_index,
                        "fields": [item.to_value_dict() for item in r.fields],
                    }
                    for r in s.rows
                ],
            }
            for s in parsed.sets
        ]

    @audit_function(
        "Orchestrator._get_form_fields_in_session",
        params_extractor=lambda self, *, session, connection, form_id, parent_folder_id, start_time: {
            "form_id": form_id,
            "parent_folder_id": parent_folder_id,
        },
        response_extractor=lambda res: res[0],
    )
    def _get_form_fields_in_session(
        self,
        *,
        session: OtcsSession,
        connection: ConnectionConfig,
        form_id: str,
        parent_folder_id: str | None,
        start_time: float,
    ) -> tuple[FormFieldsSchemaResult, ParsedEditForm]:
        """Fetch EditForm (00_012 / 00_012_01) and return dynamic field_id : field_name details."""
        parsed = self._fetch_edit_form(
            session,
            connection,
            form_id=form_id,
            parent_folder_id=parent_folder_id,
            ll_seq=None,
            step_name="00_012_get_form_fields",
        )
        effective_id = parsed.form_id or form_id
        effective_parent = parsed.parent_folder_id or parent_folder_id or ""
        result = FormFieldsSchemaResult(
            status="ok",
            form_id=effective_id,
            form_name=parsed.form_name,
            parent_folder_id=effective_parent,
            template_id=parsed.template_id,
            template_version=parsed.template_version,
            field_count=len(parsed.all_fields),
            set_count=len(parsed.sets),
            field_map=parsed.field_map,
            fields=[item.to_schema_dict() for item in parsed.all_fields],
            sets=[s.to_schema_dict() for s in parsed.sets],
            sample_submit_payload=build_sample_submit_payload(parsed),
            duration_seconds=round(time.monotonic() - start_time, 3),
        )
        return result, parsed

    @audit_function(
        "Orchestrator._edit_form_record_in_session",
        params_extractor=lambda self, *, session, connection, form_id, parent_folder_id, ll_seq, start_time: {
            "form_id": form_id,
            "parent_folder_id": parent_folder_id,
            "ll_seq": ll_seq,
        },
        response_extractor=lambda res: res,
    )
    def _edit_form_record_in_session(
        self,
        *,
        session: OtcsSession,
        connection: ConnectionConfig,
        form_id: str,
        parent_folder_id: str | None,
        ll_seq: int,
        start_time: float,
    ) -> FormRecordDetailResult:
        """Fetch EditForm&LL_seq=... (00_013) and extract field_id, field_name, and saved value."""
        parsed = self._fetch_edit_form(
            session,
            connection,
            form_id=form_id,
            parent_folder_id=parent_folder_id,
            ll_seq=ll_seq,
            step_name="00_013_edit_form_record",
        )
        effective_id = parsed.form_id or form_id
        effective_parent = parsed.parent_folder_id or parent_folder_id or ""
        resolved_seq = parsed.ll_seq if parsed.ll_seq is not None else ll_seq
        return FormRecordDetailResult(
            status="ok",
            form_id=effective_id,
            form_name=parsed.form_name,
            parent_folder_id=effective_parent,
            template_id=parsed.template_id,
            template_version=parsed.template_version,
            ll_seq=resolved_seq,
            field_count=len(parsed.all_fields),
            fields=[item.to_value_dict() for item in parsed.all_fields],
            sets=self._serialize_set_values(parsed),
            duration_seconds=round(time.monotonic() - start_time, 3),
        )

    @staticmethod
    def _find_set_by_key(sets: list[FormSetSchema], set_key: str) -> FormSetSchema | None:
        for s in sets:
            if s.set_id == set_key or s.set_name == set_key:
                return s
        lowered = set_key.strip().lower()
        matches = [s for s in sets if s.set_name.lower() == lowered]
        return matches[0] if len(matches) == 1 else None

    def _sync_set_rows_before_submit(
        self,
        *,
        session: OtcsSession,
        connection: ConnectionConfig,
        parsed: ParsedEditForm,
        form_id: str,
        parent_folder_id: str | None,
        desired_sets: dict[str, list[dict[str, Any]]],
        replace_set_rows: bool,
    ) -> ParsedEditForm:
        """Expand (AttrValueAdd) or trim (AttrValueDelete) rendered Set rows to match payload."""
        if not desired_sets:
            return parsed

        browse_next = quote(
            self._build_form_next_url(
                connection,
                folder_id=parsed.parent_folder_id or parent_folder_id,
                form_id=form_id,
            ),
            safe="",
        )
        seq_q = f"&LL_seq={parsed.ll_seq}" if parsed.ll_seq is not None else ""
        edit_next_url = quote(
            f"{connection.cs_path}?func=ll&objid={form_id}&objAction=EditForm{seq_q}&nexturl={browse_next}",
            safe="",
        )

        for set_key, target_rows in desired_sets.items():
            target_set = self._find_set_by_key(parsed.sets, set_key)
            if target_set is None:
                available = [f"{s.set_name} ({s.set_id})" for s in parsed.sets]
                raise ConfigValidationError(
                    f"Unknown set {set_key!r} for form '{parsed.form_name}' "
                    f"(id={parsed.form_id or form_id}). Available sets: {available}"
                )

            desired_count = len(target_rows)
            while len(target_set.rows) < desired_count:
                prev_len = len(target_set.rows)
                add_payload = build_attr_value_add_payload(
                    parsed,
                    set_schema=target_set,
                    next_url=edit_next_url,
                )
                updated_html = session.post_form(
                    add_payload, step_name="00_012_add_set_row"
                )
                parsed = parse_edit_form_page(updated_html)
                target_set = self._find_set_by_key(parsed.sets, set_key)
                if target_set is None or len(target_set.rows) <= prev_len:
                    raise FormParseError(
                        f"Adding row to set '{set_key}' did not increase rendered row count."
                    )

            if replace_set_rows and len(target_set.rows) > max(1, desired_count):
                min_keep = max(1, desired_count)
                while len(target_set.rows) > min_keep:
                    last_row = target_set.rows[-1]
                    if not last_row.del_row_arg:
                        break
                    prev_len = len(target_set.rows)
                    del_payload = build_attr_value_delete_payload(
                        parsed,
                        del_row_arg=last_row.del_row_arg,
                        next_url=edit_next_url,
                    )
                    updated_html = session.post_form(
                        del_payload, step_name="00_013_del_set_row"
                    )
                    parsed = parse_edit_form_page(updated_html)
                    target_set = self._find_set_by_key(parsed.sets, set_key)
                    if target_set is None or len(target_set.rows) >= prev_len:
                        break

        return parsed

    @audit_function(
        "Orchestrator._submit_form_record_in_session",
        params_extractor=lambda self, *, session, connection, form_id, parent_folder_id, ll_seq, fields_data, sets_data, replace_set_rows, dry_run, start_time: {
            "form_id": form_id,
            "parent_folder_id": parent_folder_id,
            "ll_seq": ll_seq,
            "field_keys": list((fields_data or {}).keys()),
            "set_keys": list((sets_data or {}).keys()),
            "replace_set_rows": replace_set_rows,
            "dry_run": dry_run,
        },
        response_extractor=lambda res: res,
    )
    def _submit_form_record_in_session(
        self,
        *,
        session: OtcsSession,
        connection: ConnectionConfig,
        form_id: str,
        parent_folder_id: str | None,
        ll_seq: int | None,
        fields_data: dict[str, Any] | None,
        sets_data: dict[str, list[dict[str, Any]]] | None,
        replace_set_rows: bool,
        dry_run: bool,
        start_time: float,
    ) -> FormSubmitExecutionResult:
        """Execute Flow 1/2 -> optional AttrValueAdd/Delete -> Flow 3 (00_014 form.dispatch)."""
        mode = "update" if ll_seq is not None else "create"
        step_load = "00_013_load_edit_form" if ll_seq is not None else "00_012_load_insert_form"
        parsed = self._fetch_edit_form(
            session,
            connection,
            form_id=form_id,
            parent_folder_id=parent_folder_id,
            ll_seq=ll_seq,
            step_name=step_load,
        )
        return self._submit_loaded_form_record(
            session=session,
            connection=connection,
            parsed=parsed,
            form_id=form_id,
            parent_folder_id=parent_folder_id,
            ll_seq=ll_seq,
            fields_data=fields_data,
            sets_data=sets_data,
            replace_set_rows=replace_set_rows,
            dry_run=dry_run,
            submit_step_name="00_014_submit_form",
            start_time=start_time,
        )

    def _submit_loaded_form_record(
        self,
        *,
        session: OtcsSession,
        connection: ConnectionConfig,
        parsed: ParsedEditForm,
        form_id: str,
        parent_folder_id: str | None,
        ll_seq: int | None,
        fields_data: dict[str, Any] | None,
        sets_data: dict[str, list[dict[str, Any]]] | None,
        replace_set_rows: bool,
        dry_run: bool,
        submit_step_name: str,
        start_time: float,
    ) -> FormSubmitExecutionResult:
        """Validate/normalize and submit an already-loaded ParsedEditForm record."""
        mode = "update" if ll_seq is not None else "create"
        norm_fields, norm_sets = split_fields_and_sets(
            parsed,
            fields_data=fields_data,
            sets_data=sets_data,
        )
        effective_id = parsed.form_id or form_id
        effective_parent = parsed.parent_folder_id or parent_folder_id or ""
        set_row_counts = {s_name: len(s_rows) for s_name, s_rows in norm_sets.items()}

        if dry_run:
            # Validate root fields and currently rendered Set columns offline before skipping POST
            sets_within_rendered: dict[str, list[dict[str, Any]]] = {}
            for s_name, s_rows in norm_sets.items():
                matched = self._find_set_by_key(parsed.sets, s_name)
                if matched is None:
                    available = [f"{s.set_name} ({s.set_id})" for s in parsed.sets]
                    raise ConfigValidationError(
                        f"Unknown set {s_name!r} for form '{parsed.form_name}' "
                        f"(id={effective_id}). Available sets: {available}"
                    )
                if s_rows:
                    sets_within_rendered[s_name] = s_rows[: len(matched.rows)]
            build_form_dispatch_payload(
                parsed,
                fields_data=norm_fields,
                sets_data=sets_within_rendered,
                preserve_existing_user_pair=(ll_seq is not None),
            )
            return FormSubmitExecutionResult(
                status="would_submit",
                mode=mode,
                form_id=effective_id,
                form_name=parsed.form_name,
                parent_folder_id=effective_parent,
                ll_seq=parsed.ll_seq if parsed.ll_seq is not None else ll_seq,
                message=(
                    f"Dry-run validated {len(norm_fields)} field(s) and "
                    f"{sum(set_row_counts.values())} set row(s) for "
                    f"'{parsed.form_name}' (form_id={effective_id})."
                ),
                submitted_fields_count=len(norm_fields),
                submitted_set_rows=set_row_counts,
                dry_run=True,
                duration_seconds=round(time.monotonic() - start_time, 3),
            )

        parsed = self._sync_set_rows_before_submit(
            session=session,
            connection=connection,
            parsed=parsed,
            form_id=effective_id,
            parent_folder_id=effective_parent,
            desired_sets=norm_sets,
            replace_set_rows=replace_set_rows,
        )

        effective_sets = dict(norm_sets)
        if replace_set_rows and ll_seq is not None:
            for s_name, s_rows in list(effective_sets.items()):
                if not s_rows:
                    matched = self._find_set_by_key(parsed.sets, s_name)
                    if matched is not None and matched.rows:
                        effective_sets[s_name] = [
                            {col.field_name: "" for col in matched.rows[0].fields}
                        ]

        dispatch_items = build_form_dispatch_payload(
            parsed,
            fields_data=norm_fields,
            sets_data=effective_sets,
            preserve_existing_user_pair=(ll_seq is not None),
        )
        submit_html = session.post_form(
            dispatch_items,
            step_name=submit_step_name,
        )
        submit_res = parse_form_submit_response(submit_html)
        effective_seq = parsed.ll_seq if parsed.ll_seq is not None else ll_seq
        if mode == "update":
            msg = (
                f"Form record (LL_seq={effective_seq}) updated successfully in "
                f"'{parsed.form_name}' (form_id={effective_id})."
            )
        else:
            msg = (
                f"Form record created successfully in "
                f"'{parsed.form_name}' (form_id={effective_id})."
            )

        return FormSubmitExecutionResult(
            status="submitted",
            mode=mode,
            form_id=effective_id,
            form_name=parsed.form_name,
            parent_folder_id=effective_parent,
            ll_seq=effective_seq,
            message=msg,
            submitted_fields_count=len(norm_fields),
            submitted_set_rows=set_row_counts,
            dry_run=False,
            redirect_title=submit_res.redirect_title,
            duration_seconds=round(time.monotonic() - start_time, 3),
        )

    @audit_function(
        "Orchestrator._list_form_data_in_session",
        params_extractor=lambda self, *, session, connection, form_id, parent_folder_id, start_time: {
            "form_id": form_id,
            "parent_folder_id": parent_folder_id,
        },
        response_extractor=lambda res: res,
    )
    def _list_form_data_in_session(
        self,
        *,
        session: OtcsSession,
        connection: ConnectionConfig,
        form_id: str,
        parent_folder_id: str | None,
        start_time: float,
    ) -> FormListDataResult:
        """Fetch ListData (00_015) and EditForm (00_012) to return max_seq & main fields w/ IDs (no Sets)."""
        list_html = session.get_page(
            {
                "func": "ll",
                "objid": form_id,
                "objAction": "ListData",
                "nexturl": self._build_form_next_url(
                    connection, folder_id=parent_folder_id, form_id=form_id
                ),
            },
            step_name="00_015_list_form_data",
        )
        parsed_list = parse_list_data_page(list_html)
        parsed_edit = self._fetch_edit_form(
            session,
            connection,
            form_id=form_id,
            parent_folder_id=parsed_list.parent_folder_id or parent_folder_id,
            ll_seq=None,
            step_name="00_012_get_main_field_ids",
        )

        main_field_map = parsed_edit.main_field_map
        exact_name_to_id: dict[str, str] = {}
        lower_name_to_id: dict[str, str] = {}
        for item in parsed_edit.root_fields:
            exact_name_to_id.setdefault(item.field_name, item.field_id)
            lower_name_to_id.setdefault(item.field_name.strip().lower(), item.field_id)

        ordered_main_cols = (
            parsed_list.main_columns
            if parsed_list.main_columns
            else [item.field_name for item in parsed_edit.root_fields]
        )

        serialized_records: list[dict[str, Any]] = []
        for rec in parsed_list.records:
            rec_cols = ordered_main_cols or list(rec.main_fields.keys())
            rec_fields = []
            for col_name in rec_cols:
                fid = exact_name_to_id.get(col_name) or lower_name_to_id.get(
                    col_name.strip().lower(), ""
                )
                rec_fields.append(
                    {
                        "field_id": fid,
                        "field_name": col_name,
                        "field_value": rec.main_fields.get(col_name, ""),
                    }
                )
            serialized_records.append(
                {
                    "ll_seq": rec.ll_seq,
                    "fields": rec_fields,
                }
            )

        effective_id = parsed_list.form_id or parsed_edit.form_id or form_id
        effective_name = parsed_list.form_name or parsed_edit.form_name
        effective_parent = (
            parsed_list.parent_folder_id
            or parsed_edit.parent_folder_id
            or parent_folder_id
            or ""
        )

        return FormListDataResult(
            status="ok",
            form_id=effective_id,
            form_name=effective_name,
            parent_folder_id=effective_parent,
            layout_type=parsed_list.layout_type,
            total_records=len(serialized_records),
            max_seq=parsed_list.max_seq,
            main_field_map=main_field_map,
            records=serialized_records,
            duration_seconds=round(time.monotonic() - start_time, 3),
        )

    def get_form_fields(
        self,
        connection: ConnectionConfig,
        *,
        form_id: str | None = None,
        form_name: str | None = None,
        parent_folder_id: str | None = None,
        execution: ExecutionConfig | None = None,
    ) -> FormFieldsSchemaResult:
        """Endpoint 1: Auth (_authenticate_otds_impl -> authenticate_otds + token) -> EditForm schema."""
        exec_cfg = execution or ExecutionConfig.from_env()
        target = form_name or form_id or "form"

        def _exec() -> FormFieldsSchemaResult:
            start = time.monotonic()
            with OtcsSession(connection, exec_cfg, transport=self._transport) as session:
                latest_token = session.authenticate()
                resolved_id, _, resolved_folder, _ = self._resolve_target_form(
                    session,
                    form_id=form_id,
                    form_name=form_name,
                    parent_folder_id=parent_folder_id,
                    latest_token=latest_token,
                )
                result, _ = self._get_form_fields_in_session(
                    session=session,
                    connection=connection,
                    form_id=resolved_id,
                    parent_folder_id=resolved_folder,
                    start_time=start,
                )
                return result

        params_summary = {
            "form_id": form_id,
            "form_name": form_name,
            "parent_folder_id": parent_folder_id,
        }
        return self._run_with_audit(
            connection=connection,
            exec_cfg=exec_cfg,
            operation="Orchestrator.get_form_fields",
            qualified_fn="otcs_form_gen.engine.orchestrator.TemplateOrchestrator.get_form_fields",
            target_name=target,
            parent_folder_id=parent_folder_id,
            sanitized_input={"connection": connection, **params_summary, "execution": exec_cfg},
            trace_params=params_summary,
            fn=_exec,
        )

    def edit_form_record(
        self,
        connection: ConnectionConfig,
        *,
        ll_seq: int,
        form_id: str | None = None,
        form_name: str | None = None,
        parent_folder_id: str | None = None,
        execution: ExecutionConfig | None = None,
    ) -> FormRecordDetailResult:
        """Endpoint 2: Auth -> EditForm&LL_seq=... (00_013) returning field_id, field_name, field_value."""
        exec_cfg = execution or ExecutionConfig.from_env()
        target = form_name or form_id or "form"

        def _exec() -> FormRecordDetailResult:
            start = time.monotonic()
            with OtcsSession(connection, exec_cfg, transport=self._transport) as session:
                latest_token = session.authenticate()
                resolved_id, _, resolved_folder, _ = self._resolve_target_form(
                    session,
                    form_id=form_id,
                    form_name=form_name,
                    parent_folder_id=parent_folder_id,
                    latest_token=latest_token,
                )
                return self._edit_form_record_in_session(
                    session=session,
                    connection=connection,
                    form_id=resolved_id,
                    parent_folder_id=resolved_folder,
                    ll_seq=ll_seq,
                    start_time=start,
                )

        params_summary = {
            "form_id": form_id,
            "form_name": form_name,
            "parent_folder_id": parent_folder_id,
            "ll_seq": ll_seq,
        }
        return self._run_with_audit(
            connection=connection,
            exec_cfg=exec_cfg,
            operation="Orchestrator.edit_form_record",
            qualified_fn="otcs_form_gen.engine.orchestrator.TemplateOrchestrator.edit_form_record",
            target_name=target,
            parent_folder_id=parent_folder_id,
            sanitized_input={"connection": connection, **params_summary, "execution": exec_cfg},
            trace_params=params_summary,
            fn=_exec,
        )

    def submit_form_record(
        self,
        connection: ConnectionConfig,
        *,
        form_id: str | None = None,
        form_name: str | None = None,
        parent_folder_id: str | None = None,
        ll_seq: int | None = None,
        fields_data: dict[str, Any] | None = None,
        sets_data: dict[str, list[dict[str, Any]]] | None = None,
        replace_set_rows: bool = True,
        execution: ExecutionConfig | None = None,
    ) -> FormSubmitExecutionResult:
        """Endpoint 3: Auth -> EditForm (00_012 or 00_013) -> form.dispatch (00_014)."""
        exec_cfg = execution or ExecutionConfig.from_env()
        target = form_name or form_id or "form"

        def _exec() -> FormSubmitExecutionResult:
            start = time.monotonic()
            with OtcsSession(connection, exec_cfg, transport=self._transport) as session:
                latest_token = session.authenticate()
                resolved_id, _, resolved_folder, _ = self._resolve_target_form(
                    session,
                    form_id=form_id,
                    form_name=form_name,
                    parent_folder_id=parent_folder_id,
                    latest_token=latest_token,
                )
                return self._submit_form_record_in_session(
                    session=session,
                    connection=connection,
                    form_id=resolved_id,
                    parent_folder_id=resolved_folder,
                    ll_seq=ll_seq,
                    fields_data=fields_data,
                    sets_data=sets_data,
                    replace_set_rows=replace_set_rows,
                    dry_run=exec_cfg.dry_run,
                    start_time=start,
                )

        params_summary = {
            "form_id": form_id,
            "form_name": form_name,
            "parent_folder_id": parent_folder_id,
            "ll_seq": ll_seq,
            "field_keys": list((fields_data or {}).keys()),
            "set_keys": list((sets_data or {}).keys()),
            "replace_set_rows": replace_set_rows,
            "dry_run": exec_cfg.dry_run,
        }
        return self._run_with_audit(
            connection=connection,
            exec_cfg=exec_cfg,
            operation="Orchestrator.submit_form_record",
            qualified_fn="otcs_form_gen.engine.orchestrator.TemplateOrchestrator.submit_form_record",
            target_name=target,
            parent_folder_id=parent_folder_id,
            sanitized_input={
                "connection": connection,
                "form_id": form_id,
                "form_name": form_name,
                "parent_folder_id": parent_folder_id,
                "ll_seq": ll_seq,
                "fields": fields_data or {},
                "sets": sets_data or {},
                "execution": exec_cfg,
            },
            trace_params=params_summary,
            fn=_exec,
        )

    def list_form_data(
        self,
        connection: ConnectionConfig,
        *,
        form_id: str | None = None,
        form_name: str | None = None,
        parent_folder_id: str | None = None,
        execution: ExecutionConfig | None = None,
    ) -> FormListDataResult:
        """Endpoint 4: Auth -> ListData (00_015) + EditForm (main field IDs) without Sets."""
        exec_cfg = execution or ExecutionConfig.from_env()
        target = form_name or form_id or "form"

        def _exec() -> FormListDataResult:
            start = time.monotonic()
            with OtcsSession(connection, exec_cfg, transport=self._transport) as session:
                latest_token = session.authenticate()
                resolved_id, _, resolved_folder, _ = self._resolve_target_form(
                    session,
                    form_id=form_id,
                    form_name=form_name,
                    parent_folder_id=parent_folder_id,
                    latest_token=latest_token,
                )
                return self._list_form_data_in_session(
                    session=session,
                    connection=connection,
                    form_id=resolved_id,
                    parent_folder_id=resolved_folder,
                    start_time=start,
                )

        params_summary = {
            "form_id": form_id,
            "form_name": form_name,
            "parent_folder_id": parent_folder_id,
        }
        return self._run_with_audit(
            connection=connection,
            exec_cfg=exec_cfg,
            operation="Orchestrator.list_form_data",
            qualified_fn="otcs_form_gen.engine.orchestrator.TemplateOrchestrator.list_form_data",
            target_name=target,
            parent_folder_id=parent_folder_id,
            sanitized_input={"connection": connection, **params_summary, "execution": exec_cfg},
            trace_params=params_summary,
            fn=_exec,
        )

    def create_folder(
        self,
        connection: ConnectionConfig,
        *,
        parent_id: str,
        folder_name: str,
        on_exists: str = "reuse",
        execution: ExecutionConfig | None = None,
    ) -> NodeOperationResult:
        """Standalone operation (00_016): create or reuse an OTCS folder via REST v2."""
        exec_cfg = execution or ExecutionConfig.from_env()

        def _exec() -> NodeOperationResult:
            start = time.monotonic()
            if exec_cfg.dry_run:
                return NodeOperationResult(
                    status="would_create",
                    node_id=None,
                    name=folder_name,
                    parent_id=parent_id,
                    node_type=0,
                    type_name="Folder",
                    dry_run=True,
                    duration_seconds=round(time.monotonic() - start, 3),
                )
            with OtcsSession(connection, exec_cfg, transport=self._transport) as session:
                ticket = session.authenticate_rest()
                res, _ = self._create_folder_in_session(
                    session=session,
                    connection=connection,
                    otcs_ticket=ticket,
                    parent_id=parent_id,
                    folder_name=folder_name,
                    on_exists=on_exists,
                    start_time=start,
                )
                return res

        params_summary = {
            "parent_id": parent_id,
            "folder_name": folder_name,
            "on_exists": on_exists,
            "dry_run": exec_cfg.dry_run,
        }
        return self._run_with_audit(
            connection=connection,
            exec_cfg=exec_cfg,
            operation="Orchestrator.create_folder",
            qualified_fn="otcs_form_gen.engine.orchestrator.TemplateOrchestrator.create_folder",
            target_name=folder_name,
            parent_folder_id=parent_id,
            sanitized_input={"connection": connection, **params_summary, "execution": exec_cfg},
            trace_params=params_summary,
            fn=_exec,
        )

    def copy_node(
        self,
        connection: ConnectionConfig,
        *,
        original_id: str,
        parent_id: str,
        target_name: str | None = None,
        expected_type: int | None = None,
        on_exists: str = "reuse",
        execution: ExecutionConfig | None = None,
    ) -> NodeOperationResult:
        """Standalone operation (00_017): copy an OTCS node (e.g. WebReport) via REST v2."""
        exec_cfg = execution or ExecutionConfig.from_env()
        target = target_name or f"copy_of_{original_id}"

        def _exec() -> NodeOperationResult:
            start = time.monotonic()
            if exec_cfg.dry_run:
                return NodeOperationResult(
                    status="would_copy",
                    node_id=None,
                    name=target_name or "",
                    parent_id=parent_id,
                    node_type=expected_type,
                    original_id=original_id,
                    dry_run=True,
                    duration_seconds=round(time.monotonic() - start, 3),
                )
            with OtcsSession(connection, exec_cfg, transport=self._transport) as session:
                ticket = session.authenticate_rest()
                res, _ = self._copy_node_in_session(
                    session=session,
                    connection=connection,
                    otcs_ticket=ticket,
                    original_id=original_id,
                    parent_id=parent_id,
                    target_name=target_name,
                    expected_type=expected_type,
                    on_exists=on_exists,
                    start_time=start,
                )
                return res

        params_summary = {
            "original_id": original_id,
            "parent_id": parent_id,
            "target_name": target_name,
            "expected_type": expected_type,
            "on_exists": on_exists,
            "dry_run": exec_cfg.dry_run,
        }
        return self._run_with_audit(
            connection=connection,
            exec_cfg=exec_cfg,
            operation="Orchestrator.copy_node",
            qualified_fn="otcs_form_gen.engine.orchestrator.TemplateOrchestrator.copy_node",
            target_name=target,
            parent_folder_id=parent_id,
            sanitized_input={"connection": connection, **params_summary, "execution": exec_cfg},
            trace_params=params_summary,
            fn=_exec,
        )

    def upload_document(
        self,
        connection: ConnectionConfig,
        *,
        parent_id: str,
        filename: str,
        content_text: str,
        content_type: str = "text/plain",
        on_exists: str = "update_version",
        execution: ExecutionConfig | None = None,
    ) -> NodeOperationResult:
        """Standalone operation (00_018): upload a document (type=144) into parent_id via REST v2."""
        exec_cfg = execution or ExecutionConfig.from_env()

        def _exec() -> NodeOperationResult:
            start = time.monotonic()
            if exec_cfg.dry_run:
                return NodeOperationResult(
                    status="would_upload",
                    node_id=None,
                    name=filename,
                    parent_id=parent_id,
                    node_type=144,
                    type_name="Document",
                    dry_run=True,
                    duration_seconds=round(time.monotonic() - start, 3),
                )
            with OtcsSession(connection, exec_cfg, transport=self._transport) as session:
                ticket = session.authenticate_rest()
                res, _ = self._upload_document_in_session(
                    session=session,
                    connection=connection,
                    otcs_ticket=ticket,
                    parent_id=parent_id,
                    filename=filename,
                    content_text=content_text,
                    content_type=content_type,
                    on_exists=on_exists,
                    start_time=start,
                )
                return res

        params_summary = {
            "parent_id": parent_id,
            "filename": filename,
            "content_type": content_type,
            "content_bytes": len(content_text.encode("utf-8")),
            "on_exists": on_exists,
            "dry_run": exec_cfg.dry_run,
        }
        return self._run_with_audit(
            connection=connection,
            exec_cfg=exec_cfg,
            operation="Orchestrator.upload_document",
            qualified_fn="otcs_form_gen.engine.orchestrator.TemplateOrchestrator.upload_document",
            target_name=filename,
            parent_folder_id=parent_id,
            sanitized_input={"connection": connection, **params_summary, "execution": exec_cfg},
            trace_params=params_summary,
            fn=_exec,
        )

    def validate_node_names(
        self,
        connection: ConnectionConfig,
        *,
        parent_id: str,
        names: list[str],
        execution: ExecutionConfig | None = None,
    ) -> list[dict[str, str]]:
        """Standalone operation (10): check whether names exist under parent_id via POST /api/v1/validation/nodes/names."""
        exec_cfg = execution or ExecutionConfig.from_env()
        target = ", ".join(names)

        def _exec() -> list[dict[str, str]]:
            with OtcsSession(connection, exec_cfg, transport=self._transport) as session:
                ticket = session.authenticate_rest()
                matches, _ = self._validate_node_names_in_session(
                    session=session,
                    connection=connection,
                    otcs_ticket=ticket,
                    parent_id=parent_id,
                    names=names,
                )
                return matches

        params_summary = {"parent_id": parent_id, "names": list(names)}
        return self._run_with_audit(
            connection=connection,
            exec_cfg=exec_cfg,
            operation="Orchestrator.validate_node_names",
            qualified_fn="otcs_form_gen.engine.orchestrator.TemplateOrchestrator.validate_node_names",
            target_name=target,
            parent_folder_id=parent_id,
            sanitized_input={"connection": connection, **params_summary, "execution": exec_cfg},
            trace_params=params_summary,
            fn=_exec,
        )

    def validate_table_name(
        self,
        connection: ConnectionConfig,
        *,
        verify_webreport_id: str,
        sql_table_name: str,
        execution: ExecutionConfig | None = None,
    ) -> bool:
        """Standalone operation (10.2): check whether sql_table_name already exists via WebReport /output."""
        exec_cfg = execution or ExecutionConfig.from_env()

        def _exec() -> bool:
            with OtcsSession(connection, exec_cfg, transport=self._transport) as session:
                ticket = session.authenticate_rest()
                present, _ = self._validate_table_name_in_session(
                    session=session,
                    connection=connection,
                    otcs_ticket=ticket,
                    verify_webreport_id=verify_webreport_id,
                    sql_table_name=sql_table_name,
                )
                return present

        params_summary = {
            "verify_webreport_id": verify_webreport_id,
            "sql_table_name": sql_table_name,
        }
        return self._run_with_audit(
            connection=connection,
            exec_cfg=exec_cfg,
            operation="Orchestrator.validate_table_name",
            qualified_fn="otcs_form_gen.engine.orchestrator.TemplateOrchestrator.validate_table_name",
            target_name=sql_table_name,
            sanitized_input={"connection": connection, **params_summary, "execution": exec_cfg},
            trace_params=params_summary,
            fn=_exec,
        )
