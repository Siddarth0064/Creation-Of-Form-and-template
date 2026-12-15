# Dynamic OTCS Form Template & Field Generator — Implementation Plan

## Goal
Build a modular, error-resilient Python project in `d:\Personals\Form_Template Generation V2` that reads all connection, template, field, and set definitions dynamically from a `param` JSON configuration—zero hardcoded IDs, paths, tokens, or cache values—and executes the exact OpenText Content Server (OTCS) API sequence demonstrated in your working Postman captures ([01_OTDS_Auth.html](file:///d:/Personals/Form_Template%20Generation%20V2/01_OTDS_Auth.html)–[06.3_Submitting_text_Field.html](file:///d:/Personals/Form_Template%20Generation%20V2/06.3_Submitting_text_Field.html)).

Phase 1 delivers full production support for **`text_field` (`AttrType=-1`)** and **`date_field` (`AttrType=301`)**, while building **Sets (`AttrType=-18`)** and a **pluggable field registry** into the core engine so future attribute types and sets plug in without touching existing logic.

---

## Verified API & Token Chaining Workflow

Every step extracts `secureRequestToken` (and `CacheID` / form hidden values) dynamically from the **immediately preceding API response**:

```mermaid
flowchart TD
    S1["1. OTDS Auth (01): POST /otdsws/rest/authentication/credentials -> otdsTicket"] --> S2["2. Secure Token (02): POST /otcs/cs.exe (func=ll.GetRequestToken) -> LLCookie + secureRequestToken"]
    S2 --> S3["3. Create Template (03): POST /otcs/cs.exe (objType=230, objAction=create2) using token from Step 2"]
    S3 --> S4["4. Read Child Info (04): GET /otcs/cs.exe?func=ll&objid={parent_folder_id}&objAction=browse -> DataStringToVariables -> template objId + VerNum + secureRequestToken"]
    S4 --> LOOP["For each Field / Set in param"]
    LOOP --> F1["x.1 Create Field (AttrCreate): POST CacheID=0, AttrType, AttrParentID, latest secureRequestToken -> Parse CreateAttrForm (CacheID + new secureRequestToken + options)"]
    F1 --> F2["x.2 Add Field (attrcreate2): POST CreateAttrForm hidden values + x.1 CacheID & token + param values -> Parse PainterForm (CacheID + new secureRequestToken + Set ID if Set)"]
    F2 --> F3["x.3 Submit Field (EditTemplate2): POST PainterForm control fields + x.2 CacheID & token -> BrowseViewFrm (new secureRequestToken for next field)"]
    F3 -->|"If Set (-18)"| CHILD["Recurse child fields with AttrParentID = discovered Set ID"]
    CHILD --> LOOP
    F3 -->|"Next field/set"| LOOP
    LOOP --> DONE["Final Verification & Execution Report"]
```

### Step-by-Step Dynamic Value Handoff
1. **Step 1 — OTDS Auth ([01_OTDS_Auth.html](file:///d:/Personals/Form_Template%20Generation%20V2/01_OTDS_Auth.html))**:
   - `POST {scheme}://{otds_domain}/otdsws/rest/authentication/credentials` with `userName` & `password` from `param.connection`.
   - Extracts `ticket` (`otdsTicket`) and validates `failureReason` is empty and `continuation` is `false`.
2. **Step 2 — Session Bootstrap & Secure Token ([02_Secure_token.html](file:///d:/Personals/Form_Template%20Generation%20V2/02_Secure_token.html))**:
   - `POST {scheme}://{otcs_domain}{cs_path}` with header `otdsticket: <ticket>` and form-data `func=ll.GetRequestToken`.
   - `httpx.Client` / `requests.Session` captures session cookies (`LLCookie`, `LLTZCookie`, etc.) automatically—no hardcoded `Cookie` string.
   - Extracts `token` (`secureRequestToken`) from JSON `{"ok": true, "token": "..."}`.
3. **Step 3 — Create Form Template ([03_Creation_Form.html](file:///d:/Personals/Form_Template%20Generation%20V2/03_Creation_Form.html))**:
   - Pre-checks `parent_folder_id` browse output first if configured (`on_exists`: `"error"` | `"skip"` | `"reuse"`).
   - Optionally pre-fetches `GET ?func=ll&objType=230&objAction=create&parentId={parent_folder_id}` when `ctt_path` or `template_type` is omitted in `param.template` so `CTT_Path`, `CTT_PathSaved`, `templatetype`, and defaults are discovered dynamically from OTCS rather than hardcoded.
   - `POST` `objType=230`, `objAction=create2`, `parentId={parent_folder_id}`, `name`, `comment`, `CTT_ID={parent_folder_id}`, `CTT_Path`, `CTT_PathSaved`, `nextURL=/otcs/cs.exe?func=ll&objid={parent_folder_id}&objAction=browse&sort=name&viewType=1`, and the latest `secureRequestToken`.
4. **Step 4 — Read Created Template ID ([04_Read_Created_Form.html](file:///d:/Personals/Form_Template%20Generation%20V2/04_Read_Created_Form.html#L1857))**:
   - `GET {scheme}://{otcs_domain}{cs_path}?func=ll&objid={parent_folder_id}&objAction=browse&sort=name&viewType=1`.
   - Parses `DataStringToVariables( '...' )` JSON → iterates `myRows` → matches `name == template.name` and `type == "230"` (`typeName == "Form Template"`) → extracts `dataId` (`objId`) and `versionNum` (`VerNum`).
   - Extracts the fresh `secureRequestToken` from `BrowseViewFrm` in the same HTML response (with automatic fallback to `func=ll.GetRequestToken` if absent).
5. **Step 5 — Per-Field / Per-Set 3-Step Loop (`x.1` → `x.2` → `x.3`)**:
   Executed identically for every field and set so each change is cleanly committed and works regardless of field count or order:
   - **`x.1` Create Attribute Form (`AttrCreate`, e.g., [05.1_creating_Date_field.html](file:///d:/Personals/Form_Template%20Generation%20V2/05.1_creating_Date_field.html), [06.1_creating_text_field.html](file:///d:/Personals/Form_Template%20Generation%20V2/06.1_creating_text_field.html))**:
     - `POST` `func=ll`, `objId={objId}`, `VerNum={versionNum}`, `objAction=AttrCreate`, `CacheID=0`, `AttrType={type_code}`, `AttrParentID={parent_id}` (`"1"` for root fields/sets; `<set_id>` for fields inside a set), `nextURL`, `readOnly=false`, and the **latest `secureRequestToken`** from Step 4 (or previous `x.3` response).
     - Parses `<form name="CreateAttrForm">` via `lxml.html`: extracts **all** server-returned hidden fields (`AttrParentId`, `CacheID`, `ReloadMode`, `nextURL`, **new `secureRequestToken`**), `<select>` options (`FormatStr`, `AttrMaxRows`, `AttrNumRows`, `AttrOrderSel`), and checkbox `value` attributes.
   - **`x.2` Add Attribute (`attrcreate2`, e.g., [05.2_adding_Date_field.html](file:///d:/Personals/Form_Template%20Generation%20V2/05.2_adding_Date_field.html), [06.2_adding_text_field.html](file:///d:/Personals/Form_Template%20Generation%20V2/06.2_adding_text_field.html))**:
     - Builds multipart `FormData` dynamically from `CreateAttrForm`'s hidden inputs (**using `x.1`'s `CacheID` and `secureRequestToken`**), setting `nextURL=/otcs/cs.exe?func=ll&objid={parent_folder_id}&objAction=browse&sort=name`, plus common & type-specific attributes from `param`.
     - Parses `<form name="PainterForm">` from the response: verifies the attribute was added, extracts the **new `secureRequestToken`** and `CacheID`, and extracts the control hidden fields (`func`, `objId`, `VerNum`, `objAction`, `CacheID`, `nextURL`, `readOnly`, `AttrID`, `AttrType`, `AttrParentID`, `AttrFieldName`, `AttrFieldIndex`, `secureRequestToken`).
     - If creating a **Set (`AttrType=-18`)**, discovers the newly created Set's `AttrParentID` dynamically from `PainterForm` (matching `goNewAttr(..., '<set_id>')` / `editAttrSubmit('<set_id>')` for the Set's name).
   - **`x.3` Submit Template (`EditTemplate2`, e.g., [05.3_Submitting_Date_Field.html](file:///d:/Personals/Form_Template%20Generation%20V2/05.3_Submitting_Date_Field.html), [06.3_Submitting_text_Field.html](file:///d:/Personals/Form_Template%20Generation%20V2/06.3_Submitting_text_Field.html))**:
     - `POST` the 13 `PainterForm` control fields (**using `x.2`'s `CacheID` and `secureRequestToken`**) with `objAction=EditTemplate2`.
     - Extracts the refreshed `secureRequestToken` from the resulting `BrowseViewFrm` HTML (with fallback to `ll.GetRequestToken` if needed) so the next field's `x.1` always has a valid, fresh token.
   - If the just-committed item was a **Set**, recursively runs `x.1` → `x.2` → `x.3` for each field in `set.fields` using `AttrParentID = <set_id>`.

---

## Critical Protocol Safeguards (Preventing Silent Errors)
1. **Unchecked Checkboxes Must Be Omitted**:
   - In HTML forms, checkboxes (`AttrFixedRows`=`"1"`, `TimeField`=`"1"`, `AttrShowInSearch`=`"on"`, `AttrRequired`=`"on"`, `AttrMultilingual`=`"on"`) are only included in `FormData` when `True`. In [05.2_adding_Date_field.html](file:///d:/Personals/Form_Template%20Generation%20V2/05.2_adding_Date_field.html#L27), sending `"TimeField": "0"` caused OTCS to enable time dropdowns (`_1_1_3_1_hour`, etc.). Our form serializer inspects each checkbox's `value` attribute in `CreateAttrForm` and omits the key completely when `False`.
2. **Date Format Normalization & Live Validation**:
   - Maps friendly patterns in [00_Sample_Param_Json.json](file:///d:/Personals/Form_Template%20Generation%20V2/00_Sample_Param_Json.json#L32) (e.g., `"yyyy/MM/dd"` → `"%Y/%m/%d"`) and validates against the live `<select name="FormatStr">` `<option>` values returned by `CreateAttrForm` ([05.1_creating_Date_field.html](file:///d:/Personals/Form_Template%20Generation%20V2/05.1_creating_Date_field.html#L1628)).
3. **Unclosed HTML Tags**:
   - OTCS omits closing `</OPTION>` tags in `<select>` elements; `lxml.html` handles this accurately without merging page footer text into `<option>` labels.
4. **Dynamic Ordering (`AttrOrderSel`)**:
   - By default, `CreateAttrForm` pre-selects the last existing attribute in `AttrOrderSel` so fields append in JSON order; if `order_after` is specified in `param`, it dynamically resolves the option value matching that field name.
5. **Pre-Flight Validation**:
   - All `param` entries, types, and row constraints (`num_rows <= max_rows`; if `fixed_rows`, `num_rows == max_rows`; `1 <= rows <= 50`) are validated via Pydantic **before** Step 3 creates the template, preventing orphan half-built templates.
6. **Automatic Session Recovery & HTML Diagnostics**:
   - Detects OTCS error banners or login redirects at every step, dumps optional debug HTML snapshots (`save_debug_html`), and supports retrying/re-authenticating cleanly on transient errors.

---

## Designed `param` Object Schema (`param.json`)

Standardized from [00_Sample_Param_Json.json](file:///d:/Personals/Form_Template%20Generation%20V2/00_Sample_Param_Json.json) with Pydantic alias/normalizer support so existing JSON keys (`otdsdomain`, top-level `length`, `yyyy/MM/dd`) continue working seamlessly:

```json
{
  "connection": {
    "otds_domain": "192.168.1.89:8080",
    "otcs_domain": "192.168.1.89",
    "scheme": "http",
    "cs_path": "/otcs/cs.exe",
    "username": "${OTCS_USER}",
    "password": "${OTCS_PASSWORD}",
    "verify_ssl": true,
    "timeout_seconds": 30
  },
  "template": {
    "name": "Sample_Generated_Template",
    "comment": "Generated from JSON input",
    "parent_folder_id": "11391",
    "ctt_path": null,
    "template_type": null,
    "on_exists": "error"
  },
  "fields": [
    {
      "type": "text_field",
      "name": "EmployeeName",
      "comment": "Full name",
      "required": true,
      "show_in_search": true,
      "fixed_rows": true,
      "max_rows": 1,
      "num_rows": 1,
      "order_after": null,
      "options": {
        "length": 64,
        "display_len": 32,
        "multilingual": false
      }
    },
    {
      "type": "date_field",
      "name": "JoiningDate",
      "comment": "",
      "required": true,
      "show_in_search": true,
      "options": {
        "format": "%Y/%m/%d",
        "time_field": false
      }
    }
  ],
  "sets": [],
  "execution": {
    "dry_run": false,
    "strict_types": true,
    "verify_after_commit": true,
    "retry_attempts": 3,
    "save_debug_html": false,
    "debug_dir": "logs/debug_html"
  }
}
```

---

## Extensible Field & Set Registry (Zero-Rewrite Growth)

All 16 OTCS attribute types observed in the `1M` Add Attribute menu ([05.2_adding_Date_field.html](file:///d:/Personals/Form_Template%20Generation%20V2/05.2_adding_Date_field.html#L1352-L1480)) are mapped in `registry_catalog.py`:

| `param` Type Key | OTCS Menu Label | `AttrType` Code | Phase 1 Status |
|---|---|---|---|
| `text_field` | `Text: Field` | `-1` | **Implemented** |
| `date_field` | `Date: Field` | `301` | **Implemented** |
| `set` | `Set` | `-18` | **Engine + Recursive Scaffolding Ready** |
| `date_popup` | `Date: Popup` | `13` | Registered Stub (Future) |
| `flag_checkbox` | `Flag: Checkbox` | `300` | Registered Stub (Future) |
| `integer_field` | `Integer: Field` | `2` | Registered Stub (Future) |
| `integer_popup` | `Integer: Popup` | `12` | Registered Stub (Future) |
| `real_field` | `Real: Field` | `-4` | Registered Stub (Future) |
| `real_popup` | `Real: Popup` | `20` | Registered Stub (Future) |
| `text_multiline` | `Text: MultiLine` | `11` | Registered Stub (Future) |
| `text_popup` | `Text: Popup` | `10` | Registered Stub (Future) |
| `user_field` | `User: Field` | `14` | Registered Stub (Future) |
| `ou_field` | `OU: Field` | `11480` | Registered Stub (Future) |
| `signer_field` | `Signer: Field` | `101` | Registered Stub (Future) |
| `text_table_key_lookup` | `Text: Table Key Lookup` | `10013` | Registered Stub (Future) |
| `text_adn_ce_lookup` | `Text: ADN CE Table Key Lookup` | `10137` | Registered Stub (Future) |

Adding any new type later requires only one small handler class decorated with `@FieldRegistry.register("<type>")` and its Pydantic options model—zero changes to auth, HTTP session, parsers, or orchestration.

---

## Proposed Project Layout

```text
d:\Personals\Form_Template Generation V2\
├── pyproject.toml
├── .env.example
├── configs/
│   └── param.sample.json
├── src/
│   └── otcs_form_gen/
│       ├── __init__.py
│       ├── cli.py                  # Click CLI: run, validate, dry-run, list-types
│       ├── config/
│       │   ├── models.py           # Pydantic schemas, env interpolation, normalization
│       │   └── loader.py           # JSON/dict loader & pre-flight validation
│       ├── client/
│       │   ├── exceptions.py       # Domain errors (AuthError, FormParseError, OtcsServerError...)
│       │   ├── auth.py             # Step 1 (OTDS) & Step 2 (GetRequestToken + LLCookie)
│       │   └── session.py          # Multipart FormData transport, token tracking, retries
│       ├── parsers/
│       │   ├── browse_parser.py    # Step 4 DataStringToVariables -> objId/VerNum + token
│       │   ├── attr_form_parser.py # x.1 CreateAttrForm hidden inputs, selects, checkboxes
│       │   └── painter_parser.py   # x.2 PainterForm control fields, token, Set AttrParentID
│       ├── fields/
│       │   ├── base.py             # BaseFieldHandler + FieldRegistry + common field builder
│       │   ├── text_field.py       # Text: Field (-1)
│       │   ├── date_field.py       # Date: Field (301)
│       │   ├── set_field.py        # Set (-18) + recursive child fields
│       │   └── registry_catalog.py # Full OTCS AttrType table & stub guards
│       └── engine/
│           └── orchestrator.py     # Steps 1-4 + per-field (x.1->x.2->x.3) loop + verification
└── tests/
    ├── test_models.py              # Param schema validation, aliases, env interpolation
    ├── test_parsers.py             # Real HTML captures (03..06.3) parsing tests
    ├── test_field_handlers.py      # Checkbox omission, Date FormatStr, Text length rules
    └── test_orchestrator_mocked.py # End-to-end 01->02->03->04->(x.1->x.2->x.3) replay test
```

---

## Open Decisions Before Building
1. **Handling [00_Sample_Param_Json.json](file:///d:/Personals/Form_Template%20Generation%20V2/00_Sample_Param_Json.json) Future Types**: It includes a `sets` entry with `integer_field` and `real_popup`. Should Phase 1 reject unimplemented types cleanly during pre-flight validation (and provide `configs/param.sample.json` with `text_field` + `date_field`), or do you also want `set` (`-18`) / `integer_field` (`2`) / `real_popup` (`20`) enabled now?
2. **Duplicate Template Policy (`on_exists`)**: When `template.name` already exists in `parent_folder_id`, should the default be `error`, `skip`, or `reuse` (add fields to existing template)?
3. **Existing Capture Files**: Keep `00_*`–`06.3_*` at the workspace root untouched, or organize copies into `tests/fixtures/` for the offline test suite?
