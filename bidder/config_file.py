"""Reads a YAML config and turns it into command-line flags, so it goes through the same parser and checks."""
from __future__ import annotations

from datetime import datetime

import yaml


def yaml_to_flags(path: str) -> list[str]:
    """`tariff: {grid_import_price: 0.3}` becomes `["--grid-import-price", "0.3"]`.

    Sections only group settings for readability; top-level settings work too. `null` keeps the default.
    """
    with open(path) as f:
        config = yaml.safe_load(f) or {}
    if not isinstance(config, dict):
        raise ValueError(f"{path}: expected a mapping of settings, got {type(config).__name__}")  # noqa: TRY004

    settings = {}
    for key, value in config.items():
        if isinstance(value, dict):
            settings.update(value)
        elif isinstance(value, list):
            raise ValueError(f"{path}: '{key}' must be a section or a single value, not a list")  # noqa: TRY004
        else:
            settings[key] = value

    flags = []
    for key, value in settings.items():
        if value is None:
            continue
        if isinstance(value, datetime):
            value = value.isoformat()  # YAML reads unquoted timestamps as datetimes
        flags += [f"--{key.replace('_', '-')}", str(value)]
    return flags
