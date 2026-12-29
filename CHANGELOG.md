# Changelog

All notable changes to this project will be documented in this file.

## [0.16.0] - 2026-12-29

### Added
- **`POST /api/v2/template-form/create` Pre-Validation, `Attachments` Subfolder, Optional SQL/`BlobData` Mode & Config-Only Field/Set Labels**:
  - **Step 1b Pre-Creation Root Folder Validation (`10_verifying_node_alredy_present_or_Not`)**: Added `otcs_v1_validate_names_url` (`config/models.py`), `parse_validate_node_names_response` (`parsers/node_parser.py`), `OtcsSession.post_rest_form` (`client/session.py`), and `TemplateOrchestrator.validate_node_names` / `_validate_node_names_in_session` to fail fast (`HTTP 409`) via `POST /api/v1/validation/nodes/names` before creating any package folder when `folder.validate_unique=true`.
  - **Step 1c Pre-Creation SQL Table Validation (`10.2_verify_table_name`)**: Added `otcs_node_output_url` (`config/models.py`), `parse_verify_table_name_response` (`parsers/node_parser.py`), `.env` setting `OTCS_VERIFY_TABLE_WEBR_ID`, and `TemplateOrchestrator.validate_table_name` / `_validate_table_name_in_session` to check `POST /api/v1/nodes/{wr_id}/output` (`tableName=...`, `istablepresent`) immediately after folder validation when `table.sql_table_name` is present and `table.validate_unique=true`.
  - **Optional SQL Table & Strict `submit_mechanism="3"` (`BlobData`) Rule**: Made `table` / `table.sql_table_name` optional in `V2TablePublishConfig` and `TemplateFormCreateV2Request` (`api/schemas.py`). When `sql_table_name` is omitted/blank, callers must set `form.submit_mechanism="3"` (or `3`), returning `HTTP 422` otherwise; skips Step 1c and Steps 6–7 (`CreateTable2`), sends `LL_SubmitMech="3"` when creating the Form (`_create_form_in_session`), and records `"BlobData"` in `configuration.txt` (`tables.storage_mode="blob_data"`) and Master Form `scsfb_form_master`.
  - **Step 2b `"Attachments"` Subfolder Provisioning**: Added `AttachmentsFolderConfig` (`OTCS_ATTACHMENTS_FOLDER_NAME`, default `"Attachments"`, `on_exists="reuse"`) creating/reusing an `"Attachments"` subfolder inside Step 2's package folder and recording `attachments_folder_id`, `attachments_folder_name`, and `attachments_folder` in `TemplateFormV2ExecutionResult`, `configuration.txt`, and Master Form candidate mappings.
  - **Config-Only Field & Set `label` / `labels` Metadata**: Added `BaseAttributeConfig.label` (`"labels"` alias, `str | dict | None`) without polluting `options` or OTCS template attribute payloads (`AttrCreate`/`attrcreate2`), emitting scoped `label` entries into `configuration.txt` (`template_info.root_fields[]`, `sets[]`, `sets[].fields[]`, `all_attributes[]`).
  - Updated `configs/param.template_form_v2.sample.json`, `postman/OTCS_Form_Template_API.postman_collection.json` (added `"4c."` `BlobData` example), `docs/API_ENDPOINTS.md`, `README.md`, and unit/integration test suites (`tests/test_parsers.py`, `tests/test_models.py`, `tests/test_orchestrator_mocked.py`, `tests/test_api.py`, `tests/test_audit_log.py`) — leaving all `/api/v1/*` and `/template-form/create` routes unchanged.

## [0.15.0] - 2026-12-19

