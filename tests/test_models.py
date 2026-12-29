"""Tests for param configuration loading, validation, env interpolation, and normalization."""

from __future__ import annotations

import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from otcs_form_gen.api.schemas import (
    AddWebReportVersionRequest,
    PublishTemplateRequest,
    TemplateFormCreateRequest,
    TemplateFormCreateV2Request,
)

from otcs_form_gen.client.exceptions import UnsupportedFieldTypeError
from otcs_form_gen.config import load_param_dict, load_param_file
from otcs_form_gen.engine import pre_flight_validate

ROOT_DIR = Path(__file__).resolve().parent.parent


class TestParamModels(unittest.TestCase):
    def test_sample_param_json_loads_and_validates(self) -> None:
        cfg = load_param_file(ROOT_DIR / "configs" / "param.sample.json")
        self.assertEqual(cfg.connection.otds_domain, "192.168.1.89:8080")
        self.assertEqual(cfg.connection.otcs_domain, "192.168.1.89")
        self.assertTrue(cfg.template.name)
        types = pre_flight_validate(cfg)
        self.assertEqual(types, ["text_field", "date_field", "text_multiline", "set"])

    def test_template_form_sample_json_loads_and_validates(self) -> None:
        raw = json.loads(
            (ROOT_DIR / "configs" / "param.template_form.sample.json").read_text(encoding="utf-8")
        )
        self.assertNotIn("connection", raw)
        self.assertNotIn("execution", raw)
        env_values = {
            "OTDS_DOMAIN": "https://192.168.1.89:8080/",
            "OTCS_DOMAIN": "192.168.1.89",
            "OTCS_SCHEME": "http",
            "OTCS_CS_PATH": "/otcs/cs.exe",
            "OTDS_AUTH_PATH": "/otdsws/rest/authentication/credentials",
            "OTCS_USERNAME": "Admin",
            "OTCS_PASSWORD": "unit-test-password",
            "OTCS_VERIFY_SSL": "false",
            "OTCS_TIMEOUT_SECONDS": "45",
            "OTCS_DRY_RUN": "true",
            "OTCS_STRICT_TYPES": "true",
            "OTCS_VERIFY_AFTER_COMMIT": "true",
            "OTCS_RETRY_ATTEMPTS": "4",
            "OTCS_SAVE_DEBUG_HTML": "true",
            "OTCS_DEBUG_DIR": "logs/custom_debug",
            "OTCS_AUDIT_LOG": "true",
            "OTCS_AUDIT_DIR": "logs/custom_audit",
        }
        with patch.dict(os.environ, env_values, clear=True):
            req = TemplateFormCreateRequest.model_validate(raw)
        self.assertEqual(req.connection.scheme, "https")
        self.assertEqual(req.connection.otds_domain, "192.168.1.89:8080")
        self.assertEqual(req.connection.username, "Admin")
        self.assertFalse(req.connection.verify_ssl)
        self.assertEqual(req.connection.timeout_seconds, 45.0)
        self.assertTrue(req.execution.dry_run)
        self.assertEqual(req.execution.retry_attempts, 4)
        self.assertTrue(req.execution.save_debug_html)
        self.assertEqual(req.execution.audit_dir, "logs/custom_audit")

        param_cfg = req.to_param_config()
        types = pre_flight_validate(param_cfg)
        self.assertEqual(
            set(types),
            {"text_field", "date_field", "text_multiline", "user_field", "integer_field", "set"},
        )
        self.assertEqual(len(req.fields), 5)
        self.assertEqual(len(req.sets), 2)
        for set_cfg in req.sets:
            child_types = {child.type for child in set_cfg.fields}
            self.assertEqual(
                child_types,
                {"text_field", "date_field", "text_multiline", "user_field", "integer_field"},
            )

    def test_omitted_connection_and_execution_require_env_and_support_partial_overrides(self) -> None:
        minimal_payload = {
            "template": {"name": "EnvOnlyTemplate", "parent_folder_id": "11391"},
            "fields": [{"type": "text_field", "name": "EmployeeName"}],
        }
        # Fails cleanly when neither JSON nor env provides required credentials
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValidationError):
                load_param_dict(minimal_payload)

        # Partial connection override uses JSON field while reading missing fields from env
        env_values = {
            "OTDS_DOMAIN": "192.168.1.89:8080",
            "OTCS_DOMAIN": "192.168.1.89",
            "OTCS_USERNAME": "Admin",
            "OTCS_PASSWORD": "unit-test-password",
            "OTCS_RETRY_ATTEMPTS": "5",
        }
        with patch.dict(os.environ, env_values, clear=True):
            cfg = load_param_dict(
                {
                    **minimal_payload,
                    "connection": {"username": "OverrideAdmin"},
                    "execution": None,
                }
            )
            self.assertEqual(cfg.connection.username, "OverrideAdmin")
            self.assertEqual(cfg.connection.otds_domain, "192.168.1.89:8080")
            self.assertEqual(cfg.execution.retry_attempts, 5)

            pub_req = PublishTemplateRequest.model_validate(
                {"template_obj_id": "12155", "sql_table_name": "demo4"}
            )
            self.assertEqual(pub_req.connection.otcs_domain, "192.168.1.89")
            self.assertEqual(pub_req.execution.retry_attempts, 5)

    def test_add_webreport_version_request_preserves_js_template_literals_and_uses_env(self) -> None:
        html_css_js = (
            "<style>.card { color: #222; }</style>"
            "<div id='app'>Hi</div>"
            "<script>const row = `${unmatchedJsTemplateVar}`; console.log(row);</script>"
        )
        with patch.dict(
            os.environ,
            {
                "OTDS_DOMAIN": "192.168.1.89:8080",
                "OTCS_DOMAIN": "192.168.1.89",
                "OTCS_USERNAME": "Admin",
                "OTCS_PASSWORD": "unit-test-password",
            },
            clear=True,
        ):
            req = AddWebReportVersionRequest.model_validate(
                {
                    "webreport_id": 13753,
                    "html_code": html_css_js,
                }
            )
        self.assertEqual(req.webreport_id, "13753")
        self.assertEqual(req.filename, "webreport_view.html")
        # JS `${...}` literals inside html_code must never trigger env interpolation errors
        self.assertEqual(req.html_code, html_css_js)
        self.assertEqual(req.connection.otcs_domain, "192.168.1.89")

        with patch.dict(
            os.environ,
            {
                "OTDS_DOMAIN": "192.168.1.89:8080",
                "OTCS_DOMAIN": "192.168.1.89",
                "OTCS_USERNAME": "Admin",
                "OTCS_PASSWORD": "unit-test-password",
            },
            clear=True,
        ):
            with self.assertRaises(ValidationError):
                AddWebReportVersionRequest.model_validate(
                    {"webreport_id": "13753", "html_code": "   "}
                )

    def test_placeholder_password_rejected_before_otds_call(self) -> None:
        for placeholder in ("change_me", "your_password_here"):
            with self.assertRaises(ValidationError):
                load_param_dict(
                    {
                        "connection": {
                            "otds_domain": "192.168.1.89:8080",
                            "otcs_domain": "192.168.1.89",
                            "username": "Admin",
                            "password": placeholder,
                        },
                        "template": {"name": "PlaceholderTest", "parent_folder_id": "11391"},
                    }
                )

    def test_legacy_sample_normalizes_and_strict_preflight_rejects_future_types(self) -> None:
        raw = json.loads((ROOT_DIR / "00_Sample_Param_Json.json").read_text(encoding="utf-8"))
        cfg = load_param_dict(raw)
        # Legacy 'otdsdomain' alias & flat field keys normalized cleanly
        self.assertEqual(cfg.connection.otds_domain, "192.168.1.89:8080")
        self.assertEqual(cfg.sets[0].name, "WorkHistory")
        self.assertFalse(cfg.sets[0].fixed_rows)  # max_rows=10, num_rows=1 auto-unlocked
        self.assertEqual(cfg.sets[0].fields[0].options["length"], 100)
        self.assertEqual(cfg.sets[0].fields[2].options["valid_values"], ["1.0", "2.0", "3.0", "4.0", "5.0"])

        # Strict pre-flight still rejects unimplemented future types ('real_popup') before touching OTCS
        with self.assertRaises(UnsupportedFieldTypeError) as ctx:
            pre_flight_validate(cfg)
        self.assertIn("real_popup", str(ctx.exception))

    def test_env_var_interpolation_and_missing_error(self) -> None:
        old_user = os.environ.get("TEST_OTCS_USER_XYZ")
        try:
            os.environ["TEST_OTCS_USER_XYZ"] = "DynamicUser"
            cfg = load_param_dict(
                {
                    "connection": {
                        "otds_domain": "https://auth.example.com:8443/",
                        "otcs_domain": "otcs.example.com",
                        "username": "${TEST_OTCS_USER_XYZ}",
                        "password": "${TEST_OTCS_PASS_DEFAULT:fallbackPass}",
                    },
                    "template": {"name": "EnvTest", "parent_folder_id": 11391},
                    "fields": [{"type": "text", "name": "Title"}],
                }
            )
            self.assertEqual(cfg.connection.scheme, "https")
            self.assertEqual(cfg.connection.otds_domain, "auth.example.com:8443")
            self.assertEqual(cfg.connection.username, "DynamicUser")
            self.assertEqual(cfg.connection.password.get_secret_value(), "fallbackPass")
            # Shorthand 'text' normalized to 'text_field'
            self.assertEqual(cfg.fields[0].type, "text_field")

            # Verify TextArea aliases and flat rows/cols normalization
            cfg_ta = load_param_dict(
                {
                    "connection": {
                        "otds_domain": "192.168.1.89:8080",
                        "otcs_domain": "192.168.1.89",
                        "username": "Admin",
                        "password": "secret",
                    },
                    "template": {"name": "AliasTest", "parent_folder_id": "11391"},
                    "fields": [
                        {"type": "TextArea", "name": "Summary", "rows": 5, "cols": 45},
                        {"type": "text_area", "name": "Details"},
                    ],
                }
            )
            self.assertEqual(cfg_ta.fields[0].type, "text_multiline")
            self.assertEqual(cfg_ta.fields[1].type, "text_multiline")
            self.assertEqual(cfg_ta.fields[0].options["rows"], 5)
            self.assertEqual(cfg_ta.fields[0].options["cols"], 45)
            self.assertEqual(pre_flight_validate(cfg_ta), ["text_multiline"])
        finally:
            if old_user is None:
                os.environ.pop("TEST_OTCS_USER_XYZ", None)
            else:
                os.environ["TEST_OTCS_USER_XYZ"] = old_user

        with self.assertRaises(ValidationError):
            load_param_dict(
                {
                    "connection": {
                        "otds_domain": "192.168.1.89:8080",
                        "otcs_domain": "192.168.1.89",
                        "username": "${DEFINITELY_MISSING_ENV_VAR_999}",
                        "password": "secret",
                    },
                    "template": {"name": "BadEnv", "parent_folder_id": "11391"},
                }
            )

    def test_row_constraints_and_duplicate_names_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            load_param_dict(
                {
                    "connection": {
                        "otds_domain": "192.168.1.89:8080",
                        "otcs_domain": "192.168.1.89",
                        "username": "u",
                        "password": "p",
                    },
                    "template": {"name": "BadRows", "parent_folder_id": "1"},
                    "fields": [
                        {
                            "type": "text_field",
                            "name": "F1",
                            "fixed_rows": True,
                            "max_rows": 3,
                            "num_rows": 1,
                        }
                    ],
                }
            )

        with self.assertRaises(ValidationError):
            load_param_dict(
                {
                    "connection": {
                        "otds_domain": "192.168.1.89:8080",
                        "otcs_domain": "192.168.1.89",
                        "username": "u",
                        "password": "p",
                    },
                    "template": {"name": "DupNames", "parent_folder_id": "1"},
                    "fields": [
                        {"type": "text_field", "name": "EmployeeName"},
                        {"type": "date_field", "name": "employeename"},
                    ],
                }
            )

    def test_user_field_aliases_and_flat_include_group_normalization(self) -> None:
        cfg = load_param_dict(
            {
                "connection": {
                    "otds_domain": "192.168.1.89:8080",
                    "otcs_domain": "192.168.1.89",
                    "username": "Admin",
                    "password": "secret",
                },
                "template": {"name": "UserFieldTest", "parent_folder_id": "11391"},
                "fields": [
                    {"type": "user", "name": "AssignedOwner", "include_group": True},
                    {"type": "UserField", "name": "Reviewer", "options": {"select_group": False}},
                ],
            }
        )
        self.assertEqual(cfg.fields[0].type, "user_field")
        self.assertEqual(cfg.fields[1].type, "user_field")
        self.assertTrue(cfg.fields[0].options["include_group"])
        self.assertFalse(cfg.fields[1].options["select_group"])
        self.assertEqual(pre_flight_validate(cfg), ["user_field"])

    def test_integer_field_aliases_normalization_and_validation(self) -> None:
        cfg = load_param_dict(
            {
                "connection": {
                    "otds_domain": "192.168.1.89:8080",
                    "otcs_domain": "192.168.1.89",
                    "username": "Admin",
                    "password": "secret",
                },
                "template": {"name": "IntFieldTest", "parent_folder_id": "11391"},
                "fields": [
                    {"type": "int", "name": "EmployeeAge"},
                    {"type": "integer", "name": "YearsExperience"},
                    {"type": "integer_field", "name": "BadgeNumber"},
                ],
            }
        )
        self.assertEqual([f.type for f in cfg.fields], ["integer_field", "integer_field", "integer_field"])
        self.assertEqual(pre_flight_validate(cfg), ["integer_field"])

    def test_v2_template_form_request_env_defaults_and_overrides(self) -> None:
        env_patch = {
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
        minimal_payload = {
            "template": {"name": "BatchQualification"},
            "fields": [{"type": "text", "name": "BatchCode"}],
            "table": {"sql_table_name": "batch_qual_tbl"},
            "webreport": {"name": "BatchQualification_WR"},
            "form": {"name": "BatchQualification_Form"},
        }
        with patch.dict(os.environ, env_patch, clear=True):
            req = TemplateFormCreateV2Request.model_validate(minimal_payload)
            self.assertEqual(req.folder.parent_id, "11391")
            self.assertEqual(req.folder.name, "BatchQualification")
            self.assertIsNone(req.template.parent_folder_id)
            self.assertEqual(req.copy_webreport.original_id, "10707")
            self.assertEqual(req.config_file.filename, "configuration.txt")
            self.assertEqual(req.master_record.form_id, "16616")
            self.assertEqual(req.master_record.is_active, "true")

            scoped = req.to_param_config(parent_folder_id="16106")
            self.assertEqual(scoped.template.parent_folder_id, "16106")
            self.assertEqual(pre_flight_validate(scoped), ["text_field"])

            override_payload = {
                **minimal_payload,
                "folder_name": "CustomFolder",
                "root_parent_folder_id": "22222",
                "dashboard_webreport_original_id": "33333",
                "config_filename": "custom_cfg.json",
                "master_form_id": "44444",
                "master_record": {"fields": {"is_active": "false", "custom_tag": "QA"}},
            }
            req_ov = TemplateFormCreateV2Request.model_validate(override_payload)
            self.assertEqual(req_ov.folder.name, "CustomFolder")
            self.assertEqual(req_ov.folder.parent_id, "22222")
            self.assertEqual(req_ov.copy_webreport.original_id, "33333")
            self.assertEqual(req_ov.config_file.filename, "custom_cfg.json")
            self.assertEqual(req_ov.master_record.form_id, "44444")
            self.assertEqual(req_ov.master_record.fields["custom_tag"], "QA")

        # Missing required v2 env IDs must report ALL missing sections cleanly with exact field locations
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
            with self.assertRaises(ValidationError) as err_ctx:
                TemplateFormCreateV2Request.model_validate(
                    {
                        "folder": {"name": "FolderOnly", "on_exists": "reuse"},
                        "template": {"name": "TplOnly", "on_exists": "reuse"},
                        "fields": [{"type": "text_field", "name": "EmployeeName"}],
                        "table": {"sql_table_name": "demoTB6", "verify": True},
                        "webreport": {"name": "Custom_Screen_WR"},
                        "form": {"name": "TestingForm"},
                        "master_record": {"is_active": "true", "fields": {}},
                    }
                )
            err_locs = {tuple(err["loc"]) for err in err_ctx.exception.errors()}
            self.assertEqual(
                err_locs,
                {("folder",), ("table",), ("copy_webreport",), ("master_record",)},
            )

    def test_v2_sample_file_loads_cleanly_with_env_defaults(self) -> None:
        raw = json.loads(
            (ROOT_DIR / "configs" / "param.template_form_v2.sample.json").read_text(encoding="utf-8")
        )
        env_patch = {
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
        with patch.dict(os.environ, env_patch, clear=True):
            req = TemplateFormCreateV2Request.model_validate(raw)
        self.assertEqual(req.folder.name, "Qualification_Package_V2")
        self.assertEqual(req.folder.parent_id, "11391")
        self.assertEqual(req.copy_webreport.original_id, "10707")
        self.assertEqual(req.master_record.form_id, "16616")
        self.assertEqual(req.table.verify_table_webreport_id, "33168")
        self.assertEqual(req.attachments_folder.name, "Attachments")
        scoped = req.to_param_config(parent_folder_id="16106")
        self.assertEqual(
            pre_flight_validate(scoped),
            ["text_field", "date_field", "text_multiline", "user_field", "integer_field", "set"],
        )

    def test_field_and_set_optional_labels_stored_without_polluting_options(self) -> None:
        cfg = load_param_dict(
            {
                "connection": {
                    "otds_domain": "192.168.1.89:8080",
                    "otcs_domain": "192.168.1.89",
                    "username": "Admin",
                    "password": "secret",
                },
                "template": {"name": "LabelSchemaTest", "parent_folder_id": "11391"},
                "fields": [
                    {
                        "type": "text",
                        "name": "employee_name",
                        "label": "Employee Full Name",
                        "displayLen": "32",
                    },
                    {
                        "type": "date",
                        "name": "hire_date",
                        "labels": {"en": "Hire Date", "de": "Einstellungsdatum"},
                    },
                    {
                        "type": "set",
                        "name": "training_log",
                        "label": "Training Log Entries",
                        "fields": [
                            {"type": "text", "name": "course_code", "label": "Course Code"},
                            {"type": "integer", "name": "score", "labels": "Assessment Score"},
                        ],
                    },
                ],
            }
        )
        self.assertEqual(cfg.fields[0].label, "Employee Full Name")
        self.assertNotIn("label", cfg.fields[0].options)
        self.assertNotIn("labels", cfg.fields[0].options)
        self.assertEqual(cfg.fields[1].label, {"en": "Hire Date", "de": "Einstellungsdatum"})
        set_item = next(f for f in cfg.fields if f.type == "set")
        self.assertEqual(set_item.label, "Training Log Entries")
        self.assertEqual(set_item.fields[0].label, "Course Code")
        self.assertEqual(set_item.fields[1].label, "Assessment Score")

    def test_v2_blob_data_mode_strict_submit_mechanism_and_attachments(self) -> None:
        # Notice OTCS_VERIFY_TABLE_WEBR_ID is intentionally omitted to verify BlobData mode does not require it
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
        base_payload = {
            "folder": {"name": "Blob_Pkg"},
            "template": {"name": "Blob_Tpl"},
            "fields": [{"type": "text", "name": "document_title", "label": "Document Title"}],
            "webreport": {"name": "Blob_WR"},
            "form": {"name": "Blob_Form"},
        }
        with patch.dict(os.environ, blob_env, clear=True):
            # Omitting table AND leaving default submit_mechanism="1" -> rejected
            with self.assertRaises(ValidationError) as default_mech_err:
                TemplateFormCreateV2Request.model_validate(base_payload)
            self.assertIn("submit_mechanism", str(default_mech_err.exception))

            # Explicit submit_mechanism="1" without table -> rejected
            with self.assertRaises(ValidationError) as explicit_1_err:
                TemplateFormCreateV2Request.model_validate(
                    {
                        **base_payload,
                        "table": {"sql_table_name": ""},
                        "form": {"name": "Blob_Form", "submit_mechanism": "1"},
                    }
                )
            self.assertIn("BlobData", str(explicit_1_err.exception))

            # Valid BlobData mode with numeric 3 or string "3" + custom attachments folder env
            with patch.dict(
                os.environ,
                {**blob_env, "OTCS_ATTACHMENTS_FOLDER_NAME": "SupportingDocs"},
                clear=True,
            ):
                req_blob = TemplateFormCreateV2Request.model_validate(
                    {
                        **base_payload,
                        "form": {"name": "Blob_Form", "submit_mechanism": 3},
                    }
                )
            self.assertIsNone(req_blob.table.sql_table_name)
            self.assertEqual(req_blob.form.submit_mechanism, "3")
            self.assertEqual(req_blob.attachments_folder.name, "SupportingDocs")
            self.assertTrue(req_blob.folder.validate_unique)

            # Providing sql_table_name together with submit_mechanism="3" -> rejected
            with patch.dict(
                os.environ,
                {**blob_env, "OTCS_VERIFY_TABLE_WEBR_ID": "33168"},
                clear=True,
            ):
                with self.assertRaises(ValidationError):
                    TemplateFormCreateV2Request.model_validate(
                        {
                            **base_payload,
                            "table": {"sql_table_name": "some_sql_tbl"},
                            "form": {"name": "Blob_Form", "submit_mechanism": "3"},
                        }
                    )


if __name__ == "__main__":
    unittest.main()
