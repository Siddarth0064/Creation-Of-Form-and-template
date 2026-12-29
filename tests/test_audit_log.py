"""Tests for GxP / pharmaceutical production audit trail generation & SHA-256 verification."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

from click.testing import CliRunner
from fastapi.testclient import TestClient
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_orchestrator_mocked import MockOtcsServer  # noqa: E402

from otcs_form_gen.api import create_app  # noqa: E402
from otcs_form_gen.api.routes import get_orchestrator  # noqa: E402
from otcs_form_gen.audit import sanitize_for_audit  # noqa: E402
from otcs_form_gen.cli import main  # noqa: E402
from otcs_form_gen.engine import TemplateOrchestrator  # noqa: E402


def _verify_sha256_seal(log_path: Path) -> str:
    """Recompute SHA-256 over the audit log content above INTEGRITY SEAL and verify match."""
    raw = log_path.read_text(encoding="utf-8")
    marker = "================================================================================\nINTEGRITY SEAL (SHA-256)"
    self_check_idx = raw.find(marker)
    assert self_check_idx > 0, "Audit log missing INTEGRITY SEAL banner"
    body = raw[:self_check_idx]
    footer = raw[self_check_idx:]
    m = re.search(r"Content SHA-256\s+:\s+([0-9a-f]{64})", footer)
    assert m is not None, "Audit log missing 64-hex Content SHA-256 digest"
    expected_digest = m.group(1)
    actual_digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    assert actual_digest == expected_digest, (
        f"Audit log SHA-256 mismatch: expected={expected_digest}, actual={actual_digest}"
    )
    return actual_digest


class TestAuditLogTrail(unittest.TestCase):
    def _pipeline_payload(self, audit_dir: Path, debug_dir: Path, *, audit_log: bool = True, debug_html: bool = False) -> dict:
        return {
            "connection": {
                "otds_domain": "192.168.1.89:8080",
                "otcs_domain": "192.168.1.89",
                "username": "Admin",
                "password": "SuperSecretPharmaPassword!99",
            },
            "template": {
                "name": "Audit_Template_Prod",
                "comment": "Pharma audit test",
                "parent_folder_id": "11391",
            },
            "fields": [
                {"type": "text_field", "name": "EmployeeName"},
                {"type": "integer_field", "name": "YearsExperience"},
            ],
            "sets": [
                {
                    "name": "WorkHistory",
                    "max_rows": 5,
                    "num_rows": 1,
                    "fields": [{"type": "date_field", "name": "StartDate"}],
                }
            ],
            "table": {"sql_table_name": "demo_audit", "verify": True},
            "webreport": {"name": "audit_wr"},
            "form": {"name": "AuditForm"},
            "execution": {
                "dry_run": False,
                "strict_types": True,
                "verify_after_commit": True,
                "save_debug_html": debug_html,
                "debug_dir": str(debug_dir),
                "audit_log": audit_log,
                "audit_dir": str(audit_dir),
            },
        }

    def test_sanitize_for_audit_redacts_secrets_tokens_and_html(self) -> None:
        raw = {
            "password": "MyPassword123",
            "otdsTicket": "OTDS_TICKET_MOCK",
            "secureRequestToken": "TOKEN_001",
            "latest_token": "TOKEN_002",
            "has_token": True,
            "form_fields": [("func", "ll"), ("secureRequestToken", "TOKEN_001")],
            "html_payload": "<html><body>Big OTCS Form</body></html>" * 20,
        }
        cleaned = sanitize_for_audit(raw, _salt=b"unit-test-salt")
        self.assertEqual(cleaned["password"], "***REDACTED***")
        self.assertTrue(cleaned["otdsTicket"].startswith("<REDACTED_TOKEN#"))
        self.assertEqual(cleaned["secureRequestToken"], cleaned["form_fields"]["secureRequestToken"])
        self.assertNotEqual(cleaned["secureRequestToken"], cleaned["latest_token"])
        self.assertIs(cleaned["has_token"], True)
        self.assertIn("HTML omitted:", cleaned["html_payload"])
        serialized = json.dumps(cleaned)
        for secret in ("MyPassword123", "OTDS_TICKET_MOCK", "TOKEN_001", "TOKEN_002"):
            self.assertNotIn(secret, serialized)

    def test_end_to_end_endpoint_generates_single_gxp_audit_log_with_debug_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            audit_dir = tmp_path / "audit"
            debug_dir = tmp_path / "debug_html"

            app = create_app()
            server = MockOtcsServer()
            app.dependency_overrides[get_orchestrator] = lambda: TemplateOrchestrator(
                transport=httpx.MockTransport(server.handler)
            )
            client = TestClient(app)

            resp = client.post(
                "/api/v1/template-form/create?debug_html=true",
                json=self._pipeline_payload(audit_dir, debug_dir, audit_log=True, debug_html=False),
            )
            self.assertEqual(resp.status_code, 200, msg=resp.text)
            body = resp.json()
            self.assertEqual(body["status"], "completed")
            self.assertTrue(body["audit_run_id"])
            self.assertTrue(body["audit_log_file"])
            self.assertEqual(resp.headers.get("X-Audit-Run-Id"), body["audit_run_id"])
            self.assertEqual(resp.headers.get("X-Audit-Log-File"), body["audit_log_file"])

            # Exactly ONE audit log file generated for the entire end-to-end execution
            log_files = list(audit_dir.glob("*.log"))
            self.assertEqual(len(log_files), 1)
            log_path = log_files[0]
            self.assertEqual(str(log_path), body["audit_log_file"])
            self.assertTrue(list(debug_dir.glob("*.html")))

            # Integrity checksum matches content preceding the seal banner
            _verify_sha256_seal(log_path)

            content = log_path.read_text(encoding="utf-8")
            # Zero secret leakage
            for secret in ("SuperSecretPharmaPassword!99", "OTDS_TICKET_MOCK", "TOKEN_001", "TOKEN_010"):
                self.assertNotIn(secret, content)

            # Verify required audit sections and executed function traces
            for expected_fragment in (
                "PRODUCTION AUDIT TRAIL (GxP / ALCOA+)",
                "Operation / Route : POST /api/v1/template-form/create",
                "SECTION 1: SANITIZED INPUT CONFIGURATION / PARAMS",
                "SECTION 2: END-TO-END FUNCTION & API EXECUTION TRACE",
                "SECTION 3: EXECUTION STEP SUMMARY TABLE",
                "SECTION 4: FINAL EXECUTION RESPONSE / OUTCOME",
                "Final Status      : COMPLETED",
                "otcs_form_gen.api.routes.template_form.create_template_form_v1_endpoint",
                "otcs_form_gen.engine.orchestrator.pre_flight_validate",
                "otcs_form_gen.engine.orchestrator.TemplateOrchestrator.create_template_form_end_to_end",
                "otcs_form_gen.client.auth.authenticate_otds",
                "otcs_form_gen.client.auth.fetch_secure_request_token",
                "otcs_form_gen.engine.orchestrator.TemplateOrchestrator._create_template",
                "otcs_form_gen.engine.orchestrator.TemplateOrchestrator._process_items",
                "otcs_form_gen.fields.base.BaseFieldHandler.build_attrcreate2_payload",
                "otcs_form_gen.parsers.painter_parser.parse_painter_form",
                "otcs_form_gen.engine.orchestrator.TemplateOrchestrator._sync_indices_from_painter",
                "otcs_form_gen.engine.orchestrator.TemplateOrchestrator._publish_and_verify_in_session",
                "otcs_form_gen.engine.orchestrator.TemplateOrchestrator._create_webreport_view_in_session",
                "otcs_form_gen.engine.orchestrator.TemplateOrchestrator._create_form_in_session",
                "debug_html_file",
            ):
                self.assertIn(expected_fragment, content)

    def test_failed_execution_writes_complete_sealed_audit_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            audit_dir = tmp_path / "audit"
            debug_dir = tmp_path / "debug_html"

            app = create_app()
            server = MockOtcsServer(pre_existing_template=True)
            app.dependency_overrides[get_orchestrator] = lambda: TemplateOrchestrator(
                transport=httpx.MockTransport(server.handler)
            )
            client = TestClient(app)

            payload = self._pipeline_payload(audit_dir, debug_dir)
            payload["template"]["name"] = "Sample_Generated_Template"
            payload["template"]["on_exists"] = "error"

            resp = client.post("/api/v1/template-form/create", json=payload)
            self.assertEqual(resp.status_code, 409)
            body = resp.json()
            self.assertEqual(body["error"], "template_already_exists")
            self.assertTrue(body.get("audit_run_id"))
            self.assertTrue(body.get("audit_log_file"))
            self.assertEqual(resp.headers.get("X-Audit-Run-Id"), body["audit_run_id"])

            log_files = list(audit_dir.glob("*.log"))
            self.assertEqual(len(log_files), 1)
            log_path = log_files[0]
            _verify_sha256_seal(log_path)

            content = log_path.read_text(encoding="utf-8")
            self.assertIn("Final Status      : FAILED", content)
            self.assertIn("TemplateExistsError", content)
            self.assertNotIn("SuperSecretPharmaPassword!99", content)

            # Preflight validation error (422) BEFORE session also yields an audit trail
            bad_payload = self._pipeline_payload(audit_dir, debug_dir)
            bad_payload["fields"].append({"type": "integer_popup", "name": "BadType"})
            bad_resp = client.post("/api/v1/template-form/create", json=bad_payload)
            self.assertEqual(bad_resp.status_code, 422)
            self.assertEqual(bad_resp.json()["error"], "unsupported_field_type")
            self.assertEqual(len(list(audit_dir.glob("*.log"))), 2)

    def test_audit_log_can_be_disabled_via_query_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            audit_dir = tmp_path / "audit"
            debug_dir = tmp_path / "debug_html"

            app = create_app()
            server = MockOtcsServer()
            app.dependency_overrides[get_orchestrator] = lambda: TemplateOrchestrator(
                transport=httpx.MockTransport(server.handler)
            )
            client = TestClient(app)

            resp = client.post(
                "/api/v1/template-form/create?audit_log=false",
                json=self._pipeline_payload(audit_dir, debug_dir, audit_log=True),
            )
            self.assertEqual(resp.status_code, 200, msg=resp.text)
            body = resp.json()
            self.assertIsNone(body["audit_run_id"])
            self.assertIsNone(body["audit_log_file"])
            self.assertFalse(audit_dir.exists())

    def test_cli_validate_and_help_expose_audit_options(self) -> None:
        runner = CliRunner()
        help_res = runner.invoke(main, ["run", "--help"])
        self.assertEqual(help_res.exit_code, 0)
        self.assertIn("--audit-log", help_res.output)
        self.assertIn("--audit-dir", help_res.output)

    def test_v2_end_to_end_generates_gxp_audit_log_with_step_order_and_no_secret_leakage(self) -> None:
        import os
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            audit_dir = tmp_path / "audit"
            debug_dir = tmp_path / "debug_html"

            app = create_app()
            server = MockOtcsServer()
            app.dependency_overrides[get_orchestrator] = lambda: TemplateOrchestrator(
                transport=httpx.MockTransport(server.handler)
            )
            client = TestClient(app)

            env_patch = {
                "OTDS_DOMAIN": "192.168.1.89:8080",
                "OTCS_DOMAIN": "192.168.1.89",
                "OTCS_USERNAME": "Admin",
                "OTCS_PASSWORD": "SuperSecretV2Password!99",
                "OTCS_ROOT_PARENT_FOLDER_ID": "11391",
                "OTCS_DASHBOARD_WEBR_ORIGINAL_ID": "10707",
                "OTCS_MASTER_FORM_ID": "16616",
                "OTCS_CONFIG_FILENAME": "configuration.txt",
                "OTCS_VERIFY_TABLE_WEBR_ID": "33168",
                "OTCS_AUDIT_LOG": "true",
                "OTCS_AUDIT_DIR": str(audit_dir),
                "OTCS_SAVE_DEBUG_HTML": "true",
                "OTCS_DEBUG_DIR": str(debug_dir),
            }
            payload = {
                "folder": {"name": "Audit_V2_Folder"},
                "template": {"name": "Audit_V2_Template"},
                "fields": [{"type": "text", "name": "DocRef"}],
                "table": {"sql_table_name": "audit_v2_tbl", "verify": True},
                "webreport": {"name": "Audit_V2_WR"},
                "form": {"name": "Audit_V2_Form"},
            }
            with patch.dict(os.environ, env_patch, clear=True):
                resp = client.post("/api/v2/template-form/create", json=payload)

            self.assertEqual(resp.status_code, 200, msg=resp.text)
            body = resp.json()
            self.assertEqual(body["status"], "completed")
            self.assertEqual(resp.headers.get("X-Audit-Run-Id"), body["audit_run_id"])
            self.assertEqual(resp.headers.get("X-Audit-Log-File"), body["audit_log_file"])

            log_path = Path(body["audit_log_file"])
            _verify_sha256_seal(log_path)
            content = log_path.read_text(encoding="utf-8")

            for secret in (
                "SuperSecretV2Password!99",
                "OTCS_REST_TICKET_001",
                "OTDSSSO",
                "TOKEN_001",
            ):
                self.assertNotIn(secret, content)

            ordered_traces = [
                "POST /api/v2/template-form/create",
                "TemplateOrchestrator.create_template_form_v2_end_to_end",
                "authenticate_otcs_rest",
                "_validate_node_names_in_session",
                "_validate_table_name_in_session",
                "_create_folder_in_session",
                "authenticate_otds",
                "fetch_secure_request_token",
                "_create_template",
                "_publish_and_verify_in_session",
                "_execute_preview_sql",
                "_create_webreport_view_in_session",
                "_create_form_in_session",
                "_copy_node_in_session",
                "_upload_document_in_session",
                "00_019_load_master_form",
                "00_020_submit_master_form",
            ]
            last_pos = -1
            for frag in ordered_traces:
                pos = content.find(frag)
                self.assertGreater(pos, last_pos, msg=f"Missing or out-of-order audit fragment: {frag}")
                last_pos = pos