### Added
- **`POST /api/v2/template-form/create` — 12-Step Non-Breaking End-to-End Provisioning Pipeline**:
  - Added REST v2 node helpers in `src/otcs_form_gen/config/models.py` (`otcs_v2_nodes_url`, `otcs_v2_node_children_url`), `src/otcs_form_gen/parsers/node_parser.py` (`V2NodeResponse`, `is_duplicate_node_error`, `parse_v2_node_response`, `parse_v2_node_children_find_id`), empty newly-created folder support in `browse_parser.py`, `OTvar.currentUser` extraction in `form_data_parser.py`, and shared `OtcsSession._execute_rest_step` / `get_rest_json` (`session.py`) isolating `OTCSTicket` from `otdsTicket`.
  - Added `.env`-backed v2 environment variables (`OTCS_ROOT_PARENT_FOLDER_ID`, `OTCS_DASHBOARD_WEBR_ORIGINAL_ID`, `OTCS_MASTER_FORM_ID`, `OTCS_CONFIG_FILENAME`) in `.env.example` and schemas (`FolderCreateConfig`, `CopyWebReportConfig`, `ConfigDocumentConfig`, `MasterRecordConfig`, `V2TemplateConfig`, `TemplateFormCreateV2Request`) in `src/otcs_form_gen/api/schemas.py`.
  - Added modular REST v2 operations (`create_folder`, `copy_node`, `upload_document`) and `create_template_form_v2_end_to_end` (`TemplateFormV2ExecutionResult`, `NodeOperationResult`) in `src/otcs_form_gen/engine/orchestrator.py` executing all 12 steps cleanly inside one `OtcsSession` & sealed GxP audit trail, including `configuration.txt` JSON generation and dynamic adaptation to `scsfb_form_master` (`master_form_Audit_tem_info.json`).
  - Mounted `POST /api/v2/template-form/create` (`src/otcs_form_gen/api/routes/template_form.py`), registered it in `/health`, added `configs/param.template_form_v2.sample.json`, updated `postman/OTCS_Form_Template_API.postman_collection.json`, `docs/API_ENDPOINTS.md`, `docs/BUILD_AND_DEPLOY_VM.md`, `README.md`, and extended tests across `test_parsers.py`, `test_models.py`, `test_orchestrator_mocked.py`, `test_api.py`, `test_audit_log.py`, and `test_cli.py`.

### Fixed
- **V2 `.env` Fallback Validation Error Reporting (`schemas.py`)**: Normalized omitted/`null` `folder`, `copy_webreport`, `config_file`, and `master_record` blocks inside `TemplateFormCreateV2Request._normalize_v2_input` so missing `.env` variables report exact `["body", "<section>"]` validation paths together instead of aborting early on `Field(default_factory=...)` at `["body"]`.
- **FastAPI Repo-Root `.env` Loading Fallback (`app.py`)**: Updated `create_app()` to fall back to the repository root `.env` when `uvicorn` is launched from outside the project directory.
- **REST v2 401 `OTCSTicket` Refresh & Set Config Grouping (`orchestrator.py`)**: Moved REST v2 response parsing inside `_rest_with_ticket_refresh` callbacks so HTTP `401` refreshes `OTCSTicket` once cleanly mid-pipeline, and matched Set child attributes via `parent_id` as well as `set_parent_id` when generating `configuration.txt`.
- **Empty Newly-Created Folder Browse Parsing (`browse_parser.py`)**: Handled empty newly created OTCS folders containing `BrowseViewFrm` without `DataStringToVariables` (`0` rows) cleanly.

## [0.14.1] - 2026-12-18

### Fixed
- **Form Data `nexturl` fallback when `parent_folder_id` is omitted (`[WEBLL_ERRMSG.?InvalidActionSpecified?]`)**:
  - Updated `TemplateOrchestrator._build_form_next_url` (`src/otcs_form_gen/engine/orchestrator.py`) so that when `parent_folder_id` is omitted or equals `form_id`, `nexturl` falls back to `/otcs/cs.exe?func=ll&objId={form_id}&objAction=ListData` instead of issuing `objAction=browse` against a Form object (`objType=223`), which OTCS rejected after `Form.SubmitForm` redirect.
  - Preserves `/otcs/cs.exe?func=ll&objId={folder_id}&objAction=browse&viewType=1` whenever `parent_folder_id` is supplied or resolved.
  - Added OTCS `InvalidActionSpecified` enforcement on invalid Form `browse` calls in `MockOtcsServer` and added `test_submit_form_15210_without_parent_folder_id_uses_valid_listdata_nexturl` in `tests/test_orchestrator_mocked.py` (`75` tests passing).

