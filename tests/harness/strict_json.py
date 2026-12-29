# Copyright 2026 Lusoris
"""Strict JSON decoding helpers refusing duplicate object keys."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Build a dictionary from key-value pairs, refusing duplicate keys."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key in JSON: {key!r}")
        result[key] = value
    return result


def load_strict_json(path: Path) -> Any:
    """Load a UTF-8 JSON file while refusing duplicate object keys."""
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=reject_duplicate_keys)
