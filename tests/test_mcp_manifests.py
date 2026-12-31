# Copyright 2026 Lusoris
"""Check the MCP manifests agents load when they open this repository."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFESTS = (REPO_ROOT / ".mcp.json", REPO_ROOT / ".agents" / "mcp_config.json")


def missing_scripts(manifest: dict, root: Path) -> list[str]:
    """Name every `server: path` whose script argument is not a file below root."""
    return [
        f"{name}: {arg}"
        for name, server in manifest["mcpServers"].items()
        for arg in server.get("args", [])
        if arg.endswith((".py", ".sh", ".js")) and not (root / arg).is_file()
    ]


@pytest.mark.parametrize("path", MANIFESTS, ids=lambda path: path.name)
def test_every_server_can_be_started(path: Path) -> None:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    assert manifest["mcpServers"], "a manifest without servers should be deleted"
    for name, server in manifest["mcpServers"].items():
        assert ("command" in server) != ("serverUrl" in server), name
    assert missing_scripts(manifest, REPO_ROOT) == []


def test_a_server_whose_script_was_deleted_is_named(tmp_path: Path) -> None:
    (tmp_path / "kept.py").touch()
    manifest = {
        "mcpServers": {
            "kept": {"command": "python", "args": ["kept.py"]},
            "gone": {"command": "python", "args": ["scripts/gone.py"]},
            "remote": {"serverUrl": "http://127.0.0.1:1/mcp"},
        }
    }
    assert missing_scripts(manifest, tmp_path) == ["gone: scripts/gone.py"]
