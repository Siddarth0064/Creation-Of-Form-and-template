"""Parsers for OTCS Form Template relational table Publish and Verify HTML responses."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from typing import Any

from otcs_form_gen.audit import audit_function, html_input_meta
from otcs_form_gen.client.exceptions import FormParseError, OtcsServerError
from otcs_form_gen.parsers.common import (
    extract_error_summary,
    extract_secure_request_token,
    find_form,
    parse_html,
)

OTCS_SYSTEM_SQL_COLUMNS = frozenset(
    {
        "volumeid",
        "dataid",
        "versionnum",
        "seq",
        "subseq",
        "rowseqnum",
        "iterationnum",
    }
)

_CREATE_TABLE_RE = re.compile(
    r"^\s*create\s+table\s+([^\s(]+)\s*\((.*)\)\s*;?\s*$",
    re.IGNORECASE | re.DOTALL,
)
_CREATE_INDEX_RE = re.compile(
    r"^\s*create\s+(?:unique\s+)?index\s+([^\s]+)\s+on\s+([^\s(]+)\s*\(([^)]+)\)\s*;?\s*$",
    re.IGNORECASE | re.DOTALL,
)
_COL_DEFAULT_RE = re.compile(r"\bdefault\s+([^\s,]+)", re.IGNORECASE)
_NOT_NULL_RE = re.compile(r"\bnot\s+null\b", re.IGNORECASE)
_NULL_RE = re.compile(r"\bnull\b", re.IGNORECASE)


@dataclass(slots=True)
class PublishTableResponse:
    """Parsed outcome from CreateTable2 with SQLTableCreate=1 (00_01_Publish_template)."""

    published: bool
    status_heading: str
    message: str
    secure_request_token: str | None


@dataclass(slots=True)
class VerifyTableResponse:
    """Parsed outcome from CreateTable2 with SQLTableCreate=3 (00_02_Verify_template)."""

    verified: bool
    status_heading: str
    message: str
    secure_request_token: str | None


def _extract_table_status_cells(doc) -> tuple[str, str]:
    """Extract OTCS relational table status heading (td.important) and detail (td.explanatoryText)."""
    heading = ""
    message = ""
    for td in doc.xpath("//td[contains(@class, 'important')]"):
        text = " ".join(td.text_content().split())
        if text:
            heading = text
            break
    for td in doc.xpath("//td[contains(@class, 'explanatoryText')]"):
        text = " ".join(td.text_content().split())
        if text:
            message = text
            break
    return heading, message


def _has_server_error_banner(doc) -> bool:
    """Return True if OTCS rendered an explicit error page or cs-form-message-error block."""
    title_els = doc.xpath("//title/text()")
    title = " ".join(t.strip() for t in title_els if t.strip()).lower()
    if title == "error" or "content server error" in title:
        return True
    err_nodes = doc.xpath(
        "//*[contains(@class, 'cs-form-message-error') or @id='errMsg' or contains(@class, 'errorMessage')]"
    )
    for node in err_nodes:
        if " ".join(node.text_content().split()):
            return True
    return False


@audit_function(
    "Parser.parse_publish_table_response",
    params_extractor=html_input_meta,
    response_extractor=lambda res: {
        "published": res.published,
        "status_heading": res.status_heading,
        "message": res.message,
        "secure_request_token": res.secure_request_token,
    },
)
def parse_publish_table_response(html_text: str) -> PublishTableResponse:
    """Parse response HTML after POST CreateTable2 (SQLTableCreate=1)."""
    doc = parse_html(html_text)
    if _has_server_error_banner(doc):
        raise OtcsServerError(
            "OTCS returned an error while publishing template table: "
            + extract_error_summary(doc),
            step="publish_template",
        )

    heading, message = _extract_table_status_cells(doc)
    token = extract_secure_request_token(
        doc, preferred_forms=("BrowseViewFrm", "CreateTableForm")
    )
    browse_form = find_form(doc, "BrowseViewFrm")
    create_table_form = find_form(doc, "CreateTableForm")

    if heading and any(word in heading.lower() for word in ("error", "fail", "unable")):
        raise OtcsServerError(
            f"OTCS publish failed ({heading}): {message or extract_error_summary(doc)}",
            step="publish_template",
        )

    if browse_form is None and create_table_form is None and not heading:
        raise FormParseError(
            "Unexpected response from OTCS CreateTable2 publish: "
            + extract_error_summary(doc)
        )

    return PublishTableResponse(
        published=True,
        status_heading=heading or "Publish Completed",
        message=message,
        secure_request_token=token,
    )


@audit_function(
    "Parser.parse_verify_table_response",
    params_extractor=html_input_meta,
    response_extractor=lambda res: {
        "verified": res.verified,
        "status_heading": res.status_heading,
        "message": res.message,
        "secure_request_token": res.secure_request_token,
    },
)
def parse_verify_table_response(html_text: str) -> VerifyTableResponse:
    """Parse response HTML after POST CreateTable2 (SQLTableCreate=3)."""
    doc = parse_html(html_text)
    if _has_server_error_banner(doc):
        raise OtcsServerError(
            "OTCS returned an error while verifying template table: "
            + extract_error_summary(doc),
            step="verify_template_schema",
        )

    heading, message = _extract_table_status_cells(doc)
    create_table_form = find_form(doc, "CreateTableForm")
    token = extract_secure_request_token(
        doc, preferred_forms=("CreateTableForm", "BrowseViewFrm")
    )

    if not heading and create_table_form is None:
        raise FormParseError(
            "Expected Manage Relational Tables verification status not found in response: "
            + extract_error_summary(doc)
        )

    h_lower = heading.lower()
    m_lower = message.lower()
    negative = any(
        bad in h_lower or bad in m_lower
        for bad in ("not compatible", "does not exist", "failed", "error", "incompatible")
    )
    verified = (
        not negative
        and (
            "verify successful" in h_lower
            or "compatible with this template" in m_lower
        )
    )

    return VerifyTableResponse(
        verified=verified,
        status_heading=heading,
        message=message,
        secure_request_token=token,
    )


@dataclass(slots=True)
class SqlColumnDefinition:
    """Single SQL column extracted from OTCS CreateTable2 DDL preview (00_02_1)."""

    name: str
    sql_type: str
    nullable: bool = True
    default: str | None = None
    is_system_column: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Serialize column metadata into a plain dictionary."""
        return asdict(self)


