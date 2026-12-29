# Dynamic OTCS Form Template & Field Generator (`v0.16.0`)

Python CLI and library for dynamically creating and syncing OpenText Content Server (OTCS) Form Templates (`objType=230`), fields, and nested Sets from a structured `param` JSON configuration—with zero hardcoded tokens, cache IDs, or folder paths.

## Version
- **Current Version**: `0.16.0` (`otcs-form-gen --version`)
- See [CHANGELOG.md](CHANGELOG.md) for release details.

## End-to-End API Workflow
1. **OTDS Authentication (`01_OTDS_Auth`)**: `POST /otdsws/rest/authentication/credentials` → obtains `otdsTicket`.
2. **Secure Request Token (`02_Secure_token`)**: `POST /otcs/cs.exe` (`func=ll.GetRequestToken`) → establishes session cookies (`LLCookie`, etc.) and returns initial `secureRequestToken`.
3. **Existing Template Check & View (`03.2_View_Templates`)**: Browses `parent_folder_id`. If the target template already exists (default `on_exists="reuse"` / `"sync"`), calls `GET /otcs/cs.exe?func=ll&objid={objId}&objAction=editformtemplate&nexturl=...` to extract the full live structure (`PainterAttribute` details for root fields, Sets, and Set child fields), compares against the `param` JSON, skips matching fields/sets, and returns `status="up_to_date"` if nothing new needs to be created.
4. **Form Template Creation (`03_Creation_Form`) & ID Resolution (`04_Read_Created_Form`)**: When creating a new template, fetches `objAction=create` defaults dynamically if `ctt_path`/`template_type` are omitted, submits `objType=230` (`create2`), and parses `DataStringToVariables(...).myRows` to resolve `dataId` (`objId`) and `versionNum`.
5. **Per-Field / Per-Set 3-Step Creation (`x.1` → `x.2` → `x.3`)**: Executed **only** for new/missing fields and sets:
   - `x.1` (`AttrCreate`): Opens `CreateAttrForm` with `CacheID=0`, `AttrType`, `AttrParentID`, and the latest `secureRequestToken`, parsing all hidden inputs, `<select>` options, and checkbox definitions.
   - `x.2` (`attrcreate2`): Builds multipart `FormData` using `x.1`'s `CacheID` and `secureRequestToken` (omitting unchecked checkboxes such as `TimeField` and normalizing date formats like `yyyy/MM/dd` → `%Y/%m/%d`), then parses `PainterForm` for the refreshed `secureRequestToken` and any newly assigned Set `AttrParentID`.
   - `x.3` (`EditTemplate2`): Submits the 13 `PainterForm` control fields using `x.2`'s `CacheID` and `secureRequestToken`, extracting the refreshed token from the browse response for the next field or nested Set child.

---

## Module & Function Reference

### `otcs_form_gen.config` — Param Schema & Loader
- **`models.ParamConfig`**: Root Pydantic configuration model (`connection` [optional/env-backed], `template`, `fields`, `sets`, `execution` [optional/env-backed]), supporting inline `type="set"` inside `fields[]` as well as top-level `sets[]`, duplicate name validation, `iter_root_items()`, and `collect_all_types()`.
- **`models.ConnectionConfig` / `models.ExecutionConfig`**: Automatically resolve omitted/`null` connection credentials and execution/audit flags from `.env` (`OTDS_DOMAIN`, `OTCS_DOMAIN`, `OTCS_USERNAME`, `OTCS_PASSWORD`, `OTCS_SCHEME`, `OTCS_CS_PATH`, `OTCS_AUDIT_*`, `OTCS_SAVE_DEBUG_HTML`, etc.) while supporting explicit per-request JSON overrides and `${VAR}` expansion.
- **`models.TemplateConfig`**: Validates `name`, `parent_folder_id`, optional `ctt_path` / `template_type`, auto-discovery toggle, and `on_exists` policy (`reuse` [default, alias `sync`] | `skip` | `error`).
- **`models.FieldConfig` / `models.SetConfig`**: Normalizes shorthand types (`text` → `text_field`, `date` → `date_field`), lifts flat legacy keys (`length`, `format`, `valid_values`) into `options`, and enforces OTCS row constraints (`num_rows <= max_rows`; `num_rows == max_rows` when `fixed_rows=True`).
- **`loader.load_param_file()` / `loader.load_param_dict()`**: Loads `.env` overrides and validates JSON files or dictionaries into `ParamConfig`.

