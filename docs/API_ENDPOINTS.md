# OTCS Form Template Generator — End-to-End API Reference (`v0.16.0`)

Complete REST API specification, OTCS HTTP flow mapping, request/response schemas, query overrides, error mappings, and Postman / cURL / PowerShell examples.

> **Interactive OpenAPI Docs (when server is running):**
> - Swagger UI: `http://<host>:<port>/docs`
> - ReDoc: `http://<host>:<port>/redoc`
> - OpenAPI JSON: `http://<host>:<port>/openapi.json`
> - Postman Collection: [`postman/OTCS_Form_Template_API.postman_collection.json`](../postman/OTCS_Form_Template_API.postman_collection.json)

---

## Table of Contents
1. [Service Architecture & End-to-End OTCS Lifecycle](#1-service-architecture--end-to-end-otcs-lifecycle)
2. [Endpoints Overview](#2-endpoints-overview)
3. [Common Request Concepts (`connection`, `${VAR}`, Query Overrides)](#3-common-request-concepts-connection-var-query-overrides)
4. [Endpoint Specifications](#4-endpoint-specifications)
   - [4.1 `GET /health` — Service Health & Capabilities](#41-get-health--service-health--capabilities)
   - [4.2 `POST /api/v1/templates/create` — Create or Sync Form Template, Fields & Sets](#42-post-apiv1templatescreate--create-or-sync-form-template-fields--sets)
   - [4.3 `POST /api/v1/templates/publish` — Publish Relational Table & Verify Schema](#43-post-apiv1templatespublish--publish-relational-table--verify-schema)
   - [4.4 `POST /api/v1/templates/verify` — Verify Relational Table Schema](#44-post-apiv1templatesverify--verify-relational-table-schema)
   - [4.5 `POST /api/v1/templates/views/create` — Create Form View (Planned, `501`)](#45-post-apiv1templatesviewscreate--create-form-view-planned-501)
5. [Dynamic Field & Set Reference (`fields[]` & `sets[]`)](#5-dynamic-field--set-reference-fields--sets)
6. [Error Handling & HTTP Status Codes](#6-error-handling--http-status-codes)
7. [End-to-End Execution Sequence Example](#7-end-to-end-execution-sequence-example)

---

## 1. Service Architecture & End-to-End OTCS Lifecycle

Every active endpoint is **stateless per HTTP call** and dynamically drives OTDS + OpenText Content Server (`cs.exe`) with zero hardcoded `secureRequestToken`, `CacheID`, `CTT_ID`, or `objId` values.

```text
Client / Postman
   │
   ├─── 1. POST /api/v1/templates/create ────────────────────────────────────────┐
   │       ├── (01) POST /otdsws/rest/authentication/credentials -> otdsTicket   │
   │       ├── (02) POST /otcs/cs.exe?func=ll.GetRequestToken -> cookies + token │
   │       ├── GET  browse parent_folder_id (check if template exists)           │
   │       │     ├── If exists & on_exists="reuse":                              │
   │       │     │     └── (03.2) GET editformtemplate -> compare fields/sets    │
   │       │     └── If new:                                                     │
   │       │           └── (03) create2 -> (04) browse -> resolve objId          │
   │       └── Per new field/set recursively:                                    │
   │             (x.1) AttrCreate -> (x.2) attrcreate2 -> (x.3) EditTemplate2    │
   │                                                                             │
   ├─── 2. POST /api/v1/templates/publish ───────────────────────────────────────┤
   │       ├── (01) authenticate_otds -> (02) fetch_secure_request_token         │
   │       ├── Resolve objID dynamically (if template_name + parent_folder_id)   │
   │       ├── (00_01) POST objAction=CreateTable2 (SQLTableCreate=1) -> token   │
   │       └── (00_02) POST objAction=CreateTable2 (SQLTableCreate=3) -> verify  │
   │                                                                             │
   ├─── 2b. POST /api/v1/templates/verify ───────────────────────────────────────┤
   │       ├── (01) authenticate_otds -> (02) fetch_secure_request_token         │
   │       ├── Resolve objID dynamically (if template_name + parent_folder_id)   │
   │       └── (00_02) POST objAction=CreateTable2 (SQLTableCreate=3) -> verify  │
   │                                                                             │
   └─── 3. POST /api/v1/templates/views/create (Planned — HTTP 501) ─────────────┘
```

---

## 2. Endpoints Overview

| Method | Path | Status | Summary |
|---|---|---|---|
| `GET` | `/health` | **Active (`200`)** | Service version, active field types, active/planned endpoint lists |
| `POST` | `/api/v1/templates/create` | **Active (`200`)** | Create a new Form Template or sync new fields/sets into an existing one |
| `POST` | `/api/v1/templates/publish` | **Active (`200`)** | Publish relational SQL table (`SQLTableCreate=1`) and verify schema (`SQLTableCreate=3`) |
| `POST` | `/api/v1/templates/verify` | **Active (`200`)** | Verify existing relational SQL table compatibility (`SQLTableCreate=3`) |
| `POST` | `/api/v1/templates/sql` | **Active (`200`)** | Retrieve template SQL tables, fields, indexes, and dynamic read queries (`SQLTableCreate=4`) |
| `POST` | `/api/v1/template-form/create` (alias `/template-form/create`) | **Active (`200`)** | End-to-end Auth → Template → Fields/Sets → SQL Table → Verify → WebReport → Form; returns all IDs & `template_view` |
| `POST` | `/api/v2/template-form/create` | **Active (`200`)** | Pre-validated env-backed v2 pipeline: REST Ticket → Folder Name Check (`10`) → SQL Table Name Check (`10.2`) → Folder + `Attachments` Subfolder → OTDS/Token → Template → Fields/Sets → Conditional SQL Table (`SQLTableCreate=1,3,4`) or `BlobData` (`submit_mechanism="3"`) → Custom WebReport (Step 8 `webreport_obj_id`) → Form → Copy Dashboard → Upload `configuration.txt` (with optional field/set `label`s) → Submit Master Form (`scsfb_form_master`) |
| `POST` | `/api/v1/webreports/versions/add` | **Active (`200`)** | Authenticate OTCS REST (`00_010`) and upload HTML/CSS/JS as a new WebReport version (`00_011`) |
| `POST` | `/api/v1/forms/fields` | **Active (`200`)** | Authenticate OTDS + GetRequestToken and dynamically discover Form `field_id : field_name` map (incl. Sets) (`00_012` / `00_012_01`) |
| `POST` | `/api/v1/forms/edit` | **Active (`200`)** | Load specific stored record (`LL_seq`) returning `field_id`, `field_name`, and saved `field_value` (incl. Sets) (`00_013`) |
| `POST` | `/api/v1/forms/submit` | **Active (`200`)** | Dynamically Insert (`ll_seq=null`) or Update (`ll_seq>=1`) Form records w/ Set row expansion (`00_012`/`00_013` → `00_014`) |
| `POST` | `/api/v1/forms/list-data` | **Active (`200`)** | Parse `ListData` (`00_015` / tabular) + main `EditForm` field IDs -> return `max_seq` & main fields without Sets |
| `POST` | `/api/v1/templates/views/create` | **Planned (`501`)** | Scaffolded schema & route for standalone Form Views |

---

## 3. Common Request Concepts (`connection`, `${VAR}`, Query Overrides)

### `connection` Object
Required on every `/api/v1/templates/*` request:

| Field | Type | Default | Description |
|---|---|---|---|
| `otds_domain` | `string` | *(required)* | OTDS host[:port] or full URL (`otdsdomain` alias accepted) |
| `otcs_domain` | `string` | *(required)* | OTCS host[:port] or full URL hosting `cs.exe` (`otcsdomain` alias accepted) |
| `scheme` | `"http"` \| `"https"` | `"http"` | Automatically inferred if `otds_domain`/`otcs_domain` includes `http://` or `https://` |
| `cs_path` | `string` | `"/otcs/cs.exe"` | Relative path to OTCS CGI executable |
| `otds_auth_path` | `string` | `"/otdsws/rest/authentication/credentials"` | Relative path to OTDS credential endpoint |
| `username` | `string` | *(required)* | OTDS username (`${VAR}` supported) |
| `password` | `string` | *(required)* | OTDS password (`${VAR}` supported; placeholder values rejected offline) |
| `verify_ssl` | `boolean` | `true` | Enable/disable TLS certificate verification for OTDS/OTCS calls |
| `timeout_seconds` | `number` | `30.0` | HTTP request timeout (`> 0`) |

### `${VAR}` Environment Variable Interpolation
All string config values (including `connection`, `template`, `fields`, `sets`, and table operation fields) support environment substitution resolved by the running server's `.env` or OS environment:
- `${OTCS_USERNAME:Admin}` — uses `OTCS_USERNAME` if set, otherwise falls back to `"Admin"`
- `${OTCS_PASSWORD}` — requires `OTCS_PASSWORD` to be set in environment/`.env` (returns HTTP `422` if unset)

> **Security Guard:** Placeholder secrets (`change_me`, `changeme`, `your_password_here`, `your_username_here`, `<password>`, `<username>`) are rejected offline with HTTP `422` before contacting OTDS (preventing account lockout).

---

## 4. Endpoint Specifications

### 4.1 `GET /health` — Service Health & Capabilities

Returns service health, installed version, active field handler keys, and endpoint availability.

- **URL:** `GET /health`
- **Auth / Body:** None

#### Sample Response (`200 OK`)
```json
{
  "status": "ok",
  "version": "0.16.0",
  "active_field_types": [
    "date_field",
    "integer_field",
    "set",
    "text_field",
    "text_multiline",
    "user_field"
  ],
  "active_endpoints": [
    "POST /api/v1/templates/create",
    "POST /api/v1/templates/publish",
    "POST /api/v1/templates/verify",
    "POST /api/v1/templates/sql",
    "POST /api/v1/template-form/create",
    "POST /template-form/create",
    "POST /api/v2/template-form/create",
    "POST /api/v1/webreports/versions/add",
    "POST /api/v1/forms/fields",
    "POST /api/v1/forms/edit",
    "POST /api/v1/forms/submit",
    "POST /api/v1/forms/list-data"
  ],
  "planned_endpoints": [
    "POST /api/v1/templates/views/create"
  ]
}
```

---

### 4.2 `POST /api/v1/templates/create` — Create or Sync Form Template, Fields & Sets

Creates a new OTCS Form Template (`objType=230`) or inspects an existing template (`03.2_View_Templates`) and incrementally creates only missing fields/sets.

- **URL:** `POST /api/v1/templates/create`
- **Content-Type:** `application/json`

#### Optional Query Parameters
| Query Param | Type | Values | Description |
|---|---|---|---|
| `dry_run` | `boolean` | `true` / `false` | Overrides `execution.dry_run`; authenticates & diffs without mutating OTCS |
| `debug_html` | `boolean` | `true` / `false` | Overrides `execution.save_debug_html`; saves step HTML snapshots to `execution.debug_dir` |
| `audit_log` | `boolean` | `true` / `false` | Overrides `execution.audit_log`; writes one GxP/ALCOA+ audit `.log` file per run |
| `on_exists` | `string` | `reuse`, `sync`, `skip`, `error` | Overrides `template.on_exists` (`sync` normalizes to `reuse`) |

#### Request Body (`ParamConfig`)
| Section | Type | Required | Description |
|---|---|---|---|
| `connection` | `ConnectionConfig` | No (from `.env`) | Optional OTDS & OTCS connection overrides; omitted fields load automatically from `.env` (`OTDS_DOMAIN`, `OTCS_DOMAIN`, `OTCS_USERNAME`, `OTCS_PASSWORD`, `OTCS_SCHEME`, `OTCS_CS_PATH`, `OTDS_AUTH_PATH`, `OTCS_VERIFY_SSL`, `OTCS_TIMEOUT_SECONDS`) |
| `template` | `TemplateConfig` | Yes | Target Form Template metadata & existence policy |
| `fields` | `array<FieldConfig \| SetConfig>` | No (`[]`) | Root attributes (can include inline `type="set"` blocks) |
| `sets` | `array<SetConfig>` | No (`[]`) | Dedicated root Set containers executed after `fields[]` |
| `execution` | `ExecutionConfig` | No (from `.env`) | Optional runtime overrides; omitted fields load from `.env` (`OTCS_DRY_RUN`, `OTCS_STRICT_TYPES`, `OTCS_VERIFY_AFTER_COMMIT`, `OTCS_RETRY_ATTEMPTS`, `OTCS_SAVE_DEBUG_HTML`, `OTCS_DEBUG_DIR`, `OTCS_AUDIT_LOG`, `OTCS_AUDIT_DIR`) |

##### `template` Object
| Field | Type | Default | Description |
|---|---|---|---|
| `name` | `string` | *(required)* | Form Template name (`1..248` chars) |
| `comment` | `string` | `""` | Template description |
| `parent_folder_id` | `string \| int` | *(required)* | Target OTCS folder `objId` (coerced to string) |
| `ctt_id` | `string \| null` | `null` | Optional `CTT_ID`; auto-discovered if omitted |
| `ctt_path` | `string \| null` | `null` | Optional template path; auto-discovered from `objAction=create` |
| `template_type` | `string \| null` | `null` | Optional template type; auto-discovered from `objAction=create` |
| `auto_discover_create_defaults` | `boolean` | `true` | Fetch `objAction=create` defaults automatically |
| `on_exists` | `"reuse"` \| `"skip"` \| `"error"` | `"reuse"` | Behavior if `name` already exists in `parent_folder_id` (`"sync"` accepted) |

#### Sample Request
```json
{
  "connection": {
    "otds_domain": "${OTDS_DOMAIN:192.168.1.89:8080}",
    "otcs_domain": "${OTCS_DOMAIN:192.168.1.89}",
    "scheme": "http",
    "cs_path": "/otcs/cs.exe",
    "username": "${OTCS_USERNAME}",
    "password": "${OTCS_PASSWORD}",
    "verify_ssl": true,
    "timeout_seconds": 30
  },
  "template": {
    "name": "Sample_Generated_Template5",
    "comment": "Generated dynamically via API",
    "parent_folder_id": "11391",
    "on_exists": "reuse"
  },
  "fields": [
    {
      "type": "text_field",
      "name": "EmployeeName",
      "comment": "Full name",
      "required": true,
      "show_in_search": true,
      "fixed_rows": false,
      "max_rows": 5,
      "num_rows": 3,
      "order_after": null,
      "options": { "length": 64, "display_len": 32, "multilingual": false }
    },
    {
      "type": "date_field",
      "name": "JoiningDate",
      "required": true,
      "max_rows": 5,
      "num_rows": 2,
      "order_after": "EmployeeName",
      "options": { "format": "%Y/%m/%d", "time_field": false }
    },
    {
      "type": "text_multiline",
      "name": "AddressNotes",
      "required": false,
      "fixed_rows": true,
      "max_rows": 1,
      "num_rows": 1,
      "order_after": "JoiningDate",
      "options": { "rows": 5, "columns": 40, "multilingual": false }
    }
  ],
  "sets": [
    {
      "name": "WorkHistory",
      "fixed_rows": false,
      "max_rows": 10,
      "num_rows": 1,
      "fields": [
        {
          "type": "text_field",
          "name": "CompanyName",
          "required": true,
          "options": { "length": 100, "display_len": 32 }
        },
        {
          "type": "date_field",
          "name": "StartDate",
          "required": true,
          "order_after": "CompanyName",
          "options": { "format": "%Y/%m/%d", "time_field": false }
        }
      ]
    }
  ],
  "execution": {
    "dry_run": false,
    "strict_types": true,
    "verify_after_commit": true,
    "retry_attempts": 3,
    "save_debug_html": false
  }
}
```

#### Response Schema (`ExecutionResult`)
| Field | Type | Description |
|---|---|---|
| `status` | `string` | `"created"`, `"reused"`, `"up_to_date"`, `"skipped"`, `"would_create"`, `"would_reuse"`, or `"would_skip"` |
| `template_name` | `string` | Target template name |
| `parent_folder_id` | `string` | Target OTCS folder ID |
| `template_obj_id` | `string \| null` | Resolved OTCS `objId` (`null` on dry-run creation) |
| `template_ver_num` | `string` | OTCS template version number (e.g. `"0"`) |
| `dry_run` | `boolean` | Whether run was non-mutating |
| `verified` | `boolean` | Post-commit verification outcome |
| `duration_seconds` | `number` | Elapsed execution time |
| `attributes` | `array<AttributeExecutionItem>` | Per-field / per-set outcome (`name`, `type_key`, `attr_type_code`, `parent_id`, `status`, `attr_id`, `index`, `sub_index`, `index_path`, `cache_id`, `assigned_set_parent_id`) |
| `existing_template_fields` | `array<object>` | Populated when template already existed (`03.2_View_Templates` inspection) |
| `comparison` | `object \| null` | Diff summary (`new_fields_present`, `matched_existing_count`, `missing_to_create_count`) when synced/reused |

---

### 4.3 `POST /api/v1/templates/publish` — Publish Relational Table & Verify Schema

Publishes a Form Template's relational SQL table (`objAction=CreateTable2`, `SQLTableCreate="1"`) and automatically runs verification (`SQLTableCreate="3"`) with the refreshed `secureRequestToken`.

- **URL:** `POST /api/v1/templates/publish`
- **Content-Type:** `application/json`

#### Optional Query Parameters
| Query Param | Type | Default | Description |
|---|---|---|---|
| `verify` | `boolean` | `null` | Overrides `body.verify` (`true` by default) to enable/skip post-publish Step 4 verify |
| `debug_html` | `boolean` | `null` | Overrides `execution.save_debug_html` |

#### Request Body (`PublishTemplateRequest`)
| Field | Type | Required | Description |
|---|---|---|---|
| `connection` | `ConnectionConfig` | Yes | OTDS & OTCS connection configuration |
| `template_obj_id` | `string \| int \| null` | Conditional | OTCS template object ID (aliases: `obj_id`, `objID`). Required if `template_name` + `parent_folder_id` omitted |
| `template_name` | `string \| null` | Conditional | Template name to look up dynamically inside `parent_folder_id` |
| `parent_folder_id` | `string \| int \| null` | Conditional | Folder `objId` containing the template (also used for OTCS `nextURL` return path) |
| `sql_table_name` | `string` | Yes | Target SQL table name in OTCS (`1..248` chars; aliases: `table_name`, `SQLTableName`) |
| `verify` | `boolean` | No (`true`) | Execute verification (`SQLTableCreate="3"`) immediately after publishing |
| `execution` | `ExecutionConfig` | No | Runtime retry & `save_debug_html` settings |
| `options` | `object` | No (`{}`) | Reserved extension options |

> **Target Rule:** Provide **either** `template_obj_id` **or both** `template_name` + `parent_folder_id`. Omitting both returns `422`.

#### Sample Request
```json
{
  "connection": {
    "otds_domain": "${OTDS_DOMAIN:192.168.1.89:8080}",
    "otcs_domain": "${OTCS_DOMAIN:192.168.1.89}",
    "username": "${OTCS_USERNAME}",
    "password": "${OTCS_PASSWORD}"
  },
  "template_obj_id": "12196",
  "parent_folder_id": "11391",
  "sql_table_name": "demo4",
  "verify": true
}
```

#### Sample Response (`200 OK` — `TableOperationResult`)
```json
{
  "status": "published_and_verified",
  "template_obj_id": "12196",
  "sql_table_name": "demo4",
  "template_name": "Sample_Generated_Template5",
  "parent_folder_id": "11391",
  "published": true,
  "verified": true,
  "verify_status": "Verify Successful",
  "verify_message": "The schema(s) for table(s) named demo4(*) are compatible with this template.",
  "duration_seconds": 0.421
}
```
Possible `status` values:
- `"published_and_verified"` (`published=true`, `verified=true`)
- `"publish_verification_failed"` (`published=true`, `verified=false`)
- `"published"` (when `verify=false`)

---

### 4.4 `POST /api/v1/templates/verify` — Verify Relational Table Schema

Standalone verification of an OTCS Form Template's relational SQL table (`authenticate_otds` → `fetch_secure_request_token` → optional `objId` lookup → `CreateTable2` with `SQLTableCreate="3"`).

- **URL:** `POST /api/v1/templates/verify`
- **Content-Type:** `application/json`
- **Optional Query Parameter:** `debug_html` (`boolean`) — overrides `execution.save_debug_html`

#### Request Body (`VerifyTemplateRequest`)
Identical to `PublishTemplateRequest` without the `verify` flag (`connection`, `template_obj_id` or `template_name` + `parent_folder_id`, `sql_table_name`, optional `execution`, `options`).

#### Sample Request (Resolving `objId` by Template Name)
```json
{
  "connection": {
    "otds_domain": "${OTDS_DOMAIN:192.168.1.89:8080}",
    "otcs_domain": "${OTCS_DOMAIN:192.168.1.89}",
    "username": "${OTCS_USERNAME}",
    "password": "${OTCS_PASSWORD}"
  },
  "template_name": "Sample_Generated_Template5",
  "parent_folder_id": "11391",
  "sql_table_name": "demo4"
}
```

#### Sample Response (`200 OK` — `TableOperationResult`)
```json
{
  "status": "verified",
  "template_obj_id": "12196",
  "sql_table_name": "demo4",
  "template_name": "Sample_Generated_Template5",
  "parent_folder_id": "11391",
  "published": false,
  "verified": true,
  "verify_status": "Verify Successful",
  "verify_message": "The schema(s) for table(s) named demo4(*) are compatible with this template.",
  "duration_seconds": 0.285
}
```
Possible `status` values:
- `"verified"` (`verified=true`)
- `"not_verified"` (`verified=false`, includes OTCS `verify_status` & `verify_message`)

---

### 4.4b `POST /api/v1/templates/sql` — Get Template SQL Tables, Fields & Read Queries

Dynamically extracts the full relational DDL generated by OTCS for a Form Template (`authenticate_otds` → `fetch_secure_request_token` → optional `objId` lookup → `CreateTable2` with `SQLTableCreate="4"`), covering both the main table and every Set child table, separating OTCS system columns from user business fields, and generating ready-to-use `SELECT` queries.

- **URL:** `POST /api/v1/templates/sql`
- **Content-Type:** `application/json`
- **Optional Query Parameters:** `debug_html` (`boolean`), `audit_log` (`boolean`)

#### Request Body (`SqlSchemaTemplateRequest`)
Inherits `TemplateTableRequest` (`.env`-backed `connection`/`execution`, `template_obj_id` or `template_name` + `parent_folder_id`, `sql_table_name`, optional `options`).

#### Sample Request
```json
{
  "template_obj_id": "12415",
  "template_name": "Sample_Generated_Template8",
  "parent_folder_id": "11391",
  "sql_table_name": "demo4"
}
```

#### Sample Response (`200 OK` — `TemplateSqlSchemaResult`)
```json
{
  "status": "ok",
  "template_obj_id": "12415",
  "sql_table_name": "demo4",
  "template_name": "Sample_Generated_Template8",
  "parent_folder_id": "11391",
  "status_heading": "The following SQL command would be issued to create/update the table(s) required for this template",
  "table_count": 2,
  "tables": [
    {
      "table_name": "demo4",
      "table_type": "main",
      "set_name": null,
      "fields": ["EmployeeName", "JoiningDate"],
      "field_details": [
        {"name": "EmployeeName", "sql_type": "VARCHAR(128)", "nullable": true, "default": null, "is_system_column": false},
        {"name": "JoiningDate", "sql_type": "DATETIME", "nullable": true, "default": null, "is_system_column": false}
      ],
      "system_columns": ["VolumeID", "DataID", "VersionNum", "Seq", "RowSeqNum", "IterationNum"],
      "indexes": [{"index_name": "demo4_Index1", "unique": false, "table_name": "demo4", "columns": ["VolumeID", "DataID", "VersionNum", "Seq"]}],
      "select_query": "SELECT VolumeID, DataID, VersionNum, Seq, RowSeqNum, IterationNum, EmployeeName, JoiningDate FROM demo4;",
      "select_fields_only_query": "SELECT EmployeeName, JoiningDate FROM demo4;",
      "select_by_data_id_query": "SELECT VolumeID, DataID, VersionNum, Seq, RowSeqNum, IterationNum, EmployeeName, JoiningDate FROM demo4 WHERE DataID = :data_id ORDER BY Seq;"
    },
    {
      "table_name": "demo4WorkHistory",
      "table_type": "set",
      "set_name": "WorkHistory",
      "fields": ["CompanyName", "StartDate"],
      "system_columns": ["VolumeID", "DataID", "VersionNum", "Seq", "SubSeq", "RowSeqNum", "IterationNum"],
      "select_query": "...",
      "select_fields_only_query": "...",
      "select_by_data_id_query": "..."
    }
  ],
  "main_table": {"table_name": "demo4"},
  "set_tables": [{"table_name": "demo4WorkHistory", "set_name": "WorkHistory"}],
  "combined_read_query": "SELECT m.VolumeID, m.DataID, m.VersionNum, m.Seq, m.EmployeeName, m.JoiningDate, s1.SubSeq AS WorkHistory_SubSeq, s1.CompanyName AS WorkHistory_CompanyName, s1.StartDate AS WorkHistory_StartDate FROM demo4 m LEFT JOIN demo4WorkHistory s1 ON s1.VolumeID = m.VolumeID AND s1.DataID = m.DataID AND s1.VersionNum = m.VersionNum AND s1.Seq = m.Seq ORDER BY m.DataID, m.Seq, s1.SubSeq;",
  "raw_sql": "create table demo4 (...)",
  "duration_seconds": 0.241,
  "audit_run_id": "...",
  "audit_log_file": "..."
}
```

---

### 4.5 `POST /api/v1/template-form/create` & `POST /template-form/create` — Full End-to-End Pipeline

Executes all 8 OTCS phases in a single authenticated session:
1. `authenticate_otds` → `2. fetch_secure_request_token`
3. Create or reuse Form Template (`objType=230`) → `4.` Create/sync missing Fields & Sets (`x.1`→`x.2`→`x.3`)
4. Inspect `03.2_View_Templates` (`template_view` with all fields, types, and IDs)
5. Publish SQL table (`SQLTableCreate=1`) → `6.` Verify SQL table schema (`SQLTableCreate=3`)
6. List custom views (`00_04`) & create/reuse WebReport (`objType=30303`, `00_05`→`00_06`) → `webreport_obj_id`
7. Open template `functionsmenu2` (`00_07`) → create token (`00_08`) → submit Form step 1 (`00_09_01` `LL_FormView`) → submit Form step 2 (`00_09_02` `objType=223`) → `form_obj_id`

- **URL:** `POST /template-form/create` *(or `POST /api/v1/template-form/create`)*
- **Optional Query Params:** `?dry_run=true`, `?debug_html=true`, `?verify_table=false`, `?audit_log=true`
- **Sample Param JSON:** [`configs/param.template_form.sample.json`](../configs/param.template_form.sample.json)

#### Request Schema (`TemplateFormCreateRequest`)
`connection` and `execution` are **optional** and automatically loaded from `.env` when omitted! Only the target domain sections are needed in your JSON body:
- `template`: `{ "name": "...", "comment": "...", "parent_folder_id": "11391", "on_exists": "reuse" }`
- `fields` / `sets`: attribute & Set definitions
- `table`: `{ "sql_table_name": "demo4", "verify": true }`
- `webreport`: `{ "name": "testing3", "comment": "", "reportview_list": "BlankReport", "on_exists": "reuse" }`
- `form`: `{ "name": "TestingForm", "comment": "", "parent_folder_id": null, "storage_mechanism": "0", "submit_mechanism": "1", "on_exists": "reuse" }`

*(Flat aliases `sql_table_name`, `webreport_name`, and `form_name` are also promoted automatically when nested sections are omitted. Optional `connection` or `execution` blocks can still be supplied in JSON to override `.env` per request.)*

#### Sample Response (`200 OK`)
```json
{
  "status": "completed",
  "template_obj_id": "12415",
  "template_name": "Sample_Generated_Template8",
  "parent_folder_id": "11391",
  "webreport_obj_id": "11569",
  "webreport_name": "testing3",
  "form_obj_id": "13553",
  "form_name": "TestingForm",
  "sql_table_name": "demo4",
  "table_published": true,
  "table_verified": true,
  "dry_run": false,
  "template_view": {
    "template_obj_id": "12415",
    "template_name": "Sample_Generated_Template8",
    "field_count": 2,
    "fields": [
      {
        "attr_id": "2",
        "name": "EmployeeName",
        "label_id": "label_1_1_2",
        "parent_id": "1",
        "is_set": false,
        "set_parent_id": null,
        "index": 1,
        "sub_index": null,
        "index_path": "1",
        "type_label": "Text: Field",
        "rows_info": "3 (5 max)",
        "required": true,
        "details": { "fixed_rows": false, "num_rows": 3, "max_rows": 5, "length": 64, "display_len": 32 }
      }
    ]
  },
  "steps": {
    "template": {},
    "table": {},
    "webreport": {},
    "form": {}
  },
  "duration_seconds": 2.15,
  "audit_run_id": "13248977-5c5c-4e7a-bc17-7a17c941c4ee",
  "audit_log_file": "logs/audit/20261217_105310_POST_api_v1_template-form_create_Sample_Generated_Template8_13248977.log"
}
```

---

### 4.6 `POST /api/v1/templates/views/create` — Create Form View (Planned, `501`)

Scaffolded route reserved for **Endpoint 3** (OTCS Form View generation). Accepts `CreateViewRequest` (`connection`, `template_obj_id` / `template_name` + `parent_folder_id`, `view_name`, `options`) and returns HTTP `501 Not Implemented`:

```json
{
  "status": "planned",
  "endpoint": "create_view",
  "detail": "Endpoint '/api/v1/templates/views/create' is planned for a future release."
}
```

---

### 4.7 `POST /api/v1/webreports/versions/add` — Add New HTML/CSS/JS Version to WebReport

Authenticates against OTCS REST API (`POST /otcs/cs.exe/api/v1/auth`, capture `00_010`) to obtain `OTCSTicket`, then uploads the caller's HTML/CSS/JS code as multipart `file` to `POST /otcs/cs.exe/api/v1/nodes/{webreport_id}/versions` (capture `00_011`).

- **URL:** `POST /api/v1/webreports/versions/add`
- **Optional Query Params:** `?debug_html=true`, `?audit_log=true`

#### Request Schema (`AddWebReportVersionRequest`)
`connection` and `execution` are optional (loaded automatically from `.env`):
- `webreport_id` *(required, aliases: `webreportId`, `obj_id`, `objID`, `id`)*: Target WebReport node ID (e.g. `"13753"`).
- `html_code` *(required, aliases: `html`, `code`, `content`, `webreport_code`)*: Raw HTML/CSS/JS code string uploaded as the new version (`${...}` JS template literals inside `<script>` are preserved verbatim).
- `filename` *(optional, default `"webreport_view.html"`)*: Filename metadata sent in the multipart `file` part.

#### Sample Request & Response (`200 OK`)
```json
{
  "webreport_id": "13753",
  "html_code": "<style>.card{padding:8px}</style><div class='card'>Ready</div><script>console.log('v6');</script>"
}
```

```json
{
  "status": "version_added",
  "webreport_id": "13753",
  "version": 6,
  "version_number": 6,
  "message": "Added version 6 to WebReport 13753 successfully.",
  "filename": "webreport_view.html",
  "content_bytes": 91,
  "content_sha256": "...",
  "duration_seconds": 0.214,
  "audit_run_id": "...",
  "audit_log_file": "logs/audit/..."
}
```

---

### 4.8 Dynamic Form Data CRUD Endpoints (`/api/v1/forms/*`)

All 4 Form Data endpoints share a **common payload structure** (`connection` & `execution` loaded automatically from `.env`, identifying the Form via `form_id` or `form_name` + `parent_folder_id`) and authenticate via OTDS + `GetRequestToken` (`_authenticate_otds_impl` → `authenticate_otds` → `fetch_secure_request_token`). Every execution generates a correlated GxP audit `.log` file.

1. **`POST /api/v1/forms/fields` (`GetFormFieldsRequest`)** — Calls `EditForm` (`00_012` / `00_012_01`) and returns `field_map` (`field_id : field_name` including Set child fields), full `fields[]` & `sets[]` schemas, and a `sample_submit_payload`.
2. **`POST /api/v1/forms/edit` (`EditFormRecordRequest`)** — Calls `EditForm&LL_seq=...` (`00_013`) and returns `fields[]` with saved `field_id`, `field_name`, and typed `field_value` (including Set rows).
3. **`POST /api/v1/forms/submit` (`SubmitFormRecordRequest`)** — Accepts `ll_seq` (`null` to insert; `>=1` to update), `fields` (keys matched dynamically by `field_name` or `field_id`), and `sets` (auto-expanding rows via `form.AttrValueAdd` / trimming via `form.AttrValueDelete`), supports `?dry_run=true`, submits `func=form.dispatch` (`00_014`), and returns a success `message`.
4. **`POST /api/v1/forms/list-data` (`ListFormDataRequest`)** — Fetches `ListData` (`00_015` section cards or `Form_ListData` tabular) and `EditForm`, returning `max_seq`, `main_field_map`, and `records[]` containing only main fields (`field_id`, `field_name`, `field_value`) without Sets.

---

## 5. Dynamic Field & Set Reference (`fields[]` & `sets[]`)

### Common Attribute Properties
| Key | Type | Default | Constraint |
|---|---|---|---|
| `type` | `string` | *(required)* | Accepts canonical keys & aliases below |
| `name` | `string` | *(required)* | Unique within its scope (`1..248` chars) |
| `comment` | `string` | `""` | Field/Set description |
| `required` | `boolean` | `false` | Required flag |
| `show_in_search` | `boolean` | `true` | Searchable flag |
| `fixed_rows` | `boolean` | `true` | Auto-unlocked (`false`) if omitted and `max_rows != num_rows`; if `true`, `num_rows` must equal `max_rows` |
| `max_rows` | `integer` | `1` | `1..50` (`num_rows <= max_rows`) |
| `num_rows` | `integer` | `1` | `1..50` |
| `order_after` | `string \| null` | `null` | Places attribute after an existing sibling name |
| `options` | `object` | `{}` | Type-specific options (legacy flat keys are also promoted into `options` automatically) |

### Supported Field Types
| Canonical `type` | Accepted Aliases | OTCS `AttrType` | `options` Keys & Defaults |
|---|---|---|---|
| `text_field` | `text` | `-1` (`Text: Field`) | `length` (`32`, `1..9999`), `display_len` (`32`, `1..9999`), `multilingual` (`false`) |
| `text_multiline` | `textarea`, `text_area`, `multiline`, `multiline_text` | `11` (`Text: MultiLine`) | `rows` (`3`, `1..9999`), `columns` / `cols` (`32`, `1..9999`), `multilingual` (`false`) |
| `date_field` | `date` | `301` (`Date: Field`) | `format` (`"%Y/%m/%d"`, accepts aliases like `"yyyy/MM/dd"`, `"mm/dd/yyyy"`, `"dd-mmm-yyyy"`, etc.), `time_field` (`false`) |
| `user_field` | `user`, `userfield` | `14` (`User: Field`) | `include_group` (`false`; aliases `select_group`, `include_groups`, `SelectGroup` — omits `SelectGroup` when `false`, sends `"1"` when `true`) |
| `integer_field` | `int`, `integer` | `2` (`Integer: Field`) | `{}` (uses shared row constraints, `required`, `show_in_search`, and `order_after`) |
| `set` | — | `-18` (`Set`) | Uses nested `fields: [...]` child items (supports recursive fields & nested Sets) |

> **Future Types Guard:** When `execution.strict_types` is `true` (default), unimplemented types listed in OTCS `1M` catalog (e.g. `integer_popup`, `text_popup`, `ou_field`) fail pre-flight validation with HTTP `422` (`unsupported_field_type`) before making any OTCS requests.

---

## 6. Error Handling & HTTP Status Codes

All domain exceptions return structured JSON (with `audit_run_id`, `audit_log_file`, and matching `X-Audit-Run-Id` / `X-Audit-Log-File` response headers when audit logging is active):

```json
{
  "error": "<error_code>",
  "detail": "<human-readable explanation>",
  "audit_run_id": "13248977-5c5c-4e7a-bc17-7a17c941c4ee",
  "audit_log_file": "logs/audit/20261217_105310_POST_api_v1_template-form_create_Sample_Generated_Template8_13248977.log"
}
```

### Production Pharmaceutical Audit Trail (`execution.audit_log`)

When `execution.audit_log` is `true` (enabled by default in production), every API or CLI execution writes **one unified, tamper-evident audit `.log` file** into `execution.audit_dir` (default: `logs/audit`, overrideable via `OTCS_AUDIT_DIR`):

- **Filename format:** `<YYYYMMDD>_<HHMMSS>_<operation>_<target>_<run_id[:8]>.log`
- **Response correlation:** Returned in both `audit_run_id` / `audit_log_file` JSON fields and `X-Audit-Run-Id` / `X-Audit-Log-File` HTTP headers (for both `200 OK` and failed responses).
- **Log Sections (GxP / ALCOA+):**
  - **Header**: Run UUID, application version, endpoint/route, UTC + local ISO-8601 timestamps, operator username & source IP, OTDS/OTCS URLs, target resource, execution policy, host/PID.
  - **Section 1**: Full sanitized input configuration (passwords masked `***REDACTED***`; session tokens/tickets masked per run with HMAC tags `<REDACTED_TOKEN#...>`).
  - **Section 2**: Chronological `[SEQ NNN]` trace of every executed function (`API`, `Orchestrator`, `Session`, `Auth`, `HTTP.GET`/`POST` including `debug_html_file` paths when enabled, `FieldHandler`, and `Parser`), including START/END UTC + local timestamps, duration (`ms`), parameters, responses, and failures.
  - **Section 3**: Compact Execution Step Summary Table.
  - **Section 4**: Final Execution Status (`COMPLETED` / `WOULD_EXECUTE` / `FAILED`), total duration, and final payload or error traceback.
  - **Integrity Seal**: Cumulative `Content SHA-256` digest over all preceding log content so auditors can detect any post-write tampering.

| HTTP Status | `error` Code | Trigger Condition |
|---|---|---|
| `401` | `authentication_failed` | OTDS HTTP 401/failure (invalid credentials, account lock risk, OTDS unreachable) |
| `401` | `session_expired` | OTCS returned login screen mid-workflow (`LLCookie` invalid/expired) |
| `404` | `template_not_found` | Target template not found in `parent_folder_id` during publish/verify resolution |
| `409` | `template_already_exists` | Template exists and `on_exists="error"` |
| `422` | `unsupported_field_type` | Unknown or not-yet-implemented attribute `type` |
| `422` | `config_validation_error` | Config/pre-flight option validation error or placeholder credential |
| `422` | *(FastAPI validation)* | Pydantic schema validation failure (e.g. missing `sql_table_name`, missing env var, row constraint mismatch) |
| `501` | *(Planned response)* | Endpoint not yet active (`/api/v1/templates/views/create`) |
| `502` | `otcs_parse_error` | Unexpected OTCS HTML markup (`FormParseError`) |
| `502` | `otcs_server_error` | OTCS rendered an error page (`CreateAttrForm`/`CreateTable2`/verification mismatch error) |

---

## 7. End-to-End Execution Sequence Example

### cURL Sequence (Bash / Linux)

```bash
BASE_URL="http://127.0.0.1:8000"

# 1. Check service health
curl -s "$BASE_URL/health" | jq .

# 2. Dry-run create/sync template check
curl -s -X POST "$BASE_URL/api/v1/templates/create?dry_run=true" \
  -H "Content-Type: application/json" \
  -d @configs/param.sample.json | jq .

# 3. Create or sync template + fields + sets
curl -s -X POST "$BASE_URL/api/v1/templates/create" \
  -H "Content-Type: application/json" \
  -d @configs/param.sample.json | jq .

# 4. Publish relational table + verify schema automatically
curl -s -X POST "$BASE_URL/api/v1/templates/publish" \
  -H "Content-Type: application/json" \
  -d '{
    "connection": {
      "otds_domain": "${OTDS_DOMAIN}",
      "otcs_domain": "${OTCS_DOMAIN}",
      "username": "${OTCS_USERNAME}",
      "password": "${OTCS_PASSWORD}"
    },
    "template_name": "Sample_Generated_Template5",
    "parent_folder_id": "11391",
    "sql_table_name": "demo4",
    "verify": true
  }' | jq .

# 5. Re-verify relational table schema standalone
curl -s -X POST "$BASE_URL/api/v1/templates/verify" \
  -H "Content-Type: application/json" \
  -d '{
    "connection": {
      "otds_domain": "${OTDS_DOMAIN}",
      "otcs_domain": "${OTCS_DOMAIN}",
      "username": "${OTCS_USERNAME}",
      "password": "${OTCS_PASSWORD}"
    },
    "template_name": "Sample_Generated_Template5",
    "parent_folder_id": "11391",
    "sql_table_name": "demo4"
  }' | jq .
```

### PowerShell (`Invoke-RestMethod`)

```powershell
$BaseUrl = "http://127.0.0.1:8000"

# Health Check
Invoke-RestMethod -Method Get -Uri "$BaseUrl/health"

# Create / Sync Template from param file
$CreateBody = Get-Content -Raw "configs/param.sample.json"
Invoke-RestMethod -Method Post -Uri "$BaseUrl/api/v1/templates/create" -ContentType "application/json" -Body $CreateBody

# Publish + Verify Template Table
$PublishBody = @{
    connection = @{
        otds_domain = "`${OTDS_DOMAIN}"
        otcs_domain = "`${OTCS_DOMAIN}"
        username    = "`${OTCS_USERNAME}"
        password    = "`${OTCS_PASSWORD}"
    }
    template_name    = "Sample_Generated_Template5"
    parent_folder_id = "11391"
    sql_table_name   = "demo4"
    verify           = $true
} | ConvertTo-Json -Depth 4

Invoke-RestMethod -Method Post -Uri "$BaseUrl/api/v1/templates/publish" -ContentType "application/json" -Body $PublishBody
```

---

## 8. `POST /api/v2/template-form/create` — Pre-Validated Package, `Attachments`, Optional SQL/`BlobData` & Config Pipeline

Non-breaking v2 pipeline orchestrated in a single `OtcsSession` and GxP `.log` audit trail (`TemplateOrchestrator.create_template_form_v2_end_to_end`).

### Environment Defaults (`.env`)

| Variable | Default Example | Description |
|---|---|---|
| `OTCS_ROOT_PARENT_FOLDER_ID` | `11391` | Parent folder where Step 2 creates the new target folder (`folder.parent_id`) |
| `OTCS_VERIFY_TABLE_WEBR_ID` | `33168` | WebReport node ID for Step 1c pre-creation SQL table check (`POST /api/v1/nodes/{id}/output`). Required when `table.sql_table_name` is set and `validate_unique=true`; not required in `BlobData` mode |
| `OTCS_ATTACHMENTS_FOLDER_NAME` | `Attachments` | Subfolder name created/reused inside Step 2's package folder (`attachments_folder.name`) |
| `OTCS_DASHBOARD_WEBR_ORIGINAL_ID` | `10707` | Source Dashboard WebReport copied into the created folder in Step 10 (`copy_webreport.original_id`) |
| `OTCS_MASTER_FORM_ID` | `16616` / `14681` | Master Form node ID updated in Step 12 (`master_record.form_id`, e.g. `scsfb_form_master`) |
| `OTCS_CONFIG_FILENAME` | `configuration.txt` | Document name uploaded in Step 11 (`config_file.filename`) |

### Optional SQL Table vs. `BlobData` Mode (`submit_mechanism="3"`) & Labels
- **Relational SQL Mode (`table.sql_table_name` provided):** Step 1c verifies table uniqueness (`validate_unique=true`), Steps 6 & 7 create/verify/inspect SQL tables (`SQLTableCreate=1, 3, 4`), and `form.submit_mechanism` must not be `"3"`.
- **BlobData Mode (`table` omitted or `table.sql_table_name` null/blank):** Caller **must** pass `form.submit_mechanism: "3"` (or `3`). Omitting `submit_mechanism` or passing `"1"` without `sql_table_name` fails immediately with `HTTP 422`. Steps 1c, 6, and 7 are skipped, `LL_SubmitMech="3"` is passed when creating the Form, and `configuration.txt` / Master Form (`main_template_tblname`) record `"BlobData"`.
- **Config-Only `label` / `labels`:** Optional `"label"` (or `"labels"` alias, `string` or localization object) on `fields[]`, `sets[]`, and `sets[].fields[]` is written exclusively into `configuration.txt` (`template_info.root_fields[]`, `sets[]`, `sets[].fields[]`, `all_attributes[]`) and is never sent to OTCS template attribute endpoints.

### Execution Flow
1. `authenticate_rest()` → obtain `OTCSTicket` (`POST /otcs/cs.exe/api/v1/auth`).
1b. `_validate_node_names_in_session()` (`POST /api/v1/validation/nodes/names`, `10_validate_folder_name`) → if `folder.validate_unique=true`, fail fast (`409`) when `folder.name` already exists under `OTCS_ROOT_PARENT_FOLDER_ID`.
1c. `_validate_table_name_in_session()` (`POST /api/v1/nodes/{OTCS_VERIFY_TABLE_WEBR_ID}/output`, `10_2_verify_table_name`) → when `sql_table_name` is present and `table.validate_unique=true`, fail fast (`409`) if `istablepresent` is `true` before creating any folder/template.
2. `_create_folder_in_session()` (`00_016`) → `POST /api/v2/nodes` (`type=0`) under `OTCS_ROOT_PARENT_FOLDER_ID`.
2b. `_create_folder_in_session()` (`00_016_create_attachments_folder`) → create/reuse `"Attachments"` subfolder inside the created package folder (`attachments_folder_id`).
3. `authenticate()` → `_authenticate_otds_impl` → `authenticate_otds` → `_fetch_secure_request_token_impl`.
4. `_run_template_sync_in_session()` → create/sync Form Template inside the created folder.
5. `_run_template_sync_in_session()` + `_view_template()` (`03.2_view_template_full`) → create fields/sets and capture indexed `template_view`.
6. When `sql_table_name` is provided, `_publish_and_verify_in_session()` → create SQL schema (`SQLTableCreate=1`); otherwise skip (`storage_mode="blob_data"`, `main_table_name="BlobData"`).
7. When `sql_table_name` is provided, verify SQL schema (`SQLTableCreate=3`) and fetch live table/column definitions (`SQLTableCreate=4`).
8. `_create_webreport_view_in_session()` → create/reuse Custom Screen WebReport inside Template (`webreport_obj_id`).
9. `_create_form_in_session()` → create/reuse Form inside created folder (`form_obj_id`, passing `LL_SubmitMech="3"` in `BlobData` mode).
10. `_copy_node_in_session()` (`00_017`) → copy `OTCS_DASHBOARD_WEBR_ORIGINAL_ID` into created folder (`copied_webreport_id`).
11. `_upload_document_in_session()` (`00_018`) → upload `configuration.txt` (`type=144`) containing sanitized JSON (`parent_id`, `folder_id`, `attachments_folder_id`, `attachments_folder_name`, `attachments_folder`, `template_id`, `form_id`, `webreport_view_id`, `dashboard_id`, `tables`, and hierarchical `template_info` with fields/sets/types/indices and optional `label`s).
12. `_fetch_edit_form()` + `_submit_loaded_form_record()` → dynamically adapt against live `scsfb_form_master` (`root_id`, `folder_id`, `attachments_folder_id`, `template_id`, `form_id`, `custom_view_wrid`, `config_text_fileid`, `dashboard_wrid`, `main_template_tblname`, `is_active`, `created_by`, `created_on`) and submit record cleanly.

### Standalone Modular Orchestrator Helpers
- `TemplateOrchestrator.validate_node_names(...)`
- `TemplateOrchestrator.validate_table_name(...)`
- `TemplateOrchestrator.create_folder(...)`
- `TemplateOrchestrator.copy_node(...)`
- `TemplateOrchestrator.upload_document(...)`
- Sample payload: [`configs/param.template_form_v2.sample.json`](../configs/param.template_form_v2.sample.json)