## [0.14.0] - 2026-12-17

### Added
- **`POST /api/v1/templates/sql` endpoint & dynamic SQL DDL schema reader**:
  - Added `parse_sql_output_response` (`SqlOutputResponse`, `SqlTableDefinition`, `SqlColumnDefinition`) in `otcs_form_gen.parsers.table_parser` to parse OTCS `CreateTable2` (`SQLTableCreate=4`) HTML responses for main and Set tables, extract column types/nullability/defaults/indexes, separate OTCS system columns from user business fields, and build per-table `select_query`, `select_fields_only_query`, `select_by_data_id_query`, and `combined_read_query`.
  - Added `TemplateOrchestrator.get_template_sql_schema` (`TemplateSqlSchemaResult`) and `POST /api/v1/templates/sql` (`SqlSchemaTemplateRequest`) with GxP audit logging, `/health` discovery entry, Postman item `"2c. Get Template SQL Schema & Read Queries (Active)"`, and documentation updates.

## [0.13.0] - 2026-12-17
### Added
- **4 Dynamic Schema-Agnostic Form Data CRUD Endpoints (`00_012` – `00_015`, `Form_ListData`)**:
  - Added `src/otcs_form_gen/parsers/form_data_parser.py` implementing dynamic OTCS HTML parsing across arbitrary Forms (`parse_edit_form_page`, `parse_list_data_page`, `parse_form_submit_response`, `build_form_dispatch_payload`, `build_attr_value_add_payload`, `build_attr_value_delete_payload`, `build_sample_submit_payload`) with 4-stage label discovery, widget normalization (`text`, `integer`, `textarea`, `checkbox`, `user`, `date`, `datetime`, `select`, `radio`, `custom`), multi-row Set detection, and auto-detection of both `ListData` layouts (`section_cards` with Sets & `tabular` without Sets).
  - Added modular orchestrator methods and session helpers on `TemplateOrchestrator` (`get_form_fields`, `edit_form_record`, `submit_form_record`, `list_form_data`) authenticating exclusively via `_authenticate_otds_impl` → `authenticate_otds` → `fetch_secure_request_token`, with full GxP audit trail (`@audit_function`, `execute_api_with_audit`) and `?debug_html=` support.
  - Added common `.env`-backed request schemas (`FormTargetRequest`, `GetFormFieldsRequest`, `EditFormRecordRequest`, `SubmitFormRecordRequest`, `ListFormDataRequest`) and FastAPI router `src/otcs_form_gen/api/routes/forms.py` exposing `POST /api/v1/forms/fields`, `POST /api/v1/forms/edit`, `POST /api/v1/forms/submit`, and `POST /api/v1/forms/list-data`.
  - Updated `postman/OTCS_Form_Template_API.postman_collection.json`, `docs/API_ENDPOINTS.md`, `README.md`, and added parser, mocked end-to-end orchestrator, and FastAPI integration tests (`71` tests passing).

