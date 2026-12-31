# Copyright 2026 Lusoris
"""Check the MCP manifests agents load when they open this repository."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFESTS = (REPO_ROOT / ".mcp.json", REPO_ROOT / ".agents" / "mcp_config.json")


SCRIPT_SUFFIXES = (".py", ".sh", ".js", ".mjs", ".cjs", ".ts")


def local_paths(server: dict) -> list[str]:
    """Return the command and arguments of a server that name a file of this repository."""
    command = server.get("command", "")
    paths = [command] if "/" in command else []
    paths += [arg for arg in server.get("args", []) if arg.startswith(("./", "../")) or arg.endswith(SCRIPT_SUFFIXES)]
    return paths


def missing_scripts(manifest: dict, root: Path) -> list[str]:
    """Name every `server: path` that does not exist below root."""
    return [
        f"{name}: {path}"
        for name, server in manifest["mcpServers"].items()
        for path in local_paths(server)
        if not (root / path).exists()
    ]


@pytest.mark.parametrize("path", MANIFESTS, ids=lambda path: path.name)
def test_every_server_can_be_started(path: Path) -> None:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    assert manifest["mcpServers"], "a manifest without servers should be deleted"
    for name, server in manifest["mcpServers"].items():
        assert ("command" in server) != ("serverUrl" in server), name
    assert missing_scripts(manifest, REPO_ROOT) == []


@pytest.mark.parametrize(
    ("server", "path"),
    [
        ({"command": "python", "args": ["scripts/gone.py"]}, "scripts/gone.py"),
        ({"command": "node", "args": ["gone.mjs"]}, "gone.mjs"),
        ({"command": "go", "args": ["run", "./cmd/gone"]}, "./cmd/gone"),
        ({"command": "./scripts/gone.sh"}, "./scripts/gone.sh"),
        ({"command": "scripts/gone"}, "scripts/gone"),
    ],
)
def test_a_deleted_script_is_named(server: dict, path: str, tmp_path: Path) -> None:
    assert missing_scripts({"mcpServers": {"gone": server}}, tmp_path) == [f"gone: {path}"]


@pytest.mark.parametrize(
    "server",
    [
        {"command": "python", "args": ["kept.py"]},
        {"command": "./kept.py"},
        {"command": "npx", "args": ["-y", "@scope/package@1.0.0"]},
        {"serverUrl": "http://127.0.0.1:1/mcp"},
    ],
)
def test_a_server_that_can_start_is_not_named(server: dict, tmp_path: Path) -> None:
    (tmp_path / "kept.py").touch()
    assert missing_scripts({"mcpServers": {"kept": server}}, tmp_path) == []
