"""Command-line interface for dynamic OTCS Form Template & field creation."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import click

from otcs_form_gen import __version__
from otcs_form_gen.client.exceptions import OtcsFormGenError
from otcs_form_gen.config import load_param_file
from otcs_form_gen.engine import TemplateOrchestrator, pre_flight_validate
from otcs_form_gen.fields import OTCS_ATTR_TYPE_CATALOG, FieldRegistry


@click.group()
@click.version_option(__version__, prog_name="otcs-form-gen")
def main() -> None:
    """Dynamic OpenText Content Server (OTCS) Form Template & Field Generator."""


@main.command("validate")
@click.option(
    "--param",
    "param_path",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Path to the param JSON file.",
)
@click.option(
    "--env-file",
    required=False,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Optional .env file for ${VAR} credential interpolation.",
)
def validate_cmd(param_path: Path, env_file: Path | None) -> None:
    """Validate param JSON schema, environment variables, and field types offline."""
    try:
        cfg = load_param_file(param_path, env_file=env_file)
        types = pre_flight_validate(cfg)
    except (Exception, OtcsFormGenError) as exc:
        click.echo(f"VALIDATION FAILED: {exc}", err=True)
        sys.exit(1)

    summary = {
        "valid": True,
        "template": cfg.template.name,
        "parent_folder_id": cfg.template.parent_folder_id,
        "attribute_count": len(cfg.iter_root_items()),
        "types_used": types,
    }
    click.echo(json.dumps(summary, indent=2))


@main.command("run")
@click.option(
    "--param",
    "param_path",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Path to the param JSON file.",
)
@click.option(
    "--env-file",
    required=False,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Optional .env file for ${VAR} credential interpolation.",
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Authenticate and check target folder without creating or modifying templates.",
)
@click.option(
    "--debug-html",
    is_flag=True,
    default=False,
    help="Save HTML responses for every step into execution.debug_dir.",
)
@click.option(
    "--audit-log/--no-audit-log",
    default=None,
    help="Enable or disable GxP audit trail log file generation (defaults to execution.audit_log).",
)
@click.option(
    "--audit-dir",
    default=None,
    type=str,
    help="Override directory where the single per-run audit log file is saved.",
)
@click.option(
    "--on-exists",
    type=click.Choice(["reuse", "sync", "skip", "error"], case_sensitive=False),
    default=None,
    help="Override template.on_exists policy (default from param JSON, 'reuse' syncs new fields).",
)
def run_cmd(
    param_path: Path,
    env_file: Path | None,
    dry_run: bool,
    debug_html: bool,
    audit_log: bool | None,
    audit_dir: str | None,
    on_exists: str | None,
) -> None:
    """Execute dynamic Form Template, Field, and Set creation against OTCS."""
    try:
        cfg = load_param_file(param_path, env_file=env_file)
        if dry_run:
            cfg.execution.dry_run = True
        if debug_html:
            cfg.execution.save_debug_html = True
        if audit_log is not None:
            cfg.execution.audit_log = audit_log
        if audit_dir is not None:
            cfg.execution.audit_dir = audit_dir
        if on_exists is not None:
            normalized = "reuse" if on_exists.lower() == "sync" else on_exists.lower()
            cfg.template.on_exists = normalized  # type: ignore[assignment]
        result = TemplateOrchestrator().run(cfg)
    except (Exception, OtcsFormGenError) as exc:
        click.echo(f"EXECUTION FAILED: {exc}", err=True)
        sys.exit(1)

    click.echo(json.dumps(result.to_dict(), indent=2))


@main.command("list-types")
def list_types_cmd() -> None:
    """List active and planned OTCS Form Template attribute types."""
    rows = []
    for type_key, spec in OTCS_ATTR_TYPE_CATALOG.items():
        status = "ACTIVE" if FieldRegistry.is_supported(type_key) else "PLANNED"
        rows.append(
            {
                "type_key": type_key,
                "attr_type_code": spec.attr_type_code,
                "otcs_label": spec.otcs_label,
                "status": status,
            }
        )
    click.echo(json.dumps(rows, indent=2))


@main.command("serve")
@click.option("--host", default="127.0.0.1", show_default=True, help="Bind host address.")
@click.option("--port", default=8000, show_default=True, type=int, help="Bind TCP port.")
@click.option(
    "--env-file",
    required=False,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Optional .env file loaded before starting the API server.",
)
@click.option(
    "--reload",
    is_flag=True,
    default=False,
    help="Enable auto-reload for local development.",
)
def serve_cmd(host: str, port: int, env_file: Path | None, reload: bool) -> None:
    """Start the FastAPI HTTP server for Postman and REST clients."""
    from dotenv import load_dotenv
    import uvicorn

    if env_file is not None:
        load_dotenv(dotenv_path=env_file, override=True)
    else:
        load_dotenv(override=False)

    uvicorn.run("otcs_form_gen.api.app:app", host=host, port=port, reload=reload)


if __name__ == "__main__":
    main()