## [0.12.0] - 2026-12-17
### Added
- **Add WebReport Version Endpoint (`POST /api/v1/webreports/versions/add`) & Modular REST Auth (`00_010`–`00_011`)**:
  - Added modular `authenticate_otcs_rest()` in `client/auth.py`, `OtcsSession.authenticate_rest()` & `OtcsSession.post_rest_multipart()` (sharing `_request_with_retry()`), and `ConnectionConfig.otcs_rest_auth_url` / `otcs_node_versions_url()` (`config/models.py`) to authenticate via `POST /otcs/cs.exe/api/v1/auth` (`00_010_Get_OTCS_Ticket`).
  - Added `WebReportVersionResponse` and `parse_add_webreport_version_response()` in `parsers/webreport_parser.py` for `POST /otcs/cs.exe/api/v1/nodes/{id}/versions` (`00_011_Add_Version_Webreport`), handling HTTP `401`/`404`/`4xx` REST errors cleanly.
  - Added standalone modular `TemplateOrchestrator.get_otcs_rest_ticket()`, `_add_webreport_version_in_session()`, and `add_webreport_version()` (`RestTicketResult`, `WebReportVersionResult`) in `engine/orchestrator.py`.
  - Added `AddWebReportVersionRequest` (`api/schemas.py`, preserving JS `${...}` template literals inside `html_code` while reading `connection`/`execution` from `.env`), mounted `POST /api/v1/webreports/versions/add` in `api/routes/webreports.py` & `app.py`, and ensured `OTCSTicket` headers are redacted in GxP audit logs (`audit/logger.py`).
  - Added `00_010_Get_OTCS_Ticket.html` and `00_011_Add_Version_Webreport.html` captures, updated Postman collection, `README.md`, `docs/API_ENDPOINTS.md`, and added parser, model, mocked orchestrator, and API tests (`67` tests passing).

## [0.11.0] - 2026-12-17
### Changed
- **Env-First `connection` and `execution` Defaults (Optional in Request JSON)**:
  - Made `connection` and `execution` optional across `ParamConfig`, `TemplateTableRequest` (`PublishTemplateRequest`, `VerifyTemplateRequest`), `TemplateFormCreateRequest`, and `CreateViewRequest` (`config/models.py`, `api/schemas.py`).
  - Added `_CONNECTION_ENV_DEFAULTS`, `_EXECUTION_ENV_DEFAULTS`, `normalize_env_backed_sections()`, `ConnectionConfig.from_env()`, and `ExecutionConfig.from_env()` so omitted/`null` connection and runtime settings are resolved dynamically from `.env` / environment variables (`OTDS_DOMAIN`, `OTCS_DOMAIN`, `OTCS_SCHEME`, `OTCS_CS_PATH`, `OTDS_AUTH_PATH`, `OTCS_USERNAME`, `OTCS_PASSWORD`, `OTCS_VERIFY_SSL`, `OTCS_TIMEOUT_SECONDS`, `OTCS_DRY_RUN`, `OTCS_STRICT_TYPES`, `OTCS_VERIFY_AFTER_COMMIT`, `OTCS_RETRY_ATTEMPTS`, `OTCS_SAVE_DEBUG_HTML`, `OTCS_DEBUG_DIR`, `OTCS_AUDIT_LOG`, `OTCS_AUDIT_DIR`) while preserving partial JSON overrides and full backward compatibility.
  - Updated `OtcsSession` and `TemplateOrchestrator` default `ExecutionConfig` creation to use `ExecutionConfig.from_env()`.
  - Updated `.env.example`, `configs/param.template_form.sample.json`, `postman/OTCS_Form_Template_API.postman_collection.json`, `README.md`, `docs/API_ENDPOINTS.md`, and tests (`63` tests passing).

## [0.10.0] - 2026-12-17
### Added
- **Production Pharmaceutical Audit Trail (GxP / ALCOA+)**:
  - Added `src/otcs_form_gen/audit/` (`AuditLogger`, `AuditSpan`, `audit_session`, `audit_function`, `sanitize_for_audit`) generating one single correlated `.log` file per API/CLI execution under `execution.audit_dir` (default: `logs/audit`, overrideable via `OTCS_AUDIT_DIR`).
  - Added `audit_log: bool = True` and `audit_dir: str = "logs/audit"` to `ExecutionConfig` (`config/models.py`), `?audit_log=` query overrides on active FastAPI routes, `--audit-log/--no-audit-log` & `--audit-dir` on CLI `run`, and updated `configs/param.template_form.sample.json`.
  - Instrumented FastAPI routes (`/api/v1/template-form/create`, `/template-form/create`, `/api/v1/templates/*`), `TemplateOrchestrator`, `auth.py`, `OtcsSession` (`HTTP.GET`/`POST` + linked `debug_html_file` paths), `BaseFieldHandler.build_attrcreate2_payload`, and all HTML parsers so every run captures ISO-8601 UTC & local timestamps, function names, sanitized parameters, responses, step summary table, final outcome (both `COMPLETED` and `FAILED`), and a cumulative SHA-256 Content Integrity Seal.
  - Added `audit_run_id` / `audit_log_file` correlation fields and `X-Audit-Run-Id` / `X-Audit-Log-File` response headers (both success and domain errors).
  - Updated `README.md`, `docs/API_ENDPOINTS.md`, and added `tests/test_audit_log.py` (`61` tests passing).

