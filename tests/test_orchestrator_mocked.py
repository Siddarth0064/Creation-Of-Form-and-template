"""End-to-end mocked transport tests verifying the full token & CacheID lifecycle."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import quote

import httpx

from otcs_form_gen.client.exceptions import AuthError, TemplateExistsError, TemplateNotFoundError
from otcs_form_gen.config import load_param_dict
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
        self.fail_next_verify: bool = False
        self.next_webreport_id = 11569
        self.next_form_id = 13553
        self.webreports: dict[str, list[dict[str, str]]] = {}
        self.forms: list[dict[str, str]] = []
        self.webreport_versions: dict[str, list[dict[str, str]]] = {
            "13753": [{"filename": "initial.html", "content": "v1..v5"}] * 5,
            "11569": [],
        }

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

        if request.method == "GET":
            params = dict(request.url.params)
            action = params.get("objAction", "")
            self.calls.append({"step": f"GET:{action}", "params": params})

            if action == "browse":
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

        return httpx.Response(400, text=f"Unhandled action {action}")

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


if __name__ == "__main__":
    unittest.main()
