"""Configuration loading and pre-flight validation helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from otcs_form_gen.config.models import ParamConfig


def load_param_file(
    path: str | Path,
    *,
    env_file: str | Path | None = None,
) -> ParamConfig:
    """Load and validate a param JSON file, loading .env variables first if available."""
    param_path = Path(path)
    if not param_path.is_file():
        raise FileNotFoundError(f"Param JSON file not found: {param_path}")

    if env_file is not None:
        env_path = Path(env_file)
        if not env_path.is_file():
            raise FileNotFoundError(f"Specified .env file not found: {env_path}")
        load_dotenv(dotenv_path=env_path, override=True)
    else:
        # Check cwd, param directory, and project parent directory without overriding shell env
        seen_env_paths: set[Path] = set()
        for candidate in (
            Path.cwd() / ".env",
            param_path.parent / ".env",
            param_path.parent.parent / ".env",
        ):
            resolved = candidate.resolve()
            if resolved not in seen_env_paths and resolved.is_file():
                seen_env_paths.add(resolved)
                load_dotenv(dotenv_path=resolved, override=False)

    raw_text = param_path.read_text(encoding="utf-8")
    raw_data = json.loads(raw_text)
    return load_param_dict(raw_data)


def load_param_dict(data: dict[str, Any]) -> ParamConfig:
    """Validate an in-memory param dictionary into a ParamConfig."""
    if not isinstance(data, dict):
        raise TypeError("Param configuration root must be a JSON object / dict.")
    return ParamConfig.model_validate(data)