## [0.9.0] - 2026-12-16
### Added
- **Hierarchical Field, Set Index & Child Sub-Index Metadata**:
  - Added `attr_id`, `index`, `sub_index`, and `index_path` across `PainterAttribute` (`src/otcs_form_gen/parsers/painter_parser.py`) and `AttributeExecutionItem` (`src/otcs_form_gen/engine/orchestrator.py`).
  - Root fields and `Set` containers expose sequential 1-based `index` (`sub_index=null`, `index_path="1"`, `"2"`, ...), while `Set` child fields expose their parent `Set`'s `index`, 1-based `sub_index`, and dotted `index_path` (e.g., `"6.1"`, `"6.2"`, with recursive support for deeper nested `Set`s).
  - Added `_sync_indices_from_painter()` in `TemplateOrchestrator` so returned `steps.template.attributes` stay synchronized with live OTCS display order and server `attr_id` values (`verify_after_commit=True` / `03.2_view_template_full`).
- **Comprehensive Multi-Set Sample Configuration**:
  - Updated `configs/param.template_form.sample.json` to include all 5 active scalar data types (`text_field`, `date_field`, `text_multiline`, `user_field`, `integer_field`) at root level and inside two `Set` containers (`WorkHistory` and `ProjectAssignments`) for end-to-end testing.
  - Updated `docs/API_ENDPOINTS.md` and added parser, model, mocked orchestrator, and FastAPI integration tests (`56` tests passing).

## [0.8.0] - 2026-12-16
### Added
- **End-to-End `/template-form/create` Pipeline & Modular WebReport / Form Services**:
  - Added `src/otcs_form_gen/parsers/webreport_parser.py` (`parse_list_views_page()`, `parse_create_webreport_form()`) for Custom WebReport Views (`objType=30303`, `00_04`–`00_06`).
  - Added `src/otcs_form_gen/parsers/form_parser.py` (`parse_functions_menu_for_form()`, `parse_create_form_step2()`) for OTCS Form (`objType=223`) creation wizard parsing (`00_07`–`00_09_02`), plus `folder_name` & `find_row_by_name_and_type()` in `browse_parser.py`, and shared helpers in `common.py` & `attr_form_parser.py`.
  - Added standalone modular methods `TemplateOrchestrator.create_webreport_view()` and `TemplateOrchestrator.create_form()` (ready for future individual endpoints), plus `TemplateOrchestrator.create_template_form_end_to_end()` executing Phases 1–8 in one authenticated `OtcsSession` and returning `template_obj_id`, `webreport_obj_id`, `form_obj_id`, SQL verification state, and full `template_view` (all fields, types, IDs, and details).
  - Added `TablePublishConfig`, `WebReportConfig`, `FormObjectConfig`, and `TemplateFormCreateRequest` (with flat key aliases) in `api/schemas.py`, mounted `POST /api/v1/template-form/create` and `POST /template-form/create` in `api/routes/template_form.py`, and updated `GET /health`.
  - Added `configs/param.template_form.sample.json`, updated `postman/OTCS_Form_Template_API.postman_collection.json`, `README.md`, `docs/API_ENDPOINTS.md`, `00_04`–`00_09_02` HTML captures, and parser/orchestrator/API integration tests (55 tests passing).

