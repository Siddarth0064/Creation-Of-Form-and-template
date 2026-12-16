"""End-to-end orchestration engine for dynamic OTCS Form Template & field creation."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import time
from typing import Any
from urllib.parse import quote

import httpx

from otcs_form_gen.client.exceptions import (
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
    ParamConfig,
    SetConfig,
)
from otcs_form_gen.fields import FieldRegistry
from otcs_form_gen.parsers import (
    BrowsePageData,
    BrowseRow,
    CreateTemplateDefaults,
    ParsedPainterForm,
    VerifyTableResponse,
    extract_secure_request_token,
    find_template_row,
    parse_browse_page,
    parse_create_attr_form,
    parse_create_template_form,
    parse_html,
    parse_painter_form,
    parse_publish_table_response,
    parse_verify_table_response,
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

    def to_dict(self) -> dict[str, object]:
        """Convert table operation result into a JSON-serializable dictionary."""
        return asdict(self)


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

    def run(self, param: ParamConfig) -> ExecutionResult:
        """Run pre-flight checks and execute dynamic Form Template & field creation/sync."""
        start = time.monotonic()
        pre_flight_validate(param)

        with OtcsSession(
            param.connection,
            param.execution,
            transport=self._transport,
        ) as session:
            # Steps 1 & 2: OTDS Auth + ll.GetRequestToken
            latest_token = session.authenticate()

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
                    return ExecutionResult(
                        status="would_skip" if param.execution.dry_run else "skipped",
                        template_name=param.template.name,
                        parent_folder_id=param.template.parent_folder_id,
                        template_obj_id=existing_row.data_id,
                        template_ver_num=existing_row.version_num,
                        dry_run=param.execution.dry_run,
                        duration_seconds=round(time.monotonic() - start, 3),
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
                    return ExecutionResult(
                        status=(
                            "would_reuse" if comparison["new_fields_present"] else "up_to_date"
                        ),
                        template_name=param.template.name,
                        parent_folder_id=param.template.parent_folder_id,
                        template_obj_id=obj_id,
                        template_ver_num=ver_num,
                        dry_run=True,
                        duration_seconds=round(time.monotonic() - start, 3),
                        attributes=diff_items,
                        existing_template_fields=existing_structure,
                        comparison=comparison,
                    )

                # If no new fields or sets are needed, skip field creation completely
                if not comparison["new_fields_present"]:
                    return ExecutionResult(
                        status="up_to_date",
                        template_name=param.template.name,
                        parent_folder_id=param.template.parent_folder_id,
                        template_obj_id=obj_id,
                        template_ver_num=ver_num,
                        verified=True,
                        duration_seconds=round(time.monotonic() - start, 3),
                        attributes=diff_items,
                        existing_template_fields=existing_structure,
                        comparison=comparison,
                    )

                template_status = "reused"
            else:
                if param.execution.dry_run:
                    return ExecutionResult(
                        status="would_create",
                        template_name=param.template.name,
                        parent_folder_id=param.template.parent_folder_id,
                        dry_run=True,
                        duration_seconds=round(time.monotonic() - start, 3),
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
            if param.execution.verify_after_commit and param.iter_root_items():
                verified = self._verify_template(session, param, obj_id, attr_results)

            return ExecutionResult(
                status=template_status,
                template_name=param.template.name,
                parent_folder_id=param.template.parent_folder_id,
                template_obj_id=obj_id,
                template_ver_num=ver_num,
                verified=verified,
                duration_seconds=round(time.monotonic() - start, 3),
                attributes=attr_results,
                existing_template_fields=existing_structure,
                comparison=comparison,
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
        ) -> None:
            for item in node_items:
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

                    matched_existing.append(
                        {
                            "name": item.name,
                            "type": item.type,
                            "parent_id": parent_id,
                            "attr_id": existing_attr.attr_id,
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
                        )
                    )
                    if isinstance(item, SetConfig) and item.fields and assigned_pid:
                        _walk(item.fields, assigned_pid, inside_new_set=False)
                else:
                    missing_to_create.append(
                        {
                            "name": item.name,
                            "type": item.type,
                            "parent_id": parent_id,
                        }
                    )
                    planned_items.append(
                        AttributeExecutionItem(
                            name=item.name,
                            type_key=item.type,
                            attr_type_code=handler.attr_type_code,
                            parent_id=parent_id,
                            status="would_create" if dry_run else "pending",
                        )
                    )
                    if isinstance(item, SetConfig) and item.fields:
                        _walk(
                            item.fields,
                            f"<new_set:{item.name}>",
                            inside_new_set=True,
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

    def _find_template_in_folder(
        self,
        session: OtcsSession,
        folder_id: str,
        template_name: str,
        *,
        step_name: str,
    ) -> tuple[BrowseRow | None, str | None]:
        first_page = self._browse_folder_page(session, folder_id, step_name=step_name)
        latest_token = first_page.secure_request_token
        row = find_template_row(first_page.rows, template_name)
        if row is not None or first_page.total_pages <= 1:
            return row, latest_token

        for page_num in range(2, first_page.total_pages + 1):
            next_page = self._browse_folder_page(
                session,
                folder_id,
                page=page_num,
                step_name=f"{step_name}_page_{page_num}",
            )
            latest_token = next_page.secure_request_token or latest_token
            row = find_template_row(next_page.rows, template_name)
            if row is not None:
                return row, latest_token
        return None, latest_token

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

        for item in items:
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
                results.append(
                    AttributeExecutionItem(
                        name=item.name,
                        type_key=item.type,
                        attr_type_code=handler.attr_type_code,
                        parent_id=attr_parent_id,
                        status="skipped_existing",
                        assigned_set_parent_id=assigned_set_pid,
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
            if not painter.has_attribute(item.name, parent_id=attr_parent_id):
                raise OtcsServerError(
                    f"Attribute '{item.name}' was not present in PainterForm after attrcreate2.",
                    step=f"x2_add_{item.name}",
                )

            assigned_set_pid = None
            if isinstance(item, SetConfig):
                assigned_set_pid = painter.resolve_set_parent_id(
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
                )

        return latest_token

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
        start = time.monotonic()
        exec_cfg = execution or ExecutionConfig()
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

            # Step 3: Publish Template (CreateTable2, SQLTableCreate=1)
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

            # Step 4: Verify Template Schema (CreateTable2, SQLTableCreate=3)
            if verify:
                verify_res = self._execute_verify_table(
                    session=session,
                    connection=connection,
                    obj_id=obj_id,
                    parent_folder_id=parent_folder_id,
                    sql_table_name=sql_table_name,
                    secure_request_token=latest_token,
                )
                status = (
                    "published_and_verified"
                    if verify_res.verified
                    else "publish_verification_failed"
                )
                return TableOperationResult(
                    status=status,
                    template_obj_id=obj_id,
                    template_name=resolved_name,
                    parent_folder_id=parent_folder_id,
                    sql_table_name=sql_table_name,
                    published=True,
                    verified=verify_res.verified,
                    verify_status=verify_res.status_heading,
                    verify_message=verify_res.message,
                    duration_seconds=round(time.monotonic() - start, 3),
                )

            return TableOperationResult(
                status="published",
                template_obj_id=obj_id,
                template_name=resolved_name,
                parent_folder_id=parent_folder_id,
                sql_table_name=sql_table_name,
                published=True,
                verified=False,
                verify_status=publish_res.status_heading,
                verify_message=publish_res.message,
                duration_seconds=round(time.monotonic() - start, 3),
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
        start = time.monotonic()
        exec_cfg = execution or ExecutionConfig()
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
