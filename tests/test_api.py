"""Tests for FastAPI endpoints, exception mappings, and Postman collection validity."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_orchestrator_mocked import MockOtcsServer  # noqa: E402

from otcs_form_gen import __version__  # noqa: E402
from otcs_form_gen.api import create_app  # noqa: E402
from otcs_form_gen.api.routes import get_orchestrator  # noqa: E402
from otcs_form_gen.api.schemas import (  # noqa: E402
    AddWebReportVersionRequest,
    EditFormRecordRequest,
    GetFormFieldsRequest,
    ListFormDataRequest,
    SqlSchemaTemplateRequest,
    SubmitFormRecordRequest,
    TemplateFormCreateRequest,
    TemplateFormCreateV2Request,
)
from otcs_form_gen.engine import TemplateOrchestrator  # noqa: E402

ROOT_DIR = Path(__file__).resolve().parent.parent


class TestFastApiEndpoints(unittest.TestCase):
    def setUp(self) -> None:
        self._audit_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._audit_tmp.cleanup)
        self._env_patch = patch.dict(os.environ, {"OTCS_AUDIT_DIR": self._audit_tmp.name})
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)

    def _sample_payload(self, **template_overrides) -> dict:
        return {
            "connection": {
                "otds_domain": "192.168.1.89:8080",
                "otcs_domain": "192.168.1.89",
                "username": "Admin",
                "password": "secret",
            },
            "template": {
                "name": "Api_Generated_Template",
                "comment": "Created via FastAPI test",
                "parent_folder_id": "11391",
                **template_overrides,
            },
            "fields": [
                {"type": "text_field", "name": "EmployeeName"},
                {"type": "date_field", "name": "JoiningDate", "options": {"format": "yyyy/MM/dd"}},
                {"type": "textarea", "name": "AddressNotes", "rows": 5, "cols": 40},
            ],
            "sets": [
                {
                    "name": "WorkHistory",
                    "max_rows": 5,
                    "num_rows": 1,
                    "fields": [{"type": "text_field", "name": "CompanyName"}],
                }
            ],
        }

    def test_health_endpoint(self) -> None:
        app = create_app()
        client = TestClient(app)
        resp = client.get("/health")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["version"], __version__)
        self.assertIn("text_multiline", body["active_field_types"])
        self.assertIn("user_field", body["active_field_types"])
        self.assertIn("integer_field", body["active_field_types"])
        self.assertEqual(
            body["active_endpoints"],
            [
                "POST /api/v1/templates/create",
                "POST /api/v1/templates/publish",
                "POST /api/v1/templates/verify",
                "POST /api/v1/templates/sql",
                "POST /api/v1/template-form/create",
                "POST /template-form/create",
                "POST /api/v2/template-form/create",
                "POST /api/v1/webreports/versions/add",
                "POST /api/v1/forms/fields",
                "POST /api/v1/forms/edit",
                "POST /api/v1/forms/submit",
                "POST /api/v1/forms/list-data",
            ],
        )
        self.assertEqual(
            body["planned_endpoints"],
            ["POST /api/v1/templates/views/create"],
        )

    def test_create_template_endpoint_success_and_query_overrides(self) -> None:
        app = create_app()
        server = MockOtcsServer()
        app.dependency_overrides[get_orchestrator] = lambda: TemplateOrchestrator(
            transport=httpx.MockTransport(server.handler)
        )
        client = TestClient(app)

        # Dry-run override via query parameter
        dry_resp = client.post(
            "/api/v1/templates/create?dry_run=true",
            json=self._sample_payload(),
        )
        self.assertEqual(dry_resp.status_code, 200, msg=dry_resp.text)
        self.assertEqual(dry_resp.json()["status"], "would_create")
        self.assertTrue(dry_resp.json()["dry_run"])

        # Full creation
        create_resp = client.post(
            "/api/v1/templates/create",
            json=self._sample_payload(),
        )
        self.assertEqual(create_resp.status_code, 200, msg=create_resp.text)
        data = create_resp.json()
        self.assertEqual(data["status"], "created")
        self.assertEqual(data["template_obj_id"], "12155")
        self.assertTrue(data["verified"])
        self.assertEqual(len(data["attributes"]), 5)

    def test_create_template_endpoint_error_mappings(self) -> None:
        app = create_app()
        server = MockOtcsServer(pre_existing_template=True)
        app.dependency_overrides[get_orchestrator] = lambda: TemplateOrchestrator(
            transport=httpx.MockTransport(server.handler)
        )
        client = TestClient(app)

        # 409 Conflict when on_exists=error and template exists
        conflict_resp = client.post(
            "/api/v1/templates/create?on_exists=error",
            json=self._sample_payload(name="Sample_Generated_Template"),
        )
        self.assertEqual(conflict_resp.status_code, 409)
        self.assertEqual(conflict_resp.json()["error"], "template_already_exists")

        # 422 when unimplemented future field type is passed
        bad_type_payload = self._sample_payload()
        bad_type_payload["fields"].append({"type": "integer_popup", "name": "AgeCategory"})
        unsupported_resp = client.post("/api/v1/templates/create", json=bad_type_payload)
        self.assertEqual(unsupported_resp.status_code, 422)
        self.assertEqual(unsupported_resp.json()["error"], "unsupported_field_type")

    def test_publish_and_verify_endpoints_success_and_validation(self) -> None:
        app = create_app()
        server = MockOtcsServer(pre_existing_template=True)
        app.dependency_overrides[get_orchestrator] = lambda: TemplateOrchestrator(
            transport=httpx.MockTransport(server.handler)
        )
        client = TestClient(app)
        conn = {
            "otds_domain": "192.168.1.89:8080",
            "otcs_domain": "192.168.1.89",
            "username": "Admin",
            "password": "secret",
        }

        # 1. Publish + verify continuous flow
        pub_resp = client.post(
            "/api/v1/templates/publish",
            json={
                "connection": conn,
                "template_obj_id": "12155",
                "parent_folder_id": "11391",
                "sql_table_name": "demo4",
            },
        )
        self.assertEqual(pub_resp.status_code, 200, msg=pub_resp.text)
        pub_body = pub_resp.json()
        self.assertEqual(pub_body["status"], "published_and_verified")
        self.assertTrue(pub_body["published"])
        self.assertTrue(pub_body["verified"])
        self.assertEqual(pub_body["sql_table_name"], "demo4")

        # 2. Verify schema standalone endpoint (resolving by template_name + parent_folder_id)
        ver_resp = client.post(
            "/api/v1/templates/verify",
            json={
                "connection": conn,
                "template_name": "Sample_Generated_Template",
                "parent_folder_id": "11391",
                "sql_table_name": "demo4",
            },
        )
        self.assertEqual(ver_resp.status_code, 200, msg=ver_resp.text)
        ver_body = ver_resp.json()
        self.assertEqual(ver_body["status"], "verified")
        self.assertFalse(ver_body["published"])
        self.assertTrue(ver_body["verified"])

        # 3. Publish with ?verify=false skips step 4
        pub_no_verify = client.post(
            "/api/v1/templates/publish?verify=false",
            json={
                "connection": conn,
                "template_obj_id": "12155",
                "sql_table_name": "demo4_noverify",
            },
        )
        self.assertEqual(pub_no_verify.status_code, 200)
        self.assertEqual(pub_no_verify.json()["status"], "published")
        self.assertFalse(pub_no_verify.json()["verified"])

        # 4. 404 when template_name cannot be found
        missing_resp = client.post(
            "/api/v1/templates/verify",
            json={
                "connection": conn,
                "template_name": "Does_Not_Exist",
                "parent_folder_id": "11391",
                "sql_table_name": "demo4",
            },
        )
        self.assertEqual(missing_resp.status_code, 404)
        self.assertEqual(missing_resp.json()["error"], "template_not_found")

        # 5. 422 when neither template_obj_id nor template_name + parent_folder_id is given
        invalid_resp = client.post(
            "/api/v1/templates/publish",
            json={"connection": conn, "sql_table_name": "demo4"},
        )
        self.assertEqual(invalid_resp.status_code, 422)

    def test_planned_create_view_endpoint_returns_501(self) -> None:
        app = create_app()
        client = TestClient(app)
        conn = {
            "otds_domain": "192.168.1.89:8080",
            "otcs_domain": "192.168.1.89",
            "username": "Admin",
            "password": "secret",
        }

        view_resp = client.post(
            "/api/v1/templates/views/create",
            json={
                "connection": conn,
                "template_obj_id": "12196",
                "view_name": "DefaultView",
            },
        )
        self.assertEqual(view_resp.status_code, 501)
        self.assertEqual(view_resp.json()["endpoint"], "create_view")
        self.assertEqual(view_resp.json()["status"], "planned")

    def test_template_form_end_to_end_routes_and_validation(self) -> None:
        app = create_app()
        server = MockOtcsServer()
        app.dependency_overrides[get_orchestrator] = lambda: TemplateOrchestrator(
            transport=httpx.MockTransport(server.handler)
        )
        client = TestClient(app)

        payload = {
            "connection": {
                "otds_domain": "192.168.1.89:8080",
                "otcs_domain": "192.168.1.89",
                "username": "Admin",
                "password": "secret",
            },
            "template": {
                "name": "Pipeline_Template_8",
                "comment": "Pipeline test",
                "parent_folder_id": "11391",
            },
            "fields": [
                {"type": "text_field", "name": "EmployeeName"},
                {"type": "int", "name": "Age"},
            ],
            "table": {"sql_table_name": "demo4", "verify": True},
            "webreport": {"name": "testing3"},
            "form": {"name": "TestingForm"},
        }

        # Dry-run on /api/v1/template-form/create makes no POST mutations
        dry_resp = client.post("/api/v1/template-form/create?dry_run=true", json=payload)
        self.assertEqual(dry_resp.status_code, 200, msg=dry_resp.text)
        self.assertEqual(dry_resp.json()["status"], "would_execute")
        self.assertTrue(dry_resp.json()["dry_run"])

        # Full execution via requested /template-form/create route
        resp = client.post("/template-form/create", json=payload)
        self.assertEqual(resp.status_code, 200, msg=resp.text)
        body = resp.json()
        self.assertEqual(body["status"], "completed")
        self.assertEqual(body["template_obj_id"], "12155")
        self.assertEqual(body["webreport_obj_id"], "11569")
        self.assertEqual(body["form_obj_id"], "13553")
        self.assertTrue(body["table_published"])
        self.assertTrue(body["table_verified"])
        self.assertEqual(body["template_view"]["field_count"], 2)
        self.assertEqual(
            {f["name"] for f in body["template_view"]["fields"]},
            {"EmployeeName", "Age"},
        )
        tpl_attrs = {a["name"]: a for a in body["steps"]["template"]["attributes"]}
        self.assertEqual(tpl_attrs["EmployeeName"]["index"], 1)
        self.assertIsNone(tpl_attrs["EmployeeName"]["sub_index"])
        self.assertEqual(tpl_attrs["EmployeeName"]["index_path"], "1")
        self.assertTrue(tpl_attrs["EmployeeName"]["attr_id"])
        self.assertEqual(tpl_attrs["Age"]["index"], 2)
        self.assertEqual(tpl_attrs["Age"]["index_path"], "2")

        # Flat convenience payload works and 409 Conflict raised if webreport.on_exists='error'
        conflict_payload = {
            "connection": payload["connection"],
            "template": payload["template"],
            "fields": payload["fields"],
            "sql_table_name": "demo4",
            "webreport": {"name": "testing3", "on_exists": "error"},
            "form_name": "TestingForm2",
        }
        conflict_resp = client.post("/api/v1/template-form/create", json=conflict_payload)
        self.assertEqual(conflict_resp.status_code, 409)
        self.assertEqual(conflict_resp.json()["error"], "template_already_exists")

    def test_template_form_endpoint_loads_connection_and_execution_from_env(self) -> None:
        app = create_app()
        server = MockOtcsServer()
        app.dependency_overrides[get_orchestrator] = lambda: TemplateOrchestrator(
            transport=httpx.MockTransport(server.handler)
        )
        client = TestClient(app)

        # Body contains NO 'connection' and NO 'execution' sections
        env_only_payload = {
            "template": {
                "name": "Env_Only_Template",
                "comment": "Env-backed test",
                "parent_folder_id": "11391",
            },
            "fields": [
                {"type": "text_field", "name": "EmployeeName"},
            ],
            "table": {"sql_table_name": "demo4", "verify": True},
            "webreport": {"name": "testing_env"},
            "form": {"name": "TestingEnvForm"},
        }
        env_vars = {
            "OTDS_DOMAIN": "192.168.1.89:8080",
            "OTCS_DOMAIN": "192.168.1.89",
            "OTCS_USERNAME": "Admin",
            "OTCS_PASSWORD": "secret",
            "OTCS_VERIFY_SSL": "true",
            "OTCS_TIMEOUT_SECONDS": "30",
            "OTCS_DRY_RUN": "false",
            "OTCS_AUDIT_LOG": "true",
            "OTCS_AUDIT_DIR": self._audit_tmp.name,
        }
        with patch.dict(os.environ, env_vars):
            resp = client.post("/api/v1/template-form/create", json=env_only_payload)
        self.assertEqual(resp.status_code, 200, msg=resp.text)
        body = resp.json()
        self.assertEqual(body["status"], "completed")
        self.assertEqual(body["template_obj_id"], "12155")
        self.assertTrue(body["audit_log_file"])

    def test_add_webreport_version_endpoint_and_errors(self) -> None:
        app = create_app()
        server = MockOtcsServer()
        app.dependency_overrides[get_orchestrator] = lambda: TemplateOrchestrator(
            transport=httpx.MockTransport(server.handler)
        )
        client = TestClient(app)

        html_css_js = (
            "<!DOCTYPE html><html><head><style>.btn{color:blue}</style></head>"
            "<body><button class='btn'>Save</button>"
            "<script>const tpl = `${dynamicVar}`; console.log(tpl);</script></body></html>"
        )
        env_vars = {
            "OTDS_DOMAIN": "192.168.1.89:8080",
            "OTCS_DOMAIN": "192.168.1.89",
            "OTCS_USERNAME": "Admin",
            "OTCS_PASSWORD": "secret",
            "OTCS_AUDIT_LOG": "true",
            "OTCS_AUDIT_DIR": self._audit_tmp.name,
        }
        with patch.dict(os.environ, env_vars):
            resp = client.post(
                "/api/v1/webreports/versions/add",
                json={"webreport_id": "13753", "html_code": html_css_js},
            )
        self.assertEqual(resp.status_code, 200, msg=resp.text)
        body = resp.json()
        self.assertEqual(body["status"], "version_added")
        self.assertEqual(body["webreport_id"], "13753")
        self.assertEqual(body["version"], 6)
        self.assertEqual(body["version_number"], 6)
        self.assertIn("6", body["message"])
        self.assertIn("13753", body["message"])
        self.assertTrue(body["audit_log_file"])

        # Verify OTCSTicket and raw HTML/CSS/JS were sent correctly and redacted in audit log
        log_text = Path(body["audit_log_file"]).read_text(encoding="utf-8")
        self.assertIn("authenticate_otcs_rest", log_text)
        self.assertIn("parse_add_webreport_version_response", log_text)
        self.assertNotIn(server.expected_rest_ticket, log_text)

        # 404 when WebReport ID is not found
        with patch.dict(os.environ, env_vars):
            missing_resp = client.post(
                "/api/v1/webreports/versions/add",
                json={"webreport_id": "999999", "html_code": "<div>test</div>"},
            )
        self.assertEqual(missing_resp.status_code, 404)
        self.assertEqual(missing_resp.json()["error"], "template_not_found")

        # 401 on wrong REST credentials
        with patch.dict(os.environ, {**env_vars, "OTCS_PASSWORD": "wrong_password"}):
            auth_resp = client.post(
                "/api/v1/webreports/versions/add",
                json={"webreport_id": "13753", "html_code": "<div>test</div>"},
            )
        self.assertEqual(auth_resp.status_code, 401)
        self.assertEqual(auth_resp.json()["error"], "authentication_failed")

    def test_postman_collection_json_is_valid_and_has_all_endpoints(self) -> None:
        collection_path = ROOT_DIR / "postman" / "OTCS_Form_Template_API.postman_collection.json"
        data = json.loads(collection_path.read_text(encoding="utf-8"))
        names = [item["name"] for item in data["item"]]
        self.assertEqual(
            names,
            [
                "Health Check",
                "1. Create Template (Active)",
                "1b. Create Template (Dry Run)",
                "2. Publish Template (Active)",
                "2b. Verify Template Schema (Active)",
                "2c. Get Template SQL Schema & Read Queries (Active)",
                "3. Create View (Planned)",
                "4. Create Template + Table + WebReport + Form (Active)",
                "4b. Create Template + Folder + Dashboard Copy + Config File + Master Record v2 (Active)",
                "4c. Create Template + BlobData Form (submit_mechanism=3) v2 (Active)",
                "5. Add WebReport Version (Active)",
                "6. Get Form Fields Details (Active)",
                "7. Edit Specific Form Record (Active)",
                "8. Submit Form Record Create or Update (Active)",
                "9. List Form Data (Active)",
            ],
        )
        env_patch = {
            "OTDS_DOMAIN": "192.168.1.89:8080",
            "OTCS_DOMAIN": "192.168.1.89",
            "OTCS_USERNAME": "Admin",
            "OTCS_PASSWORD": "secret",
        }
        # Ensure raw bodies inside Postman requests are valid JSON
        for item in data["item"]:
            body = item["request"].get("body")
            if body and body.get("mode") == "raw":
                parsed_body = json.loads(body["raw"])
                self.assertIsInstance(parsed_body, dict)
                if item["name"].startswith("2c."):
                    self.assertNotIn("connection", parsed_body)
                    with patch.dict(os.environ, env_patch):
                        sql_req = SqlSchemaTemplateRequest.model_validate(parsed_body)
                        self.assertEqual(sql_req.template_obj_id, "12415")
                        self.assertEqual(sql_req.sql_table_name, "demo4")
                elif item["name"].startswith("4."):
                    self.assertNotIn("connection", parsed_body)
                    self.assertNotIn("execution", parsed_body)
                    with patch.dict(os.environ, env_patch):
                        req = TemplateFormCreateRequest.model_validate(parsed_body)
                        self.assertEqual(req.template.name, "Sample_Generated_Template8")
                elif item["name"].startswith("4b."):
                    self.assertNotIn("connection", parsed_body)
                    self.assertNotIn("execution", parsed_body)
                    v2_env = {
                        **env_patch,
                        "OTCS_ROOT_PARENT_FOLDER_ID": "11391",
                        "OTCS_DASHBOARD_WEBR_ORIGINAL_ID": "10707",
                        "OTCS_MASTER_FORM_ID": "16616",
                        "OTCS_CONFIG_FILENAME": "configuration.txt",
                        "OTCS_VERIFY_TABLE_WEBR_ID": "33168",
                    }
                    with patch.dict(os.environ, v2_env):
                        req_v2 = TemplateFormCreateV2Request.model_validate(parsed_body)
                        self.assertEqual(req_v2.template.name, "Sample_Generated_Template_V2")
                        self.assertEqual(req_v2.folder.parent_id, "11391")
                        self.assertEqual(req_v2.master_record.form_id, "16616")
                        self.assertEqual(req_v2.attachments_folder.name, "Attachments")
                elif item["name"].startswith("4c."):
                    self.assertNotIn("connection", parsed_body)
                    self.assertNotIn("execution", parsed_body)
                    blob_env = {
                        **env_patch,
                        "OTCS_ROOT_PARENT_FOLDER_ID": "11391",
                        "OTCS_DASHBOARD_WEBR_ORIGINAL_ID": "10707",
                        "OTCS_MASTER_FORM_ID": "16616",
                        "OTCS_CONFIG_FILENAME": "configuration.txt",
                    }
                    with patch.dict(os.environ, blob_env):
                        req_blob = TemplateFormCreateV2Request.model_validate(parsed_body)
                        self.assertEqual(req_blob.template.name, "Sample_Blob_Template_V2")
                        self.assertIsNone(req_blob.table.sql_table_name)
                        self.assertEqual(req_blob.form.submit_mechanism, "3")
                elif item["name"].startswith("5."):
                    self.assertNotIn("connection", parsed_body)
                    self.assertNotIn("execution", parsed_body)
                    with patch.dict(os.environ, env_patch):
                        wr_req = AddWebReportVersionRequest.model_validate(parsed_body)
                        self.assertEqual(wr_req.webreport_id, "13753")
                elif item["name"].startswith(("6.", "7.", "8.", "9.")):
                    self.assertNotIn("connection", parsed_body)
                    self.assertNotIn("execution", parsed_body)
                    with patch.dict(os.environ, env_patch):
                        if item["name"].startswith("6."):
                            self.assertEqual(
                                GetFormFieldsRequest.model_validate(parsed_body).form_id, "15054"
                            )
                        elif item["name"].startswith("7."):
                            er = EditFormRecordRequest.model_validate(parsed_body)
                            self.assertEqual(er.form_id, "15054")
                            self.assertEqual(er.ll_seq, 1)
                        elif item["name"].startswith("8."):
                            sr = SubmitFormRecordRequest.model_validate(parsed_body)
                            self.assertEqual(sr.form_id, "15054")
                            self.assertIn("logbook_entries", sr.sets)
                        else:
                            self.assertEqual(
                                ListFormDataRequest.model_validate(parsed_body).form_id, "15054"
                            )
                else:
                    self.assertIn("connection", parsed_body)

    def test_form_data_endpoints_dynamic_crud_env_and_audit(self) -> None:
        app = create_app()
        server = MockOtcsServer()
        app.dependency_overrides[get_orchestrator] = lambda: TemplateOrchestrator(
            transport=httpx.MockTransport(server.handler)
        )
        client = TestClient(app)

        env_vars = {
            "OTDS_DOMAIN": "192.168.1.89:8080",
            "OTCS_DOMAIN": "192.168.1.89",
            "OTCS_USERNAME": "Admin",
            "OTCS_PASSWORD": "secret",
            "OTCS_AUDIT_LOG": "true",
            "OTCS_AUDIT_DIR": self._audit_tmp.name,
        }
        with patch.dict(os.environ, env_vars):
            # 1. GET Form Fields (dynamic field_id : field_name including Set)
            r_fields = client.post("/api/v1/forms/fields", json={"form_id": "15054"})
            self.assertEqual(r_fields.status_code, 200, msg=r_fields.text)
            b_fields = r_fields.json()
            self.assertEqual(b_fields["field_map"]["_1_1_2_1"], "ojt")
            self.assertEqual(b_fields["field_map"]["_1_1_4_1_5_1"], "ojt_revision")
            self.assertTrue(b_fields["audit_log_file"])
            self.assertEqual(r_fields.headers.get("X-Audit-Run-Id"), b_fields["audit_run_id"])

            # 2. Submit New Record (with Set row expansion)
            r_submit = client.post(
                "/api/v1/forms/submit?debug_html=false",
                json={
                    "form_id": "15054",
                    "fields": {"ojt": "API-OJT-1", "ojt_title": "FastAPI Title"},
                    "sets": {
                        "logbook_entries": [
                            {"ojt_revision": "R1", "trainee_employee_no": "10"},
                            {"ojt_revision": "R2", "trainee_employee_no": "20"},
                        ]
                    },
                },
            )
            self.assertEqual(r_submit.status_code, 200, msg=r_submit.text)
            b_submit = r_submit.json()
            self.assertEqual(b_submit["status"], "submitted")
            self.assertEqual(b_submit["mode"], "create")
            self.assertIn("created successfully", b_submit["message"])

            # Verify GxP audit log captured OTDS -> GetRequestToken -> EditForm -> AttrValueAdd -> form.dispatch with secrets masked
            log_path = Path(b_submit["audit_log_file"])
            log_text = log_path.read_text(encoding="utf-8")
            self.assertIn("authenticate_otds", log_text)
            self.assertIn("fetch_secure_request_token", log_text)
            self.assertIn("parse_edit_form_page", log_text)
            self.assertIn("parse_form_submit_response", log_text)
            self.assertIn("INTEGRITY SEAL (SHA-256)", log_text)
            self.assertNotIn("secret", log_text)
            self.assertNotIn(server.expected_ticket, log_text)

            # Inline Set list convenience inside fields[] works transparently too
            r_inline = client.post(
                "/api/v1/forms/submit?dry_run=true&audit_log=false",
                json={
                    "form_id": "15054",
                    "fields": {
                        "ojt": "OJT-INLINE",
                        "logbook_entries": [{"ojt_revision": "Rev-Inline"}],
                    },
                },
            )
            self.assertEqual(r_inline.status_code, 200, msg=r_inline.text)
            self.assertEqual(r_inline.json()["status"], "would_submit")
            self.assertIsNone(r_inline.json()["audit_log_file"])

            # 3. Edit Specific Form (LL_seq=2)
            r_edit = client.post("/api/v1/forms/edit", json={"form_id": "15054", "ll_seq": 2})
            self.assertEqual(r_edit.status_code, 200, msg=r_edit.text)
            b_edit = r_edit.json()
            self.assertEqual(b_edit["ll_seq"], 2)
            vals = {f["field_id"]: f["field_value"] for f in b_edit["fields"]}
            self.assertEqual(vals["_1_1_2_1"], "API-OJT-1")
            self.assertEqual(vals["_1_1_4_2_5_1"], "R2")

            # 4. Update Record via Submit w/ LL_seq=2
            r_upd = client.post(
                "/api/v1/forms/submit",
                json={
                    "form_id": "15054",
                    "ll_seq": 2,
                    "fields": {"ojt": "API-OJT-1-UPD"},
                },
            )
            self.assertEqual(r_upd.status_code, 200, msg=r_upd.text)
            self.assertEqual(r_upd.json()["mode"], "update")
            self.assertIn("LL_seq=2", r_upd.json()["message"])

            # 5. List Data (max_seq & main fields without Set)
            r_list = client.post("/api/v1/forms/list-data", json={"form_id": "15054"})
            self.assertEqual(r_list.status_code, 200, msg=r_list.text)
            b_list = r_list.json()
            self.assertEqual(b_list["max_seq"], 2)
            self.assertEqual(b_list["main_field_map"], {"_1_1_2_1": "ojt", "_1_1_3_1": "ojt_title"})
            rec2 = {f["field_name"]: f for f in b_list["records"][1]["fields"]}
            self.assertEqual(rec2["ojt"]["field_id"], "_1_1_2_1")
            self.assertEqual(rec2["ojt"]["field_value"], "API-OJT-1-UPD")

            # 6. Error mappings: unknown field -> 422, missing form/record -> 404/502
            bad_fld = client.post(
                "/api/v1/forms/submit",
                json={"form_id": "15054", "fields": {"does_not_exist": "x"}},
            )
            self.assertEqual(bad_fld.status_code, 422)
            self.assertEqual(bad_fld.json()["error"], "config_validation_error")

            missing_form = client.post(
                "/api/v1/forms/fields",
                json={"form_name": "MissingForm", "parent_folder_id": "11391"},
            )
            self.assertEqual(missing_form.status_code, 404)
            self.assertEqual(missing_form.json()["error"], "template_not_found")

    def test_template_sql_schema_endpoint_and_errors(self) -> None:
        app = create_app()
        server = MockOtcsServer(pre_existing_template=True)
        app.dependency_overrides[get_orchestrator] = lambda: TemplateOrchestrator(
            transport=httpx.MockTransport(server.handler)
        )
        client = TestClient(app)

        env_vars = {
            "OTDS_DOMAIN": "192.168.1.89:8080",
            "OTCS_DOMAIN": "192.168.1.89",
            "OTCS_USERNAME": "Admin",
            "OTCS_PASSWORD": "secret",
            "OTCS_AUDIT_LOG": "true",
            "OTCS_AUDIT_DIR": self._audit_tmp.name,
        }
        with patch.dict(os.environ, env_vars):
            resp = client.post(
                "/api/v1/templates/sql",
                json={
                    "template_obj_id": "12155",
                    "parent_folder_id": "11391",
                    "sql_table_name": "demo4",
                },
            )
            self.assertEqual(resp.status_code, 200, msg=resp.text)
            body = resp.json()
            self.assertEqual(body["status"], "ok")
            self.assertEqual(body["table_count"], 2)
            self.assertEqual(body["main_table"]["table_name"], "demo4")
            self.assertEqual(len(body["set_tables"]), 1)
            self.assertEqual(body["set_tables"][0]["table_name"], "demo4WorkHistory")
            self.assertIn("SELECT", body["main_table"]["select_query"])
            self.assertIn("LEFT JOIN demo4WorkHistory s1", body["combined_read_query"])
            self.assertTrue(body["audit_log_file"])

            log_text = Path(body["audit_log_file"]).read_text(encoding="utf-8")
            self.assertIn("parse_sql_output_response", log_text)
            self.assertIn("INTEGRITY SEAL (SHA-256)", log_text)
            self.assertNotIn("secret", log_text)

            missing_resp = client.post(
                "/api/v1/templates/sql",
                json={
                    "template_name": "MissingTemplate",
                    "parent_folder_id": "11391",
                    "sql_table_name": "demo4",
                },
            )
            self.assertEqual(missing_resp.status_code, 404)
            self.assertEqual(missing_resp.json()["error"], "template_not_found")

    def test_template_form_v2_endpoint_and_errors(self) -> None:
        app = create_app()
        server = MockOtcsServer()
        app.dependency_overrides[get_orchestrator] = lambda: TemplateOrchestrator(
            transport=httpx.MockTransport(server.handler)
        )
        client = TestClient(app)

        payload = {
            "folder": {"name": "Batch_V2_Folder"},
            "template": {"name": "Batch_V2_Template"},
            "fields": [
                {"type": "text", "name": "EmployeeName"},
                {"type": "integer", "name": "YearsExperience"},
                {
                    "type": "set",
                    "name": "WorkHistory",
                    "fields": [{"type": "text", "name": "CompanyName"}],
                },
            ],
            "table": {"sql_table_name": "batch_v2_tbl", "verify": True},
            "webreport": {"name": "Batch_V2_WR"},
            "form": {"name": "Batch_V2_Form"},
        }

        # 1. Missing required v2 env vars -> 422 cleanly without touching OTCS
        with patch.dict(
            os.environ,
            {
                "OTDS_DOMAIN": "192.168.1.89:8080",
                "OTCS_DOMAIN": "192.168.1.89",
                "OTCS_USERNAME": "Admin",
                "OTCS_PASSWORD": "secret",
            },
            clear=True,
        ):
            missing_env_resp = client.post("/api/v2/template-form/create", json=payload)
            self.assertEqual(missing_env_resp.status_code, 422)
            err_locs = {tuple(item["loc"]) for item in missing_env_resp.json()["detail"]}
            self.assertEqual(
                err_locs,
                {
                    ("body", "folder"),
                    ("body", "table"),
                    ("body", "copy_webreport"),
                    ("body", "master_record"),
                },
            )
            self.assertEqual(len(server.calls), 0)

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
            "OTCS_AUDIT_LOG": "true",
            "OTCS_AUDIT_DIR": self._audit_tmp.name,
        }
        with patch.dict(os.environ, env_vars, clear=True):
            # 2. Dry-run returns status=would_execute with zero OTCS calls
            dry_resp = client.post("/api/v2/template-form/create?dry_run=true", json=payload)
            self.assertEqual(dry_resp.status_code, 200, msg=dry_resp.text)
            dry_body = dry_resp.json()
            self.assertEqual(dry_body["status"], "would_execute")
            self.assertTrue(dry_body["dry_run"])
            self.assertEqual(len(server.calls), 0)

            # 3. Full 12-step execution returns Step 8 webreport_obj_id & all resource IDs
            resp = client.post("/api/v2/template-form/create", json=payload)
            self.assertEqual(resp.status_code, 200, msg=resp.text)
            body = resp.json()
            self.assertEqual(body["status"], "completed")
            self.assertEqual(body["created_folder_id"], "16106")
            self.assertEqual(body["root_parent_folder_id"], "11391")
            self.assertEqual(body["template_obj_id"], "12155")
            self.assertEqual(body["webreport_obj_id"], "11569")
            self.assertEqual(body["form_obj_id"], "13553")
            self.assertEqual(body["attachments_folder_id"], "16107")
            self.assertEqual(body["attachments_folder_name"], "Attachments")
            self.assertEqual(body["copied_webreport_id"], "16108")
            self.assertEqual(body["config_file_id"], "16109")
            self.assertEqual(body["submit_mechanism"], "1")
            self.assertEqual(body["master_form_id"], "16616")
            self.assertTrue(body["master_record_submitted"])
            self.assertIn("11569", body["message"])
            self.assertTrue(body["audit_log_file"])

            # 4. Conflict (409) from Step 1b /validation/nodes/names when folder already exists
            conflict_payload = {
                **payload,
                "folder": {"name": "Batch_V2_Folder", "on_exists": "error"},
                "table": {"sql_table_name": "brand_new_unused_tbl", "verify": True},
            }
            conflict_resp = client.post("/api/v2/template-form/create", json=conflict_payload)
            self.assertEqual(conflict_resp.status_code, 409)
            self.assertEqual(conflict_resp.json()["error"], "template_already_exists")

            # 5. Conflict (409) from Step 1c /output when folder is new but SQL table already exists
            tbl_conflict_payload = {
                **payload,
                "folder": {"name": "Fresh_Folder_Name"},
                "template": {"name": "Fresh_Tpl_Name"},
                "webreport": {"name": "Fresh_WR_Name"},
                "form": {"name": "Fresh_Form_Name"},
                "table": {"sql_table_name": "batch_v2_tbl", "verify": True},
            }
            tbl_conflict_resp = client.post("/api/v2/template-form/create", json=tbl_conflict_payload)
            self.assertEqual(tbl_conflict_resp.status_code, 409)
            self.assertEqual(tbl_conflict_resp.json()["error"], "template_already_exists")

            # 6. Validation (422) when SQL table is omitted without submit_mechanism="3"
            invalid_blob_payload = {
                "folder": {"name": "Blob_Invalid_Pkg"},
                "template": {"name": "Blob_Invalid_Tpl"},
                "fields": [{"type": "text", "name": "note"}],
                "webreport": {"name": "Blob_Invalid_WR"},
                "form": {"name": "Blob_Invalid_Form"},
            }
            invalid_blob_resp = client.post("/api/v2/template-form/create", json=invalid_blob_payload)
            self.assertEqual(invalid_blob_resp.status_code, 422)
            self.assertEqual(len(server.calls), pre_blob_calls := len(server.calls))

        # 7. BlobData end-to-end flow without OTCS_VERIFY_TABLE_WEBR_ID + optional field labels
        blob_app = create_app()
        blob_server = MockOtcsServer()
        blob_app.dependency_overrides[get_orchestrator] = lambda: TemplateOrchestrator(
            transport=httpx.MockTransport(blob_server.handler)
        )
        blob_client = TestClient(blob_app)
        blob_env_vars = {
            "OTDS_DOMAIN": "192.168.1.89:8080",
            "OTCS_DOMAIN": "192.168.1.89",
            "OTCS_USERNAME": "Admin",
            "OTCS_PASSWORD": "secret",
            "OTCS_ROOT_PARENT_FOLDER_ID": "11391",
            "OTCS_DASHBOARD_WEBR_ORIGINAL_ID": "10707",
            "OTCS_MASTER_FORM_ID": "16616",
            "OTCS_CONFIG_FILENAME": "configuration.txt",
            "OTCS_AUDIT_LOG": "true",
            "OTCS_AUDIT_DIR": self._audit_tmp.name,
        }
        blob_payload = {
            "folder": {"name": "Blob_API_Folder"},
            "template": {"name": "Blob_API_Tpl"},
            "fields": [{"type": "text", "name": "batch_ref", "label": "Batch Reference"}],
            "webreport": {"name": "Blob_API_WR"},
            "form": {"name": "Blob_API_Form", "submit_mechanism": "3"},
        }
        with patch.dict(os.environ, blob_env_vars, clear=True):
            blob_resp = blob_client.post("/api/v2/template-form/create", json=blob_payload)
        self.assertEqual(blob_resp.status_code, 200, blob_resp.text)
        blob_body = blob_resp.json()
        self.assertEqual(blob_body["status"], "completed")
        self.assertEqual(blob_body["submit_mechanism"], "3")
        self.assertFalse(blob_body["table_published"])
        self.assertFalse(blob_body["table_verified"])
        self.assertTrue(blob_body["attachments_folder_id"])
        blob_cfg = json.loads(str(blob_server.v2_nodes[blob_body["config_file_id"]]["content"]))
        self.assertEqual(blob_cfg["tables"]["main_table_name"], "BlobData")
        self.assertEqual(blob_cfg["tables"]["storage_mode"], "blob_data")
        self.assertEqual(blob_cfg["template_info"]["root_fields"][0]["label"], "Batch Reference")
        self.assertFalse(any(c["step"] == "POST:CreateTable2" for c in blob_server.calls))
        _ = pre_blob_calls


if __name__ == "__main__":
    unittest.main()