## [0.7.0] - 2026-12-16
### Added
- **Integer: Field (`AttrType=2`) Data Type Support**:
  - Added `IntegerFieldHandler` and `IntegerFieldOptions` in `src/otcs_form_gen/fields/integer_field.py` and exported in `fields/__init__.py`.
  - Added `"int"`, `"integer"`, and `"integer_field"` aliases in `src/otcs_form_gen/config/models.py`.
  - Updated `_extract_widget_details()` in `src/otcs_form_gen/parsers/painter_parser.py` to detect `Integer: Field` controls (`pattern="[-+]?[0-9]*[.,]?[0-9]+"` / integer range title) ahead of `Text: Field` fallback—preventing misclassification inside `Set` containers and avoiding `length`/`display_len` leakage in extracted `details`.
  - Added `09.1_Creating_Int_Field.html`, `09.2_Adding_int_Field.html`, and `09.3_Submitting_Int_field.html` captures plus unit, parser, API, CLI, and mocked integration tests across `tests/test_models.py`, `tests/test_field_handlers.py`, `tests/test_parsers.py`, `tests/test_cli.py`, `tests/test_api.py`, and `tests/test_orchestrator_mocked.py`.
  - Updated `README.md` and `docs/API_ENDPOINTS.md` to document active `integer_field` support.

## [0.6.0] - 2026-12-16
### Added
- **User: Field (`AttrType=14`) Data Type Support**:
  - Added `UserFieldHandler` and `UserFieldOptions` (`include_group`, aliases `select_group`, `include_groups`, `SelectGroup`) in `src/otcs_form_gen/fields/user_field.py` and exported in `fields/__init__.py`.
  - Uses `apply_checkbox(..., "SelectGroup", ...)` so `SelectGroup="1"` is sent only when `include_group=True` and omitted completely when `False`.
  - Added `"user"`, `"user_field"`, and `"userfield"` aliases in `src/otcs_form_gen/config/models.py`.
  - Updated `_extract_widget_details()` in `src/otcs_form_gen/parsers/painter_parser.py` to detect `User: Field` (`_ID` / `_SavedName` / `_Name` + `SelectUserDlg` `NoGroups`) before the generic `Text: Field` fallback—preventing misclassification inside root and nested `Set` tables.
  - Added `08.1_creating_User_Field.html`, `08.2_Adding_User_Field.html`, and `08.3_Submitting_user_Field.html` captures plus unit, parser, and mocked integration tests across `tests/test_models.py`, `tests/test_field_handlers.py`, `tests/test_parsers.py`, and `tests/test_orchestrator_mocked.py`.
- **Production Build, VM Service Deployment & API Reference**:
  - Added end-to-end API reference in `docs/API_ENDPOINTS.md` and VM build/service deployment guide in `docs/BUILD_AND_DEPLOY_VM.md`.
  - Added Linux `systemd` service unit (`deploy/systemd/otcs-form-gen.service`), Windows Server NSSM service installer (`deploy/windows/install-service.ps1`), and container image assets (`Dockerfile`, `.dockerignore`).

## [0.5.0] - 2026-12-16
### Added
- **Relational Table Publish & Schema Verify Parsers (`src/otcs_form_gen/parsers/table_parser.py`)**:
  - Added `parse_publish_table_response()` and `PublishTableResponse` for `CreateTable2` (`SQLTableCreate="1"`, `00_01_Publish_template`).
  - Added `parse_verify_table_response()` and `VerifyTableResponse` for `CreateTable2` (`SQLTableCreate="3"`, `00_02_Verify_template`) to extract verification heading, compatibility message, and refreshed `secureRequestToken`.
