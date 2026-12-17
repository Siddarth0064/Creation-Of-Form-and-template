"""Tests parsing real OTCS HTTP HTML responses captured in the workspace."""

from __future__ import annotations

from pathlib import Path
import unittest

from otcs_form_gen.client.exceptions import (
    AuthError,
    FormParseError,
    OtcsServerError,
    TemplateNotFoundError,
)
from otcs_form_gen.parsers import (
    find_row_by_name_and_type,
    find_template_row,
    parse_add_webreport_version_response,
    parse_browse_page,
    parse_create_attr_form,
    parse_create_form_step2,
    parse_create_webreport_form,
    parse_functions_menu_for_form,
    parse_list_views_page,
    parse_painter_form,
    parse_publish_table_response,
    parse_verify_table_response,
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

    def test_parse_painter_form_resolves_multiple_nested_sets_innermost_first(self) -> None:
        html = """
        <html><body>
        <form name="PainterForm" method="POST" action="/otcs/cs.exe">
          <input type="hidden" name="func" value="ll">
          <input type="hidden" name="objId" value="12155">
          <input type="hidden" name="CacheID" value="777">
          <input type="hidden" name="secureRequestToken" value="TOK_SET">
          <div id="1M" class="menu"><a href="#" onClick="goNewAttr(-18, '1')">Set</a></div>
          <table>
            <tr><td>
              <table>
                <tr><td><a id="label_1_1_3" href="#" onClick="editAttrSubmit('3')">RootText</a></td></tr>
                <tr><td>
                  <a id="label_1_1_4" href="#" onClick="editAttrSubmit('4')">WorkHistory</a>
                  <div id="4M" class="menu"><a href="#" onClick="goNewAttr(-1, '4')">Text: Field</a></div>
                </td></tr>
                <tr><td>
                  <a id="label_1_1_7" href="#" onClick="editAttrSubmit('7')">Projects</a>
                  <div id="7M" class="menu"><a href="#" onClick="goNewAttr(301, '7')">Date: Field</a></div>
                </td></tr>
              </table>
            </td></tr>
          </table>
        </form>
        </body></html>
        """
        painter = parse_painter_form(html)
        self.assertEqual(painter.resolve_set_parent_id("WorkHistory"), "4")
        self.assertEqual(painter.resolve_set_parent_id("Projects"), "7")
        self.assertNotIn("RootText", painter.set_parent_map)

    def test_parse_03_2_view_templates_real_structure(self) -> None:
        html = _read_html_response("03.2_View_Templates.html")
        painter = parse_painter_form(html)

        self.assertEqual(
            painter.secure_request_token,
            "KYGnk1qNJPL+KSWHX4m7Kphc+wcrQL5ln2XgEuHuF7gP/kR0bafm2okV/IYebja5T/I98PAkGRo=",
        )
        self.assertEqual(painter.set_parent_map, {"WorkHistory": "4"})

        emp = painter.get_attribute("EmployeeName", parent_id="1")
        self.assertIsNotNone(emp)
        assert emp is not None
        self.assertEqual(emp.attr_id, "2")
        self.assertEqual(emp.index, 1)
        self.assertIsNone(emp.sub_index)
        self.assertEqual(emp.index_path, "1")
        self.assertEqual(emp.type_label, "Text: Field")
        self.assertEqual(emp.rows_info, "3 (5 max)")
        self.assertTrue(emp.required)
        self.assertEqual(emp.details["length"], 64)
        self.assertEqual(emp.details["display_len"], 32)

        joining = painter.get_attribute("JoiningDate", parent_id="1")
        self.assertIsNotNone(joining)
        assert joining is not None
        self.assertEqual(joining.attr_id, "3")
        self.assertEqual(joining.index, 2)
        self.assertIsNone(joining.sub_index)
        self.assertEqual(joining.index_path, "2")
        self.assertEqual(joining.type_label, "Date: Field")
        self.assertFalse(joining.details["time_field"])

        wh = painter.get_attribute("WorkHistory", parent_id="1")
        self.assertIsNotNone(wh)
        assert wh is not None
        self.assertTrue(wh.is_set)
        self.assertEqual(wh.attr_id, "4")
        self.assertEqual(wh.index, 3)
        self.assertIsNone(wh.sub_index)
        self.assertEqual(wh.index_path, "3")
        self.assertEqual(wh.set_parent_id, "4")
        self.assertEqual(wh.details["max_rows"], 10)

        company = painter.get_attribute("CompanyName", parent_id="4")
        self.assertIsNotNone(company)
        assert company is not None
        self.assertFalse(company.is_set)
        self.assertEqual(company.attr_id, "5")
        self.assertEqual(company.index, 3)
        self.assertEqual(company.sub_index, 1)
        self.assertEqual(company.index_path, "3.1")
        self.assertEqual(company.type_label, "Text: Field")
        self.assertEqual(company.details["length"], 100)

        start = painter.get_attribute("StartDate", parent_id="4")
        self.assertIsNotNone(start)
        assert start is not None
        self.assertEqual(start.attr_id, "6")
        self.assertEqual(start.index, 3)
        self.assertEqual(start.sub_index, 2)
        self.assertEqual(start.index_path, "3.2")
        self.assertFalse(start.is_set)
        self.assertEqual(start.type_label, "Date: Field")
        self.assertFalse(start.details["time_field"])

    def test_parse_07_1_create_textarea_and_07_2_error_summary(self) -> None:
        html_71 = _read_html_response("07.1_creating_TextArea_Field.html")
        form = parse_create_attr_form(html_71)
        self.assertEqual(form.cache_id, "814971075")
        self.assertEqual(form.hidden_inputs["AttrType"], "11")
        self.assertEqual(form.text_inputs["AttrRows"], "3")
        self.assertEqual(form.text_inputs["AttrColumns"], "32")
        self.assertEqual(form.checkboxes["AttrMultilingual"].checked_value, "on")
        self.assertEqual(
            [o.text for o in form.selects["AttrOrderSel"].options],
            ["<None>", "EmployeeName", "JoiningDate", "WorkHistory", "EmployeeName1"],
        )

        html_72 = _read_html_response("07.2_Adding_Textarea_field.html")
        with self.assertRaises(FormParseError) as ctx:
            parse_painter_form(html_72)
        self.assertIn("Error processing request", str(ctx.exception))

    def test_parse_painter_form_extracts_textarea_widget_details(self) -> None:
        html = """
        <html><body><form name="PainterForm" method="POST" action="/otcs/cs.exe">
          <input type="hidden" name="func" value="ll">
          <input type="hidden" name="objId" value="12196">
          <input type="hidden" name="CacheID" value="0">
          <input type="hidden" name="secureRequestToken" value="TOK_TA">
          <table class="attrTable">
            <tr>
              <td class="attrLabel">Text: MultiLine</td>
              <td class="attrLabel">1 (locked)</td>
              <td>
                <a id="label_1_1_7" href="#" onClick="editAttrSubmit('7')">Notes</a>
                <textarea name="_1_1_7_1" rows="5" cols="40"></textarea>
              </td>
            </tr>
          </table>
        </form></body></html>
        """
        painter = parse_painter_form(html)
        notes = painter.get_attribute("Notes", parent_id="1")
        self.assertIsNotNone(notes)
        assert notes is not None
        self.assertEqual(notes.type_label, "Text: MultiLine")
        self.assertEqual(notes.details["rows"], 5)
        self.assertEqual(notes.details["columns"], 40)

    def test_parse_00_01_publish_and_00_02_verify_template_captures(self) -> None:
        publish_html = _read_html_response("00_01_Publish_template.html")
        pub_res = parse_publish_table_response(publish_html)
        self.assertTrue(pub_res.published)
        self.assertTrue(pub_res.secure_request_token)

        verify_html = _read_html_response("00_02_Verify_template.html")
        ver_res = parse_verify_table_response(verify_html)
        self.assertTrue(ver_res.verified)
        self.assertEqual(ver_res.status_heading, "Verify Successful")
        self.assertIn("demo4(*) are compatible with this template", ver_res.message)
        self.assertTrue(ver_res.secure_request_token)

    def test_parse_verify_table_response_handles_incompatible_and_error(self) -> None:
        mismatch_html = """
        <html><head><title>Manage Relational Tables for Sample</title></head><body>
        <form name="CreateTableForm">
          <input type="hidden" name="secureRequestToken" value="TOK_MISMATCH">
          <table>
            <tr><td class="important">Verify Failed</td></tr>
            <tr><td class="explanatoryText">The schema(s) for table(s) named missing_tbl(*) does not exist.</td></tr>
          </table>
        </form></body></html>
        """
        ver_res = parse_verify_table_response(mismatch_html)
        self.assertFalse(ver_res.verified)
        self.assertEqual(ver_res.status_heading, "Verify Failed")
        self.assertEqual(ver_res.secure_request_token, "TOK_MISMATCH")

        error_html = """
        <html><head><title>Content Server Error</title></head><body>
          <div class="cs-form-message-error">Table creation failed due to permissions.</div>
        </body></html>
        """
        with self.assertRaises(OtcsServerError):
            parse_publish_table_response(error_html)
        with self.assertRaises(OtcsServerError):
            parse_verify_table_response(error_html)

    def test_parse_08_1_create_user_08_2_painter_and_08_3_submit(self) -> None:
        html_81 = _read_html_response("08.1_creating_User_Field.html")
        form = parse_create_attr_form(html_81)
        self.assertEqual(form.cache_id, "1366089417")
        self.assertEqual(form.hidden_inputs["AttrType"], "14")
        self.assertEqual(form.checkboxes["SelectGroup"].checked_value, "1")
        self.assertFalse(form.checkboxes["SelectGroup"].default_checked)
        self.assertEqual(
            [o.text for o in form.selects["AttrOrderSel"].options],
            ["<None>", "EmployeeName", "JoiningDate", "WorkHistory"],
        )

        html_82 = _read_html_response("08.2_Adding_User_Field.html")
        painter = parse_painter_form(html_82)
        self.assertEqual(painter.cache_id, "1827877610")
        user_attr = painter.get_attribute("NewUserField", parent_id="1")
        self.assertIsNotNone(user_attr)
        assert user_attr is not None
        self.assertEqual(user_attr.attr_id, "11")
        self.assertEqual(user_attr.type_label, "User: Field")
        self.assertTrue(user_attr.required)
        self.assertTrue(user_attr.details["include_group"])
        self.assertNotIn("display_len", user_attr.details)

        html_83 = _read_html_response("08.3_Submitting_user_Field.html")
        browse = parse_browse_page(html_83)
        self.assertGreater(browse.total_count, 0)
        self.assertTrue(browse.secure_request_token)

    def test_parse_painter_form_user_field_inside_set_not_misclassified_as_text(self) -> None:
        html = """
        <html><body><form name="PainterForm" method="POST" action="/otcs/cs.exe">
          <input type="hidden" name="func" value="ll">
          <input type="hidden" name="objId" value="10723">
          <input type="hidden" name="CacheID" value="0">
          <input type="hidden" name="secureRequestToken" value="TOK_USER_SET">
          <table class="attrTable">
            <tr>
              <td class="attrLabel">Set</td>
              <td class="attrLabel">1 (5 max)</td>
              <td>
                <table class="specificAttrTable">
                  <tr class="containerAttributeHeader">
                    <td><a id="label_1_1_4" href="#" onClick="editAttrSubmit('4')">Approvals</a></td>
                    <td><a href="#" onClick="goNewAttr(14, '4')">User: Field</a></td>
                  </tr>
                  <tr>
                    <td>
                      <script>
                        url = '/otcs/cs.exe?func=user.SelectUserDlg&formname=PainterForm&fieldprefix=_1_1_4_1_5_1&title=Select%20User&DisplayUserName&NoGroups=TRUE';
                      </script>
                      <a id="Approver__1_1_4" href="#" onClick="editAttrSubmit('5')">Approver</a>
                      <input type="hidden" name="_1_1_4_1_5_1_ID" value="">
                      <input type="hidden" name="_1_1_4_1_5_1_SavedName" value="">
                      <input type="text" name="_1_1_4_1_5_1_Name" alt="Select User" size="23">
                    </td>
                  </tr>
                </table>
              </td>
            </tr>
          </table>
        </form></body></html>
        """
        painter = parse_painter_form(html)
        approver = painter.get_attribute("Approver", parent_id="4")
        self.assertIsNotNone(approver)
        assert approver is not None
        self.assertEqual(approver.type_label, "User: Field")
        self.assertFalse(approver.details["include_group"])
        self.assertNotIn("display_len", approver.details)

    def test_parse_09_1_create_int_09_2_painter_and_09_3_submit(self) -> None:
        html_91 = _read_html_response("09.1_Creating_Int_Field.html")
        form = parse_create_attr_form(html_91)
        self.assertEqual(form.cache_id, "2131531404")
        self.assertEqual(form.hidden_inputs["AttrType"], "2")
        self.assertEqual(
            [o.text for o in form.selects["AttrOrderSel"].options],
            [
                "<None>",
                "NewUserField",
                "NewDateField",
                "EmployeeName",
                "JoiningDate",
                "AddressNotes",
                "EmployeeName1",
                "WorkHistory",
            ],
        )

        html_92 = _read_html_response("09.2_Adding_int_Field.html")
        painter = parse_painter_form(html_92)
        self.assertEqual(painter.cache_id, "1827877610")
        int_attr = painter.get_attribute("NewIntegerField1", parent_id="1")
        self.assertIsNotNone(int_attr)
        assert int_attr is not None
        self.assertEqual(int_attr.attr_id, "13")
        self.assertEqual(int_attr.type_label, "Integer: Field")
        self.assertTrue(int_attr.required)
        self.assertNotIn("length", int_attr.details)
        self.assertNotIn("display_len", int_attr.details)

        html_93 = _read_html_response("09.3_Submitting_Int_field.html")
        browse = parse_browse_page(html_93)
        self.assertGreater(browse.total_count, 0)
        self.assertTrue(browse.secure_request_token)

    def test_parse_painter_form_integer_field_inside_set_not_misclassified_as_text(self) -> None:
        html = """
        <html><body><form name="PainterForm" method="POST" action="/otcs/cs.exe">
          <input type="hidden" name="func" value="ll">
          <input type="hidden" name="objId" value="10939">
          <input type="hidden" name="CacheID" value="0">
          <input type="hidden" name="secureRequestToken" value="TOK_INT_SET">
          <table class="attrTable">
            <tr>
              <td class="attrLabel">Set</td>
              <td class="attrLabel">1 (5 max)</td>
              <td>
                <table class="specificAttrTable">
                  <tr class="containerAttributeHeader">
                    <td><a id="label_1_1_4" href="#" onClick="editAttrSubmit('4')">WorkHistory</a></td>
                    <td><a href="#" onClick="goNewAttr(2, '4')">Integer: Field</a></td>
                  </tr>
                  <tr>
                    <td>
                      <a id="YearsWorked__1_1_4" href="#" onClick="editAttrSubmit('5')">YearsWorked</a>
                      <input type="text" pattern="[-+]?[0-9]*[.,]?[0-9]+" name="_1_1_4_1_5_1" title="The value of the attribute 'YearsWorked' must be an integer in the range of -9223372036854775808 to 9223372036854775807." size="20" maxlength="20">
                    </td>
                  </tr>
                </table>
              </td>
            </tr>
          </table>
        </form></body></html>
        """
        painter = parse_painter_form(html)
        years = painter.get_attribute("YearsWorked", parent_id="4")
        self.assertIsNotNone(years)
        assert years is not None
        self.assertEqual(years.type_label, "Integer: Field")
        self.assertNotIn("length", years.details)
        self.assertNotIn("display_len", years.details)

    def test_parse_00_04_to_00_06_webreport_captures(self) -> None:
        lv04 = parse_list_views_page(_read_html_response("00_04_List_Custom_Views_Templates.html"))
        self.assertIn("Test1", lv04.template_title)
        self.assertIsNotNone(lv04.add_webreport_url)
        assert lv04.add_webreport_url is not None
        self.assertIn("objType=30303", lv04.add_webreport_url)

        cw05 = parse_create_webreport_form(
            _read_html_response("00_05_Create_CustomForm_FormSection.html")
        )
        self.assertTrue(cw05.secure_request_token)
        self.assertEqual(cw05.form_fields["objAction"], "create2")

        lv06 = parse_list_views_page(
            _read_html_response("00_06_Submit_custom_view_Template.html")
        )
        found_wr = lv06.find_view("testing3")
        self.assertIsNotNone(found_wr)
        assert found_wr is not None
        self.assertEqual(found_wr.obj_id, "11569")

    def test_parse_00_07_to_00_09_02_form_captures(self) -> None:
        fm07 = parse_functions_menu_for_form(
            _read_html_response("00_07_Funtional_menu_for_Form.html")
        )
        self.assertEqual(fm07.aft_id, "12415")
        self.assertEqual(fm07.parent_id, "11391")
        self.assertEqual(fm07.folder_name, "Form And Template Creation PlayZone")
        self.assertIn("Sample_Generated_Template8", fm07.aft_path)

        cw08 = parse_create_webreport_form(_read_html_response("00_08_Make_Form_From.html"))
        self.assertTrue(cw08.secure_request_token)

        step2 = parse_create_form_step2(_read_html_response("00_09_01_Submit_Form.html"))
        self.assertEqual(step2.form_fields["AFT_ID"], "12415")
        self.assertEqual(step2.form_fields["LL_StorageMech"], "0")
        self.assertEqual(step2.form_fields["LL_SubmitMech"], "1")
        self.assertTrue(step2.secure_request_token)
        self.assertIn("testing3", step2.selects["LL_FormView"].values())

        browse92 = parse_browse_page(_read_html_response("00_09_02_Submit_form.html"))
        self.assertEqual(browse92.folder_name, "Form And Template Creation PlayZone")
        form_row = find_row_by_name_and_type(
            browse92.rows,
            "archival_request_log - form",
            obj_type="223",
        )
        self.assertIsNotNone(form_row)
        assert form_row is not None
        self.assertEqual(form_row.data_id, "13553")

    def test_parse_00_011_add_webreport_version_response_and_errors(self) -> None:
        raw_011 = _read_html_response("00_011_Add_Version_Webreport.html")
        parsed = parse_add_webreport_version_response(raw_011, status_code=200, expected_id="13753")
        self.assertEqual(parsed.webreport_id, "13753")
        self.assertEqual(parsed.version_number, 6)
        self.assertIn("6", parsed.message)
        self.assertIn("13753", parsed.message)

        with self.assertRaises(AuthError):
            parse_add_webreport_version_response('{"error":"Invalid ticket"}', status_code=401)
        with self.assertRaises(TemplateNotFoundError):
            parse_add_webreport_version_response('{"error":"Node not found"}', status_code=404, expected_id="999")
        with self.assertRaises(OtcsServerError):
            parse_add_webreport_version_response('{"error":"Version locked"}', status_code=400)
        with self.assertRaises(FormParseError):
            parse_add_webreport_version_response('{"unexpected": true}', status_code=200)


if __name__ == "__main__":
    unittest.main()