@dataclass(slots=True)
class SqlTableDefinition:
    """Parsed relational SQL table, fields, indexes, and dynamic read queries."""

    table_name: str
    table_type: str  # "main" | "set"
    set_name: str | None = None
    fields: list[str] = field(default_factory=list)
    field_details: list[SqlColumnDefinition] = field(default_factory=list)
    system_columns: list[str] = field(default_factory=list)
    all_columns: list[SqlColumnDefinition] = field(default_factory=list)
    indexes: list[dict[str, Any]] = field(default_factory=list)
    select_query: str = ""
    select_fields_only_query: str = ""
    select_by_data_id_query: str = ""
    ddl_statement: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize parsed SQL table definition and generated queries cleanly."""
        return {
            "table_name": self.table_name,
            "table_type": self.table_type,
            "set_name": self.set_name,
            "fields": list(self.fields),
            "field_details": [c.to_dict() for c in self.field_details],
            "system_columns": list(self.system_columns),
            "all_columns": [c.to_dict() for c in self.all_columns],
            "indexes": list(self.indexes),
            "select_query": self.select_query,
            "select_fields_only_query": self.select_fields_only_query,
            "select_by_data_id_query": self.select_by_data_id_query,
            "ddl_statement": self.ddl_statement,
        }


@dataclass(slots=True)
class SqlOutputResponse:
    """Full parsed outcome from POST CreateTable2 (SQLTableCreate=4, 00_02_1)."""

    status_heading: str
    tables: list[SqlTableDefinition]
    combined_read_query: str
    raw_sql: str
    secure_request_token: str | None


def _unquote_sql_ident(ident: str) -> str:
    cleaned = ident.strip()
    if len(cleaned) >= 2 and (
        (cleaned[0] == '"' and cleaned[-1] == '"')
        or (cleaned[0] == "[" and cleaned[-1] == "]")
        or (cleaned[0] == "`" and cleaned[-1] == "`")
    ):
        return cleaned[1:-1]
    return cleaned


def _split_top_level_commas(body: str) -> list[str]:
    """Split SQL column definitions on commas outside parentheses."""
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in body:
        if ch == "(":
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
        elif ch == "," and depth == 0:
            segment = "".join(buf).strip()
            if segment:
                parts.append(segment)
            buf.clear()
            continue
        buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _parse_column_def(col_expr: str) -> SqlColumnDefinition | None:
    """Parse one SQL column line (e.g. 'EmployeeName VARCHAR(255) NULL')."""
    tokens = col_expr.strip().split()
    if len(tokens) < 2:
        return None
    if tokens[0].upper() in {"CONSTRAINT", "PRIMARY", "FOREIGN", "UNIQUE", "CHECK"}:
        return None
    col_name = _unquote_sql_ident(tokens[0])
    rest = col_expr.strip()[len(tokens[0]) :].strip()

    default_val: str | None = None
    m_def = _COL_DEFAULT_RE.search(rest)
    if m_def:
        default_val = m_def.group(1)
        rest_no_def = (rest[: m_def.start()] + " " + rest[m_def.end() :]).strip()
    else:
        rest_no_def = rest

    nullable = True
    if _NOT_NULL_RE.search(rest_no_def):
        nullable = False
        rest_no_def = _NOT_NULL_RE.sub("", rest_no_def).strip()
    elif _NULL_RE.search(rest_no_def):
        rest_no_def = _NULL_RE.sub("", rest_no_def).strip()

    sql_type = " ".join(rest_no_def.split())
    return SqlColumnDefinition(
        name=col_name,
        sql_type=sql_type,
        nullable=nullable,
        default=default_val,
        is_system_column=(col_name.lower() in OTCS_SYSTEM_SQL_COLUMNS),
    )


def _extract_sql_block_text(doc) -> str:
    """Extract formatted multiline SQL text from td.explanatoryText converting <br> to newlines."""
    for td in doc.xpath("//td[contains(@class, 'explanatoryText')]"):
        # Work on stringified element or replace <br> tags with newlines via text scan
        chunks: list[str] = []

        def _walk(node) -> None:
            if node.text:
                chunks.append(node.text)
            for child in node:
                tag = (child.tag or "").lower() if isinstance(child.tag, str) else ""
                if tag == "br":
                    chunks.append("\n")
                else:
                    _walk(child)
                if child.tail:
                    chunks.append(child.tail)

        _walk(td)
        rendered = "".join(chunks).replace("\r\n", "\n").strip()
        if rendered:
            return rendered
    return ""


def _split_ddl_statements(raw_sql: str) -> list[str]:
    """Split OTCS SQL preview blocks delimited by standalone '/' lines."""
    statements: list[str] = []
    current: list[str] = []
    for line in raw_sql.splitlines():
        if line.strip() == "/":
            stmt = "\n".join(current).strip()
            if stmt:
                statements.append(stmt)
            current.clear()
        else:
            current.append(line.rstrip())
    tail = "\n".join(current).strip()
    if tail:
        statements.append(tail)
    return statements


def _build_table_queries(
    table_name: str,
    *,
    fields: list[str],
    system_columns: list[str],
    is_set_table: bool,
) -> tuple[str, str, str]:
    """Build dynamic SQL SELECT statements for reading business fields & keyed OTCS rows."""
    order_cols = ["Seq", "SubSeq"] if is_set_table else ["Seq"]
    if "RowSeqNum" in system_columns:
        order_cols.append("RowSeqNum")
    order_clause = ", ".join(order_cols)

    # Core OTCS key columns + all business/template fields
    key_cols = [c for c in ("DataID", "VersionNum", "Seq", "SubSeq") if c in system_columns]
    cols_with_keys = [*key_cols, *fields]
    if not cols_with_keys:
        cols_with_keys = ["*"]

    col_expr = ", ".join(cols_with_keys)
    select_query = f"SELECT {col_expr} FROM {table_name} ORDER BY {order_clause};"
    fields_expr = ", ".join(fields) if fields else col_expr
    select_fields_only = f"SELECT {fields_expr} FROM {table_name};"
    select_by_data_id = (
        f"SELECT {col_expr} FROM {table_name} WHERE DataID = :data_id ORDER BY {order_clause};"
    )
    return select_query, select_fields_only, select_by_data_id


def _build_combined_join_query(tables: list[SqlTableDefinition]) -> str:
    """Build a single SQL SELECT reading the main table joined with all Set tables."""
    if not tables:
        return ""
    main_tbl = tables[0]
    if len(tables) == 1:
        return main_tbl.select_query

    select_parts: list[str] = [
        f"m.{c}"
        for c in (
            *[k for k in ("DataID", "VersionNum", "Seq") if k in main_tbl.system_columns],
            *main_tbl.fields,
        )
    ]
    join_clauses: list[str] = []
    for idx, set_tbl in enumerate(tables[1:], start=1):
        alias = f"s{idx}"
        if "SubSeq" in set_tbl.system_columns:
            select_parts.append(f"{alias}.SubSeq AS {set_tbl.set_name or set_tbl.table_name}_SubSeq")
        for col in set_tbl.fields:
            select_parts.append(f"{alias}.{col} AS {set_tbl.set_name or set_tbl.table_name}_{col}")
        join_clauses.append(
            f"LEFT JOIN {set_tbl.table_name} {alias} "
            f"ON {alias}.VolumeID = m.VolumeID "
            f"AND {alias}.DataID = m.DataID "
            f"AND {alias}.VersionNum = m.VersionNum "
            f"AND {alias}.Seq = m.Seq"
        )

    order_expr = "m.Seq" + (", s1.SubSeq" if "SubSeq" in tables[1].system_columns else "")
    return (
        f"SELECT {', '.join(select_parts)} "
        f"FROM {main_tbl.table_name} m "
        + " ".join(join_clauses)
        + f" ORDER BY {order_expr};"
    )


@audit_function(
    "Parser.parse_sql_output_response",
    params_extractor=html_input_meta,
    response_extractor=lambda res: {
        "status_heading": res.status_heading,
        "table_count": len(res.tables),
        "tables": [t.table_name for t in res.tables],
        "secure_request_token": res.secure_request_token,
    },
)
def parse_sql_output_response(
    html_text: str,
    *,
    sql_table_name: str | None = None,
) -> SqlOutputResponse:
    """Parse CreateTable2 SQL preview response (SQLTableCreate=4, 00_02_1) dynamically."""
    doc = parse_html(html_text)
    if _has_server_error_banner(doc):
        raise OtcsServerError(
            "OTCS returned an error while fetching template SQL schema: "
            + extract_error_summary(doc),
            step="get_template_sql",
        )

    heading, _ = _extract_table_status_cells(doc)
    raw_sql = _extract_sql_block_text(doc)
    token = extract_secure_request_token(
        doc, preferred_forms=("CreateTableForm", "BrowseViewFrm")
    )

    if heading and any(word in heading.lower() for word in ("error", "fail", "unable")):
        raise OtcsServerError(
            f"OTCS SQL preview failed ({heading}): {raw_sql or extract_error_summary(doc)}",
            step="get_template_sql",
        )

    if not raw_sql:
        raise FormParseError(
            "Expected SQL schema statements not found in CreateTable2 (SQLTableCreate=4) response: "
            + extract_error_summary(doc)
        )

    statements = _split_ddl_statements(raw_sql)
    tables_by_lower: dict[str, SqlTableDefinition] = {}
    ordered_tables: list[SqlTableDefinition] = []
    base_name = (sql_table_name or "").strip()

    for stmt in statements:
        m_tbl = _CREATE_TABLE_RE.match(stmt)
        if m_tbl:
            tbl_name = _unquote_sql_ident(m_tbl.group(1).split(".")[-1])
            col_defs: list[SqlColumnDefinition] = []
            for raw_col in _split_top_level_commas(m_tbl.group(2)):
                parsed_col = _parse_column_def(raw_col)
                if parsed_col is not None:
                    col_defs.append(parsed_col)

            sys_cols = [c.name for c in col_defs if c.is_system_column]
            user_cols = [c for c in col_defs if not c.is_system_column]
            user_field_names = [c.name for c in user_cols]

            has_subseq = any(c.lower() == "subseq" for c in sys_cols)
            is_set = bool(
                len(ordered_tables) > 0
                and (
                    has_subseq
                    or (base_name and tbl_name.lower() != base_name.lower())
                )
            )
            inferred_set_name: str | None = None
            if is_set:
                if base_name and tbl_name.lower().startswith(base_name.lower()):
                    inferred_set_name = tbl_name[len(base_name) :] or tbl_name
                else:
                    inferred_set_name = tbl_name

            sel_q, sel_fields_q, sel_by_id_q = _build_table_queries(
                tbl_name,
                fields=user_field_names,
                system_columns=sys_cols,
                is_set_table=is_set,
            )
            tbl_obj = SqlTableDefinition(
                table_name=tbl_name,
                table_type="set" if is_set else "main",
                set_name=inferred_set_name,
                fields=user_field_names,
                field_details=user_cols,
                system_columns=sys_cols,
                all_columns=col_defs,
                select_query=sel_q,
                select_fields_only_query=sel_fields_q,
                select_by_data_id_query=sel_by_id_q,
                ddl_statement=stmt,
            )
            ordered_tables.append(tbl_obj)
            tables_by_lower[tbl_name.lower()] = tbl_obj
            continue

        m_idx = _CREATE_INDEX_RE.match(stmt)
        if m_idx:
            idx_name = _unquote_sql_ident(m_idx.group(1))
            idx_tbl = _unquote_sql_ident(m_idx.group(2).split(".")[-1])
            idx_cols = [_unquote_sql_ident(c) for c in m_idx.group(3).split(",") if c.strip()]
            target_tbl = tables_by_lower.get(idx_tbl.lower())
            if target_tbl is not None:
                target_tbl.indexes.append({"index_name": idx_name, "columns": idx_cols})

    if not ordered_tables:
        raise FormParseError(
            "No SQL CREATE TABLE statements parsed from CreateTable2 response: "
            + raw_sql[:200]
        )

    return SqlOutputResponse(
        status_heading=heading,
        tables=ordered_tables,
        combined_read_query=_build_combined_join_query(ordered_tables),
        raw_sql=raw_sql,
        secure_request_token=token,
    )
