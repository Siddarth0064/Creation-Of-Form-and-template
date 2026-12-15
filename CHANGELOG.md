# Changelog

All notable changes to this project will be documented in this file.

## [0.1.0] - 2026-12-16
### Added
- Dynamic OTDS (`01_OTDS_Auth`) and OTCS (`02_Secure_token`) session and `secureRequestToken` authentication flow.
- Dynamic Form Template (`objType=230`) creation (`03_Creation_Form`), `create` default auto-discovery, and folder browse `DataStringToVariables` ID resolution (`04_Read_Created_Form`).
- Per-field/per-set 3-step creation loop (`x.1 AttrCreate` → `x.2 attrcreate2` → `x.3 EditTemplate2`) with dynamic `CacheID` and latest-response `secureRequestToken` chaining.
- Extensible `FieldRegistry` plugin system with `text_field` (`AttrType=-1`), `date_field` (`AttrType=301`), `set` (`AttrType=-18`) scaffolding, and `OTCS_ATTR_TYPE_CATALOG` mapping all 16 OTCS attribute types.
- Pydantic `ParamConfig` validation with `${VAR}` env interpolation, shorthand/alias normalization, row constraint checks, and strict pre-flight type validation.
- Click CLI (`validate`, `run`, `list-types`, `--version`) and offline `unittest` suite using `httpx.MockTransport` and workspace HTML capture tests.
