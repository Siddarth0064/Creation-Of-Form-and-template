"""End-to-end mocked transport tests verifying the full token & CacheID lifecycle."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, quote

import httpx

from otcs_form_gen.api.schemas import TemplateFormCreateV2Request
from otcs_form_gen.client.exceptions import (
    AuthError,
    ConfigValidationError,
    TemplateExistsError,
    TemplateNotFoundError,
)
from otcs_form_gen.config import ConnectionConfig, ExecutionConfig, load_param_dict
from otcs_form_gen.engine import TemplateOrchestrator

ROOT_DIR = Path(__file__).resolve().parent.parent


def _extract_response_html(filename: str) -> str:
    raw = (ROOT_DIR / filename).read_text(encoding="utf-8", errors="replace")
    return raw.split("Response:", 1)[1].strip()


def _parse_multipart_parts(request: httpx.Request) -> tuple[dict[str, str], dict[str, str]]:
    """Decode multipart/form-data field values and optional filenames from an httpx Request."""
    content_type = request.headers.get("content-type", "")
    boundary = content_type.split("boundary=")[-1].strip().strip('"')
    raw_body = request.content.decode("utf-8", errors="replace")
    fields: dict[str, str] = {}
    filenames: dict[str, str] = {}
    for part in raw_body.split(f"--{boundary}"):
        if 'name="' not in part:
            continue
        header_block, _, value_block = part.partition("\r\n\r\n")
        name = header_block.split('name="', 1)[1].split('"', 1)[0]
        fields[name] = value_block.rstrip("\r\n")
        m_fn = re.search(r'filename="([^"]*)"', header_block)
        if m_fn:
            filenames[name] = m_fn.group(1)
    return fields, filenames


def _parse_multipart_fields(request: httpx.Request) -> dict[str, str]:
    """Decode multipart/form-data fields from an httpx Request."""
    fields, _ = _parse_multipart_parts(request)
    return fields


class MockOtcsServer:
    """Stateful fake OTDS + OTCS server enforcing strict token & CacheID chaining."""

    def __init__(
        self,
        *,
        pre_existing_template: bool = False,
        published_tables: dict[str, str] | None = None,
        existing_sql_tables: set[str] | list[str] | None = None,
    ) -> None:
        self.calls: list[dict[str, object]] = []
        self.expected_ticket = "*OTDSSSO*MOCK_TICKET_1"
        self.expected_rest_ticket = "OTCS_REST_TICKET_001"
        self.valid_token = "TOKEN_001"
        self.token_seq = 1
        self.cache_seq = 1000
        self.next_attr_id = 3
        self.created_template_id: str | None = "12155" if pre_existing_template else None
        self.template_name: str | None = "Sample_Generated_Template" if pre_existing_template else None
        self.committed_attrs: list[dict[str, str]] = (
            [{"id": "3", "name": "EmployeeName", "parent": "1"}] if pre_existing_template else []
        )
        self.uncommitted_caches: dict[str, list[dict[str, str]]] = {}
        self.published_tables: dict[str, str] = dict(published_tables or {})
        self.existing_sql_tables: set[str] = set(existing_sql_tables or ())
        self.fail_next_verify: bool = False
        self.next_webreport_id = 11569
        self.next_form_id = 13553
        self.webreports: dict[str, list[dict[str, str]]] = {}
        self.forms: list[dict[str, str]] = []
        self.webreport_versions: dict[str, list[dict[str, str]]] = {
            "13753": [{"filename": "initial.html", "content": "v1..v5"}] * 5,
            "11569": [],
        }
        # Stateful dynamic OTCS Form records for Form CRUD tests (14681=no Set, 15054=with Set, 15999=empty)
        self.form_records: dict[str, list[dict[str, object]]] = {
            "14681": [
                {
                    "seq": 1,
                    "fields": {
                        "document_number": "DOC-001",
                        "form_template_id": 14990,
                        "fields": "Initial fields",
                        "is_active": True,
                        "created_by": {"id": "1000", "name": "Admin"},
                        "created_on": "2026-12-17T08:00:00",
                    },
                    "sets": {},
                },
                {
                    "seq": 2,
                    "fields": {
                        "document_number": "222",
                        "form_template_id": 222,
                        "fields": "2",
                        "is_active": True,
                        "created_by": {"id": "1000", "name": "Admin"},
                        "created_on": "2026-12-17T08:00:00",
                    },
                    "sets": {},
                },
            ],
            "15054": [
                {
                    "seq": 1,
                    "fields": {
                        "ojt": "OJT-001",
                        "ojt_title": "Initial Training",
                    },
                    "sets": {
                        "logbook_entries": [
                            {
                                "ojt_revision": "Rev 1",
                                "trainee_employee_no": "0085",
                                "date_of_completed_training": "2026-12-23",
                                "qa_review_initials_date": {"id": "1000", "name": "Admin"},
                            },
                            {
                                "ojt_revision": "Rev 2",
                                "trainee_employee_no": "0086",
                                "date_of_completed_training": "2026-12-24",
                                "qa_review_initials_date": None,
                            },
                        ]
                    },
                }
            ],
            "15999": [],
            "15210": [],
            "16616": [],
        }
        self.next_v2_node_id = 16106
        self.fail_next_v2_with_401: bool = False
        self.v2_nodes: dict[str, dict[str, object]] = {
            "10707": {
                "id": 10707,
                "name": "Generate Dashboard WR",
                "parent_id": 11391,
                "type": 30303,
                "type_name": "WebReport",
            }
        }
        self.v2_versions: dict[str, list[dict[str, str]]] = {}

    def _next_token(self) -> str:
        self.token_seq += 1
        self.valid_token = f"TOKEN_{self.token_seq:03d}"
        return self.valid_token

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/otdsws/rest/authentication/credentials"):
            body = json.loads(request.content.decode("utf-8"))
            self.calls.append({"step": "otds_auth", "user": body["userName"]})
            return httpx.Response(
                200,
                json={"ticket": self.expected_ticket, "failureReason": None, "continuation": False},
            )

        if path.endswith("/api/v1/auth"):
            fields, _ = _parse_multipart_parts(request)
            username = fields.get("username", "")
            password = fields.get("password", "")
            self.calls.append({"step": "POST:rest_auth", "username": username})
            if not username or password == "wrong_password":
                return httpx.Response(401, json={"error": "Invalid username/password specified."})
            return httpx.Response(200, json={"ticket": self.expected_rest_ticket})

        if path.endswith("/api/v1/validation/nodes/names") and request.method == "POST":
            assert request.headers.get("otdsticket") is None, "otdsTicket must not leak on REST v1 calls"
            ticket_hdr = request.headers.get("OTCSTicket") or ""
            form_data = parse_qs(request.content.decode("utf-8"))
            body_raw = (form_data.get("body") or ["{}"])[0]
            body_obj = json.loads(body_raw)
            parent_id = str(body_obj.get("parent_id", "")).strip()
            names = [str(x).strip() for x in body_obj.get("names", [])]
            self.calls.append(
                {
                    "step": "POST:v1_validate_node_names",
                    "otcsticket": ticket_hdr,
                    "parent_id": parent_id,
                    "names": names,
                }
            )
            if self.fail_next_v2_with_401:
                self.fail_next_v2_with_401 = False
                return httpx.Response(401, json={"error": "REST ticket expired."})
            if ticket_hdr != self.expected_rest_ticket:
                return httpx.Response(401, json={"error": "Authentication required."})
            matched_nodes = [
                {
                    "name": str(node["name"]),
                    "id": int(node["id"]) if str(node["id"]).isdigit() else node["id"],
                }
                for node in self.v2_nodes.values()
                if str(node["parent_id"]) == parent_id and str(node["name"]).strip() in names
            ]
            return httpx.Response(200, json={"results": matched_nodes})

        m_v1_out = re.match(r".*/api/v1/nodes/([^/]+)/output$", path)
        if m_v1_out and request.method == "POST":
            assert request.headers.get("otdsticket") is None, "otdsTicket must not leak on REST v1 calls"
            wr_id = m_v1_out.group(1)
            ticket_hdr = request.headers.get("OTCSTicket") or ""
            form_data = parse_qs(request.content.decode("utf-8"))
            tbl_name = (form_data.get("tableName") or [""])[0].strip()
            self.calls.append(
                {
                    "step": "POST:v1_verify_table_name",
                    "webreport_id": wr_id,
                    "otcsticket": ticket_hdr,
                    "table_name": tbl_name,
                }
            )
            if self.fail_next_v2_with_401:
                self.fail_next_v2_with_401 = False
                return httpx.Response(401, json={"error": "REST ticket expired."})
            if ticket_hdr != self.expected_rest_ticket:
                return httpx.Response(401, json={"error": "Authentication required."})
            all_existing = self.existing_sql_tables | set(self.published_tables.values())
            is_present = tbl_name in all_existing
            return httpx.Response(
                200,
                json={
                    "data": json.dumps(
                        [{"istablepresent": is_present, "_SOURCEROWNUM": 1, "_ORIGROWNUM": None}]
                    )
                },
            )

        m_ver = re.match(r".*/api/v1/nodes/([^/]+)/versions$", path)
        if m_ver and request.method == "POST":
            wr_id = m_ver.group(1)
            ticket_hdr = request.headers.get("OTCSTicket") or ""
            fields, filenames = _parse_multipart_parts(request)
            self.calls.append(
                {
                    "step": "POST:add_webreport_version",
                    "webreport_id": wr_id,
                    "otcsticket": ticket_hdr,
                    "filename": filenames.get("file"),
                    "file_content": fields.get("file"),
                }
            )
            if ticket_hdr != self.expected_rest_ticket:
                return httpx.Response(401, json={"error": "Authentication required."})
            if wr_id in self.v2_versions:
                if "file" not in fields:
                    return httpx.Response(400, json={"error": "Missing file upload."})
                versions = self.v2_versions[wr_id]
                versions.append({"filename": filenames.get("file", ""), "content": fields["file"]})
                self.v2_nodes[wr_id]["content"] = fields["file"]
                new_ver = len(versions)
                return httpx.Response(
                    200,
                    json={
                        "id": int(wr_id) if wr_id.isdigit() else wr_id,
                        "version_number": new_ver,
                    },
                )
            if wr_id not in self.webreport_versions:
                return httpx.Response(404, json={"error": "Requested object could not be found."})
            if "file" not in fields:
                return httpx.Response(400, json={"error": "Missing file upload."})
            versions = self.webreport_versions[wr_id]
            versions.append({"filename": filenames.get("file", ""), "content": fields["file"]})
            new_ver = len(versions)
            return httpx.Response(
                200,
                json={
                    "id": int(wr_id) if wr_id.isdigit() else wr_id,
                    "version_number": new_ver,
                },
            )

        if path.endswith("/api/v2/nodes") and request.method == "POST":
            assert request.headers.get("otdsticket") is None, "otdsTicket must not leak on REST v2 calls"
            ticket_hdr = request.headers.get("OTCSTicket") or ""
            fields, filenames = _parse_multipart_parts(request)
            self.calls.append(
                {
                    "step": "POST:v2_nodes",
                    "otcsticket": ticket_hdr,
                    "fields": {k: v for k, v in fields.items() if k != "file"},
                    "filenames": filenames,
                    "has_file": "file" in fields,
                }
            )
            if self.fail_next_v2_with_401:
                self.fail_next_v2_with_401 = False
                return httpx.Response(401, json={"error": "REST ticket expired."})
            if ticket_hdr != self.expected_rest_ticket:
                return httpx.Response(401, json={"error": "Authentication required."})

            parent_id_str = str(fields.get("parent_id", "")).strip()
            parent_int = int(parent_id_str) if parent_id_str.isdigit() else parent_id_str

            if "original_id" in fields:
                orig_id = str(fields["original_id"]).strip()
                orig = self.v2_nodes.get(orig_id)
                if not orig:
                    return httpx.Response(404, json={"error": "Source node not found."})
                target_name = str(fields.get("name") or orig["name"]).strip()
                dup = next(
                    (
                        n
                        for n in self.v2_nodes.values()
                        if str(n["parent_id"]) == parent_id_str and str(n["name"]) == target_name
                    ),
                    None,
                )
                if dup:
                    return httpx.Response(
                        400,
                        json={"error": f"An item with the name '{target_name}' already exists."},
                    )
                nid = str(self.next_v2_node_id)
                self.next_v2_node_id += 1
                props = {
                    "id": int(nid),
                    "name": target_name,
                    "parent_id": parent_int,
                    "type": orig["type"],
                    "type_name": orig["type_name"],
                }
                self.v2_nodes[nid] = props
                return httpx.Response(200, json={"results": {"data": {"properties": props}}})

            node_type_str = str(fields.get("type", "")).strip()
            target_name = str(fields.get("name", "")).strip()
            dup = next(
                (
                    n
                    for n in self.v2_nodes.values()
                    if str(n["parent_id"]) == parent_id_str and str(n["name"]) == target_name
                ),
                None,
            )
            if dup:
                return httpx.Response(
                    400,
                    json={"error": f"An item with the name '{target_name}' already exists."},
                )

            nid = str(self.next_v2_node_id)
            self.next_v2_node_id += 1
            if node_type_str == "0":
                props = {
                    "id": int(nid),
                    "name": target_name,
                    "parent_id": parent_int,
                    "type": 0,
                    "type_name": "Folder",
                }
                self.v2_nodes[nid] = props
                return httpx.Response(200, json={"results": {"data": {"properties": props}}})

            if node_type_str == "144":
                content_str = fields.get("file", "")
                props = {
                    "id": int(nid),
                    "name": target_name,
                    "parent_id": parent_int,
                    "type": 144,
                    "type_name": "Document",
                    "mime_type": "text/plain",
                    "size": len(content_str.encode("utf-8")),
                    "content": content_str,
                }
                self.v2_nodes[nid] = props
                self.v2_versions[nid] = [{"filename": filenames.get("file", target_name), "content": content_str}]
                return httpx.Response(
                    200,
                    json={
                        "results": {
                            "data": {
                                "properties": {
                                    k: v for k, v in props.items() if k != "content"
                                }
                            }
                        }
                    },
                )

            return httpx.Response(400, json={"error": f"Unsupported type {node_type_str}"})

        m_v2_children = re.match(r".*/api/v2/nodes/([^/]+)/nodes$", path)
        if m_v2_children and request.method == "GET":
            assert request.headers.get("otdsticket") is None, "otdsTicket must not leak on REST v2 calls"
            ticket_hdr = request.headers.get("OTCSTicket") or ""
            if ticket_hdr != self.expected_rest_ticket:
                return httpx.Response(401, json={"error": "Authentication required."})
            pid = m_v2_children.group(1)
            q = dict(request.url.params)
            where_name = q.get("where_name")
            where_type = q.get("where_type")
            matched = []
            for node in self.v2_nodes.values():
                if str(node["parent_id"]) != pid:
                    continue
                if where_name and str(node["name"]) != where_name:
                    continue
                if where_type and str(node["type"]) != where_type:
                    continue
                matched.append(
                    {"data": {"properties": {k: v for k, v in node.items() if k != "content"}}}
                )
            self.calls.append({"step": "GET:v2_node_children", "parent_id": pid, "params": q})
            return httpx.Response(200, json={"results": matched})

        m_v2_node = re.match(r".*/api/v2/nodes/([^/]+)$", path)
        if m_v2_node and request.method == "GET":
            assert request.headers.get("otdsticket") is None, "otdsTicket must not leak on REST v2 calls"
            ticket_hdr = request.headers.get("OTCSTicket") or ""
            if ticket_hdr != self.expected_rest_ticket:
                return httpx.Response(401, json={"error": "Authentication required."})
            nid = m_v2_node.group(1)
            node = self.v2_nodes.get(nid)
            self.calls.append({"step": "GET:v2_node", "node_id": nid})
            if not node:
                return httpx.Response(404, json={"error": "Node not found."})
            return httpx.Response(
                200,
                json={"results": {"data": {"properties": {k: v for k, v in node.items() if k != "content"}}}},
            )

        if request.method == "GET":
            params = dict(request.url.params)
            action = params.get("objAction", "")
            self.calls.append({"step": f"GET:{action}", "params": params})

            if action == "browse":
                browse_target = (params.get("objId") or params.get("objid") or "").strip()
                if browse_target in self.form_records:
                    return httpx.Response(
                        200,
                        text=(
                            "<html><head><title>Error</title></head><body>"
                            "<div class='errorMessage'>Error: Error processing request. "
                            "[WEBLL_ERRMSG.?InvalidActionSpecified?]</div></body></html>"
                        ),
                    )
                rows = []
                if self.created_template_id and self.template_name:
                    rows.append(
                        {
                            "dataId": self.created_template_id,
                            "name": self.template_name,
                            "type": "230",
                            "typeName": "Form Template",
                            "versionNum": "0",
                            "dateReal": "20261215090000",
                            "link": f"/otcs/cs.exe?func=ll&objId={self.created_template_id}&objAction=editformtemplate",
                        }
                    )
                for form_entry in self.forms:
                    rows.append(dict(form_entry))
                tok = self._next_token()
                payload_json = json.dumps(
                    {
                        "currentPageNum": 0,
                        "totalPages": 1,
                        "totalCount": len(rows),
                        "myRows": rows,
                    }
                )
                html = (
                    f"<html><body>"
                    f"<form name='BrowseViewFrm'>"
                    f"<input type='hidden' name='name' value='Form And Template Creation PlayZone'>"
                    f"<input type='hidden' name='secureRequestToken' value='{tok}'>"
                    f"</form>"
                    f"<script>DataStringToVariables( '{payload_json}' );</script>"
                    f"</body></html>"
                )
                return httpx.Response(200, text=html)

            if action == "create":
                tok = self._next_token()
                obj_type = params.get("objType", "230")
                parent_id = params.get("parentId", params.get("objid", ""))
                if obj_type == "30303":
                    html = (
                        f"<html><body><form name='CreateForm' action='/otcs/cs.exe' method='post'>"
                        f"<input type='hidden' name='func' value='ll'>"
                        f"<input type='hidden' name='objType' value='30303'>"
                        f"<input type='hidden' name='objAction' value='create2'>"
                        f"<input type='hidden' name='parentId' value='{parent_id}'>"
                        f"<input type='hidden' name='CTT_ID' value='{parent_id}'>"
                        f"<input type='hidden' name='CTT_Path' value='{self.template_name or ''}'>"
                        f"<input type='hidden' name='CTT_PathSaved' value='{self.template_name or ''}'>"
                        f"<input type='hidden' name='secureRequestToken' value='{tok}'>"
                        f"<select name='reportviewList'>"
                        f"<option value='BlankReport' selected>Blank WebReport</option>"
                        f"</select>"
                        f"</form></body></html>"
                    )
                else:
                    html = (
                        f"<html><body><form name='CreateForm' action='/otcs/cs.exe' method='post'>"
                        f"<input type='hidden' name='func' value='ll'>"
                        f"<input type='hidden' name='objType' value='230'>"
                        f"<input type='hidden' name='objAction' value='create2'>"
                        f"<input type='hidden' name='CTT_ID' value='{parent_id}'>"
                        f"<input type='hidden' name='CTT_Path' value='Dynamic PlayZone'>"
                        f"<input type='hidden' name='CTT_PathSaved' value='Dynamic PlayZone'>"
                        f"<input type='hidden' name='templatetype' value='Standard'>"
                        f"<input type='hidden' name='secureRequestToken' value='{tok}'>"
                        f"</form></body></html>"
                    )
                return httpx.Response(200, text=html)

            if action == "listviews":
                obj_id = params.get("objid", self.created_template_id or "12155")
                return httpx.Response(
                    200,
                    text=self._render_listviews_html(obj_id, tok=self._next_token()),
                )

            if action == "functionsmenu2":
                obj_id = params.get("objid", self.created_template_id or "12155")
                tpl_name = self.template_name or "Sample_Generated_Template"
                aft_path = f"Enterprise:Form And Template Creation PlayZone:{tpl_name}"
                encoded_url = quote(
                    f"/otcs/cs.exe?func=ll&objType=223&ObjAction=create&AFT_ID={obj_id}"
                    f"&AFT_PATH={quote(aft_path, safe='')}&parentid=11391",
                    safe="",
                )
                return httpx.Response(
                    200,
                    text=(
                        f"<html><body><span id='functionMenu{obj_id}'>"
                        f"<div onclick=\"popup_callback( '{encoded_url}', '' );return false;\">"
                        f"<a id='menuItem_Make Form_{obj_id}' href='#'>Make Form</a></div>"
                        f"</span></body></html>"
                    ),
                )

            if action == "editformtemplate":
                return httpx.Response(200, text=self._render_painter_html(self.committed_attrs, cache_id="900"))

            if action == "EditForm":
                form_id = params.get("objid", "")
                if form_id not in self.form_records:
                    return httpx.Response(
                        200,
                        text="<html><head><title>Content Server Error</title></head><body><div class='errorMessage'>Form not found.</div></body></html>",
                    )
                seq_raw = params.get("LL_seq")
                seq_num = int(seq_raw) if seq_raw and seq_raw.isdigit() else None
                return httpx.Response(
                    200,
                    text=self._render_mock_edit_form(
                        form_id, seq_num=seq_num, next_url=params.get("nexturl")
                    ),
                )

            if action == "ListData":
                form_id = params.get("objid", "")
                if form_id not in self.form_records:
                    return httpx.Response(
                        200,
                        text="<html><head><title>Content Server Error</title></head><body><div class='errorMessage'>Form not found.</div></body></html>",
                    )
                return httpx.Response(200, text=self._render_mock_list_data(form_id))

        # POST requests to cs.exe
        fields = _parse_multipart_fields(request)
        func = fields.get("func")
        if func == "ll.GetRequestToken":
            assert request.headers.get("otdsticket") == self.expected_ticket
            tok = self._next_token()
            self.calls.append({"step": "GetRequestToken", "token": tok})
            return httpx.Response(
                200,
                json={"errMsg": "", "ok": True, "token": tok},
                headers={"Set-Cookie": "LLCookie=mockcookie123; Path=/"},
            )

        action = fields.get("objAction", "")
        self.calls.append({"step": f"POST:{action}", "fields": dict(fields)})

        # Enforce strict latest-token validation on every POST mutation!
        sent_token = fields.get("secureRequestToken")
        if sent_token != self.valid_token:
            return httpx.Response(
                403,
                text=f"<html><title>Token Error</title><body>Expected {self.valid_token}, got {sent_token}</body></html>",
            )

        if action == "create" and fields.get("objType") == "223":
            aft_id = fields["AFT_ID"]
            tok = self._next_token()
            view_opts = "".join(
                f"<option value='{v['name']}'>{v['name']}</option>"
                for v in self.webreports.get(aft_id, [])
            )
            html = (
                f"<html><head><title>Add: Form</title></head><body>"
                f"<form name='CreateForm' action='/otcs/cs.exe' method='post'>"
                f"<input type='hidden' name='func' value='ll'>"
                f"<input type='hidden' name='objType' value='223'>"
                f"<input type='hidden' name='objAction' value='create2'>"
                f"<input type='hidden' name='parentId' value='{aft_id}'>"
                f"<input type='hidden' name='secureRequestToken' value='{tok}'>"
                f"<input type='hidden' name='AFT_ID' value='{aft_id}'>"
                f"<input type='hidden' name='LL_StorageMech' value='{fields.get('LL_StorageMech', '0')}'>"
                f"<input type='hidden' name='LL_SubmitMech' value='{fields.get('LL_SubmitMech', '1')}'>"
                f"<input type='hidden' name='LL_RetainMechs' value='An unknown feature was specified'>"
                f"<select name='LL_FormView'><option value='?' selected>&lt;None&gt;</option>{view_opts}</select>"
                f"</form></body></html>"
            )
            return httpx.Response(200, text=html)

        if action == "create2":
            obj_type = fields.get("objType", "230")
            if obj_type == "30303":
                tpl_id = fields["parentId"]
                wr_id = str(self.next_webreport_id)
                self.next_webreport_id += 1
                self.webreports.setdefault(tpl_id, []).append(
                    {"obj_id": wr_id, "name": fields["name"]}
                )
                return httpx.Response(
                    200,
                    text=self._render_listviews_html(tpl_id, tok=self._next_token()),
                )

            if obj_type == "223":
                fid = str(self.next_form_id)
                self.next_form_id += 1
                self.forms.append(
                    {
                        "dataId": fid,
                        "name": fields["name"],
                        "type": "223",
                        "typeName": "Form",
                        "versionNum": "0",
                        "dateReal": "20261216090000",
                        "link": f"/otcs/cs.exe?func=ll&objId={fid}&objAction=EditForm",
                    }
                )
                rows = []
                if self.created_template_id and self.template_name:
                    rows.append(
                        {
                            "dataId": self.created_template_id,
                            "name": self.template_name,
                            "type": "230",
                            "typeName": "Form Template",
                            "versionNum": "0",
                            "dateReal": "20261215090000",
                            "link": f"/otcs/cs.exe?func=ll&objId={self.created_template_id}&objAction=editformtemplate",
                        }
                    )
                rows.extend(self.forms)
                tok = self._next_token()
                payload_json = json.dumps(
                    {"currentPageNum": 0, "totalPages": 1, "totalCount": len(rows), "myRows": rows}
                )
                return httpx.Response(
                    200,
                    text=(
                        f"<html><body><form name='BrowseViewFrm'>"
                        f"<input type='hidden' name='name' value='Form And Template Creation PlayZone'>"
                        f"<input type='hidden' name='secureRequestToken' value='{tok}'>"
                        f"</form><script>DataStringToVariables( '{payload_json}' );</script></body></html>"
                    ),
                )

            self.created_template_id = "12155"
            self.template_name = fields["name"]
            tok = self._next_token()
            return httpx.Response(
                200,
                text=f"<html><body><form name='BrowseViewFrm'><input type='hidden' name='secureRequestToken' value='{tok}'></form></body></html>",
            )

        if action == "AttrCreate":
            self.cache_seq += 1
            cid = str(self.cache_seq)
            self.uncommitted_caches[cid] = list(self.committed_attrs)
            attr_type = fields["AttrType"]
            parent_id = fields["AttrParentID"]
            tok = self._next_token()
            return httpx.Response(
                200,
                text=self._render_attr_create_html(
                    attr_type=attr_type,
                    parent_id=parent_id,
                    cache_id=cid,
                    token=tok,
                ),
            )

        if action == "attrcreate2":
            cid = fields["CacheID"]
            assert cid in self.uncommitted_caches, f"Unknown CacheID {cid}"
            attr_id = str(self.next_attr_id)
            self.next_attr_id += 1
            self.uncommitted_caches[cid].append(
                {
                    "id": attr_id,
                    "name": fields["AttrDisplayName"],
                    "parent": fields["AttrParentId"],
                    "type": fields["AttrType"],
                }
            )
            return httpx.Response(
                200,
                text=self._render_painter_html(self.uncommitted_caches[cid], cache_id=cid),
            )

        if action == "EditTemplate2":
            cid = fields["CacheID"]
            assert cid in self.uncommitted_caches, f"Unknown CacheID {cid}"
            self.committed_attrs = list(self.uncommitted_caches[cid])
            tok = self._next_token()
            return httpx.Response(
                200,
                text=(
                    f"<html><body><form name='BrowseViewFrm'>"
                    f"<input type='hidden' name='secureRequestToken' value='{tok}'>"
                    f"</form></body></html>"
                ),
            )

        if action == "CreateTable2":
            obj_id = fields["objID"]
            table_name = fields["SQLTableName"]
            sql_create = fields.get("SQLTableCreate", "")
            tok = self._next_token()

            if sql_create == "1":
                self.published_tables[obj_id] = table_name
                return httpx.Response(
                    200,
                    text=(
                        f"<html><body><form name='BrowseViewFrm'>"
                        f"<input type='hidden' name='secureRequestToken' value='{tok}'>"
                        f"</form></body></html>"
                    ),
                )

            if sql_create == "3":
                is_match = (
                    not self.fail_next_verify
                    and self.published_tables.get(obj_id) == table_name
                )
                self.fail_next_verify = False
                heading = "Verify Successful" if is_match else "Verify Failed"
                message = (
                    f"The schema(s) for table(s) named {table_name}(*) are compatible with this template."
                    if is_match
                    else f"The schema(s) for table(s) named {table_name}(*) does not exist or is incompatible."
                )
                return httpx.Response(
                    200,
                    text=(
                        f"<html><head><title>Manage Relational Tables for Sample</title></head>"
                        f"<body><form name='CreateTableForm'>"
                        f"<input type='hidden' name='secureRequestToken' value='{tok}'>"
                        f"<table><tr><td class='important'>{heading}</td></tr>"
                        f"<tr><td class='explanatoryText'>{message}</td></tr></table>"
                        f"</form></body></html>"
                    ),
                )

            if sql_create == "4":
                return httpx.Response(
                    200,
                    text=self._render_mock_sql_output_html(table_name=table_name, tok=tok),
                )

        if func in ("form.AttrValueAdd", "form.AttrValueDelete"):
            return self._handle_mock_form_row_change(fields, is_add=(func == "form.AttrValueAdd"))

        if func == "form.dispatch":
            return self._handle_mock_form_dispatch(fields)

        return httpx.Response(400, text=f"Unhandled action {action}")

    def _render_mock_edit_form(
        self,
        form_id: str,
        *,
        seq_num: int | None = None,
        set_row_count_override: int | None = None,
        next_url: str | None = None,
    ) -> str:
        tok = self._next_token()
        records = self.form_records[form_id]
        rec_data: dict[str, object] | None = None
        if seq_num is not None:
            rec_data = next((r for r in records if r["seq"] == seq_num), None)
            if rec_data is None:
                return "<html><head><title>Content Server Error</title></head><body><div class='errorMessage'>Record sequence not found.</div></body></html>"

        seq_clause = f",'LL_Seq'={seq_num}" if seq_num is not None else ""
        if form_id == "14681":
            form_name = "form builder master data form"
            parent_id = "14989"
            tpl_id = "14990"
            fvals = rec_data["fields"] if rec_data else {}
            doc_num = str(fvals.get("document_number", ""))
            tpl_int = "" if fvals.get("form_template_id") is None else str(fvals["form_template_id"])
            notes_val = str(fvals.get("fields", ""))
            chk_attr = " checked" if fvals.get("is_active") else ""
            usr = fvals.get("created_by") or {}
            uid = str(usr.get("id", "")) if isinstance(usr, dict) else ""
            uname = str(usr.get("name", "")) if isinstance(usr, dict) else ""
            iso_dt = str(fvals.get("created_on") or "")
            if iso_dt and "T" in iso_dt:
                d_part, t_part = iso_dt.split("T", 1)
                yy, mm, dd = (int(x) for x in d_part.split("-"))
                hh, mi, ss = (int(x) for x in t_part.split(":"))
                oscript_dt = f"D/{yy}/{mm}/{dd}:{hh}:{mi}:{ss}"
                picker_dt = f"{mm:02d}/{dd:02d}/{yy:04d}"
                hr12 = str(hh % 12)
                ampm_v = "1" if hh < 12 else "2"
            else:
                oscript_dt, picker_dt, hr12, mi, ampm_v = "?", "", "-1", -1, "-1"

            body_rows = (
                f"<tr><td class='label'>document_number:</td><td><input type='text' name='_1_1_2_1' title='document_number' value='{doc_num}' maxlength='32'></td></tr>"
                f"<tr><td class='label'>form_template_id:</td><td><input type='text' name='_1_1_4_1' pattern='[-+]?[0-9]*[.,]?[0-9]+' title=\"The value of the attribute 'form_template_id' must be an integer.\" value='{tpl_int}'></td></tr>"
                f"<tr><td class='label'>fields:</td><td><textarea name='_1_1_14_1' title='fields'>{notes_val}</textarea></td></tr>"
                f"<tr><td class='label'>is_active:</td><td><input type='CHECKBOX' name='_1_1_15_1' value='1'{chk_attr}></td></tr>"
                f"<tr><td class='label'>created_by:</td><td>"
                f"<input type='hidden' name='_1_1_16_1_ID' value='{uid}'>"
                f"<input type='hidden' name='_1_1_16_1_SavedName' value='{uname}'>"
                f"<input type='TEXT' name='_1_1_16_1_Name' value='{uname}' alt='Select User'></td></tr>"
                f"<tr><td class='label'>created_on:</td><td>"
                f"<input type='hidden' name='_1_1_17_1' value='{oscript_dt}'>"
                f"<input type='hidden' name='_1_1_17_1_dirtyFlag' value='0'>"
                f"<input type='text' name='_datepicker__1_1_17_1' value='{picker_dt}'>"
                f"<select name='_1_1_17_1_hour'><option value='-1' {'selected' if hr12=='-1' else ''}>Hour</option>"
                + "".join(f"<option value='{h}' {'selected' if hr12==str(h) else ''}>{h}</option>" for h in range(12))
                + f"</select><select name='_1_1_17_1_minute'><option value='-1' {'selected' if mi==-1 else ''}>Minute</option>"
                + "".join(f"<option value='{m}' {'selected' if mi==m else ''}>{m:02d}</option>" for m in range(60))
                + f"</select><select name='_1_1_17_1_ampm'><option value='-1'>AM/PM</option>"
                + f"<option value='1' {'selected' if ampm_v=='1' else ''}>AM</option>"
                + f"<option value='2' {'selected' if ampm_v=='2' else ''}>PM</option></select>"
                + "<input type='hidden' name='_1_1_17_1_second' value='0'></td></tr>"
            )
            set_section = ""
            state_rows = 0
        elif form_id == "15999":
            form_name = "Empty Custom Form"
            parent_id = "11391"
            tpl_id = "14800"
            body_rows = "<tr><td class='label'>sample_code:</td><td><input type='text' name='_1_1_2_1' title='sample_code' value=''></td></tr>"
            set_section = ""
            state_rows = 0
        elif form_id == "16616":
            form_name = "scsfb_form_master"
            parent_id = "11391"
            tpl_id = "16615"
            fvals = rec_data["fields"] if rec_data else {}
            text_cols = (
                ("2", "root_id"),
                ("3", "folder_id"),
                ("4", "template_id"),
                ("5", "form_id"),
                ("6", "custom_view_wrid"),
                ("7", "config_text_fileid"),
                ("8", "dashboard_wrid"),
                ("9", "main_template_tblname"),
                ("10", "is_active"),
            )
            int_cols = (("11", "created_by"), ("13", "modified_by"))
            date_cols = (("12", "created_on"), ("14", "updated_on"))
            parts_rows: list[str] = []
            for fid_num, col_name in text_cols:
                v = str(fvals.get(col_name, ""))
                parts_rows.append(
                    f"<tr><td class='label'>{col_name}:</td>"
                    f"<td><input type='text' name='_1_1_{fid_num}_1' title='{col_name}' value='{v}' maxlength='255'></td></tr>"
                )
            for fid_num, col_name in int_cols:
                raw_iv = fvals.get(col_name)
                iv = "" if raw_iv is None else str(raw_iv)
                parts_rows.append(
                    f"<tr><td class='label'>{col_name}:</td>"
                    f"<td><input type='text' name='_1_1_{fid_num}_1' pattern='[-+]?[0-9]*[.,]?[0-9]+' "
                    f"title=\"The value of the attribute '{col_name}' must be an integer.\" value='{iv}'></td></tr>"
                )
            for fid_num, col_name in date_cols:
                parts_rows.append(
                    f"<tr><td class='label'>{col_name}:</td><td>"
                    f"<input type='hidden' name='_1_1_{fid_num}_1' value='?'>"
                    f"<input type='hidden' name='_1_1_{fid_num}_1_dirtyFlag' value='0'>"
                    f"<input type='text' name='_datepicker__1_1_{fid_num}_1' value=''>"
                    f"<select name='_1_1_{fid_num}_1_hour'><option value='-1' selected>Hour</option>"
                    f"<option value='0'>0</option><option value='8'>8</option></select>"
                    f"<select name='_1_1_{fid_num}_1_minute'><option value='-1' selected>Minute</option>"
                    f"<option value='0'>00</option><option value='30'>30</option></select>"
                    f"<select name='_1_1_{fid_num}_1_ampm'><option value='-1' selected>AM/PM</option>"
                    f"<option value='1'>AM</option><option value='2'>PM</option></select>"
                    f"<input type='hidden' name='_1_1_{fid_num}_1_second' value='0'></td></tr>"
                )
            body_rows = "".join(parts_rows)
            set_section = ""
            state_rows = 0
        elif form_id == "15210":
            form_name = "Form - archival_request_log_new"
            parent_id = "14339"
            tpl_id = "15055"
            fvals = rec_data["fields"] if rec_data else {}
            user_fields = (
                ("10", "requested_by_initials_date"),
                ("11", "approved_by_qc"),
                ("12", "approved_by_aqa"),
                ("14", "performed_by_it"),
                ("15", "checked_by_qc_initials_date"),
            )
            text_specs = (
                ("3", "name_of_instruments"),
                ("4", "instrument_id"),
                ("5", "data_path"),
                ("6", "type_of_archival"),
                ("7", "backup_required"),
                ("8", "archival_verification_required"),
            )
            u_map = {}
            for _, uname_key in user_fields:
                uv = fvals.get(uname_key) or {}
                u_map[uname_key] = (
                    (str(uv.get("id", "")), str(uv.get("name", "")))
                    if isinstance(uv, dict)
                    else ("", "")
                )
            sd_val = str(fvals.get("starting_date") or "")
            if sd_val and "-" in sd_val:
                yy, mm, dd = (int(x) for x in sd_val.split("-")[:3])
                sd_os = f"D/{yy}/{mm}/{dd}:0:0:0"
                sd_pk = f"{mm:02d}/{dd:02d}/{yy:04d}"
            else:
                sd_os, sd_pk = "?", ""
            body_rows = (
                f"<tr><td class='label'>starting_date:</td><td>"
                f"<input type='hidden' name='_1_1_2_1' value='{sd_os}'>"
                f"<input type='hidden' name='_1_1_2_1_dirtyFlag' value='0'>"
                f"<input type='text' name='_datepicker__1_1_2_1' value='{sd_pk}'>"
                f"<input type='hidden' name='_1_1_2_1_hour' value='2'>"
                f"<input type='hidden' name='_1_1_2_1_minute' value='17'>"
                f"<input type='hidden' name='_1_1_2_1_second' value='0'>"
                f"<input type='hidden' name='_1_1_2_1_ampm' value='0'></td></tr>"
                + "".join(
                    f"<tr><td class='label'>{tname}:</td><td><input type='text' name='_1_1_{tid}_1' title='{tname}' value='{fvals.get(tname, '')}' maxlength='254'></td></tr>"
                    for tid, tname in text_specs[:4]
                )
                + "".join(
                    f"<tr><td class='label'>{tname}:</td><td><input type='text' name='_1_1_{tid}_1' title='{tname}' value='{fvals.get(tname, '')}' maxlength='254'></td></tr>"
                    for tid, tname in text_specs[4:]
                )
                + f"<tr><td class='label'>justification:</td><td><textarea name='_1_1_9_1' title='justification'>{fvals.get('justification', '')}</textarea></td></tr>"
                + "".join(
                    f"<tr><td class='label'>{uname_key}:</td><td>"
                    f"<input type='hidden' name='_1_1_{uid_num}_1_ID' value='{u_map[uname_key][0]}'>"
                    f"<input type='hidden' name='_1_1_{uid_num}_1_SavedName' value='{u_map[uname_key][1]}'>"
                    f"<input type='TEXT' name='_1_1_{uid_num}_1_Name' value='{u_map[uname_key][1]}' alt='Select User'></td></tr>"
                    for uid_num, uname_key in user_fields[:3]
                )
                + f"<tr><td class='label'>remarks_by_it_designee:</td><td><textarea name='_1_1_13_1' title='remarks_by_it_designee'>{fvals.get('remarks_by_it_designee', '')}</textarea></td></tr>"
                + "".join(
                    f"<tr><td class='label'>{uname_key}:</td><td>"
                    f"<input type='hidden' name='_1_1_{uid_num}_1_ID' value='{u_map[uname_key][0]}'>"
                    f"<input type='hidden' name='_1_1_{uid_num}_1_SavedName' value='{u_map[uname_key][1]}'>"
                    f"<input type='TEXT' name='_1_1_{uid_num}_1_Name' value='{u_map[uname_key][1]}' alt='Select User'></td></tr>"
                    for uid_num, uname_key in user_fields[3:]
                )
            )
            set_section = ""
            state_rows = 0
        else:
            form_name = "Form - logbook_for_ojt"
            parent_id = "14339"
            tpl_id = "14786"
            fvals = rec_data["fields"] if rec_data else {}
            set_rows = list((rec_data["sets"] or {}).get("logbook_entries", [])) if rec_data else [{}]
            if set_row_count_override is not None:
                while len(set_rows) < set_row_count_override:
                    set_rows.append({})
                set_rows = set_rows[:set_row_count_override]
            state_rows = len(set_rows)
            body_rows = (
                f"<tr><td class='label'>ojt:</td><td><input type='text' name='_1_1_2_1' title='ojt' value='{fvals.get('ojt', '')}' maxlength='254'></td></tr>"
                f"<tr><td class='label'>ojt_title:</td><td><input type='text' name='_1_1_3_1' title='ojt_title' value='{fvals.get('ojt_title', '')}' maxlength='254'></td></tr>"
            )
            rows_html = []
            for r_idx, r_data in enumerate(set_rows, start=1):
                rev = str(r_data.get("ojt_revision", ""))
                emp_no = str(r_data.get("trainee_employee_no", ""))
                d_val = str(r_data.get("date_of_completed_training") or "")
                if d_val and "-" in d_val:
                    yy, mm, dd = (int(x) for x in d_val.split("-")[:3])
                    os_d = f"D/{yy}/{mm}/{dd}:0:0:0"
                    pk_d = f"{mm:02d}/{dd:02d}/{yy:04d}"
                else:
                    os_d, pk_d = "?", ""
                qa = r_data.get("qa_review_initials_date") or {}
                qa_id = str(qa.get("id", "")) if isinstance(qa, dict) else ""
                qa_name = str(qa.get("name", "")) if isinstance(qa, dict) else ""
                add_btn = (
                    f"<a href='#' onclick=\"addRowSubmit( '_1_1_4', '{state_rows + 1}' )\">Add</a>"
                    if r_idx == state_rows
                    else ""
                )
                del_btn = (
                    f"<a href='#' onclick=\"delRowSubmit( '_1_1_4_{r_idx}', 'Delete row?' )\">Del</a>"
                    if state_rows > 1
                    else ""
                )
                rows_html.append(
                    f"<tr class='browseRow1'>"
                    f"<td class='browseItemName'><input type='text' name='_1_1_4_{r_idx}_5_1' value='{rev}'></td>"
                    f"<td class='browseItemName'><input type='text' name='_1_1_4_{r_idx}_6_1' value='{emp_no}'></td>"
                    f"<td class='browseItemName'>"
                    f"<input type='hidden' name='_1_1_4_{r_idx}_7_1' value='{os_d}'>"
                    f"<input type='hidden' name='_1_1_4_{r_idx}_7_1_dirtyFlag' value='0'>"
                    f"<input type='text' name='_datepicker__1_1_4_{r_idx}_7_1' value='{pk_d}'>"
                    f"<input type='hidden' name='_1_1_4_{r_idx}_7_1_second' value='0'>"
                    f"</td>"
                    f"<td class='browseItemName'>"
                    f"<input type='hidden' name='_1_1_4_{r_idx}_9_1_ID' value='{qa_id}'>"
                    f"<input type='hidden' name='_1_1_4_{r_idx}_9_1_SavedName' value='{qa_name}'>"
                    f"<input type='TEXT' name='_1_1_4_{r_idx}_9_1_Name' value='{qa_name}' alt='Select User'>"
                    f"</td>"
                    f"<td class='addDeleteBox'>{add_btn}{del_btn}</td>"
                    f"</tr>"
                )
            set_section = (
                "<tr><td><table><tr><td class='browseBoxHeader'>logbook_entries</td></tr></table></td></tr>"
                "<tr><td><table>"
                "<tr class='browseListHeader'>"
                "<td class='browseListHeaderName'>ojt_revision</td>"
                "<td class='browseListHeaderName'>trainee_employee_no</td>"
                "<td class='browseListHeaderName'>date_of_completed_training</td>"
                "<td class='browseListHeaderName'>qa_review_initials_date</td>"
                "<td class='browseListHeaderName'>Row</td>"
                "</tr>"
                + "".join(rows_html)
                + "</table></td></tr>"
            )

        next_clause = f",'nextUrl'='{next_url}'" if next_url else ""
        ll_func_vals = (
            f"A<1,?,'func'='Form.SubmitForm','LL_ReadOnly'=false{seq_clause},"
            f"'LL_TemplateID'={tpl_id},'LL_TemplateVersion'=1{next_clause},'nodeID'={form_id}>"
        )
        form_blob = json.dumps({"form_id": form_id, "seq": seq_num, "set_rows": state_rows})
        otvar = (
            "{\\u0022node\\u0022:{\\u0022ID\\u0022:"
            + form_id
            + ",\\u0022name\\u0022:\\u0022"
            + form_name
            + "\\u0022,\\u0022parentID\\u0022:"
            + parent_id
            + "},\\u0022currentUser\\u0022:{\\u0022ID\\u0022:1000,\\u0022name\\u0022:\\u0022Admin\\u0022}}"
        )
        return (
            f"<html><head><title>Edit {form_name}</title>"
            f"<script>var OTvar = jQuery.parseJSON( '{otvar}' );</script></head><body>"
            f"<form name='myForm' action='/otcs/cs.exe' method='POST' enctype='multipart/form-data'>"
            f"<input type='hidden' name='secureRequestToken' value='{tok}'>"
            f"<input type='hidden' name='func' value='form.dispatch'>"
            f"<input type='hidden' name='LL_FUNC_VALUES' value=\"{ll_func_vals}\">"
            f"<input type='hidden' name='LL_AttrCacheID' value='0'>"
            f"<input type='hidden' name='LL_AttrFieldName' value=''>"
            f"<input type='hidden' name='LL_AttrFieldIndex' value='0'>"
            f"<input type='hidden' name='LL_NextURL' value=''>"
            f"<input type='hidden' name='LL_FormData' value='{form_blob}'>"
            f"<table>{body_rows}{set_section}</table></form></body></html>"
        )

    def _handle_mock_form_row_change(
        self, fields: dict[str, str], *, is_add: bool
    ) -> httpx.Response:
        blob = json.loads(fields["LL_FormData"])
        form_id = str(blob["form_id"])
        seq_num = blob.get("seq")
        cur_rows = int(blob.get("set_rows", 1))
        new_rows = cur_rows + 1 if is_add else max(1, cur_rows - 1)
        return httpx.Response(
            200,
            text=self._render_mock_edit_form(
                form_id, seq_num=seq_num, set_row_count_override=new_rows
            ),
        )

    def _handle_mock_form_dispatch(self, fields: dict[str, str]) -> httpx.Response:
        blob = json.loads(fields["LL_FormData"])
        form_id = str(blob["form_id"])
        seq_num = blob.get("seq")
        set_rows_count = int(blob.get("set_rows", 0))

        if form_id == "14681":
            updated_fields: dict[str, object] = {
                "document_number": fields.get("_1_1_2_1", ""),
                "form_template_id": int(fields["_1_1_4_1"]) if fields.get("_1_1_4_1", "").strip() else None,
                "fields": fields.get("_1_1_14_1", ""),
                "is_active": fields.get("_1_1_15_1") == "1",
                "created_by": (
                    {"id": fields.get("_1_1_16_1_ID", ""), "name": fields.get("_1_1_16_1_Name", "")}
                    if fields.get("_1_1_16_1_ID") or fields.get("_1_1_16_1_Name")
                    else None
                ),
                "created_on": (
                    fields.get("_1_1_17_1", "")
                    if fields.get("_1_1_17_1", "?") != "?"
                    else None
                ),
            }
            if isinstance(updated_fields["created_on"], str) and updated_fields["created_on"].startswith("D/"):
                parts = updated_fields["created_on"][2:].split(":")
                yy, mm, dd = (int(x) for x in parts[0].split("/"))
                hh, mi, ss = int(parts[1]), int(parts[2]), int(parts[3])
                updated_fields["created_on"] = f"{yy:04d}-{mm:02d}-{dd:02d}T{hh:02d}:{mi:02d}:{ss:02d}"
            updated_sets: dict[str, list[dict[str, object]]] = {}
        elif form_id == "16616":
            updated_fields = {
                "root_id": fields.get("_1_1_2_1", ""),
                "folder_id": fields.get("_1_1_3_1", ""),
                "template_id": fields.get("_1_1_4_1", ""),
                "form_id": fields.get("_1_1_5_1", ""),
                "custom_view_wrid": fields.get("_1_1_6_1", ""),
                "config_text_fileid": fields.get("_1_1_7_1", ""),
                "dashboard_wrid": fields.get("_1_1_8_1", ""),
                "main_template_tblname": fields.get("_1_1_9_1", ""),
                "is_active": fields.get("_1_1_10_1", ""),
                "created_by": int(fields["_1_1_11_1"]) if fields.get("_1_1_11_1", "").strip() else None,
                "created_on": (
                    fields.get("_1_1_12_1", "")
                    if fields.get("_1_1_12_1", "?") != "?"
                    else None
                ),
                "modified_by": int(fields["_1_1_13_1"]) if fields.get("_1_1_13_1", "").strip() else None,
                "updated_on": (
                    fields.get("_1_1_14_1", "")
                    if fields.get("_1_1_14_1", "?") != "?"
                    else None
                ),
            }
            updated_sets = {}
        elif form_id == "15210":
            raw_sd = fields.get("_1_1_2_1", "?")
            iso_sd = None
            if raw_sd and raw_sd.startswith("D/"):
                sd_parts = raw_sd[2:].split(":")[0].split("/")
                iso_sd = f"{int(sd_parts[0]):04d}-{int(sd_parts[1]):02d}-{int(sd_parts[2]):02d}"
            updated_fields = {
                "starting_date": iso_sd or "",
                "name_of_instruments": fields.get("_1_1_3_1", ""),
                "instrument_id": fields.get("_1_1_4_1", ""),
                "data_path": fields.get("_1_1_5_1", ""),
                "type_of_archival": fields.get("_1_1_6_1", ""),
                "backup_required": fields.get("_1_1_7_1", ""),
                "archival_verification_required": fields.get("_1_1_8_1", ""),
                "justification": fields.get("_1_1_9_1", ""),
                "requested_by_initials_date": {
                    "id": fields.get("_1_1_10_1_ID", ""),
                    "name": fields.get("_1_1_10_1_Name", ""),
                },
                "approved_by_qc": {
                    "id": fields.get("_1_1_11_1_ID", ""),
                    "name": fields.get("_1_1_11_1_Name", ""),
                },
                "approved_by_aqa": {
                    "id": fields.get("_1_1_12_1_ID", ""),
                    "name": fields.get("_1_1_12_1_Name", ""),
                },
                "remarks_by_it_designee": fields.get("_1_1_13_1", ""),
                "performed_by_it": {
                    "id": fields.get("_1_1_14_1_ID", ""),
                    "name": fields.get("_1_1_14_1_Name", ""),
                },
                "checked_by_qc_initials_date": {
                    "id": fields.get("_1_1_15_1_ID", ""),
                    "name": fields.get("_1_1_15_1_Name", ""),
                },
            }
            updated_sets = {}
        else:
            updated_fields = {
                "ojt": fields.get("_1_1_2_1", ""),
                "ojt_title": fields.get("_1_1_3_1", ""),
            }
            rows_out: list[dict[str, object]] = []
            for r_idx in range(1, max(1, set_rows_count) + 1):
                raw_dt = fields.get(f"_1_1_4_{r_idx}_7_1", "?")
                iso_dt = None
                if raw_dt and raw_dt.startswith("D/"):
                    dpart = raw_dt[2:].split(":")[0].split("/")
                    iso_dt = f"{int(dpart[0]):04d}-{int(dpart[1]):02d}-{int(dpart[2]):02d}"
                qa_id = fields.get(f"_1_1_4_{r_idx}_9_1_ID", "")
                qa_name = fields.get(f"_1_1_4_{r_idx}_9_1_Name", "")
                rows_out.append(
                    {
                        "ojt_revision": fields.get(f"_1_1_4_{r_idx}_5_1", ""),
                        "trainee_employee_no": fields.get(f"_1_1_4_{r_idx}_6_1", ""),
                        "date_of_completed_training": iso_dt,
                        "qa_review_initials_date": (
                            {"id": qa_id, "name": qa_name} if (qa_id or qa_name) else None
                        ),
                    }
                )
            updated_sets = {"logbook_entries": rows_out}

        records = self.form_records[form_id]
        if seq_num is None:
            new_seq = max((int(r["seq"]) for r in records), default=0) + 1
            records.append({"seq": new_seq, "fields": updated_fields, "sets": updated_sets})
        else:
            target = next(r for r in records if r["seq"] == seq_num)
            target["fields"] = updated_fields
            target["sets"] = updated_sets

        ll_fv = fields.get("LL_FUNC_VALUES", "")
        if f"objId={form_id}&objAction=browse" in ll_fv:
            return httpx.Response(
                200,
                text=(
                    "<html><head><title>Error</title></head><body>"
                    "<div class='errorMessage'>Error: Error processing request. "
                    "[WEBLL_ERRMSG.?InvalidActionSpecified?]</div></body></html>"
                ),
            )
        if f"objId={form_id}&objAction=ListData" in ll_fv:
            return httpx.Response(200, text=self._render_mock_list_data(form_id))

        tok = self._next_token()
        return httpx.Response(
            200,
            text=(
                f"<html><head><title>Form And Template Creation PlayZone</title>"
                f"<script>var reqAction = 'browse';</script></head><body>"
                f"<form name='BrowseViewFrm'><input type='hidden' name='secureRequestToken' value='{tok}'></form>"
                f"</body></html>"
            ),
        )

    def _render_mock_list_data(self, form_id: str) -> str:
        tok = self._next_token()
        records = self.form_records[form_id]
        if form_id == "14681":
            form_name = "form builder master data form"
            parent_id = "14989"
            cols = ["document_number", "form_template_id", "fields", "is_active", "created_by", "created_on"]
            hdr = (
                "<tr class='browseListHeader'>"
                "<td class='browseListHeaderType'>Edit</td>"
                "<td class='browseListHeaderType'>Delete</td>"
                + "".join(f"<td class='browseListHeaderType'>{c}</td>" for c in cols)
                + "</tr>"
            )
            row_trs = []
            for idx, r in enumerate(records):
                seq = int(r["seq"])
                fv = r["fields"]
                prev_s = seq - 1 if idx > 0 else 0
                next_s = records[idx + 1]["seq"] if idx + 1 < len(records) else seq
                usr = fv.get("created_by")
                usr_str = usr["name"] if isinstance(usr, dict) else ""
                cells = [
                    str(fv.get("document_number") or ""),
                    "" if fv.get("form_template_id") is None else str(fv["form_template_id"]),
                    str(fv.get("fields") or ""),
                    str(bool(fv.get("is_active"))),
                    usr_str,
                    str(fv.get("created_on") or ""),
                ]
                row_trs.append(
                    f"<tr class='browseRow?'>"
                    f"<td><a href='/otcs/cs.exe?func=ll&amp;objId={form_id}&amp;objAction=EditForm&amp;LL_seq={seq}&amp;LL_seqprev={prev_s}&amp;LL_seqnext={next_s}'>Edit</a></td>"
                    f"<td><a href='/otcs/cs.exe?func=ll&amp;objId={form_id}&amp;objAction=DeleteStored&amp;LL_Seq={seq}&amp;LL_VisualSeq={seq}'>Delete</a></td>"
                    + "".join(f"<td>{c}</td>" for c in cells)
                    + "</tr>"
                )
            table_html = f"<table>{hdr}{''.join(row_trs)}</table>"
        elif form_id == "15999":
            form_name = "Empty Custom Form"
            parent_id = "11391"
            table_html = "<p>No records</p>"
        elif form_id == "15210":
            form_name = "Form - archival_request_log_new"
            parent_id = "14339"
            cols = [
                "starting_date",
                "name_of_instruments",
                "instrument_id",
                "data_path",
                "type_of_archival",
                "backup_required",
                "archival_verification_required",
                "justification",
                "requested_by_initials_date",
                "approved_by_qc",
                "approved_by_aqa",
                "remarks_by_it_designee",
                "performed_by_it",
                "checked_by_qc_initials_date",
            ]
            hdr = (
                "<tr class='browseListHeader'>"
                "<td class='browseListHeaderType'>Edit</td>"
                "<td class='browseListHeaderType'>Delete</td>"
                + "".join(f"<td class='browseListHeaderType'>{c}</td>" for c in cols)
                + "</tr>"
            )
            row_trs = []
            for idx, r in enumerate(records):
                seq = int(r["seq"])
                fv = r["fields"]
                prev_s = seq - 1 if idx > 0 else 0
                next_s = records[idx + 1]["seq"] if idx + 1 < len(records) else seq
                cells = []
                for c in cols:
                    v = fv.get(c, "")
                    cells.append(v["name"] if isinstance(v, dict) else str(v or ""))
                row_trs.append(
                    f"<tr class='browseRow?'>"
                    f"<td><a href='/otcs/cs.exe?func=ll&amp;objId={form_id}&amp;objAction=EditForm&amp;LL_seq={seq}&amp;LL_seqprev={prev_s}&amp;LL_seqnext={next_s}'>Edit</a></td>"
                    f"<td><a href='/otcs/cs.exe?func=ll&amp;objId={form_id}&amp;objAction=DeleteStored&amp;LL_Seq={seq}&amp;LL_VisualSeq={seq}'>Delete</a></td>"
                    + "".join(f"<td>{c}</td>" for c in cells)
                    + "</tr>"
                )
            table_html = f"<table>{hdr}{''.join(row_trs)}</table>" if row_trs else "<p>No records</p>"
        else:
            form_name = "Form - logbook_for_ojt"
            parent_id = "14339"
            blocks = []
            for idx, r in enumerate(records):
                seq = int(r["seq"])
                fv = r["fields"]
                prev_s = seq - 1 if idx > 0 else 0
                next_s = records[idx + 1]["seq"] if idx + 1 < len(records) else 0
                blocks.append(
                    f"<tr><td class='listdatasectionlabel' colspan='4'>Record {idx + 1}: "
                    f"<a href='/otcs/cs.exe?func=ll&amp;objId={form_id}&amp;objAction=EditForm&amp;LL_seq={seq}&amp;LL_seqprev={prev_s}&amp;LL_seqnext={next_s}'>Edit</a> "
                    f"<a href='/otcs/cs.exe?func=ll&amp;objId={form_id}&amp;objAction=DeleteStored&amp;LL_Seq={seq}&amp;LL_VisualSeq={seq}'>Delete</a></td></tr>"
                    f"<tr><td class='label'><label for='ojt'>ojt</label></td><td class='valueStatic' id='ojt'>{fv.get('ojt', '')}</td></tr>"
                    f"<tr><td class='label'><label for='ojt_title'>ojt_title</label></td><td class='valueStatic' id='ojt_title'>{fv.get('ojt_title', '')}</td></tr>"
                    "<tr><td class='label' colspan='4'>Set: logbook_entries</td></tr>"
                )
                for sr_i, sr in enumerate(r["sets"].get("logbook_entries", []), start=1):
                    qa = sr.get("qa_review_initials_date")
                    qa_txt = qa["name"] if isinstance(qa, dict) else ""
                    blocks.append(
                        f"<tr><td class='label' colspan='4'>Row {sr_i}:</td></tr>"
                        f"<tr><td class='label'><label for='ojt_revision'>ojt_revision</label></td><td class='valueStatic' id='ojt_revision'>{sr.get('ojt_revision', '')}</td></tr>"
                        f"<tr><td class='label'><label for='trainee_employee_no'>trainee_employee_no</label></td><td class='valueStatic' id='trainee_employee_no'>{sr.get('trainee_employee_no', '')}</td></tr>"
                        f"<tr><td class='label'><label for='date_of_completed_training'>date_of_completed_training</label></td><td class='valueStatic' id='date_of_completed_training'>{sr.get('date_of_completed_training') or ''}</td></tr>"
                        f"<tr><td class='label'><label for='qa_review_initials_date'>qa_review_initials_date</label></td><td class='valueStatic' id='qa_review_initials_date'>{qa_txt}</td></tr>"
                    )
            table_html = f"<table>{''.join(blocks)}</table>"

        otvar = (
            "{\\u0022node\\u0022:{\\u0022ID\\u0022:"
            + form_id
            + ",\\u0022name\\u0022:\\u0022"
            + form_name
            + "\\u0022,\\u0022parentID\\u0022:"
            + parent_id
            + "},\\u0022currentUser\\u0022:{\\u0022ID\\u0022:1000,\\u0022name\\u0022:\\u0022Admin\\u0022}}"
        )
        return (
            f"<html><head><title>List Data for Form {form_name}</title>"
            f"<script>var OTvar = jQuery.parseJSON( '{otvar}' );</script></head><body>"
            f"<form name='ListDataActions'>"
            f"<input type='hidden' name='secureRequestToken' value='{tok}'>"
            f"{table_html}</form></body></html>"
        )

    def _render_mock_sql_output_html(self, *, table_name: str, tok: str) -> str:
        """Render CreateTable2 SQLTableCreate=4 HTML dynamically from committed_attrs or 00_02_1 capture."""
        root_attrs = [a for a in self.committed_attrs if a.get("parent") == "1" and a.get("type") != "-18"]
        set_attrs = [a for a in self.committed_attrs if a.get("parent") == "1" and a.get("type") == "-18"]

        def _sql_col_type(attr_type: str) -> str:
            return {
                "301": "TIMESTAMP(3)",
                "11": "TEXT",
                "14": "INT8",
                "2": "INT8",
            }.get(attr_type, "VARCHAR(255)")

        if len(root_attrs) <= 1 and not set_attrs:
            html = _extract_response_html("00_02_1_SQL_OutPut_Tempalte.html")
            html = html.replace(
                "create  table demo4", f"create  table {table_name}"
            ).replace(
                "create index demo4_Index1", f"create index {table_name}_Index1"
            ).replace(
                "on demo4 (", f"on {table_name} ("
            ).replace(
                "demo4WorkHistory", f"{table_name}WorkHistory"
            ).replace(
                'value="WYXrRLDi0Tx1TmUNuK7w0R2VOeCaxJMJzpUE18hewl4rL/1FMbXrJeR1GaXA6R6kvG5oseG5664="',
                f'value="{tok}"',
            )
            return html

        col_lines = [f"{a['name']} {_sql_col_type(a.get('type', '-1'))} NULL" for a in root_attrs]
        blocks = [
            f"create table {table_name} (<br>"
            "VolumeID INT8 NOT NULL,<br>DataID INT8 NOT NULL,<br>VersionNum INT8 NOT NULL,<br>"
            "Seq INT8 NULL,<br>RowSeqNum INT4 default 1 NOT NULL,<br>IterationNum INT4 default 1 NOT NULL,<br>"
            + ",<br>".join(col_lines)
            + f"<br>)<br>/<br>create index {table_name}_Index1 on {table_name} ( VolumeID, DataID, VersionNum, Seq )<br>/<br>"
        ]
        for s_attr in set_attrs:
            s_id = s_attr["id"]
            s_tbl = f"{table_name}{s_attr['name']}"
            child_attrs = [a for a in self.committed_attrs if a.get("parent") == s_id]
            s_cols = [f"{c['name']} {_sql_col_type(c.get('type', '-1'))} NULL" for c in child_attrs]
            blocks.append(
                f"create table {s_tbl} (<br>"
                "VolumeID INT8 NOT NULL,<br>DataID INT8 NOT NULL,<br>VersionNum INT8 NOT NULL,<br>"
                "Seq INT8 NULL,<br>SubSeq INT4 NULL,<br>RowSeqNum INT4 default 1 NOT NULL,<br>IterationNum INT4 default 1 NOT NULL,<br>"
                + ",<br>".join(s_cols)
                + f"<br>)<br>/<br>create index {s_tbl}_Index1 on {s_tbl} ( VolumeID, DataID, VersionNum, Seq )<br>/<br>"
            )
        return (
            f"<html><head><title>Manage Relational Tables for {self.template_name or 'Template'}</title></head><body>"
            "<table><tr><td class='important'><br>The following SQL command would be issued to create/update the table(s) required for this template<br><br></td></tr>"
            f"<tr><td class='explanatoryText'><br>{''.join(blocks)}<br></td></tr></table>"
            f"<form name='CreateTableForm'><input type='hidden' name='secureRequestToken' value='{tok}'></form>"
            "</body></html>"
        )

    def _render_listviews_html(self, tpl_id: str, *, tok: str) -> str:
        tpl_name = self.template_name or "Sample_Generated_Template"
        rows = "".join(
            f"<tr class='browseRow1'><td class='browseItemName nowrap'>"
            f"<a href='/otcs/cs.exe?func=ll&amp;objId={wr['obj_id']}&amp;objAction=RunReport'>{wr['name']}</a>"
            f"</td></tr>"
            for wr in self.webreports.get(tpl_id, [])
        )
        add_url = quote(
            f"/otcs/cs.exe?func=ll&objType=30303&objAction=create&parentId={tpl_id}",
            safe="/:?=&",
        )
        return (
            f"<html><head><title>Form Template Properties: {tpl_name}</title></head><body>"
            f"<form name='BrowseViewFrm'><input type='hidden' name='secureRequestToken' value='{tok}'></form>"
            f"<a href=\"javascript:openURL( '{add_url}', '')\">WR Power View</a>"
            f"<table>{rows}</table></body></html>"
        )

    def _render_attr_create_html(
        self, *, attr_type: str, parent_id: str, cache_id: str, token: str
    ) -> str:
        # Use real HTML capture base for Date (301) and Text (-1), patching hidden values
        if attr_type == "301":
            html = _extract_response_html("05.1_creating_Date_field.html")
        elif attr_type == "11":
            html = _extract_response_html("07.1_creating_TextArea_Field.html")
        elif attr_type == "14":
            html = _extract_response_html("08.1_creating_User_Field.html")
        elif attr_type == "2":
            html = _extract_response_html("09.1_Creating_Int_Field.html")
        elif attr_type == "-1":
            html = _extract_response_html("06.1_creating_text_field.html")
        else:
            html = _extract_response_html("06.1_creating_text_field.html")

        # Replace hidden dynamic tokens/CacheID/AttrType/AttrParentId cleanly
        html = (
            html.replace('NAME="CacheID" VALUE="753810334"', f'NAME="CacheID" VALUE="{cache_id}"')
            .replace('NAME="CacheID" VALUE="1402168905"', f'NAME="CacheID" VALUE="{cache_id}"')
            .replace('NAME="CacheID" VALUE="814971075"', f'NAME="CacheID" VALUE="{cache_id}"')
            .replace('NAME="CacheID" VALUE="1366089417"', f'NAME="CacheID" VALUE="{cache_id}"')
            .replace('NAME="CacheID" VALUE="2131531404"', f'NAME="CacheID" VALUE="{cache_id}"')
        )
        html = html.replace(
            'NAME="AttrParentId" VALUE="1"', f'NAME="AttrParentId" VALUE="{parent_id}"'
        )
        html = (
            html.replace('NAME="AttrType" VALUE="301"', f'NAME="AttrType" VALUE="{attr_type}"')
            .replace('NAME="AttrType" VALUE="11"', f'NAME="AttrType" VALUE="{attr_type}"')
            .replace('NAME="AttrType" VALUE="14"', f'NAME="AttrType" VALUE="{attr_type}"')
            .replace('NAME="AttrType" VALUE="2"', f'NAME="AttrType" VALUE="{attr_type}"')
            .replace('NAME="AttrType" VALUE="-1"', f'NAME="AttrType" VALUE="{attr_type}"')
        )
        html = (
            html.replace(
                'value="FVGuyXxiQ6c85f91+KC+DCia5Fpf8xzf50dKoVpc2xka8Q9LM1G5hR9PquMA6UZ1C3hcBy0qb6s="',
                f'value="{token}"',
            )
            .replace(
                'value="RzFR6JxWTzWqqh52DwNeZvDNkK8242jp+LVF56OsiP/TA01uRe1lzvvoFeY/jStzbnoVJSAMdA0="',
                f'value="{token}"',
            )
            .replace(
                'value="UcRmpokgj7Dm7eL5rmpeC/GHbl0KtRMI1UbC68QCy/fKxXvb9+T1vUSP4nPKEvIfMkO9BGyZq/U="',
                f'value="{token}"',
            )
            .replace(
                'value="pfH9s3n4L2GfCHWEyyBnK44zkZMDIPwt3P8g6jNxLMJAYJGKxGByA8QSB9XeBb2h2ovvNjeuEoA="',
                f'value="{token}"',
            )
            .replace(
                'value="vUyBf5Nnl6HuDKZ2HDnoW87XrSMXAtIC8oR7zAyssYHrbnc9rVmsBYVovphSXlYmx4fypsHR9/w="',
                f'value="{token}"',
            )
        )
        return html

    def _render_painter_html(self, attrs: list[dict[str, str]], *, cache_id: str) -> str:
        tok = self._next_token()
        rows_html = []
        children_by_parent: dict[str, list[dict[str, str]]] = {}
        for attr in attrs:
            parent = attr.get("parent", "1")
            if parent != "1":
                children_by_parent.setdefault(parent, []).append(attr)

        for attr in attrs:
            if attr.get("parent", "1") != "1":
                continue
            aid = attr["id"]
            if attr.get("type") == "-18":
                child_cells = "".join(
                    f"<td><a id='{c['name']}__1_1_{aid}' href='#' "
                    f"onClick=\"editAttrSubmit( '{c['id']}' )\">{c['name']}</a></td>"
                    for c in children_by_parent.get(aid, [])
                )
                rows_html.append(
                    f"<tr>"
                    f"<td class='attrLabel'>Set</td>"
                    f"<td class='attrLabel'>1 (10 max)</td>"
                    f"<td><table class='specificAttrTable tightTable'>"
                    f"<tr class='containerAttributeHeader'>"
                    f"<td><a href='#' onClick=\"editAttrSubmit( '{aid}' )\">{attr['name']}</a></td>"
                    f"<td><div id='{aid}M' class='menu'>"
                    f"<a href='#' onClick=\"goNewAttr( -1, '{aid}' )\">Text: Field</a>"
                    f"</div></td></tr>"
                    f"<tr class='unlockedContainerAttributeHeaderRow'>{child_cells}</tr>"
                    f"</table></td></tr>"
                )
            else:
                rows_html.append(
                    f"<tr>"
                    f"<td class='attrLabel'>Field</td>"
                    f"<td class='attrLabel'>1 (locked)</td>"
                    f"<td><a id='label_1_1_{aid}' href='#' "
                    f"onClick=\"editAttrSubmit( '{aid}' )\">{attr['name']}</a></td></tr>"
                )
        return (
            f"<html><body><form name='PainterForm' method='POST' action='/otcs/cs.exe'>"
            f"<input type='hidden' name='func' value='ll'>"
            f"<input type='hidden' name='objId' value='12155'>"
            f"<input type='hidden' name='VerNum' value='0'>"
            f"<input type='hidden' name='objAction' value='EditTemplate2'>"
            f"<input type='hidden' name='CacheID' value='{cache_id}'>"
            f"<input type='hidden' name='nextURL' value='/otcs/cs.exe?func=ll&objid=11391&objAction=browse&sort=name'>"
            f"<input type='hidden' name='readOnly' value='false'>"
            f"<input type='hidden' name='AttrID' value=''>"
            f"<input type='hidden' name='AttrType' value=''>"
            f"<input type='hidden' name='AttrParentID' value=''>"
            f"<input type='hidden' name='AttrFieldName' value=''>"
            f"<input type='hidden' name='AttrFieldIndex' value=''>"
            f"<input type='hidden' name='secureRequestToken' value='{tok}'>"
            f"<div id='1M' class='menu'><a href='#' onClick=\"goNewAttr( -1, '1' )\">Text</a></div>"
            f"<table class='attrTable'>{''.join(rows_html)}</table>"
            f"</form></body></html>"
        )


class TestOrchestratorMocked(unittest.TestCase):
    def setUp(self) -> None:
        self._audit_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._audit_tmp.cleanup)
        self._env_patch = patch.dict(os.environ, {"OTCS_AUDIT_DIR": self._audit_tmp.name})
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)

    def _base_param(self, **template_overrides) -> dict:
        return {
            "connection": {
                "otds_domain": "192.168.1.89:8080",
                "otcs_domain": "192.168.1.89",
                "username": "Admin",
                "password": "secret",
            },
            "template": {
                "name": "Sample_Generated_Template",
                "comment": "Test comment",
                "parent_folder_id": "11391",
                **template_overrides,
            },
            "fields": [
                {
                    "type": "text_field",
                    "name": "EmployeeName",
                    "required": True,
                    "options": {"length": 64, "display_len": 32, "multilingual": False},
                },
                {
                    "type": "date_field",
                    "name": "JoiningDate",
                    "required": True,
                    "options": {"format": "yyyy/MM/dd", "time_field": False},
                },
            ],
            "sets": [
                {
                    "name": "WorkHistory",
                    "max_rows": 10,
                    "num_rows": 1,
                    "fields": [
                        {"type": "text_field", "name": "CompanyName", "length": 100},
                        {
                            "type": "date_field",
                            "name": "StartDate",
                            "options": {"format": "yyyy/MM/dd", "time_field": False},
                        },
                    ],
                }
            ],
        }

    def test_full_end_to_end_flow_with_sets_and_token_chaining(self) -> None:
        server = MockOtcsServer()
        transport = httpx.MockTransport(server.handler)
        cfg = load_param_dict(self._base_param())
        result = TemplateOrchestrator(transport=transport).run(cfg)

        self.assertEqual(result.status, "created")
        self.assertEqual(result.template_obj_id, "12155")
        self.assertTrue(result.verified)
        self.assertEqual(
            [(a.name, a.parent_id, a.status) for a in result.attributes],
            [
                ("EmployeeName", "1", "created"),
                ("JoiningDate", "1", "created"),
                ("WorkHistory", "1", "created"),
                ("CompanyName", "5", "created"),
                ("StartDate", "5", "created"),
            ],
        )

        # Verify dynamic CTT_Path discovery worked without hardcoding
        create2_call = next(c for c in server.calls if c["step"] == "POST:create2")
        self.assertEqual(create2_call["fields"]["CTT_Path"], "Dynamic PlayZone")

        # Verify Date field omitted TimeField & normalized yyyy/MM/dd -> %Y/%m/%d
        add_calls = [c for c in server.calls if c["step"] == "POST:attrcreate2"]
        date_add = next(c["fields"] for c in add_calls if c["fields"]["AttrDisplayName"] == "JoiningDate")
        self.assertNotIn("TimeField", date_add)
        self.assertEqual(date_add["FormatStr"], "%Y/%m/%d")

        # Verify Set child fields (text + date) used dynamically discovered parent ID ("5")
        child_creates = [
            c["fields"]
            for c in server.calls
            if c["step"] == "POST:AttrCreate" and c["fields"]["AttrParentID"] != "1"
        ]
        self.assertEqual(len(child_creates), 2)
        self.assertTrue(all(f["AttrParentID"] == "5" for f in child_creates))

    def test_on_exists_policies(self) -> None:
        # 1. error policy
        server_err = MockOtcsServer(pre_existing_template=True)
        cfg_err = load_param_dict(self._base_param(on_exists="error"))
        with self.assertRaises(TemplateExistsError):
            TemplateOrchestrator(transport=httpx.MockTransport(server_err.handler)).run(cfg_err)

        # 2. skip policy
        server_skip = MockOtcsServer(pre_existing_template=True)
        cfg_skip = load_param_dict(self._base_param(on_exists="skip"))
        res_skip = TemplateOrchestrator(transport=httpx.MockTransport(server_skip.handler)).run(cfg_skip)
        self.assertEqual(res_skip.status, "skipped")
        self.assertEqual(res_skip.template_obj_id, "12155")

        # 3. reuse policy skips EmployeeName (already present) and creates remaining items
        server_reuse = MockOtcsServer(pre_existing_template=True)
        cfg_reuse = load_param_dict(self._base_param(on_exists="reuse"))
        res_reuse = TemplateOrchestrator(transport=httpx.MockTransport(server_reuse.handler)).run(cfg_reuse)
        self.assertEqual(res_reuse.status, "reused")
        self.assertEqual(res_reuse.attributes[0].status, "skipped_existing")
        self.assertEqual(res_reuse.attributes[1].status, "created")
        self.assertIsNotNone(res_reuse.comparison)
        assert res_reuse.comparison is not None
        self.assertTrue(res_reuse.comparison["new_fields_present"])

    def test_existing_template_up_to_date_skips_all_creation(self) -> None:
        server = MockOtcsServer(pre_existing_template=True)
        server.committed_attrs = [
            {"id": "2", "name": "EmployeeName", "parent": "1", "type": "-1"},
            {"id": "3", "name": "JoiningDate", "parent": "1", "type": "301"},
            {"id": "4", "name": "WorkHistory", "parent": "1", "type": "-18"},
            {"id": "5", "name": "CompanyName", "parent": "4", "type": "-1"},
            {"id": "6", "name": "StartDate", "parent": "4", "type": "301"},
        ]
        cfg = load_param_dict(self._base_param())  # default on_exists='reuse'
        res = TemplateOrchestrator(transport=httpx.MockTransport(server.handler)).run(cfg)

        self.assertEqual(res.status, "up_to_date")
        self.assertTrue(res.verified)
        self.assertIsNotNone(res.comparison)
        assert res.comparison is not None
        self.assertFalse(res.comparison["new_fields_present"])
        self.assertEqual(res.comparison["matched_existing_count"], 5)
        self.assertEqual(res.comparison["missing_to_create_count"], 0)
        self.assertTrue(all(a.status == "skipped_existing" for a in res.attributes))
        # No AttrCreate / attrcreate2 / EditTemplate2 / create2 mutations allowed
        mutation_posts = [
            c["step"]
            for c in server.calls
            if str(c["step"]).startswith("POST:")
        ]
        self.assertEqual(mutation_posts, [])

    def test_existing_template_adds_only_new_root_and_new_set_child_fields(self) -> None:
        server = MockOtcsServer(pre_existing_template=True)
        server.committed_attrs = [
            {"id": "2", "name": "EmployeeName", "parent": "1", "type": "-1"},
            {"id": "3", "name": "JoiningDate", "parent": "1", "type": "301"},
            {"id": "4", "name": "WorkHistory", "parent": "1", "type": "-18"},
            {"id": "5", "name": "CompanyName", "parent": "4", "type": "-1"},
            {"id": "6", "name": "StartDate", "parent": "4", "type": "301"},
        ]
        raw = self._base_param()
        raw["fields"].append({"type": "text_field", "name": "Department"})
        raw["fields"].append(
            {
                "type": "textarea",
                "name": "Notes",
                "options": {"rows": 5, "columns": 40, "multilingual": False},
            }
        )
        raw["sets"][0]["fields"].append({"type": "text_field", "name": "RoleTitle"})
        raw["sets"][0]["fields"].append(
            {"type": "text_multiline", "name": "Responsibilities", "rows": 4, "cols": 50}
        )
        cfg = load_param_dict(raw)

        res = TemplateOrchestrator(transport=httpx.MockTransport(server.handler)).run(cfg)
        self.assertEqual(res.status, "reused")
        self.assertTrue(res.verified)
        created = [(a.name, a.parent_id, a.attr_type_code) for a in res.attributes if a.status == "created"]
        skipped = [(a.name, a.parent_id) for a in res.attributes if a.status == "skipped_existing"]
        self.assertEqual(
            created,
            [
                ("Department", "1", -1),
                ("Notes", "1", 11),
                ("RoleTitle", "4", -1),
                ("Responsibilities", "4", 11),
            ],
        )
        self.assertEqual(
            skipped,
            [
                ("EmployeeName", "1"),
                ("JoiningDate", "1"),
                ("WorkHistory", "1"),
                ("CompanyName", "4"),
                ("StartDate", "4"),
            ],
        )

        # Verify TextArea payloads sent AttrRows/AttrColumns and omitted AttrMultilingual when False
        add_calls = [c["fields"] for c in server.calls if c["step"] == "POST:attrcreate2"]
        notes_add = next(f for f in add_calls if f["AttrDisplayName"] == "Notes")
        self.assertEqual(notes_add["AttrType"], "11")
        self.assertEqual(notes_add["AttrRows"], "5")
        self.assertEqual(notes_add["AttrColumns"], "40")
        self.assertNotIn("AttrMultilingual", notes_add)
        resp_add = next(f for f in add_calls if f["AttrDisplayName"] == "Responsibilities")
        self.assertEqual(resp_add["AttrParentId"], "4")
        self.assertEqual(resp_add["AttrRows"], "4")
        self.assertEqual(resp_add["AttrColumns"], "50")

    def test_dry_run_on_existing_template_returns_diff_without_mutations(self) -> None:
        server = MockOtcsServer(pre_existing_template=True)
        raw = self._base_param()
        raw["execution"] = {"dry_run": True}
        cfg = load_param_dict(raw)

        res = TemplateOrchestrator(transport=httpx.MockTransport(server.handler)).run(cfg)
        self.assertTrue(res.dry_run)
        self.assertEqual(res.status, "would_reuse")
        self.assertEqual(len(res.existing_template_fields), 1)
        self.assertIsNotNone(res.comparison)
        assert res.comparison is not None
        self.assertEqual(res.comparison["matched_existing_count"], 1)
        self.assertEqual(res.comparison["missing_to_create_count"], 4)
        post_actions = [c["step"] for c in server.calls if str(c["step"]).startswith("POST:")]
        self.assertEqual(post_actions, [])

    def test_dry_run_makes_no_mutations(self) -> None:
        server = MockOtcsServer()
        raw = self._base_param()
        raw["execution"] = {"dry_run": True}
        cfg = load_param_dict(raw)
        res = TemplateOrchestrator(transport=httpx.MockTransport(server.handler)).run(cfg)

        self.assertTrue(res.dry_run)
        self.assertEqual(res.status, "would_create")
        post_actions = [c["step"] for c in server.calls if str(c["step"]).startswith("POST:")]
        self.assertEqual(post_actions, [])

    def test_publish_template_by_obj_id_runs_auth_token_publish_and_verify(self) -> None:
        server = MockOtcsServer(pre_existing_template=True)
        cfg = load_param_dict(self._base_param())
        orchestrator = TemplateOrchestrator(transport=httpx.MockTransport(server.handler))

        res = orchestrator.publish_template(
            cfg.connection,
            sql_table_name="demo4",
            template_obj_id="12155",
            parent_folder_id="11391",
            verify=True,
        )
        self.assertEqual(res.status, "published_and_verified")
        self.assertTrue(res.published)
        self.assertTrue(res.verified)
        self.assertEqual(res.template_obj_id, "12155")
        self.assertEqual(res.sql_table_name, "demo4")
        self.assertEqual(res.verify_status, "Verify Successful")

        steps = [c["step"] for c in server.calls]
        self.assertEqual(steps, ["otds_auth", "GetRequestToken", "POST:CreateTable2", "POST:CreateTable2"])
        create_table_calls = [c["fields"] for c in server.calls if c["step"] == "POST:CreateTable2"]
        self.assertEqual(create_table_calls[0]["SQLTableCreate"], "1")
        self.assertEqual(create_table_calls[0]["SQLTableName"], "demo4")
        self.assertEqual(create_table_calls[1]["SQLTableCreate"], "3")
        self.assertNotEqual(
            create_table_calls[0]["secureRequestToken"],
            create_table_calls[1]["secureRequestToken"],
        )

    def test_publish_template_resolves_obj_id_from_name_and_folder(self) -> None:
        server = MockOtcsServer(pre_existing_template=True)
        cfg = load_param_dict(self._base_param())
        orchestrator = TemplateOrchestrator(transport=httpx.MockTransport(server.handler))

        res = orchestrator.publish_template(
            cfg.connection,
            sql_table_name="demo_orders",
            template_name="Sample_Generated_Template",
            parent_folder_id="11391",
            verify=False,
        )
        self.assertEqual(res.status, "published")
        self.assertEqual(res.template_obj_id, "12155")
        self.assertEqual(res.template_name, "Sample_Generated_Template")
        self.assertTrue(res.published)
        self.assertFalse(res.verified)
        steps = [c["step"] for c in server.calls]
        self.assertEqual(steps, ["otds_auth", "GetRequestToken", "GET:browse", "POST:CreateTable2"])

    def test_verify_template_schema_compatible_and_incompatible(self) -> None:
        server = MockOtcsServer(
            pre_existing_template=True,
            published_tables={"12155": "demo4"},
        )
        cfg = load_param_dict(self._base_param())
        orchestrator = TemplateOrchestrator(transport=httpx.MockTransport(server.handler))

        ok_res = orchestrator.verify_template_schema(
            cfg.connection,
            sql_table_name="demo4",
            template_obj_id="12155",
        )
        self.assertEqual(ok_res.status, "verified")
        self.assertFalse(ok_res.published)
        self.assertTrue(ok_res.verified)

        bad_res = orchestrator.verify_template_schema(
            cfg.connection,
            sql_table_name="other_table",
            template_obj_id="12155",
        )
        self.assertEqual(bad_res.status, "not_verified")
        self.assertFalse(bad_res.verified)
        self.assertEqual(bad_res.verify_status, "Verify Failed")

    def test_full_end_to_end_flow_with_user_field_root_and_in_set(self) -> None:
        server = MockOtcsServer()
        raw = self._base_param()
        raw["fields"].append(
            {
                "type": "user",
                "name": "AssignedOwner",
                "required": True,
                "options": {"include_group": True},
            }
        )
        raw["sets"][0]["fields"].append(
            {
                "type": "user_field",
                "name": "Supervisor",
                "options": {"include_group": False},
            }
        )
        cfg = load_param_dict(raw)

        res = TemplateOrchestrator(transport=httpx.MockTransport(server.handler)).run(cfg)
        self.assertEqual(res.status, "created")
        self.assertTrue(res.verified)

        add_calls = [c["fields"] for c in server.calls if c["step"] == "POST:attrcreate2"]
        owner_add = next(f for f in add_calls if f["AttrDisplayName"] == "AssignedOwner")
        self.assertEqual(owner_add["AttrType"], "14")
        self.assertEqual(owner_add["AttrParentId"], "1")
        self.assertEqual(owner_add["SelectGroup"], "1")

        wh_item = next(a for a in res.attributes if a.name == "WorkHistory")
        sup_add = next(f for f in add_calls if f["AttrDisplayName"] == "Supervisor")
        self.assertEqual(sup_add["AttrType"], "14")
        self.assertEqual(sup_add["AttrParentId"], wh_item.assigned_set_parent_id)
        self.assertNotIn("SelectGroup", sup_add)

    def test_full_end_to_end_flow_with_integer_field_root_and_in_set(self) -> None:
        server = MockOtcsServer()
        raw = self._base_param()
        raw["fields"].append(
            {
                "type": "int",
                "name": "EmployeeAge",
                "required": True,
            }
        )
        raw["sets"][0]["fields"].append(
            {
                "type": "integer",
                "name": "YearsWorked",
                "required": False,
            }
        )
        cfg = load_param_dict(raw)

        res = TemplateOrchestrator(transport=httpx.MockTransport(server.handler)).run(cfg)
        self.assertEqual(res.status, "created")
        self.assertTrue(res.verified)

        add_calls = [c["fields"] for c in server.calls if c["step"] == "POST:attrcreate2"]
        age_add = next(f for f in add_calls if f["AttrDisplayName"] == "EmployeeAge")
        self.assertEqual(age_add["AttrType"], "2")
        self.assertEqual(age_add["AttrParentId"], "1")
        self.assertEqual(age_add["AttrRequired"], "on")

        wh_item = next(a for a in res.attributes if a.name == "WorkHistory")
        years_add = next(f for f in add_calls if f["AttrDisplayName"] == "YearsWorked")
        self.assertEqual(years_add["AttrType"], "2")
        self.assertEqual(years_add["AttrParentId"], wh_item.assigned_set_parent_id)
        self.assertNotIn("AttrRequired", years_add)

    def test_end_to_end_template_form_pipeline_and_standalone_modular_calls(self) -> None:
        server = MockOtcsServer()
        cfg = load_param_dict(self._base_param())
        orchestrator = TemplateOrchestrator(transport=httpx.MockTransport(server.handler))

        # 1. Full 8-phase end-to-end execution
        e2e = orchestrator.create_template_form_end_to_end(
            cfg,
            sql_table_name="demo4",
            verify_table=True,
            webreport_name="testing3",
            webreport_comment="Custom view",
            form_name="TestingForm",
            form_comment="Entry form",
        )
        self.assertEqual(e2e.status, "completed")
        self.assertEqual(e2e.template_obj_id, "12155")
        self.assertEqual(e2e.webreport_obj_id, "11569")
        self.assertEqual(e2e.form_obj_id, "13553")
        self.assertTrue(e2e.table_published)
        self.assertTrue(e2e.table_verified)
        self.assertEqual(e2e.template_view["template_obj_id"], "12155")
        self.assertEqual(e2e.template_view["field_count"], 5)
        view_names = {f["name"]: f for f in e2e.template_view["fields"]}
        self.assertIn("EmployeeName", view_names)
        self.assertIn("WorkHistory", view_names)
        self.assertTrue(view_names["WorkHistory"]["is_set"])
        self.assertIn("CompanyName", view_names)

        # Verify attr_id, index, sub_index, and index_path on both steps.template.attributes & template_view
        attrs_by_name = {a["name"]: a for a in e2e.steps["template"]["attributes"]}
        self.assertEqual(attrs_by_name["EmployeeName"]["index"], 1)
        self.assertIsNone(attrs_by_name["EmployeeName"]["sub_index"])
        self.assertEqual(attrs_by_name["EmployeeName"]["index_path"], "1")
        self.assertTrue(attrs_by_name["EmployeeName"]["attr_id"])

        self.assertEqual(attrs_by_name["JoiningDate"]["index"], 2)
        self.assertIsNone(attrs_by_name["JoiningDate"]["sub_index"])
        self.assertEqual(attrs_by_name["JoiningDate"]["index_path"], "2")

        self.assertEqual(attrs_by_name["WorkHistory"]["index"], 3)
        self.assertIsNone(attrs_by_name["WorkHistory"]["sub_index"])
        self.assertEqual(attrs_by_name["WorkHistory"]["index_path"], "3")

        self.assertEqual(attrs_by_name["CompanyName"]["index"], 3)
        self.assertEqual(attrs_by_name["CompanyName"]["sub_index"], 1)
        self.assertEqual(attrs_by_name["CompanyName"]["index_path"], "3.1")
        self.assertEqual(attrs_by_name["CompanyName"]["attr_id"], view_names["CompanyName"]["attr_id"])

        self.assertEqual(attrs_by_name["StartDate"]["index"], 3)
        self.assertEqual(attrs_by_name["StartDate"]["sub_index"], 2)
        self.assertEqual(attrs_by_name["StartDate"]["index_path"], "3.2")
        self.assertEqual(view_names["StartDate"]["sub_index"], 2)
        self.assertEqual(view_names["StartDate"]["index_path"], "3.2")

        # Verify strict token chaining across Form Step 1 -> Form Step 2 (00_09_01 -> 00_09_02)
        form_step2_posts = [
            c["fields"]
            for c in server.calls
            if c["step"] == "POST:create2" and c["fields"].get("objType") == "223"
        ]
        self.assertEqual(len(form_step2_posts), 1)
        self.assertEqual(form_step2_posts[0]["LL_FormView"], "testing3")
        self.assertEqual(form_step2_posts[0]["CTT_Path"], "Form And Template Creation PlayZone")

        # 2. Re-running with reuse policy reuses template, WebReport, and Form cleanly
        e2e_reuse = orchestrator.create_template_form_end_to_end(
            cfg,
            sql_table_name="demo4",
            verify_table=True,
            webreport_name="testing3",
            form_name="TestingForm",
        )
        self.assertEqual(e2e_reuse.steps["template"]["status"], "up_to_date")
        self.assertEqual(e2e_reuse.steps["webreport"]["status"], "reused_existing")
        self.assertEqual(e2e_reuse.steps["form"]["status"], "reused_existing")
        self.assertEqual(e2e_reuse.webreport_obj_id, "11569")
        self.assertEqual(e2e_reuse.form_obj_id, "13553")

        # 3. Standalone modular methods (ready for future separate endpoints)
        wr_new = orchestrator.create_webreport_view(
            cfg.connection,
            webreport_name="testing4",
            template_obj_id="12155",
            template_name=cfg.template.name,
            parent_folder_id="11391",
        )
        self.assertEqual(wr_new.status, "created")
        self.assertEqual(wr_new.webreport_obj_id, "11570")

        form_new = orchestrator.create_form(
            cfg.connection,
            form_name="TestingForm2",
            template_obj_id="12155",
            template_parent_folder_id="11391",
            webreport_name="testing4",
        )
        self.assertEqual(form_new.status, "created")
        self.assertEqual(form_new.form_obj_id, "13554")

    def test_get_otcs_rest_ticket_and_add_webreport_version_modular(self) -> None:
        cfg = load_param_dict(self._base_param())
        server = MockOtcsServer()
        orchestrator = TemplateOrchestrator(transport=httpx.MockTransport(server.handler))

        # 1. Modular standalone Function 1: get_otcs_rest_ticket (00_010)
        ticket_res = orchestrator.get_otcs_rest_ticket(cfg.connection, execution=cfg.execution)
        self.assertEqual(ticket_res.status, "authenticated")
        self.assertEqual(ticket_res.otcs_ticket, server.expected_rest_ticket)

        # 2. Combined flow: get OTCS ticket (00_010) + upload HTML/CSS/JS version (00_011)
        html_css_js = (
            "<!DOCTYPE html><html><head><style>.wr{color:red}</style></head>"
            "<body><div class='wr'>Hello ${var}</div><script>const x=1;</script></body></html>"
        )
        ver_res = orchestrator.add_webreport_version(
            cfg.connection,
            webreport_id="13753",
            html_code=html_css_js,
            filename="custom_tag.html",
            execution=cfg.execution,
        )
        self.assertEqual(ver_res.status, "version_added")
        self.assertEqual(ver_res.webreport_id, "13753")
        self.assertEqual(ver_res.version, 6)
        self.assertEqual(ver_res.version_number, 6)
        self.assertIn("6", ver_res.message)
        self.assertIn("13753", ver_res.message)

        upload_calls = [c for c in server.calls if c["step"] == "POST:add_webreport_version"]
        self.assertEqual(len(upload_calls), 1)
        self.assertEqual(upload_calls[0]["otcsticket"], server.expected_rest_ticket)
        self.assertEqual(upload_calls[0]["filename"], "custom_tag.html")
        self.assertEqual(upload_calls[0]["file_content"], html_css_js)

        # 3. Missing WebReport ID maps cleanly to TemplateNotFoundError
        with self.assertRaises(TemplateNotFoundError):
            orchestrator.add_webreport_version(
                cfg.connection,
                webreport_id="999999",
                html_code="<div>missing</div>",
                execution=cfg.execution,
            )

        # 4. Invalid REST credentials map cleanly to AuthError
        bad_cfg = load_param_dict(
            {
                **self._base_param(),
                "connection": {
                    "otds_domain": "192.168.1.89:8080",
                    "otcs_domain": "192.168.1.89",
                    "username": "Admin",
                    "password": "wrong_password",
                },
            }
        )
        with self.assertRaises(AuthError):
            orchestrator.add_webreport_version(
                bad_cfg.connection,
                webreport_id="13753",
                html_code="<div>bad auth</div>",
                execution=bad_cfg.execution,
            )

    def test_dynamic_form_data_crud_across_different_forms_and_sets(self) -> None:
        cfg = load_param_dict(self._base_param())
        server = MockOtcsServer()
        orchestrator = TemplateOrchestrator(transport=httpx.MockTransport(server.handler))

        # 1. Endpoint 1: Get Form Fields (no Set: 14681, with Set: 15054)
        f14681 = orchestrator.get_form_fields(
            cfg.connection, form_id="14681", execution=cfg.execution
        )
        self.assertEqual(f14681.status, "ok")
        self.assertEqual(f14681.form_id, "14681")
        self.assertEqual(f14681.parent_folder_id, "14989")
        self.assertEqual(f14681.set_count, 0)
        self.assertEqual(f14681.field_map["_1_1_2_1"], "document_number")
        self.assertEqual(f14681.field_map["_1_1_16_1"], "created_by")
        self.assertEqual(f14681.field_map["_1_1_17_1"], "created_on")
        # Confirm OTDS auth + GetRequestToken ran (never REST auth)
        self.assertTrue(any(c["step"] == "otds_auth" for c in server.calls))
        self.assertTrue(any(c["step"] == "GetRequestToken" for c in server.calls))
        self.assertFalse(any(c["step"] == "POST:rest_auth" for c in server.calls))

        f15054 = orchestrator.get_form_fields(
            cfg.connection, form_id="15054", execution=cfg.execution
        )
        self.assertEqual(f15054.set_count, 1)
        self.assertEqual(f15054.field_map["_1_1_2_1"], "ojt")
        self.assertEqual(f15054.field_map["_1_1_4_1_5_1"], "ojt_revision")
        self.assertEqual(f15054.field_map["_1_1_4_1_9_1"], "qa_review_initials_date")

        # 2. Endpoint 3 Dry-Run makes zero POST form.dispatch calls
        before_posts = len([c for c in server.calls if str(c["step"]).startswith("POST:")])
        dry = orchestrator.submit_form_record(
            cfg.connection,
            form_id="15054",
            fields_data={"ojt": "OJT-DRY"},
            sets_data={"logbook_entries": [{"ojt_revision": "R1"}]},
            execution=load_param_dict({**self._base_param(), "execution": {"dry_run": True}}).execution,
        )
        self.assertEqual(dry.status, "would_submit")
        self.assertTrue(dry.dry_run)
        after_dry_posts = len([c for c in server.calls if str(c["step"]).startswith("POST:")])
        self.assertEqual(before_posts, after_dry_posts)

        # 3. Endpoint 3 Insert w/ Multi-Row Set (triggers AttrValueAdd before form.dispatch)
        created = orchestrator.submit_form_record(
            cfg.connection,
            form_id="15054",
            fields_data={"ojt": "OJT-NEW", "ojt_title": "Dynamic Multi Row"},
            sets_data={
                "logbook_entries": [
                    {
                        "ojt_revision": "Rev A",
                        "trainee_employee_no": "101",
                        "date_of_completed_training": "2026-12-20",
                        "qa_review_initials_date": {"id": "1000", "name": "Admin"},
                    },
                    {
                        "ojt_revision": "Rev B",
                        "trainee_employee_no": "102",
                        "date_of_completed_training": "2026-12-21",
                    },
                ]
            },
            execution=cfg.execution,
        )
        self.assertEqual(created.status, "submitted")
        self.assertEqual(created.mode, "create")
        self.assertIn("created successfully", created.message)

        # 4. Endpoint 4 List Data: max_seq=2 & returns ONLY main fields with field_id (no Set)
        listed_15054 = orchestrator.list_form_data(
            cfg.connection, form_id="15054", execution=cfg.execution
        )
        self.assertEqual(listed_15054.layout_type, "section_cards")
        self.assertEqual(listed_15054.max_seq, 2)
        self.assertEqual(listed_15054.total_records, 2)
        self.assertEqual(listed_15054.main_field_map, {"_1_1_2_1": "ojt", "_1_1_3_1": "ojt_title"})
        rec2_main = {f["field_name"]: f for f in listed_15054.records[1]["fields"]}
        self.assertEqual(rec2_main["ojt"]["field_id"], "_1_1_2_1")
        self.assertEqual(rec2_main["ojt"]["field_value"], "OJT-NEW")
        self.assertNotIn("ojt_revision", rec2_main)

        # 5. Endpoint 2 Edit Form Record (includes Set rows and values)
        edited_15054 = orchestrator.edit_form_record(
            cfg.connection, form_id="15054", ll_seq=2, execution=cfg.execution
        )
        self.assertEqual(edited_15054.ll_seq, 2)
        by_id = {f["field_id"]: f for f in edited_15054.fields}
        self.assertEqual(by_id["_1_1_2_1"]["field_value"], "OJT-NEW")
        self.assertEqual(by_id["_1_1_4_2_5_1"]["field_value"], "Rev B")
        self.assertEqual(by_id["_1_1_4_1_9_1"]["field_value"], {"id": "1000", "name": "Admin"})

        # 6. Endpoint 3 Update Record (field_id key + shrinking Set row via AttrValueDelete + partial fields)
        updated = orchestrator.submit_form_record(
            cfg.connection,
            form_id="15054",
            ll_seq=2,
            fields_data={"_1_1_2_1": "OJT-UPDATED"},
            sets_data={"logbook_entries": [{"ojt_revision": "Rev Single", "trainee_employee_no": "999"}]},
            execution=cfg.execution,
        )
        self.assertEqual(updated.status, "submitted")
        self.assertEqual(updated.mode, "update")
        self.assertEqual(updated.ll_seq, 2)
        self.assertIn("LL_seq=2", updated.message)

        after_upd = orchestrator.edit_form_record(
            cfg.connection, form_id="15054", ll_seq=2, execution=cfg.execution
        )
        after_map = {f["field_name"]: f["field_value"] for f in after_upd.fields}
        self.assertEqual(after_map["ojt"], "OJT-UPDATED")
        self.assertEqual(after_map["ojt_title"], "Dynamic Multi Row")  # untouched field preserved
        self.assertEqual(after_upd.sets[0]["row_count"], 1)

        # 7. Tabular (14681) + Empty Form (15999) ListData
        listed_14681 = orchestrator.list_form_data(
            cfg.connection, form_id="14681", execution=cfg.execution
        )
        self.assertEqual(listed_14681.layout_type, "tabular")
        self.assertEqual(listed_14681.max_seq, 2)
        rec1_fields = {f["field_name"]: f for f in listed_14681.records[0]["fields"]}
        self.assertEqual(rec1_fields["document_number"]["field_id"], "_1_1_2_1")
        self.assertEqual(rec1_fields["created_by"]["field_value"], "Admin")

        listed_empty = orchestrator.list_form_data(
            cfg.connection, form_id="15999", execution=cfg.execution
        )
        self.assertEqual(listed_empty.layout_type, "empty")
        self.assertEqual(listed_empty.max_seq, 0)
        self.assertEqual(listed_empty.main_field_map, {"_1_1_2_1": "sample_code"})

    def test_submit_form_15210_without_parent_folder_id_uses_valid_listdata_nexturl(self) -> None:
        server = MockOtcsServer()
        cfg = load_param_dict(self._base_param())
        orchestrator = TemplateOrchestrator(transport=httpx.MockTransport(server.handler))

        # Helper contract: ListData on Form ID when folder_id omitted; browse when folder_id given
        self.assertEqual(
            TemplateOrchestrator._build_form_next_url(
                cfg.connection, folder_id=None, form_id="15210"
            ),
            "/otcs/cs.exe?func=ll&objId=15210&objAction=ListData",
        )
        self.assertEqual(
            TemplateOrchestrator._build_form_next_url(
                cfg.connection, folder_id="14339", form_id="15210"
            ),
            "/otcs/cs.exe?func=ll&objId=14339&objAction=browse&viewType=1",
        )

        # Regression for error_log1.log: submit 14-field Form 15210 without parent_folder_id
        res = orchestrator.submit_form_record(
            cfg.connection,
            form_id="15210",
            fields_data={
                "starting_date": "2026-12-18",
                "name_of_instruments": "HPLC System 01",
                "instrument_id": "QC-HPLC-001",
                "data_path": "/archive/qc-hplc-001/2026",
                "type_of_archival": "Yearly Archival",
                "backup_required": "Yes",
                "archival_verification_required": "Yes",
                "justification": "Annual GxP raw chromatography data archival for audit readiness.",
                "requested_by_initials_date": {"id": "1000", "name": "Admin"},
                "approved_by_qc": {"id": "1000", "name": "Admin"},
                "approved_by_aqa": {"id": "1000", "name": "Admin"},
                "remarks_by_it_designee": "Verified backup integrity and checksums.",
                "performed_by_it": {"id": "1000", "name": "Admin"},
                "checked_by_qc_initials_date": {"id": "1000", "name": "Admin"},
            },
            execution=cfg.execution,
        )
        self.assertEqual(res.status, "submitted")
        self.assertEqual(res.mode, "create")
        self.assertEqual(res.parent_folder_id, "14339")
        self.assertIn("List Data for Form", res.redirect_title or "")

        edit_calls = [c for c in server.calls if c["step"] == "GET:EditForm"]
        self.assertTrue(edit_calls)
        self.assertEqual(
            edit_calls[-1]["params"]["nexturl"],
            "/otcs/cs.exe?func=ll&objId=15210&objAction=ListData",
        )

        # Also verify explicit parent_folder_id uses folder browse nexturl cleanly
        res_with_folder = orchestrator.submit_form_record(
            cfg.connection,
            form_id="15210",
            parent_folder_id="14339",
            fields_data={"name_of_instruments": "LC-MS 02"},
            execution=cfg.execution,
        )
        self.assertEqual(res_with_folder.status, "submitted")
        self.assertEqual(
            [c for c in server.calls if c["step"] == "GET:EditForm"][-1]["params"]["nexturl"],
            "/otcs/cs.exe?func=ll&objId=14339&objAction=browse&viewType=1",
        )

    def test_get_template_sql_schema_returns_tables_fields_and_queries(self) -> None:
        server = MockOtcsServer(pre_existing_template=True)
        cfg = load_param_dict(self._base_param())
        orchestrator = TemplateOrchestrator(transport=httpx.MockTransport(server.handler))

        # 1. Resolve dynamically by template_name + parent_folder_id
        sql_res = orchestrator.get_template_sql_schema(
            cfg.connection,
            sql_table_name="demo4",
            template_name="Sample_Generated_Template",
            parent_folder_id="11391",
            execution=cfg.execution,
        )
        self.assertEqual(sql_res.status, "ok")
        self.assertEqual(sql_res.template_obj_id, "12155")
        self.assertEqual(sql_res.table_count, 2)
        self.assertEqual(sql_res.main_table["table_name"], "demo4")
        self.assertEqual(
            sql_res.main_table["fields"],
            ["EmployeeName", "JoiningDate", "AddressNotes", "EmployeeName1"],
        )
        self.assertIn("FROM demo4", sql_res.main_table["select_query"])
        self.assertEqual(len(sql_res.set_tables), 1)
        self.assertEqual(sql_res.set_tables[0]["table_name"], "demo4WorkHistory")
        self.assertEqual(sql_res.set_tables[0]["set_name"], "WorkHistory")
        self.assertEqual(
            sql_res.set_tables[0]["fields"],
            ["CompanyName", "StartDate", "Responsibilities"],
        )
        self.assertIn("FROM demo4WorkHistory", sql_res.set_tables[0]["select_query"])
        self.assertIn("LEFT JOIN demo4WorkHistory s1", sql_res.combined_read_query)

        sql_posts = [
            c["fields"]
            for c in server.calls
            if c["step"] == "POST:CreateTable2" and c["fields"].get("SQLTableCreate") == "4"
        ]
        self.assertEqual(len(sql_posts), 1)
        self.assertEqual(sql_posts[0]["objID"], "12155")
        self.assertEqual(sql_posts[0]["SQLTableName"], "demo4")

    def test_create_template_form_v2_12_steps_and_master_scsfb_form(self) -> None:
        server = MockOtcsServer()
        orch = TemplateOrchestrator(transport=httpx.MockTransport(server.handler))
        env_vars = {
            "OTDS_DOMAIN": "192.168.1.89:8080",
            "OTCS_DOMAIN": "192.168.1.89",
            "OTCS_USERNAME": "Admin",
            "OTCS_PASSWORD": "secret",
            "OTCS_ROOT_PARENT_FOLDER_ID": "11391",
            "OTCS_DASHBOARD_WEBR_ORIGINAL_ID": "10707",
            "OTCS_MASTER_FORM_ID": "16616",
            "OTCS_CONFIG_FILENAME": "configuration.txt",
            "OTCS_VERIFY_TABLE_WEBR_ID": "33168",
        }
        raw_v2 = {
            "folder": {"name": "Qualified_Form_Pkg"},
            "template": {"name": "Qualified_Tpl"},
            "fields": [
                {"type": "text", "name": "EmployeeName", "label": "Employee Full Name"},
                {"type": "date", "name": "JoiningDate"},
                {
                    "type": "set",
                    "name": "WorkHistory",
                    "label": "Work History Section",
                    "fields": [{"type": "text", "name": "CompanyName", "label": "Company Label"}],
                },
            ],
            "table": {"sql_table_name": "qual_main_tbl", "verify": True},
            "webreport": {"name": "Qualified_Custom_WR"},
            "form": {"name": "Qualified_Form"},
            "config_file": {"extra_data": {"department": "QA", "api_secret_token": "MUST_REDACT"}},
        }
        with patch.dict(os.environ, env_vars, clear=True):
            req = TemplateFormCreateV2Request.model_validate(raw_v2)

        res = orch.create_template_form_v2_end_to_end(
            connection=req.connection,
            execution=req.execution,
            root_parent_folder_id=req.folder.parent_id,
            folder_name=req.folder.name or req.template.name,
            folder_on_exists=req.folder.on_exists,
            validate_folder_unique=req.folder.validate_unique,
            attachments_folder_name=req.attachments_folder.name,
            attachments_folder_on_exists=req.attachments_folder.on_exists,
            create_attachments_folder=req.attachments_folder.enabled,
            template_param_builder=lambda fid: req.to_param_config(parent_folder_id=fid),
            sql_table_name=req.table.sql_table_name if req.table else None,
            verify_table=req.table.verify if req.table else False,
            validate_table_unique=req.table.validate_unique if req.table else False,
            verify_table_webreport_id=req.table.verify_table_webreport_id if req.table else None,
            webreport_name=req.webreport.name,
            webreport_comment=req.webreport.comment,
            reportview_list=req.webreport.reportview_list,
            webreport_on_exists=req.webreport.on_exists,
            form_name=req.form.name,
            form_comment=req.form.comment,
            form_parent_folder_id=req.form.parent_folder_id,
            storage_mechanism=req.form.storage_mechanism,
            submit_mechanism=req.form.submit_mechanism,
            form_on_exists=req.form.on_exists,
            copy_webreport_original_id=req.copy_webreport.original_id,
            copy_webreport_name=req.copy_webreport.name,
            copy_webreport_on_exists=req.copy_webreport.on_exists,
            config_filename=req.config_file.filename,
            config_on_exists=req.config_file.on_exists,
            config_extra_data=req.config_file.extra_data,
            master_form_id=req.master_record.form_id,
            master_ll_seq=req.master_record.ll_seq,
            master_is_active=req.master_record.is_active,
            master_populate_modified_on_create=req.master_record.populate_modified_on_create,
            master_fields_overrides=req.master_record.fields,
        )

        self.assertEqual(res.status, "completed")
        self.assertEqual(res.root_parent_folder_id, "11391")
        self.assertEqual(res.created_folder_id, "16106")
        self.assertEqual(res.attachments_folder_id, "16107")
        self.assertEqual(res.attachments_folder_name, "Attachments")
        self.assertEqual(res.template_obj_id, "12155")
        self.assertEqual(res.webreport_obj_id, "11569")
        self.assertEqual(res.form_obj_id, "13553")
        self.assertEqual(res.submit_mechanism, "1")
        self.assertEqual(res.copied_webreport_id, "16108")
        self.assertEqual(res.copied_webreport_name, "Generate Dashboard WR")
        self.assertEqual(res.config_file_id, "16109")
        self.assertEqual(res.master_form_id, "16616")
        self.assertTrue(res.master_record_submitted)
        self.assertTrue(res.table_published)
        self.assertTrue(res.table_verified)

        # Verify step call sequence order across REST + OTCS classic flows
        steps_seq = [c["step"] for c in server.calls]
        idx_rest = steps_seq.index("POST:rest_auth")
        idx_val_folder = steps_seq.index("POST:v1_validate_node_names")
        idx_val_table = steps_seq.index("POST:v1_verify_table_name")
        idx_folder = next(
            i for i, c in enumerate(server.calls)
            if c["step"] == "POST:v2_nodes" and c["fields"].get("type") == "0"
        )
        idx_att = next(
            i
            for i, c in enumerate(server.calls)
            if c["step"] == "POST:v2_nodes"
            and c["fields"].get("type") == "0"
            and c["fields"].get("name") == "Attachments"
        )
        idx_otds = steps_seq.index("otds_auth")
        idx_tok = steps_seq.index("GetRequestToken")
        idx_copy = next(
            i for i, c in enumerate(server.calls)
            if c["step"] == "POST:v2_nodes" and "original_id" in c["fields"]
        )
        idx_cfg = next(
            i for i, c in enumerate(server.calls)
            if c["step"] == "POST:v2_nodes" and c["fields"].get("type") == "144"
        )
        idx_master_get = next(
            i for i, c in enumerate(server.calls)
            if c["step"] == "GET:EditForm" and c["params"].get("objid") == "16616"
        )
        idx_master_post = len(steps_seq) - 1 - steps_seq[::-1].index("POST:")
        self.assertLess(idx_rest, idx_val_folder)
        self.assertLess(idx_val_folder, idx_val_table)
        self.assertLess(idx_val_table, idx_folder)
        self.assertLess(idx_folder, idx_att)
        self.assertLess(idx_att, idx_otds)
        self.assertLess(idx_otds, idx_tok)
        self.assertLess(idx_tok, idx_copy)
        self.assertLess(idx_copy, idx_cfg)
        self.assertLess(idx_cfg, idx_master_get)
        self.assertLess(idx_master_get, idx_master_post)

        # Ensure OTCS attribute payloads never received label/labels metadata
        attr_calls = [
            c["fields"]
            for c in server.calls
            if c["step"] in ("POST:AttrCreate", "POST:attrcreate2")
        ]
        self.assertGreater(len(attr_calls), 0)
        for attr_call in attr_calls:
            self.assertNotIn("label", attr_call)
            self.assertNotIn("labels", attr_call)

        # Inspect uploaded configuration.txt JSON contents & ensure zero secrets leaked
        cfg_node = server.v2_nodes["16109"]
        cfg_text = str(cfg_node["content"])
        self.assertNotIn('"secret"', cfg_text)
        self.assertNotIn("MUST_REDACT", cfg_text)
        self.assertNotIn("OTCS_REST_TICKET", cfg_text)
        cfg_json = json.loads(cfg_text)
        self.assertEqual(cfg_json["parent_id"], "11391")
        self.assertEqual(cfg_json["folder_id"], "16106")
        self.assertEqual(cfg_json["attachments_folder_id"], "16107")
        self.assertEqual(cfg_json["attachments_folder_name"], "Attachments")
        self.assertEqual(cfg_json["attachments_folder"]["folder_id"], "16107")
        self.assertEqual(cfg_json["template_id"], "12155")
        self.assertEqual(cfg_json["form_id"], "13553")
        self.assertEqual(cfg_json["webreport_view_id"], "11569")
        self.assertEqual(cfg_json["dashboard_id"], "16108")
        self.assertEqual(cfg_json["tables"]["storage_mode"], "relational_table")
        self.assertEqual(cfg_json["tables"]["submit_mechanism"], "1")
        self.assertEqual(cfg_json["tables"]["main_table_name"], "qual_main_tbl")
        self.assertIn("qual_main_tblWorkHistory", cfg_json["tables"]["table_names"])
        self.assertEqual(len(cfg_json["template_info"]["root_fields"]), 2)
        self.assertEqual(cfg_json["template_info"]["root_fields"][0]["label"], "Employee Full Name")
        self.assertIsNone(cfg_json["template_info"]["root_fields"][1]["label"])
        self.assertEqual(len(cfg_json["template_info"]["sets"]), 1)
        self.assertEqual(cfg_json["template_info"]["sets"][0]["label"], "Work History Section")
        self.assertEqual(cfg_json["template_info"]["sets"][0]["fields"][0]["sub_index"], 1)
        self.assertEqual(cfg_json["template_info"]["sets"][0]["fields"][0]["label"], "Company Label")
        self.assertEqual(cfg_json["metadata"]["department"], "QA")

        # Inspect submitted Master Form scsfb_form_master row
        self.assertEqual(len(server.form_records["16616"]), 1)
        m_fields = server.form_records["16616"][0]["fields"]
        self.assertEqual(m_fields["root_id"], "11391")
        self.assertEqual(m_fields["folder_id"], "16106")
        self.assertEqual(m_fields["template_id"], "12155")
        self.assertEqual(m_fields["form_id"], "13553")
        self.assertEqual(m_fields["custom_view_wrid"], "11569")
        self.assertEqual(m_fields["config_text_fileid"], "16109")
        self.assertEqual(m_fields["dashboard_wrid"], "16108")
        self.assertEqual(m_fields["main_template_tblname"], "qual_main_tbl")
        self.assertEqual(m_fields["is_active"], "true")
        self.assertEqual(m_fields["created_by"], 1000)
        self.assertIsNotNone(m_fields["created_on"])
        self.assertIsNone(m_fields["modified_by"])
        self.assertIsNone(m_fields["updated_on"])

    def test_create_template_form_v2_reuse_config_version_and_ticket_refresh(self) -> None:
        server = MockOtcsServer()
        orch = TemplateOrchestrator(transport=httpx.MockTransport(server.handler))
        env_vars = {
            "OTDS_DOMAIN": "192.168.1.89:8080",
            "OTCS_DOMAIN": "192.168.1.89",
            "OTCS_USERNAME": "Admin",
            "OTCS_PASSWORD": "secret",
            "OTCS_ROOT_PARENT_FOLDER_ID": "11391",
            "OTCS_DASHBOARD_WEBR_ORIGINAL_ID": "10707",
            "OTCS_MASTER_FORM_ID": "16616",
            "OTCS_CONFIG_FILENAME": "configuration.txt",
            "OTCS_VERIFY_TABLE_WEBR_ID": "33168",
        }
        raw_v2 = {
            "folder": {"name": "Reuse_Pkg", "on_exists": "reuse", "validate_unique": False},
            "template": {"name": "Reuse_Tpl", "on_exists": "reuse"},
            "fields": [{"type": "text", "name": "EmployeeName"}],
            "table": {"sql_table_name": "reuse_tbl", "verify": True, "validate_unique": False},
            "webreport": {"name": "Reuse_WR", "on_exists": "reuse"},
            "form": {"name": "Reuse_Form", "on_exists": "reuse"},
            "copy_webreport": {"on_exists": "reuse"},
            "config_file": {"on_exists": "update_version"},
        }
        with patch.dict(os.environ, env_vars, clear=True):
            req = TemplateFormCreateV2Request.model_validate(raw_v2)

        def _invoke():
            return orch.create_template_form_v2_end_to_end(
                connection=req.connection,
                execution=req.execution,
                root_parent_folder_id=req.folder.parent_id,
                folder_name=req.folder.name or req.template.name,
                folder_on_exists=req.folder.on_exists,
                validate_folder_unique=req.folder.validate_unique,
                attachments_folder_name=req.attachments_folder.name,
                attachments_folder_on_exists=req.attachments_folder.on_exists,
                create_attachments_folder=req.attachments_folder.enabled,
                template_param_builder=lambda fid: req.to_param_config(parent_folder_id=fid),
                sql_table_name=req.table.sql_table_name,
                verify_table=req.table.verify,
                validate_table_unique=req.table.validate_unique,
                verify_table_webreport_id=req.table.verify_table_webreport_id,
                webreport_name=req.webreport.name,
                webreport_comment=req.webreport.comment,
                reportview_list=req.webreport.reportview_list,
                webreport_on_exists=req.webreport.on_exists,
                form_name=req.form.name,
                form_comment=req.form.comment,
                form_parent_folder_id=req.form.parent_folder_id,
                storage_mechanism=req.form.storage_mechanism,
                submit_mechanism=req.form.submit_mechanism,
                form_on_exists=req.form.on_exists,
                copy_webreport_original_id=req.copy_webreport.original_id,
                copy_webreport_name=req.copy_webreport.name,
                copy_webreport_on_exists=req.copy_webreport.on_exists,
                config_filename=req.config_file.filename,
                config_on_exists=req.config_file.on_exists,
                config_extra_data=req.config_file.extra_data,
                master_form_id=req.master_record.form_id,
                master_ll_seq=req.master_record.ll_seq,
                master_is_active=req.master_record.is_active,
                master_populate_modified_on_create=req.master_record.populate_modified_on_create,
                master_fields_overrides=req.master_record.fields,
            )

        res1 = _invoke()
        self.assertEqual(res1.created_folder_id, "16106")
        self.assertEqual(res1.attachments_folder_id, "16107")
        self.assertEqual(len(server.v2_versions["16109"]), 1)

        # Simulate expired OTCSTicket before second run's first REST v2 POST after rest_auth
        # Folder & Attachments are reused, dashboard reused, config file version updated!
        server.fail_next_v2_with_401 = True
        res2 = _invoke()
        self.assertEqual(res2.steps["folder"]["status"], "reused")
        self.assertEqual(res2.steps["attachments_folder"]["status"], "reused")
        self.assertEqual(res2.steps["copy_webreport"]["status"], "reused")
        self.assertEqual(res2.steps["config_file"]["status"], "version_updated")
        self.assertEqual(res2.created_folder_id, "16106")
        self.assertEqual(res2.attachments_folder_id, "16107")
        self.assertEqual(res2.copied_webreport_id, "16108")
        self.assertEqual(res2.config_file_id, "16109")
        self.assertEqual(len(server.v2_versions["16109"]), 2)

    def test_v2_pre_validation_fails_fast_on_existing_folder_or_table(self) -> None:
        conn = ConnectionConfig(
            otds_domain="192.168.1.89:8080",
            otcs_domain="192.168.1.89",
            username="Admin",
            password="secret",
        )
        live_exec = ExecutionConfig(dry_run=False, audit_log=False)

        # 1. Existing folder under root folder stops immediately at Step 1b before table check or folder create
        folder_srv = MockOtcsServer()
        folder_srv.v2_nodes["99999"] = {
            "id": 99999,
            "name": "Existing_Pkg",
            "parent_id": 11391,
            "type": 0,
            "type_name": "Folder",
        }
        orch_f = TemplateOrchestrator(transport=httpx.MockTransport(folder_srv.handler))
        tpl_param_f = load_param_dict(
            {
                "connection": {"otds_domain": "192.168.1.89:8080", "otcs_domain": "192.168.1.89", "username": "Admin", "password": "secret"},
                "template": {"name": "New_Tpl", "parent_folder_id": "99999"},
                "fields": [{"type": "text", "name": "f1"}],
            }
        )
        with self.assertRaises(TemplateExistsError):
            orch_f.create_template_form_v2_end_to_end(
                connection=conn,
                execution=live_exec,
                root_parent_folder_id="11391",
                folder_name="Existing_Pkg",
                template_param_builder=lambda fid: tpl_param_f,
                sql_table_name="unused_tbl_name",
                verify_table_webreport_id="33168",
                webreport_name="WR1",
                form_name="F1",
                copy_webreport_original_id="10707",
                master_form_id="16616",
            )
        f_steps = [c["step"] for c in folder_srv.calls]
        self.assertEqual(f_steps, ["POST:rest_auth", "POST:v1_validate_node_names"])

        # 2. New folder + existing SQL table stops immediately at Step 1c before creating folder or template
        tbl_srv = MockOtcsServer(existing_sql_tables={"already_taken_tbl"})
        orch_t = TemplateOrchestrator(transport=httpx.MockTransport(tbl_srv.handler))
        with self.assertRaises(TemplateExistsError):
            orch_t.create_template_form_v2_end_to_end(
                connection=conn,
                execution=live_exec,
                root_parent_folder_id="11391",
                folder_name="Brand_New_Pkg",
                template_param_builder=lambda fid: tpl_param_f,
                sql_table_name="already_taken_tbl",
                verify_table_webreport_id="33168",
                webreport_name="WR1",
                form_name="F1",
                copy_webreport_original_id="10707",
                master_form_id="16616",
            )
        t_steps = [c["step"] for c in tbl_srv.calls]
        self.assertEqual(
            t_steps,
            ["POST:rest_auth", "POST:v1_validate_node_names", "POST:v1_verify_table_name"],
        )

    def test_v2_blob_data_mode_submit_mechanism_3_labels_disambiguation_and_attachments(self) -> None:
        server = MockOtcsServer()
        orch = TemplateOrchestrator(transport=httpx.MockTransport(server.handler))
        # OTCS_VERIFY_TABLE_WEBR_ID omitted intentionally in BlobData mode
        blob_env = {
            "OTDS_DOMAIN": "192.168.1.89:8080",
            "OTCS_DOMAIN": "192.168.1.89",
            "OTCS_USERNAME": "Admin",
            "OTCS_PASSWORD": "secret",
            "OTCS_ROOT_PARENT_FOLDER_ID": "11391",
            "OTCS_DASHBOARD_WEBR_ORIGINAL_ID": "10707",
            "OTCS_MASTER_FORM_ID": "16616",
            "OTCS_CONFIG_FILENAME": "configuration.txt",
        }
        raw_blob = {
            "folder": {"name": "Blob_Data_Pkg"},
            "template": {"name": "Blob_Data_Tpl"},
            "fields": [
                {"type": "text", "name": "notes", "label": "Root Notes"},
                {
                    "type": "set",
                    "name": "SetA",
                    "label": "First Section",
                    "fields": [{"type": "text", "name": "notes", "label": "Set A Notes"}],
                },
                {
                    "type": "set",
                    "name": "SetB",
                    "labels": {"en": "Second Section"},
                    "fields": [{"type": "text", "name": "notes", "label": "Set B Notes"}],
                },
            ],
            "webreport": {"name": "Blob_WR"},
            "form": {"name": "Blob_Form", "submit_mechanism": 3},
            "attachments_folder": {"name": "Attachments"},
        }
        with patch.dict(os.environ, blob_env, clear=True):
            req = TemplateFormCreateV2Request.model_validate(raw_blob)

        # Reject invalid combinations before making any HTTP calls
        with self.assertRaises(ConfigValidationError):
            orch.create_template_form_v2_end_to_end(
                connection=req.connection,
                execution=req.execution,
                root_parent_folder_id=req.folder.parent_id,
                folder_name="Invalid_NoTable_Mech1",
                template_param_builder=lambda fid: req.to_param_config(parent_folder_id=fid),
                sql_table_name=None,
                submit_mechanism="1",
                webreport_name="W1",
                form_name="F1",
                copy_webreport_original_id="10707",
                master_form_id="16616",
            )
        with self.assertRaises(ConfigValidationError):
            orch.create_template_form_v2_end_to_end(
                connection=req.connection,
                execution=req.execution,
                root_parent_folder_id=req.folder.parent_id,
                folder_name="Invalid_Table_Mech3",
                template_param_builder=lambda fid: req.to_param_config(parent_folder_id=fid),
                sql_table_name="some_tbl",
                submit_mechanism="3",
                webreport_name="W1",
                form_name="F1",
                copy_webreport_original_id="10707",
                master_form_id="16616",
            )
        self.assertEqual(len(server.calls), 0)

        res = orch.create_template_form_v2_end_to_end(
            connection=req.connection,
            execution=req.execution,
            root_parent_folder_id=req.folder.parent_id,
            folder_name=req.folder.name or req.template.name,
            folder_on_exists=req.folder.on_exists,
            validate_folder_unique=req.folder.validate_unique,
            attachments_folder_name=req.attachments_folder.name,
            attachments_folder_on_exists=req.attachments_folder.on_exists,
            create_attachments_folder=req.attachments_folder.enabled,
            template_param_builder=lambda fid: req.to_param_config(parent_folder_id=fid),
            sql_table_name=None,
            verify_table=False,
            validate_table_unique=False,
            verify_table_webreport_id=None,
            webreport_name=req.webreport.name,
            webreport_comment=req.webreport.comment,
            reportview_list=req.webreport.reportview_list,
            webreport_on_exists=req.webreport.on_exists,
            form_name=req.form.name,
            form_comment=req.form.comment,
            form_parent_folder_id=req.form.parent_folder_id,
            storage_mechanism=req.form.storage_mechanism,
            submit_mechanism=req.form.submit_mechanism,
            form_on_exists=req.form.on_exists,
            copy_webreport_original_id=req.copy_webreport.original_id,
            copy_webreport_name=req.copy_webreport.name,
            copy_webreport_on_exists=req.copy_webreport.on_exists,
            config_filename=req.config_file.filename,
            config_on_exists=req.config_file.on_exists,
            config_extra_data=req.config_file.extra_data,
            master_form_id=req.master_record.form_id,
            master_ll_seq=req.master_record.ll_seq,
            master_is_active=req.master_record.is_active,
            master_populate_modified_on_create=req.master_record.populate_modified_on_create,
            master_fields_overrides=req.master_record.fields,
        )

        self.assertEqual(res.status, "completed")
        self.assertEqual(res.submit_mechanism, "3")
        self.assertFalse(res.table_published)
        self.assertFalse(res.table_verified)
        self.assertEqual(res.steps["table_validation"]["status"], "skipped_no_table_name")
        self.assertEqual(res.steps["table"]["status"], "skipped_blob_storage")
        self.assertIn("BlobData", str(res.steps["table"]["verify_status"]))
        self.assertEqual(res.steps["table"]["storage_mode"], "blob_data")
        self.assertEqual(res.steps["table"]["sql_table_name"], "BlobData")

        # Assert zero SQL table creation/verification calls were dispatched
        self.assertFalse(any(c["step"] == "POST:v1_verify_table_name" for c in server.calls))
        self.assertFalse(any(c["step"] == "POST:CreateTable2" for c in server.calls))

        # Assert LL_SubmitMech="3" flowed into BOTH MakeForm step 1 (create) and step 2 (create2)
        make_form_s1 = next(
            c["fields"] for c in server.calls if c["step"] == "POST:create" and c["fields"].get("objType") == "223"
        )
        make_form_s2 = next(
            c["fields"] for c in server.calls if c["step"] == "POST:create2" and c["fields"].get("objType") == "223"
        )
        self.assertEqual(make_form_s1["LL_SubmitMech"], "3")
        self.assertEqual(make_form_s2["LL_SubmitMech"], "3")

        # Inspect configuration.txt for scoped labels across root and identically named set fields
        cfg_json = json.loads(str(server.v2_nodes[res.config_file_id]["content"]))
        self.assertEqual(cfg_json["attachments_folder_id"], res.attachments_folder_id)
        self.assertEqual(cfg_json["attachments_folder_name"], "Attachments")
        self.assertEqual(cfg_json["tables"]["storage_mode"], "blob_data")
        self.assertFalse(cfg_json["tables"]["custom_table_created"])
        self.assertEqual(cfg_json["tables"]["submit_mechanism"], "3")
        self.assertEqual(cfg_json["tables"]["main_table_name"], "BlobData")
        self.assertEqual(cfg_json["template_info"]["root_fields"][0]["label"], "Root Notes")
        sets_by_name = {s["name"]: s for s in cfg_json["template_info"]["sets"]}
        self.assertEqual(sets_by_name["SetA"]["label"], "First Section")
        self.assertEqual(sets_by_name["SetA"]["fields"][0]["label"], "Set A Notes")
        self.assertEqual(sets_by_name["SetB"]["label"], {"en": "Second Section"})
        self.assertEqual(sets_by_name["SetB"]["fields"][0]["label"], "Set B Notes")

        # Master form scsfb_form_master stores BlobData as main_template_tblname
        m_fields = server.form_records["16616"][0]["fields"]
        self.assertEqual(m_fields["main_template_tblname"], "BlobData")

    def test_standalone_v2_pre_validation_helpers(self) -> None:
        server = MockOtcsServer(existing_sql_tables={"Taken_Table"})
        server.v2_nodes["55501"] = {
            "id": 55501,
            "name": "ExistingFolder",
            "parent_id": 11391,
            "type": 0,
            "type_name": "Folder",
        }
        orch = TemplateOrchestrator(transport=httpx.MockTransport(server.handler))
        conn = ConnectionConfig(
            otds_domain="192.168.1.89:8080",
            otcs_domain="192.168.1.89",
            username="Admin",
            password="secret",
        )
        live_exec = ExecutionConfig(dry_run=False, audit_log=False)

        self.assertEqual(
            orch.validate_node_names(conn, parent_id="11391", names=["FreeFolder"], execution=live_exec),
            [],
        )
        self.assertEqual(
            orch.validate_node_names(conn, parent_id="11391", names=["ExistingFolder"], execution=live_exec),
            [{"id": "55501", "name": "ExistingFolder"}],
        )
        self.assertFalse(
            orch.validate_table_name(conn, verify_webreport_id="33168", sql_table_name="Free_Table", execution=live_exec)
        )
        self.assertTrue(
            orch.validate_table_name(conn, verify_webreport_id="33168", sql_table_name="Taken_Table", execution=live_exec)
        )

    def test_standalone_v2_node_helpers(self) -> None:
        server = MockOtcsServer()
        orch = TemplateOrchestrator(transport=httpx.MockTransport(server.handler))
        conn = ConnectionConfig(
            otds_domain="192.168.1.89:8080",
            otcs_domain="192.168.1.89",
            username="Admin",
            password="secret",
        )
        dry_exec = ExecutionConfig(dry_run=True, audit_log=False)
        live_exec = ExecutionConfig(dry_run=False, audit_log=False)

        dry_folder = orch.create_folder(conn, parent_id="11391", folder_name="SoloFolder", execution=dry_exec)
        self.assertEqual(dry_folder.status, "would_create")
        self.assertEqual(len(server.calls), 0)

        folder = orch.create_folder(conn, parent_id="11391", folder_name="SoloFolder", execution=live_exec)
        self.assertEqual(folder.status, "created")
        assert folder.node_id is not None

        copied = orch.copy_node(
            conn, original_id="10707", parent_id=folder.node_id, expected_type=30303, execution=live_exec
        )
        self.assertEqual(copied.status, "copied")
        self.assertEqual(copied.parent_id, folder.node_id)

        doc = orch.upload_document(
            conn,
            parent_id=folder.node_id,
            filename="notes.txt",
            content_text='{"ok": true}',
            execution=live_exec,
        )
        self.assertEqual(doc.status, "created")
        self.assertEqual(doc.parent_id, folder.node_id)


if __name__ == "__main__":
    unittest.main()