### `otcs_form_gen.client` — Auth, Session & Exceptions
- **`auth.authenticate_otds()`**: Calls OTDS credential REST API (`01_OTDS_Auth`), verifies `failureReason`/`continuation`, and returns `otdsTicket`.
- **`auth.fetch_secure_request_token()`**: Calls `func=ll.GetRequestToken` (`02_Secure_token`) with `otdsticket` header to bootstrap OTCS session cookies and return `secureRequestToken`.
- **`auth.authenticate_otcs_rest()`**: Calls OTCS REST v1 `/api/v1/auth` (`00_010_Get_OTCS_Ticket`) with multipart username/password and returns `OTCSTicket`.
- **`session.OtcsSession`**: Stateful `httpx.Client` wrapper managing `otdsTicket`, `otcs_rest_ticket`, cookie jar, `multipart/form-data` submissions (`post_form()`, `post_rest_multipart()`), page reads (`get_page()`), `tenacity` retries, login-expiry checks, and optional HTML snapshot dumps (`--debug-html`).
- **`exceptions`**: Structured domain errors (`AuthError`, `SessionExpiredError`, `ConfigValidationError`, `UnsupportedFieldTypeError`, `TemplateExistsError`, `TemplateNotFoundError`, `FormParseError`, `OtcsServerError`).

### `otcs_form_gen.parsers` — `lxml.html` OTCS Response Parsers
- **`common.parse_html()` / `find_form()` / `extract_hidden_inputs()` / `extract_secure_request_token()`**: Robust HTML parsing handling OTCS's unclosed `<OPTION>` tags and extracting the latest form-scoped `secureRequestToken`.
- **`browse_parser.parse_browse_page()` / `find_template_row()`**: Extracts `DataStringToVariables(...)` JSON `myRows` (handling JS escaped quotes) to locate Form Templates (`type="230"`) and resolve `dataId` (`objId`) + `versionNum`.
- **`create_form_parser.parse_create_template_form()`**: Extracts dynamic `CTT_ID`, `CTT_Path`, `CTT_PathSaved`, `templatetype`, and `CREATE_*` defaults from `objAction=create`.
- **`attr_form_parser.parse_create_attr_form()`**: Parses `<form name="CreateAttrForm">` hidden values, `CacheID`, `secureRequestToken`, checkbox `value` metadata, and `<select>` options (`FormatStr`, `AttrMaxRows`, `AttrNumRows`, `AttrOrderSel`).
- **`painter_parser.parse_painter_form()`**: Parses `<form name="PainterForm">` 13 control fields, full hierarchical field/set metadata (`PainterAttribute` with `attr_id`, `parent_id`, `is_set`, `set_parent_id`, `index`, `sub_index`, `index_path`, `type_label`, `rows_info`, `required`, and widget `details`), `1M` menu `AttrType` codes, `to_structure_summary()`, and `resolve_set_parent_id()`.
- **`table_parser.parse_publish_table_response()` / `parse_verify_table_response()`**: Parses `CreateTable2` responses (`00_01_Publish_template` redirect browse page and `00_02_Verify_template` verification heading/message + refreshed `secureRequestToken`).

### `otcs_form_gen.fields` — Extensible Plugin Registry
- **`base.FieldRegistry`**: Decorator-based plugin registry (`@FieldRegistry.register(...)`, `get()`, `is_supported()`, `active_handlers()`).
- **`base.BaseFieldHandler`**: Base strategy class providing `validate_options()`, `build_common_fields()`, `build_attrcreate2_payload()`, HTML checkbox omission (`apply_checkbox()`), and live `<select>` option validation (`resolve_select_value()`).
- **`text_field.TextFieldHandler`**: Handles `text_field` (`AttrType=-1`, alias `text`) with `length`, `display_len`, and `multilingual`.
- **`text_multiline.TextMultilineHandler`**: Handles `text_multiline` (`AttrType=11`, aliases `textarea`, `text_area`, `multiline`, `multiline_text`) with `rows`, `columns` (alias `cols`), and `multilingual`.
- **`date_field.DateFieldHandler`**: Handles `date_field` (`AttrType=301`, alias `date`) with `format` normalization (`yyyy/MM/dd` → `%Y/%m/%d`) and safe `TimeField` checkbox omission when `false`.
- **`user_field.UserFieldHandler`**: Handles `user_field` (`AttrType=14`, aliases `user`, `userfield`) with `include_group` (aliases `select_group`, `include_groups`, `SelectGroup`) and safe `SelectGroup` checkbox omission when `false`.
- **`integer_field.IntegerFieldHandler`**: Handles `integer_field` (`AttrType=2`, aliases `int`, `integer`) for 64-bit signed integers with shared row/search/required/ordering wiring.
- **`set_field.SetFieldHandler`**: Handles `set` (`AttrType=-18`) containers with recursive child field wiring.
- **`registry_catalog.OTCS_ATTR_TYPE_CATALOG`**: Complete catalog of all 16 OTCS `AttrType` codes discovered from the `1M` Add Attribute menu.