- **Orchestrator Publish & Verify Flows (`src/otcs_form_gen/engine/orchestrator.py`)**:
  - Added `TemplateOrchestrator.publish_template()` executing `authenticate_otds` → `fetch_secure_request_token` → Publish (`SQLTableCreate=1`) → Verify (`SQLTableCreate=3`, optional via `verify=True`), returning `TableOperationResult`.
  - Added `TemplateOrchestrator.verify_template_schema()` executing `authenticate_otds` → `fetch_secure_request_token` → Verify (`SQLTableCreate=3`).
  - Added `_resolve_table_target_template()` to dynamically target templates by either `template_obj_id` or `template_name` + `parent_folder_id`.
- **Active REST Endpoints & Schemas (`src/otcs_form_gen/api/`)**:
  - Activated `POST /api/v1/templates/publish` (`PublishTemplateRequest`, optional `?verify=` & `?debug_html=` query overrides) and added `POST /api/v1/templates/verify` (`VerifyTemplateRequest`, optional `?debug_html=`).
  - Added shared `TemplateTableRequest` schema supporting `obj_id`/`objID`/`table_name`/`SQLTableName` aliases, `${VAR}` interpolation, and target validation.
  - Updated `GET /health` (`HealthResponse.active_endpoints`) to list active endpoints while keeping `POST /api/v1/templates/views/create` (`501`) planned.
- **Postman Collection, Captures & Tests**:
  - Updated `postman/OTCS_Form_Template_API.postman_collection.json` with `2. Publish Template (Active)` and `2b. Verify Template Schema (Active)`.
  - Added `00_01_Publish_template.html` and `00_02_Verify_template.html` captures plus unit/integration tests across `tests/test_parsers.py`, `tests/test_orchestrator_mocked.py`, and `tests/test_api.py`.

## [0.4.0] - 2026-12-16
### Added
- **FastAPI REST API Layer (`src/otcs_form_gen/api/`)**:
  - `POST /api/v1/templates/create` (Active): Accepts `ParamConfig` JSON with optional `?dry_run=true`, `?debug_html=true`, and `?on_exists=...` query overrides, calling `TemplateOrchestrator.run()` and returning `ExecutionResult` JSON.
  - `POST /api/v1/templates/publish` (Planned, `501`) and `POST /api/v1/templates/views/create` (Planned, `501`): Scaffolded routes and `PublishTemplateRequest` / `CreateViewRequest` schemas ready for future workflows.
  - `GET /health`: Reports service status, version, active field types, and planned endpoints.
  - Domain exception handlers mapping validation, authentication, conflict, not-found, and OTCS parse/server errors to structured HTTP responses (`422`, `401`, `409`, `404`, `502`).
- **CLI `serve` Command**: Added `python -m otcs_form_gen.cli serve [--host] [--port] [--env-file] [--reload]` powered by Uvicorn.
- **Postman Collection**: Added `postman/OTCS_Form_Template_API.postman_collection.json` covering Health Check, active Template Create/Dry Run, and planned Publish/View requests.
- **API & Postman Tests**: Added `tests/test_api.py` covering all endpoints, error status mappings, and Postman collection JSON validity.

## [0.3.0] - 2026-12-16
### Added
- **TextArea (`Text: MultiLine`, `AttrType=11`) Support**: Implemented `TextMultilineHandler` and `TextMultilineOptions` (`rows`, `columns`/`cols`, `multilingual`) in `src/otcs_form_gen/fields/text_multiline.py`, registered under `@FieldRegistry.register("text_multiline")`.
- **Aliases & Normalization**: Added type aliases `textarea`, `text_area`, `text_multiline`, `multiline`, and `multiline_text` in `src/otcs_form_gen/config/models.py` with support for flat or nested `options`.
- **`PainterForm` `<textarea>` Inspection**: Updated `_extract_widget_details()` in `painter_parser.py` to detect `<textarea>` widgets and extract `type_label="Text: MultiLine"`, `rows`, and `columns`.
- **OTCS Error Banner Extraction**: Enhanced `extract_error_summary()` in `parsers/common.py` to extract `cs-form-message-error` / `id='errMsg'` alerts.
- **Sample Config & Captures**: Added `AddressNotes` (root) and `Responsibilities` (inside `WorkHistory` Set) `text_multiline` fields to `configs/param.sample.json`, added `07.1`–`07.3` captures, and added unit + mocked end-to-end TextArea tests.

