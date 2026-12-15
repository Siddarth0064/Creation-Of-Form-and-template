"""Tests parsing real OTCS HTTP HTML responses captured in the workspace."""

from __future__ import annotations

from pathlib import Path
import unittest

from otcs_form_gen.parsers import (
    find_template_row,
    parse_browse_page,
    parse_create_attr_form,
    parse_painter_form,
)

ROOT_DIR = Path(__file__).resolve().parent.parent


def _read_html_response(filename: str) -> str:
    raw = (ROOT_DIR / filename).read_text(encoding="utf-8", errors="replace")
    if "Response:" in raw:
        return raw.split("Response:", 1)[1].strip()
    return raw


class TestParsersOnCaptures(unittest.TestCase):
    def test_parse_04_read_created_form_browse_page(self) -> None:
        html = _read_html_response("04_Read_Created_Form.html")
        parsed = parse_browse_page(html)

        self.assertEqual(parsed.total_pages, 1)
        self.assertEqual(parsed.total_count, 2)
        self.assertEqual(
            parsed.secure_request_token,
            "qbT8Mx9Q/l8skeT6rGFni52YqxABZraToXYDkXvK2WS62jrxqWjLLdQZ9RsC7Xi1C1+8UJH40rQ=",
        )

        row = find_template_row(parsed.rows, "test2")
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row.data_id, "12155")
        self.assertEqual(row.obj_type, "230")
        self.assertEqual(row.version_num, "0")

    def test_parse_browse_page_handles_escaped_single_quotes(self) -> None:
        snippet = """
        <html><body>
        <form name="BrowseViewFrm"><input type="hidden" name="secureRequestToken" value="TOK123"></form>
        <script>
        DataStringToVariables( '{"currentPageNum":0,"totalPages":1,"totalCount":1,"myRows":[{"dataId":"999","name":"O\\'Reilly Form","type":"230","typeName":"Form Template","versionNum":"0","dateReal":"20261215"}]}' );
        </script>
        </body></html>
        """
        parsed = parse_browse_page(snippet)
        row = find_template_row(parsed.rows, "O'Reilly Form")
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row.data_id, "999")
        self.assertEqual(parsed.secure_request_token, "TOK123")

    def test_parse_05_1_create_date_attr_form(self) -> None:
        html = _read_html_response("05.1_creating_Date_field.html")
        form = parse_create_attr_form(html)

        self.assertEqual(form.cache_id, "753810334")
        self.assertEqual(
            form.secure_request_token,
            "FVGuyXxiQ6c85f91+KC+DCia5Fpf8xzf50dKoVpc2xka8Q9LM1G5hR9PquMA6UZ1C3hcBy0qb6s=",
        )
        self.assertEqual(form.hidden_inputs["AttrType"], "301")
        self.assertEqual(form.hidden_inputs["AttrParentId"], "1")
        self.assertEqual(form.checkboxes["TimeField"].checked_value, "1")
        self.assertFalse(form.checkboxes["TimeField"].default_checked)
        self.assertEqual(form.checkboxes["AttrShowInSearch"].checked_value, "on")
        self.assertTrue(form.checkboxes["AttrShowInSearch"].default_checked)

        # Verify lxml.html handled unclosed <OPTION> tags cleanly without footer bleed
        format_sel = form.selects["FormatStr"]
        self.assertEqual(len(format_sel.options), 10)
        self.assertEqual(format_sel.options[-1].value, "%B %d, %Y")
        self.assertEqual(format_sel.options[-1].text, "January 03, 1981")

    def test_parse_06_1_create_text_attr_form(self) -> None:
        html = _read_html_response("06.1_creating_text_field.html")
        form = parse_create_attr_form(html)

        self.assertEqual(form.cache_id, "1402168905")
        self.assertEqual(form.hidden_inputs["AttrType"], "-1")
        self.assertEqual(form.text_inputs["AttrLength"], "32")
        self.assertEqual(form.text_inputs["AttrDisplayLen"], "32")
        self.assertEqual(form.checkboxes["AttrMultilingual"].checked_value, "on")

        order_sel = form.selects["AttrOrderSel"]
        self.assertEqual([(o.value, o.text, o.selected) for o in order_sel.options], [
            ("0", "<None>", False),
            ("1", "NewDateField", True),
        ])

    def test_parse_05_2_and_06_2_painter_forms(self) -> None:
        html_date = _read_html_response("05.2_adding_Date_field.html")
        painter_date = parse_painter_form(html_date)
        self.assertEqual(painter_date.cache_id, "753810334")
        self.assertEqual(
            painter_date.secure_request_token,
            "IFJgTnGHUovzpz1tuEiqXxiA3Jeo7+/zWXcbf7vKKyaygIeoZ8G0WMkvu7d8KtLoleKASFzlwkU=",
        )
        self.assertEqual(len(painter_date.control_inputs), 13)
        self.assertNotIn("_1_1_3_1", painter_date.control_inputs)
        self.assertTrue(painter_date.has_attribute("NewDateField"))
        self.assertEqual(len(painter_date.supported_attr_types), 16)
        self.assertEqual(painter_date.supported_attr_types[-18], "Set")

        html_text = _read_html_response("06.2_adding_text_field.html")
        painter_text = parse_painter_form(html_text)
        self.assertTrue(painter_text.has_attribute("NewTextField"))
        self.assertTrue(painter_text.has_attribute("NewDateField"))


if __name__ == "__main__":
    unittest.main()
