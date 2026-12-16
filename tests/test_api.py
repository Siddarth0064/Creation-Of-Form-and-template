"""Tests for FastAPI endpoints, exception mappings, and Postman collection validity."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest

from fastapi.testclient import TestClient
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_orchestrator_mocked import MockOtcsServer  # noqa: E402

from otcs_form_gen import __version__  # noqa: E402
from otcs_form_gen.api import create_app  # noqa: E402
from otcs_form_gen.api.routes import get_orchestrator  # noqa: E402
from otcs_form_gen.engine import TemplateOrchestrator  # noqa: E402

ROOT_DIR = Path(__file__).resolve().parent.parent


class TestFastApiEndpoints(unittest.TestCase):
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
        self.assertEqual(
            body["planned_endpoints"],
            ["POST /api/v1/templates/publish", "POST /api/v1/templates/views/create"],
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
        bad_type_payload["fields"].append({"type": "integer_field", "name": "Age"})
        unsupported_resp = client.post("/api/v1/templates/create", json=bad_type_payload)
        self.assertEqual(unsupported_resp.status_code, 422)
        self.assertEqual(unsupported_resp.json()["error"], "unsupported_field_type")

    def test_planned_publish_and_create_view_endpoints_return_501(self) -> None:
        app = create_app()
        client = TestClient(app)
        conn = {
            "otds_domain": "192.168.1.89:8080",
            "otcs_domain": "192.168.1.89",
            "username": "Admin",
            "password": "secret",
        }

        pub_resp = client.post(
            "/api/v1/templates/publish",
            json={"connection": conn, "template_obj_id": "12196"},
        )
        self.assertEqual(pub_resp.status_code, 501)
        self.assertEqual(pub_resp.json()["endpoint"], "publish_template")
        self.assertEqual(pub_resp.json()["status"], "planned")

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
                "2. Publish Template (Planned)",
                "3. Create View (Planned)",
            ],
        )
        # Ensure raw bodies inside Postman requests are valid JSON
        for item in data["item"]:
            body = item["request"].get("body")
            if body and body.get("mode") == "raw":
                parsed_body = json.loads(body["raw"])
                self.assertIn("connection", parsed_body)


if __name__ == "__main__":
    unittest.main()
