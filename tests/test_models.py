"""Tests for param configuration loading, validation, env interpolation, and normalization."""

from __future__ import annotations

import json
import os
from pathlib import Path
import unittest

from pydantic import ValidationError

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
        self.assertEqual(types, ["text_field", "date_field", "set"])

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

        # Strict pre-flight rejects future types ('integer_field') before touching OTCS
        with self.assertRaises(UnsupportedFieldTypeError) as ctx:
            pre_flight_validate(cfg)
        self.assertIn("integer_field", str(ctx.exception))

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


if __name__ == "__main__":
    unittest.main()
