"""Shared lxml HTML parsing helpers, error extraction, and token discovery."""

from __future__ import annotations

import re
from lxml import html as lxml_html
from lxml.html import HtmlElement

from otcs_form_gen.client.exceptions import FormParseError, OtcsServerError


def parse_html(html_text: str) -> HtmlElement:
    """Parse an OTCS HTML document string cleanly using lxml.html."""
    if not html_text or not html_text.strip():
        raise FormParseError("Received empty HTML response from OTCS.")
    try:
        return lxml_html.fromstring(html_text)
    except Exception as exc:
        raise FormParseError(f"Failed to parse OTCS HTML response: {exc}") from exc


def find_form(doc: HtmlElement, form_name: str) -> HtmlElement | None:
    """Locate a <form> element by name (case-insensitive)."""
    target = form_name.lower()
    for form in doc.xpath("//form"):
        name = (form.get("name") or "").strip().lower()
        if name == target:
            return form
    return None


def extract_hidden_inputs(form: HtmlElement) -> dict[str, str]:
    """Extract all hidden <input> name->value pairs from a form."""
    result: dict[str, str] = {}
    for inp in form.xpath(".//input"):
        input_type = (inp.get("type") or "text").strip().lower()
        name = inp.get("name")
        if input_type == "hidden" and name:
            result[name] = inp.get("value") or ""
    return result


def extract_non_hidden_inputs(form: HtmlElement) -> dict[str, str]:
    """Extract text/checkbox default values from non-hidden <input> controls."""
    result: dict[str, str] = {}
    for inp in form.xpath(".//input"):
        name = inp.get("name")
        inp_type = (inp.get("type") or "text").strip().lower()
        if not name or inp_type in ("button", "submit", "reset", "hidden"):
            continue
        if inp_type == "checkbox":
            if "checked" in inp.attrib:
                result[name] = inp.get("value") or "on"
        else:
            result.setdefault(name, inp.get("value") or "")
    return result


def raise_if_otcs_error_page(doc: HtmlElement, *, step: str) -> None:
    """Raise OtcsServerError if doc renders an OTCS Error title or error banner."""
    title_els = doc.xpath("//title/text()")
    title = " ".join(t.strip() for t in title_els if t.strip()).lower()
    if title == "error" or "content server error" in title:
        raise OtcsServerError(
            "OTCS returned an error page: " + extract_error_summary(doc),
            step=step,
        )
    err_nodes = doc.xpath(
        "//*[contains(@class, 'cs-form-message-error') or @id='errMsg' or contains(@class, 'errorMessage')]"
    )
    for node in err_nodes:
        if " ".join(node.text_content().split()):
            raise OtcsServerError(
                "OTCS reported an error: " + extract_error_summary(doc),
                step=step,
            )


def extract_secure_request_token(
    doc: HtmlElement,
    *,
    preferred_forms: tuple[str, ...] = ("CreateAttrForm", "PainterForm", "BrowseViewFrm"),
) -> str | None:
    """Extract the latest secureRequestToken from OTCS HTML form inputs."""
    for form_name in preferred_forms:
        form = find_form(doc, form_name)
        if form is not None:
            for inp in form.xpath(".//input[@name='secureRequestToken']"):
                val = (inp.get("value") or "").strip()
                if val:
                    return val

    # Fallback: any form targeting cs.exe that carries a secureRequestToken input
    for form in doc.xpath("//form"):
        action = (form.get("action") or "").lower()
        if action and "cs.exe" not in action:
            continue
        for inp in form.xpath(".//input[@name='secureRequestToken']"):
            val = (inp.get("value") or "").strip()
            if val:
                return val

    # Final fallback: regex on hidden input in case form markup is malformed
    match = re.search(
        r'<input[^>]*name=["\']secureRequestToken["\'][^>]*value=["\']([^"\']+)["\']',
        lxml_html.tostring(doc, encoding="unicode"),
        re.IGNORECASE,
    )
    return match.group(1).strip() if match else None


def extract_error_summary(doc: HtmlElement) -> str:
    """Extract readable OTCS error message text when an expected form/data is missing."""
    title_els = doc.xpath("//title/text()")
    title = " ".join(t.strip() for t in title_els if t.strip())

    snippets: list[str] = []
    for xpath_expr in (
        "//*[contains(@class, 'errorMessage') or contains(@class, 'errorMsg') or contains(@class, 'errMsg') or contains(@class, 'cs-form-message-error')]",
        "//*[@id='errMsg' or (contains(@id, 'error') and not(contains(@id, 'nameErrorMsg')))]",
    ):
        for el in doc.xpath(xpath_expr):
            text = " ".join(el.text_content().split())
            if text and text not in snippets:
                snippets.append(text)

    if snippets:
        return f"title='{title}' | " + " ; ".join(snippets[:3])
    if title:
        return f"title='{title}'"
    return "No recognizable error container found in OTCS response."
