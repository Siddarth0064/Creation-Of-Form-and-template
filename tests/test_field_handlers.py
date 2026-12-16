"""Tests for dynamic field serialization, checkbox omission, and registry errors."""

from __future__ import annotations

from pathlib import Path
import unittest

from otcs_form_gen.client.exceptions import (
    ConfigValidationError,
    UnsupportedFieldTypeError,
)
from otcs_form_gen.config.models import FieldConfig
from otcs_form_gen.fields import FieldRegistry
from otcs_form_gen.parsers import parse_create_attr_form

ROOT_DIR = Path(__file__).resolve().parent.parent


def _load_attr_form(filename: str):
    raw = (ROOT_DIR / filename).read_text(encoding="utf-8", errors="replace")
    return parse_create_attr_form(raw.split("Response:", 1)[1].strip())


class TestFieldHandlers(unittest.TestCase):
    def test_date_field_omits_time_field_when_false_and_normalizes_format(self) -> None:
        form = _load_attr_form("05.1_creating_Date_field.html")
        cfg = FieldConfig(
            type="date_field",
            name="JoiningDate",
            comment="Start date",
            required=True,
            show_in_search=False,
            options={"format": "yyyy/MM/dd", "time_field": False},
        )
        handler = FieldRegistry.get("date_field")
        payload = handler.build_attrcreate2_payload(
            cfg,
            form,
            next_url="/otcs/cs.exe?func=ll&objid=11391&objAction=browse&sort=name",
        )

        self.assertEqual(payload["AttrDisplayName"], "JoiningDate")
        self.assertEqual(payload["FormatStr"], "%Y/%m/%d")
        self.assertEqual(payload["AttrRequired"], "on")
        self.assertNotIn("AttrShowInSearch", payload)
        # Critical safeguard: unchecked TimeField must be omitted completely
        self.assertNotIn("TimeField", payload)
        self.assertEqual(payload["CacheID"], "753810334")
        self.assertEqual(payload["secureRequestToken"], form.secure_request_token)

    def test_date_field_includes_time_field_when_true_and_rejects_bad_format(self) -> None:
        form = _load_attr_form("05.1_creating_Date_field.html")
        handler = FieldRegistry.get("date_field")

        cfg_time = FieldConfig(
            type="date_field",
            name="EventTimestamp",
            options={"format": "%Y-%m-%d", "time_field": True},
        )
        payload = handler.build_attrcreate2_payload(cfg_time, form, next_url="/otcs/cs.exe")
        self.assertEqual(payload["TimeField"], "1")
        self.assertEqual(payload["FormatStr"], "%Y-%m-%d")

        cfg_bad = FieldConfig(
            type="date_field",
            name="BadDate",
            options={"format": "dd/invalid/yyyy"},
        )
        with self.assertRaises(ConfigValidationError):
            handler.build_attrcreate2_payload(cfg_bad, form, next_url="/otcs/cs.exe")

    def test_text_field_payload_and_order_after_resolution(self) -> None:
        form = _load_attr_form("06.1_creating_text_field.html")
        handler = FieldRegistry.get("text_field")

        # Default order_after=None preserves OTCS pre-selected last attribute ('1' = NewDateField)
        cfg_append = FieldConfig(
            type="text_field",
            name="EmployeeName",
            required=True,
            show_in_search=True,
            options={"length": 64, "display_len": 32, "multilingual": True},
        )
        payload = handler.build_attrcreate2_payload(cfg_append, form, next_url="/otcs/cs.exe")
        self.assertEqual(payload["AttrLength"], "64")
        self.assertEqual(payload["AttrDisplayLen"], "32")
        self.assertEqual(payload["AttrMultilingual"], "on")
        self.assertEqual(payload["AttrOrderSel"], "1")

        # Explicit order_after='<None>' places first ('0')
        cfg_first = FieldConfig(
            type="text_field",
            name="FirstField",
            order_after="__first__",
            options={"multilingual": False},
        )
        payload_first = handler.build_attrcreate2_payload(cfg_first, form, next_url="/otcs/cs.exe")
        self.assertEqual(payload_first["AttrOrderSel"], "0")
        self.assertNotIn("AttrMultilingual", payload_first)

    def test_text_multiline_textarea_payload_and_checkbox_omission(self) -> None:
        form = _load_attr_form("07.1_creating_TextArea_Field.html")
        handler = FieldRegistry.get("text_multiline")
        self.assertEqual(handler.attr_type_code, 11)

        cfg = FieldConfig(
            type="textarea",
            name="AddressNotes",
            comment="Mailing address",
            required=True,
            show_in_search=True,
            options={"rows": 5, "cols": 40, "multilingual": False},
        )
        payload = handler.build_attrcreate2_payload(cfg, form, next_url="/otcs/cs.exe")
        self.assertEqual(payload["AttrType"], "11")
        self.assertEqual(payload["AttrDisplayName"], "AddressNotes")
        self.assertEqual(payload["AttrRows"], "5")
        self.assertEqual(payload["AttrColumns"], "40")
        self.assertEqual(payload["AttrRequired"], "on")
        self.assertEqual(payload["AttrShowInSearch"], "on")
        self.assertNotIn("AttrMultilingual", payload)
        self.assertEqual(payload["CacheID"], "814971075")
        self.assertEqual(payload["secureRequestToken"], form.secure_request_token)

        # Verify multilingual=True sends 'on'
        cfg_ml = FieldConfig(
            type="text_multiline",
            name="BioNotes",
            options={"rows": 4, "columns": 50, "multilingual": True},
        )
        payload_ml = handler.build_attrcreate2_payload(cfg_ml, form, next_url="/otcs/cs.exe")
        self.assertEqual(payload_ml["AttrMultilingual"], "on")
        self.assertEqual(payload_ml["AttrRows"], "4")
        self.assertEqual(payload_ml["AttrColumns"], "50")

    def test_user_field_payload_and_select_group_omission(self) -> None:
        form = _load_attr_form("08.1_creating_User_Field.html")
        handler = FieldRegistry.get("user_field")
        self.assertEqual(handler.attr_type_code, 14)

        # Default include_group=False must omit SelectGroup completely
        cfg_user_only = FieldConfig(
            type="user",
            name="AssignedOwner",
            comment="Primary owner",
            required=True,
            show_in_search=True,
            order_after="EmployeeName",
            options={"include_group": False},
        )
        payload = handler.build_attrcreate2_payload(
            cfg_user_only,
            form,
            next_url="/otcs/cs.exe?func=ll&objid=11391&objAction=browse&sort=name",
        )
        self.assertEqual(payload["AttrType"], "14")
        self.assertEqual(payload["AttrDisplayName"], "AssignedOwner")
        self.assertEqual(payload["AttrRequired"], "on")
        self.assertEqual(payload["AttrShowInSearch"], "on")
        self.assertEqual(payload["AttrOrderSel"], "1")
        self.assertNotIn("SelectGroup", payload)
        self.assertEqual(payload["CacheID"], "1366089417")
        self.assertEqual(payload["secureRequestToken"], form.secure_request_token)

        # include_group=True sends checked SelectGroup value '1'
        cfg_with_group = FieldConfig(
            type="user_field",
            name="ApproverGroupOrUser",
            options={"include_group": True},
        )
        payload_grp = handler.build_attrcreate2_payload(
            cfg_with_group,
            form,
            next_url="/otcs/cs.exe",
        )
        self.assertEqual(payload_grp["SelectGroup"], "1")
        self.assertEqual(payload_grp["AttrOrderSel"], "3")  # WorkHistory pre-selected

        # Invalid option must raise ConfigValidationError
        cfg_bad = FieldConfig(
            type="user_field",
            name="BadUserField",
            options={"unknown_flag": True},
        )
        with self.assertRaises(ConfigValidationError):
            handler.validate_options(cfg_bad)

    def test_integer_field_payload_from_09_1_capture(self) -> None:
        form = _load_attr_form("09.1_Creating_Int_Field.html")
        handler = FieldRegistry.get("integer_field")
        self.assertEqual(handler.attr_type_code, 2)

        cfg = FieldConfig(
            type="int",
            name="EmployeeAge",
            comment="Employee age in years",
            required=True,
            show_in_search=True,
            order_after="EmployeeName",
        )
        payload = handler.build_attrcreate2_payload(
            cfg,
            form,
            next_url="/otcs/cs.exe?func=ll&objid=11391&objAction=browse&sort=name",
        )
        self.assertEqual(payload["AttrType"], "2")
        self.assertEqual(payload["AttrDisplayName"], "EmployeeAge")
        self.assertEqual(payload["AttrComment"], "Employee age in years")
        self.assertEqual(payload["AttrFixedRows"], "1")
        self.assertEqual(payload["AttrMaxRows"], "1")
        self.assertEqual(payload["AttrNumRows"], "1")
        self.assertEqual(payload["AttrRequired"], "on")
        self.assertEqual(payload["AttrShowInSearch"], "on")
        self.assertEqual(payload["AttrOrderSel"], "3")  # EmployeeName in 09.1
        self.assertEqual(payload["CacheID"], "2131531404")
        self.assertEqual(payload["secureRequestToken"], form.secure_request_token)

        # Invalid option must raise ConfigValidationError
        cfg_bad = FieldConfig(
            type="integer_field",
            name="BadIntField",
            options={"length": 10},
        )
        with self.assertRaises(ConfigValidationError):
            handler.validate_options(cfg_bad)

    def test_unimplemented_future_type_raises_helpful_error(self) -> None:
        with self.assertRaises(UnsupportedFieldTypeError) as ctx:
            FieldRegistry.get("integer_popup")
        self.assertIn("Integer: Popup", str(ctx.exception))
        self.assertIn("AttrType=12", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