### `otcs_form_gen.audit` — Pharmaceutical Production Audit Trail (GxP / ALCOA+)
- **`logger.AuditLogger` / `audit_session()` / `audit_function()`**: Writes one unified, tamper-evident `.log` file per API/CLI execution (`logs/audit/<stamp>_<op>_<target>_<run_id>.log`) containing Header metadata, Section 1 (sanitized configuration), Section 2 (`[SEQ NNN]` end-to-end trace across API routes, orchestrator, auth, HTTP calls + linked `debug_html_file` paths, field handlers, and parsers with UTC & local timestamps, params, responses, and timings), Section 3 (Execution Step Summary Table), Section 4 (Final Status / Error Traceback), and a cumulative `Content SHA-256` Integrity Seal.

### `otcs_form_gen.engine` & `otcs_form_gen.cli`
- **`orchestrator.pre_flight_validate()`**: Validates all field types and options offline prior to any OTCS call.
- **`orchestrator.TemplateOrchestrator`**: Executes Endpoint 1 creation/sync (`01` → `02` → `03.2` or `03` → `04` → selective `x.1` → `x.2` → `x.3`), Endpoint 2a publish + verify (`01` → `02` → `00_01` → `00_02`), Endpoint 2b schema verify (`01` → `02` → `00_02`), modular `create_webreport_view()` (`00_04`–`00_06`), `create_form()` (`00_07`–`00_09_02`), `get_otcs_rest_ticket()` (`00_010`), `add_webreport_version()` (`00_010`–`00_011`), standalone REST helpers (`validate_node_names()`, `validate_table_name()`, `create_folder()`, `copy_node()`, `upload_document()`), unified `create_template_form_end_to_end()`, and v2 `create_template_form_v2_end_to_end()`.
- **`cli.main`**: Click CLI exposing `--version`, `validate`, `run` (`--dry-run`, `--debug-html`, `--audit-log/--no-audit-log`, `--audit-dir`, `--on-exists`), `list-types`, and `serve` (launches FastAPI server).