## [0.2.0] - 2026-12-16
### Added
- **Live Template View & Selective Sync (`03.2_View_Templates`)**: Added `_view_template()` and `_compare_param_with_existing()` in `TemplateOrchestrator` to inspect existing templates via `objAction=editformtemplate`, compare root fields, Sets, and Set child fields against the `param` JSON, skip creation (`status="up_to_date"`) when no new items exist, and create only missing root or nested Set fields.
- **Full `PainterForm` Structure Extraction**: Upgraded `PainterAttribute` and `parse_painter_form()` to extract `parent_id`, `is_set`, `set_parent_id`, `type_label`, `rows_info`, `required`, widget `details` (`length`, `display_len`, `num_rows`, `max_rows`, `fixed_rows`, `time_field`), and `to_structure_summary()`.
- **Set Support in Sample Config**: Added `WorkHistory` Set containing `text_field` (`CompanyName`) and `date_field` (`StartDate`) in `configs/param.sample.json`.
- **CLI & Policy Enhancements**: Added `--on-exists [reuse|sync|skip|error]` override on `run`, added `"sync"` alias for `"reuse"`, and set default `TemplateConfig.on_exists` to `"reuse"`.
- **Tests & Capture**: Added `03.2_View_Templates.html` capture and tests for real `03.2_View_Templates` parsing, multi-Set table isolation, `up_to_date` skip behavior, selective root + Set child creation, and `--dry-run` field diff output.

### Fixed
- Fixed Set header vs. child row classification (`containerattributeheader` exact CSS class token check vs. substring match on `unlockedContainerAttributeHeaderRow`) and innermost-first table traversal in `painter_parser.py`.

## [0.1.1] - 2026-12-16
### Added
- Placeholder secret guard (`_PLACEHOLDER_SECRETS`) in `ConnectionConfig` to fail offline before sending unedited placeholder credentials (`change_me`, `your_password_here`, etc.) to OTDS.
- `test_placeholder_password_rejected_before_otds_call` in `tests/test_models.py`.

### Changed
- Improved `load_param_file` `.env` discovery across CWD, param directory, and project root directory, and applied `override=True` when `--env-file` is passed explicitly.
- Enhanced `authenticate_otds` HTTP 401 `INVALID_CREDENTIALS` error diagnostics with attempted username, OTDS URL, and account-lockout guidance.
- Relaxed `test_sample_param_json_loads_and_validates` so sample template name updates remain test-compatible.

## [0.1.0] - 2026-12-16
### Added
- Dynamic OTDS (`01_OTDS_Auth`) and OTCS (`02_Secure_token`) session and `secureRequestToken` authentication flow.
- Dynamic Form Template (`objType=230`) creation (`03_Creation_Form`), `create` default auto-discovery, and folder browse `DataStringToVariables` ID resolution (`04_Read_Created_Form`).
- Per-field/per-set 3-step creation loop (`x.1 AttrCreate` → `x.2 attrcreate2` → `x.3 EditTemplate2`) with dynamic `CacheID` and latest-response `secureRequestToken` chaining.
- Extensible `FieldRegistry` plugin system with `text_field` (`AttrType=-1`), `date_field` (`AttrType=301`), `set` (`AttrType=-18`) scaffolding, and `OTCS_ATTR_TYPE_CATALOG` mapping all 16 OTCS attribute types.
- Pydantic `ParamConfig` validation with `${VAR}` env interpolation, shorthand/alias normalization, row constraint checks, and strict pre-flight type validation.
- Click CLI (`validate`, `run`, `list-types`, `--version`) and offline `unittest` suite using `httpx.MockTransport` and workspace HTML capture tests.
