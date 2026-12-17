"""Parsers for OTCS Form Template relational table Publish and Verify HTML responses."""

from __future__ import annotations

from dataclasses import dataclass

from otcs_form_gen.audit import audit_function, html_input_meta
from otcs_form_gen.client.exceptions import FormParseError, OtcsServerError
from otcs_form_gen.parsers.common import (
    extract_error_summary,
    extract_secure_request_token,
    find_form,
    parse_html,
)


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