### `otcs_form_gen.api` — REST API for Postman
- **`GET /health`**: Service health, version, active field types, active endpoints, and planned endpoints.
- **`POST /api/v1/templates/create` (Active)**: Accepts the dynamic `param` JSON body (`ParamConfig`), supports optional `?dry_run=true`, `?debug_html=true`, `?on_exists=...` query overrides, and returns `ExecutionResult` JSON.
- **`POST /api/v1/templates/publish` (Active)**: Accepts `PublishTemplateRequest` (`connection`, `template_obj_id` or `template_name` + `parent_folder_id`, `sql_table_name`, optional `verify=true`), executes `authenticate_otds` → `fetch_secure_request_token` → Publish (`SQLTableCreate=1`) → Verify (`SQLTableCreate=3`), and returns `TableOperationResult` JSON.
- **`POST /api/v1/templates/verify` (Active)**: Accepts `VerifyTemplateRequest`, executes `authenticate_otds` → `fetch_secure_request_token` → Verify (`SQLTableCreate=3`), and returns `TableOperationResult` JSON.
- **`POST /api/v1/templates/sql` (Active)**: Accepts `SqlSchemaTemplateRequest` (`.env`-backed `connection`, `template_obj_id` or `template_name` + `parent_folder_id`, `sql_table_name`), executes `authenticate_otds` → `fetch_secure_request_token` → `CreateTable2` (`SQLTableCreate=4`), and returns `TemplateSqlSchemaResult` JSON with main & Set SQL tables, columns, indexes, per-table `SELECT` queries, and `combined_read_query`.
- **`POST /template-form/create` & `POST /api/v1/template-form/create` (Active)**: End-to-end 8-phase pipeline (`Auth` → `Token` → `Template` → `Fields/Sets` → `Publish Table` → `Verify Schema` → `WebReport View` → `Form`), returning `template_obj_id`, `webreport_obj_id`, `form_obj_id`, and live `template_view` (all fields, types, IDs, and hierarchical Set/sub-indices).
- **`POST /api/v2/template-form/create` (Active)**: Non-breaking v2 end-to-end pipeline reading `.env` defaults (`OTCS_ROOT_PARENT_FOLDER_ID`, `OTCS_VERIFY_TABLE_WEBR_ID`, `OTCS_ATTACHMENTS_FOLDER_NAME`, `OTCS_DASHBOARD_WEBR_ORIGINAL_ID`, `OTCS_MASTER_FORM_ID`, `OTCS_CONFIG_FILENAME`), pre-validating folder name (`10`) and SQL table name (`10.2`), creating the target package folder + `"Attachments"` subfolder, template, fields/sets, optional SQL schema or `BlobData` Form (`submit_mechanism="3"` required when `table.sql_table_name` is omitted), custom WebReport (Step 8 `webreport_obj_id`), Form, dashboard copy, `configuration.txt` (with optional field/set `label` metadata), and Master Form record (`scsfb_form_master`). Sample config: `configs/param.template_form_v2.sample.json`.
- **`POST /api/v1/webreports/versions/add` (Active)**: Authenticates via OTCS REST (`/api/v1/auth`, `00_010`) and uploads HTML/CSS/JS source as a new WebReport version (`/api/v1/nodes/{webreport_id}/versions`, `00_011`), returning `webreport_id`, `version`, `version_number`, and `message`.
- **`POST /api/v1/forms/fields` (Active)**: Authenticates via OTDS + `GetRequestToken` and dynamically returns `field_id : field_name` (`field_map`), `fields[]`, `sets[]`, and `sample_submit_payload` from `EditForm` (`00_012` / `00_012_01`).
- **`POST /api/v1/forms/edit` (Active)**: Reads stored record (`LL_seq`) via `EditForm&LL_seq=...` (`00_013`) and returns `field_id`, `field_name`, and saved `field_value` (including Set rows).
- **`POST /api/v1/forms/submit` (Active)**: Dynamically inserts (`ll_seq=null`) or updates (`ll_seq>=1`) records for any Form using `field_name` or `field_id` keys, with multi-row Set `AttrValueAdd`/`AttrValueDelete`, `?dry_run=true`, and `func=form.dispatch` (`00_014`).
- **`POST /api/v1/forms/list-data` (Active)**: Auto-detects both `ListData` layouts (`section_cards` / `tabular`) and joins main field IDs from `EditForm` to return `max_seq` and main field IDs, names & values without Sets.
- **`POST /api/v1/templates/views/create` (Planned, `501`)**: Scaffolded route and `CreateViewRequest` schema for creating form views.
- Import [OTCS_Form_Template_API.postman_collection.json](postman/OTCS_Form_Template_API.postman_collection.json) into Postman or open interactive Swagger docs at `http://127.0.0.1:8000/docs`.

---

## Setup & Usage

```powershell
# Editable install
python -m pip install --no-build-isolation --no-deps -e .

# Copy and configure environment secrets for ${VAR} interpolation
copy .env.example .env
```

### CLI Commands

```powershell
# Show installed version
python -m otcs_form_gen.cli --version

# 1. Validate param JSON offline (schema, env vars, active field types, row rules)
python -m otcs_form_gen.cli validate --param configs/param.sample.json

# 2. List active and planned OTCS field types
python -m otcs_form_gen.cli list-types

# 3. Dry-run against OTCS (authenticates & checks parent folder without creating/editing)
python -m otcs_form_gen.cli run --param configs/param.sample.json --dry-run

# 4. Run full dynamic creation (with optional HTML snapshot logging)
python -m otcs_form_gen.cli run --param configs/param.sample.json --debug-html

# 5. Start REST API server for Postman (Swagger UI at http://127.0.0.1:8000/docs)
python -m otcs_form_gen.cli serve --host 127.0.0.1 --port 8000 --env-file .env
```

## Documentation & Deployment Guides
- **[End-to-End API Endpoints Reference](docs/API_ENDPOINTS.md)**: Full request/response schemas, query overrides, field options, OTCS flow mapping, and Postman / cURL / PowerShell examples.
- **[Build, VM Server Deploy & Service Guide](docs/BUILD_AND_DEPLOY_VM.md)**: Building wheels/offline bundles and running as a service on Linux (`systemd`), Windows Server (`NSSM` / Task Scheduler), or Docker (`Dockerfile`).

## Adding Future Field Types
1. Look up the `AttrType` code in `src/otcs_form_gen/fields/registry_catalog.py`.
2. Create a new module under `src/otcs_form_gen/fields/` defining a Pydantic options model and a `BaseFieldHandler` subclass decorated with `@FieldRegistry.register("<type_key>")`.
3. Import the new handler in `src/otcs_form_gen/fields/__init__.py`.

## Running Tests

```powershell
python -m unittest discover -s tests -v
```
