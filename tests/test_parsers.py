"""Tests parsing real OTCS HTTP HTML responses captured in the workspace."""

from __future__ import annotations

from pathlib import Path
import unittest

from otcs_form_gen.client.exceptions import (
    AuthError,
    ConfigValidationError,
    FormParseError,
    OtcsServerError,
    TemplateNotFoundError,
)
from otcs_form_gen.parsers import (
    build_form_dispatch_payload,
    find_row_by_name_and_type,
    find_template_row,
    is_duplicate_node_error,
    parse_add_webreport_version_response,
    parse_browse_page,
    parse_create_attr_form,
    parse_create_form_step2,
    parse_create_webreport_form,
    parse_edit_form_page,
    parse_form_submit_response,
    parse_functions_menu_for_form,
    parse_list_data_page,
    parse_list_views_page,
    parse_painter_form,
    parse_publish_table_response,
    parse_sql_output_response,
    parse_v2_node_children_find_id,
    parse_v2_node_response,
    parse_validate_node_names_response,
    parse_verify_table_name_response,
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

    def test_parse_00_012_00_013_edit_form_and_custom_widgets(self) -> None:
        # 1. Insert form without Sets (00_012)
        f12 = parse_edit_form_page(_read_html_response("00_012_Insert_Form_Data_FromSection.html"))
        self.assertEqual(f12.form_id, "14681")
        self.assertEqual(f12.form_name, "form builder master data form")
        self.assertEqual(f12.parent_folder_id, "14989")
        self.assertIsNone(f12.ll_seq)
        self.assertEqual(len(f12.sets), 0)
        self.assertEqual(f12.field_map["_1_1_2_1"], "document_number")
        self.assertEqual(f12.field_map["_1_1_14_1"], "fields")
        self.assertEqual(f12.field_map["_1_1_15_1"], "is_active")
        self.assertEqual(f12.field_map["_1_1_16_1"], "created_by")
        self.assertEqual(f12.field_map["_1_1_17_1"], "created_on")
        types = {f.field_name: f.field_type for f in f12.all_fields}
        self.assertEqual(types["form_template_id"], "integer")
        self.assertEqual(types["fields"], "textarea")
        self.assertEqual(types["is_active"], "checkbox")
        self.assertEqual(types["created_by"], "user")
        self.assertEqual(types["created_on"], "datetime")

        # 2. Insert form with Set (00_012_01)
        f12_set = parse_edit_form_page(
            _read_html_response("00_012_01_Insert_form_data_WithSet_FormSection.html")
        )
        self.assertEqual(f12_set.form_id, "15054")
        self.assertEqual(f12_set.form_name, "Form - logbook_for_ojt")
        self.assertEqual(f12_set.parent_folder_id, "14339")
        self.assertEqual(len(f12_set.sets), 1)
        logbook_set = f12_set.sets[0]
        self.assertEqual(logbook_set.set_name, "logbook_entries")
        self.assertEqual(logbook_set.set_id, "_1_1_4")
        self.assertEqual(logbook_set.add_row_prefix, "_1_1_4")
        self.assertEqual(logbook_set.add_row_next_index, "2")
        self.assertEqual(f12_set.field_map["_1_1_4_1_5_1"], "ojt_revision")
        self.assertEqual(f12_set.field_map["_1_1_4_1_9_1"], "qa_review_initials_date")
        set_types = {f.field_name: f.field_type for f in logbook_set.rows[0].fields}
        self.assertEqual(set_types["date_of_completed_training"], "date")
        self.assertEqual(set_types["qa_review_initials_date"], "user")

        # 3. Edit form saved values (00_013)
        f13 = parse_edit_form_page(_read_html_response("00_013_Edit_Form_Data_FromSection.html"))
        self.assertEqual(f13.ll_seq, 2)
        vals = {f.field_name: f.field_value for f in f13.all_fields}
        self.assertEqual(vals["document_number"], "222")
        self.assertEqual(vals["form_template_id"], 222)
        self.assertEqual(vals["fields"], "2")
        self.assertIs(vals["is_active"], True)
        self.assertEqual(vals["created_by"], {"id": "1000", "name": "Admin"})
        self.assertEqual(vals["created_on"], "2026-12-17T08:00:00")
        self.assertEqual(vals["modified_on"], "2026-12-18T08:00:00")

        # Payload builder handles field_id or field_name, checkbox false, date, int, and validation errors
        items = dict(
            build_form_dispatch_payload(
                f13,
                fields_data={
                    "_1_1_2_1": "DOC-999",
                    "form_template_id": 500,
                    "is_active": False,
                    "created_on": "2026-12-25T14:30:00",
                },
            )
        )
        self.assertEqual(items["_1_1_2_1"], "DOC-999")
        self.assertEqual(items["_1_1_4_1"], "500")
        self.assertNotIn("_1_1_15_1", items)  # Unchecked checkbox omitted like browser submit
        self.assertEqual(items["_1_1_17_1"], "D/2026/12/25:14:30:0")
        self.assertEqual(items["_datepicker__1_1_17_1"], "12/25/2026")
        self.assertEqual(items["_1_1_17_1_hour"], "2")
        self.assertEqual(items["_1_1_17_1_minute"], "30")
        self.assertEqual(items["_1_1_17_1_ampm"], "2")

        with self.assertRaises(ConfigValidationError):
            build_form_dispatch_payload(f13, fields_data={"form_template_id": "not_an_int"})
        with self.assertRaises(ConfigValidationError):
            build_form_dispatch_payload(f13, fields_data={"nonexistent_field": "abc"})

        # 4. Custom HTML form layout fallback (<label for=...>, select, radio)
        custom_html = """
        <html><body>
        <form name="CustomEntryForm" action="/otcs/cs.exe" method="POST">
          <input type="hidden" name="secureRequestToken" value="TOK_CUST">
          <input type="hidden" name="func" value="form.dispatch">
          <input type="hidden" name="LL_FormData" value="BLOB">
          <input type="hidden" name="LL_FUNC_VALUES" value="A<1,?,'nodeID'=8888,'LL_TemplateID'=777,'LL_TemplateVersion'=1>">
          <div>
            <label for="f_status">Approval Status:</label>
            <select id="f_status" name="_1_1_2_1">
              <option value="P">Pending</option>
              <option value="A" selected>Approved</option>
            </select>
            <label for="r_yes">Mode Choice:</label>
            <input type="radio" id="r_yes" name="_1_1_3_1" value="Auto" checked>
            <input type="radio" id="r_no" name="_1_1_3_1" value="Manual">
          </div>
        </form></body></html>
        """
        custom_parsed = parse_edit_form_page(custom_html)
        self.assertEqual(custom_parsed.form_id, "8888")
        c_vals = {f.field_name: f.field_value for f in custom_parsed.root_fields}
        self.assertEqual(c_vals["Approval Status"], "A")
        self.assertEqual(c_vals["Mode Choice"], "Auto")

    def test_parse_00_014_submit_and_00_015_both_listdata_layouts(self) -> None:
        sub_res = parse_form_submit_response(_read_html_response("00_014_Submit_Records_into_Form.html"))
        self.assertEqual(sub_res.redirect_action, "browse")
        self.assertTrue(sub_res.secure_request_token)

        # Layout A: section_cards with Sets (00_015)
        ld_cards = parse_list_data_page(_read_html_response("00_015_ListData_Records_From.html"))
        self.assertEqual(ld_cards.form_id, "15054")
        self.assertEqual(ld_cards.layout_type, "section_cards")
        self.assertEqual(ld_cards.max_seq, 4)
        self.assertEqual(len(ld_cards.records), 4)
        self.assertEqual(ld_cards.main_columns, ["ojt", "ojt_title"])
        self.assertEqual(
            ld_cards.records[0].main_fields,
            {"ojt": "Testing Form Submission with values", "ojt_title": "Testing Form Submission with values From View"},
        )
        self.assertEqual(len(ld_cards.records[0].sets["logbook_entries"]), 2)

        # Layout B: tabular without Sets (Form_ListData.html)
        ld_tab = parse_list_data_page(_read_html_response("Form_ListData.html"))
        self.assertEqual(ld_tab.form_id, "14681")
        self.assertEqual(ld_tab.layout_type, "tabular")
        self.assertEqual(ld_tab.max_seq, 3)
        self.assertEqual(len(ld_tab.records), 3)
        self.assertIn("document_number", ld_tab.main_columns)
        self.assertEqual(ld_tab.records[0].main_fields["document_number"], "11111")
        self.assertEqual(ld_tab.records[1].ll_seq, 2)

        # Empty form ListData
        empty_ld = parse_list_data_page(
            "<html><head><title>List Data for Form Empty</title></head>"
            "<body><form name='ListDataActions'><p>No records</p></form></body></html>"
        )
        self.assertEqual(empty_ld.layout_type, "empty")
        self.assertEqual(empty_ld.max_seq, 0)
        self.assertEqual(empty_ld.records, [])

    def test_parse_00_02_1_sql_output_template_with_sets_and_edge_cases(self) -> None:
        raw_sql_html = _read_html_response("00_02_1_SQL_OutPut_Tempalte.html")
        parsed = parse_sql_output_response(raw_sql_html, sql_table_name="demo4")
        self.assertIn("The following SQL command would be issued", parsed.status_heading)
        self.assertEqual(len(parsed.tables), 2)
        self.assertTrue(parsed.secure_request_token)

        main_tbl, set_tbl = parsed.tables
        self.assertEqual(main_tbl.table_name, "demo4")
        self.assertEqual(main_tbl.table_type, "main")
        self.assertIsNone(main_tbl.set_name)
        self.assertEqual(
            main_tbl.fields,
            ["EmployeeName", "JoiningDate", "AddressNotes", "EmployeeName1"],
        )
        self.assertEqual(
            [c.sql_type for c in main_tbl.field_details],
            ["VARCHAR(255)", "TIMESTAMP(3)", "TEXT", "VARCHAR(255)"],
        )
        self.assertEqual(main_tbl.indexes[0]["index_name"], "demo4_Index1")
        self.assertEqual(
            main_tbl.select_query,
            "SELECT DataID, VersionNum, Seq, EmployeeName, JoiningDate, AddressNotes, EmployeeName1 FROM demo4 ORDER BY Seq, RowSeqNum;",
        )
        self.assertEqual(
            main_tbl.select_fields_only_query,
            "SELECT EmployeeName, JoiningDate, AddressNotes, EmployeeName1 FROM demo4;",
        )

        self.assertEqual(set_tbl.table_name, "demo4WorkHistory")
        self.assertEqual(set_tbl.table_type, "set")
        self.assertEqual(set_tbl.set_name, "WorkHistory")
        self.assertEqual(
            set_tbl.fields,
            ["CompanyName", "StartDate", "Responsibilities"],
        )
        self.assertIn("SubSeq", set_tbl.system_columns)
        self.assertEqual(
            set_tbl.select_query,
            "SELECT DataID, VersionNum, Seq, SubSeq, CompanyName, StartDate, Responsibilities FROM demo4WorkHistory ORDER BY Seq, SubSeq, RowSeqNum;",
        )
        self.assertIn("LEFT JOIN demo4WorkHistory s1", parsed.combined_read_query)
        self.assertIn("s1.CompanyName AS WorkHistory_CompanyName", parsed.combined_read_query)

        # Multi-precision NUMERIC(10, 2) and CONSTRAINT line handling
        custom_sql_html = """
        <html><body><form name="CreateTableForm">
          <input type="hidden" name="secureRequestToken" value="TOK_SQL">
          <table>
            <tr><td class="important">The following SQL command would be issued</td></tr>
            <tr><td class="explanatoryText">
              create table custom_tbl (<br>
                VolumeID INT8 NOT NULL,<br>
                DataID INT8 NOT NULL,<br>
                VersionNum INT8 NOT NULL,<br>
                Seq INT8 NULL,<br>
                Amount NUMERIC(10, 2) NULL,<br>
                CONSTRAINT pk_custom PRIMARY KEY (DataID)<br>
              )<br>/<br>
            </td></tr>
          </table>
        </form></body></html>
        """
        custom = parse_sql_output_response(custom_sql_html, sql_table_name="custom_tbl")
        self.assertEqual(custom.tables[0].fields, ["Amount"])
        self.assertEqual(custom.tables[0].field_details[0].sql_type, "NUMERIC(10, 2)")

        with self.assertRaises(FormParseError):
            parse_sql_output_response("<html><body><form name='CreateTableForm'></form></body></html>")

    def test_parse_v2_node_captures_00_016_00_017_00_018_and_errors(self) -> None:
        folder_json = _read_html_response("00_016_Creating_Folder.html")
        folder_res = parse_v2_node_response(folder_json, status_code=200, step="00_016_create_folder")
        self.assertEqual(folder_res.node_id, "16106")
        self.assertEqual(folder_res.name, "aa")
        self.assertEqual(folder_res.parent_id, "11391")
        self.assertEqual(folder_res.node_type, 0)
        self.assertEqual(folder_res.type_name, "Folder")

        copy_json = _read_html_response("00_017_Copy_Dashboard_Webreport.html")
        copy_res = parse_v2_node_response(
            copy_json, status_code=200, step="00_017_copy_dashboard_webreport"
        )
        self.assertEqual(copy_res.node_id, "16502")
        self.assertEqual(copy_res.name, "Generate Dashboard WR")
        self.assertEqual(copy_res.parent_id, "16106")
        self.assertEqual(copy_res.node_type, 30303)
        self.assertEqual(copy_res.type_name, "WebReport")

        doc_json = _read_html_response("00_018_creating_Config_Text_File.html")
        doc_res = parse_v2_node_response(
            doc_json, status_code=200, step="00_018_create_config_text_file"
        )
        self.assertEqual(doc_res.node_id, "16107")
        self.assertEqual(doc_res.name, "configuration.txt")
        self.assertEqual(doc_res.parent_id, "16106")
        self.assertEqual(doc_res.node_type, 144)
        self.assertEqual(doc_res.type_name, "Document")

        children_json = (
            '{"results": ['
            '{"data": {"properties": {"id": 16502, "name": "Generate Dashboard WR", "type": 30303}}},'
            '{"data": {"properties": {"id": 16107, "name": "configuration.txt", "type": 144}}}'
            "]}"
        )
        self.assertEqual(
            parse_v2_node_children_find_id(
                children_json, target_name="configuration.txt", expected_type=144
            ),
            "16107",
        )
        self.assertIsNone(
            parse_v2_node_children_find_id(
                children_json, target_name="configuration.txt", expected_type=0
            )
        )

        with self.assertRaises(AuthError):
            parse_v2_node_response('{"error": "Authentication required."}', status_code=401)
        with self.assertRaises(TemplateNotFoundError):
            parse_v2_node_response('{"error": "Node not found."}', status_code=404)
        with self.assertRaises(OtcsServerError) as dup_ctx:
            parse_v2_node_response(
                '{"error": "An item with the name \'aa\' already exists."}',
                status_code=400,
                step="00_016_create_folder",
            )
        self.assertTrue(is_duplicate_node_error(dup_ctx.exception))

    def test_parse_empty_newly_created_folder_and_otvar_current_user(self) -> None:
        empty_folder_html = (
            "<html><body><form name='BrowseViewFrm'>"
            "<input type='hidden' name='name' value='aa'>"
            "<input type='hidden' name='secureRequestToken' value='EMPTY_TOK_1'>"
            "</form></body></html>"
        )
        parsed_empty = parse_browse_page(empty_folder_html)
        self.assertEqual(parsed_empty.rows, [])
        self.assertEqual(parsed_empty.total_count, 0)
        self.assertEqual(parsed_empty.secure_request_token, "EMPTY_TOK_1")

        with self.assertRaises(FormParseError):
            parse_browse_page("<html><body><div>Unexpected page</div></body></html>")

        edit_html = (
            "<html><head>"
            "<script>var OTvar = jQuery.parseJSON( "
            '\'{"node":{"ID":16616,"name":"scsfb_form_master","parentID":11391},'
            '"currentUser":{"ID":1000,"name":"Admin"}}\' );</script></head>'
            "<body><form name='myForm' action='/otcs/cs.exe' method='POST'>"
            "<input type='hidden' name='secureRequestToken' value='TOK_EDIT'>"
            "<input type='hidden' name='LL_FUNC_VALUES' value=\"A<1,?,'func'='Form.SubmitForm','LL_TemplateID'=16615>\">"
            "<input type='hidden' name='LL_FormData' value='{\"form_id\":\"16616\",\"seq\":null,\"set_rows\":0}'>"
            "<table><tr><td class='label'>root_id:</td><td><input type='text' name='_1_1_2_1' value=''></td></tr></table>"
            "</form></body></html>"
        )
        parsed_edit = parse_edit_form_page(edit_html)
        self.assertEqual(parsed_edit.current_user, {"id": "1000", "name": "Admin"})

    def test_parse_validate_node_names_and_verify_table_name_responses(self) -> None:
        empty_matches = parse_validate_node_names_response('{"results": []}')
        self.assertEqual(empty_matches, [])

        dup_matches = parse_validate_node_names_response(
            '{"results": [{"name": "001_Testing Attachments", "id": 33341}]}'
        )
        self.assertEqual(
            dup_matches,
            [{"id": "33341", "name": "001_Testing Attachments"}],
        )

        with self.assertRaises(AuthError):
            parse_validate_node_names_response('{"error": "Authentication required."}', status_code=401)
        with self.assertRaises(OtcsServerError):
            parse_validate_node_names_response('{"error": "Invalid parent_id."}', status_code=400)
        with self.assertRaises(FormParseError):
            parse_validate_node_names_response('{"ok": true}')

        self.assertFalse(
            parse_verify_table_name_response(
                '{"data": "[{\\"istablepresent\\":false,\\"_SOURCEROWNUM\\":1,\\"_ORIGROWNUM\\":null}]"}'
            )
        )
        self.assertTrue(
            parse_verify_table_name_response(
                '{"data": "[{\\"istablepresent\\":true,\\"_SOURCEROWNUM\\":1,\\"_ORIGROWNUM\\":null}]"}'
            )
        )
        self.assertTrue(parse_verify_table_name_response('{"data": [{"isTablePresent": 1}]}'))
        with self.assertRaises(AuthError):
            parse_verify_table_name_response('{"error": "Authentication required."}', status_code=401)
        with self.assertRaises(FormParseError):
            parse_verify_table_name_response('{"data": "[]"}')


if __name__ == "__main__":
    unittest.main()
