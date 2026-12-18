"""Tests for Click CLI commands and create_form_parser."""

from __future__ import annotations

from pathlib import Path
import json
import unittest

from click.testing import CliRunner

from otcs_form_gen import __version__
from otcs_form_gen.cli import main
from otcs_form_gen.parsers import parse_create_template_form

ROOT_DIR = Path(__file__).resolve().parent.parent


class TestCliAndCreateFormParser(unittest.TestCase):
    def test_cli_version(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["--version"])
        self.assertEqual(result.exit_code, 0, msg=result.output)
        self.assertIn(__version__, result.output)
        self.assertIn("0.14.1", result.output)

    def test_cli_validate_sample_param_succeeds(self) -> None:
        runner = CliRunner()
        result = runner.invoke(
            main,
            ["validate", "--param", str(ROOT_DIR / "configs" / "param.sample.json")],
        )
        self.assertEqual(result.exit_code, 0, msg=result.output)
        data = json.loads(result.output)
        self.assertTrue(data["valid"])
        self.assertEqual(data["types_used"], ["text_field", "date_field", "text_multiline", "set"])

    def test_cli_validate_legacy_sample_rejects_future_types(self) -> None:
        runner = CliRunner()
        result = runner.invoke(
            main,
            ["validate", "--param", str(ROOT_DIR / "00_Sample_Param_Json.json")],
        )
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("real_popup", result.output)

    def test_cli_list_types(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["list-types"])
        self.assertEqual(result.exit_code, 0, msg=result.output)
        rows = json.loads(result.output)
        by_key = {row["type_key"]: row for row in rows}
        self.assertEqual(by_key["text_field"]["status"], "ACTIVE")
        self.assertEqual(by_key["text_multiline"]["status"], "ACTIVE")
        self.assertEqual(by_key["date_field"]["status"], "ACTIVE")
        self.assertEqual(by_key["user_field"]["status"], "ACTIVE")
        self.assertEqual(by_key["integer_field"]["status"], "ACTIVE")
        self.assertEqual(by_key["set"]["status"], "ACTIVE")
        self.assertEqual(by_key["real_popup"]["status"], "PLANNED")

    def test_parse_create_template_form_preserves_empty_selected_option(self) -> None:
        html = """
        <html><body><form name="CreateForm" action="/otcs/cs.exe" method="post">
            <input type="hidden" name="func" value="ll">
            <input type="hidden" name="objType" value="230">
            <input type="hidden" name="objAction" value="create2">
            <input type="hidden" name="CTT_ID" value="11391">
            <input type="hidden" name="CTT_Path" value="My Folder">
            <input type="hidden" name="secureRequestToken" value="TOK_CREATE">
            <select name="templatetype">
                <option value="" selected>Default</option>
                <option value="Custom">Custom</option>
            </select>
        </form></body></html>
        """
        parsed = parse_create_template_form(html)
        self.assertEqual(parsed.secure_request_token, "TOK_CREATE")
        self.assertEqual(parsed.form_fields["CTT_Path"], "My Folder")
        self.assertEqual(parsed.form_fields["templatetype"], "")


if __name__ == "__main__":
    unittest.main()
