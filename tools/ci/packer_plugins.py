#!/usr/bin/env python3
# Copyright 2026 Lusoris
# SPDX-License-Identifier: EUPL-1.2
"""Install the Packer plugins pinned in versions.json from their pinned archives.

`packer init` looks a plugin up in the vendor's release index and falls back to the assets of
the forge release. On 2026-12-30 the index answered 502 while the QEMU plugin's releases held
no assets, so no build could start although the archive itself was available. This tool
downloads the archive the manifest names, checks its SHA-256 before opening it and the SHA-256
of the plugin binary inside it, and hands that binary to `packer plugins install --path`. A plugin that is already installed with the
pinned digest is left alone. `make init` runs it before `packer init`.

The manifest must pin exactly the plugins packer/versions.pkr.hcl requires, each with a digest
for linux/amd64, where the images are built. On another platform without a digest the tool says so and leaves the plugin to `packer init`.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import pathlib
import platform
import re
import subprocess
import sys
import tempfile
import typing
import zipfile
from collections.abc import Callable

ROOT = pathlib.Path(__file__).resolve().parents[2]
DOWNLOAD_TIMEOUT_SECONDS = 300
COMMAND_TIMEOUT_SECONDS = 120
MAX_BYTES = 256 * 1024 * 1024
BUILD_PLATFORM = "linux_amd64"
# These two values become a path below the plugin directory.
SOURCE = re.compile(r"github\.com/[a-z0-9][a-z0-9-]*/[a-z0-9][a-z0-9-]*")
VERSION = re.compile(r"\d+\.\d+\.\d+")
# The same pattern as in versions.schema.json.
ARCHIVE = re.compile(
    r"^https://([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}/[A-Za-z0-9._~/-]*(\{version\}[A-Za-z0-9._~/-]*)+\.zip$"
)
DIGEST = re.compile(r"[0-9a-f]{64}")
# The one form of packer/versions.pkr.hcl this tool accepts: comments only above the block, so none can hide a value.
REQUIREMENT = re.compile(r'\s*[a-z0-9_-]+ = \{\s*version\s*= "= ([0-9.]+)"\s*source\s*= "([a-z0-9./-]+)"\s*\}')
PACKER_CONFIG = re.compile(
    r'(?:#[^\n]*\n)*packer \{\s*required_version = "= [0-9.]+"\s*required_plugins \{'
    rf"((?:{REQUIREMENT.pattern})+)\s*\}}\s*\}}\s*"
)
MACHINES = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}


class PluginError(Exception):
    """A pinned plugin that cannot be downloaded, verified or installed."""


def current_platform() -> str:
    machine = platform.machine().lower()
    return f"{platform.system().lower()}_{MACHINES.get(machine, machine)}"


def plugin_dir() -> pathlib.Path:
    # The same precedence as pkg/builder/local.go.
    configured = os.environ.get("PACKER_PLUGIN_PATH")
    if not configured:
        return pathlib.Path.home() / ".config" / "packer" / "plugins"
    directory = pathlib.Path(configured)
    if not directory.is_absolute():
        # The Makefile runs packer inside packer/, where a relative path names another directory.
        raise PluginError(f"PACKER_PLUGIN_PATH must be an absolute path, got {configured!r}")
    return directory


def run(command: list[str], timeout: int, env: dict[str, str]) -> None:
    label = " ".join(command[:3])
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PluginError(f"{label}: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[:400]
        raise PluginError(f"{label} exited {result.returncode}: {detail}")


def download(url: str) -> bytes:
    """Fetch url with curl, which holds one time limit over connection, redirects and body."""
    command = ["curl", "-q", "--fail", "--silent", "--show-error", "--globoff", "--location"]
    command += ["--proto", "=https", "--proto-redir", "=https", "--max-redirs", "5"]
    command += ["--max-time", str(DOWNLOAD_TIMEOUT_SECONDS), url]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as curl:
        assert curl.stdout is not None
        # The size limit is held here: curl before 8.4.0 applies its own only to a length the server announces.
        body = curl.stdout.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            curl.kill()
            raise PluginError(f"{url}: larger than {MAX_BYTES} bytes")
        if curl.wait(COMMAND_TIMEOUT_SECONDS) != 0:
            raise PluginError(f"{url}: curl exited {curl.returncode}")
    return body


def check_digest(label: str, content: bytes, digest: str) -> None:
    actual = hashlib.sha256(content).hexdigest()
    if actual != digest:
        raise PluginError(f"{label}: want sha256 {digest}, got {actual}")


def fetch_pinned(plugin: dict[str, str], target: str, digest: str, fetch: Callable[[str], bytes]) -> tuple[str, bytes]:
    """Return the file name and content of the pinned binary; the archive is opened only after its own check."""
    url = plugin[f"archive_{target}"].replace("{version}", plugin["version"])
    archive = fetch(url)
    check_digest(url, archive, plugin[f"zip_sha256_{target}"])
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        members = [m for m in bundle.namelist() if m.startswith("packer-plugin-")]
        if len(members) != 1:
            raise PluginError(f"{url}: expected one plugin binary, found {len(members)}")
        content = bundle.read(members[0])
    check_digest(f"{url} {members[0]}", content, digest)
    return pathlib.PurePosixPath(members[0]).name, content


def installed_binary(directory: pathlib.Path, plugin: dict[str, str], target: str) -> pathlib.Path:
    name = plugin["source"].rsplit("/", 1)[1]
    folder = directory / plugin["source"]
    if folder.resolve() != directory.resolve() / plugin["source"]:
        raise PluginError(f"{folder}: a symbolic link leads out of the plugin directory")
    return folder / f"packer-plugin-{name}_v{plugin['version']}_x5.0_{target}"


def checksum_file(binary: pathlib.Path) -> pathlib.Path:
    return binary.with_name(f"{binary.name}_SHA256SUM")


def is_installed(binary: pathlib.Path, digest: str) -> bool:
    checksum = checksum_file(binary)
    if (
        binary.is_symlink()
        or checksum.is_symlink()
        or not binary.is_file()
        or not checksum.is_file()
        or not os.access(binary, os.X_OK)
    ):
        return False
    # pkg/builder/local.go refuses a link. Packer ignores a binary whose checksum file is absent or names another digest.
    recorded = checksum.read_text(encoding="utf-8", errors="replace").strip()
    return recorded == digest and hashlib.sha256(binary.read_bytes()).hexdigest() == digest


def install(packer: str, directory: pathlib.Path, source: str, name: str, content: bytes) -> None:
    # Without the variable Packer may pick another directory, such as an existing ~/.packer.d.
    env = {**os.environ, "PACKER_PLUGIN_PATH": str(directory)}
    with tempfile.TemporaryDirectory(prefix="imago-packer-plugin-") as scratch:
        binary = pathlib.Path(scratch) / name
        binary.write_bytes(content)
        binary.chmod(0o755)
        run([packer, "plugins", "install", "--force", "--path", str(binary), source], COMMAND_TIMEOUT_SECONDS, env)


def refuse_duplicate_keys(pairs: list[tuple[str, typing.Any]]) -> dict[str, typing.Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise PluginError(f"the manifest repeats a key: {[key for key, _ in pairs]}")
    return result


def check_pins(plugins: dict[str, dict[str, str]], packer_config: str) -> None:
    """Refuse pins that differ from the required plugins or cannot name a path in the plugin directory."""
    for plugin in plugins.values():
        if not SOURCE.fullmatch(plugin["source"]) or not VERSION.fullmatch(plugin["version"]):
            raise PluginError(f"invalid plugin source or version: {plugin['source']!r} {plugin['version']!r}")
    config = PACKER_CONFIG.fullmatch(packer_config)
    if config is None:
        raise PluginError("the Packer version file differs from the form this tool reads")
    pinned = sorted((plugin["version"], plugin["source"]) for plugin in plugins.values())
    required = sorted(REQUIREMENT.findall(config[1]))
    if pinned != required:
        raise PluginError(f"the manifest pins {pinned}, but Packer requires {required}")


def pinned_digest(plugin: dict[str, str], label: str, target: str) -> str | None:
    """Return the digest of the plugin binary, or None for a platform other than the build platform without any pin."""
    forms = {f"archive_{target}": ARCHIVE, f"zip_sha256_{target}": DIGEST, f"sha256_{target}": DIGEST}
    if target != BUILD_PLATFORM and not forms.keys() & plugin.keys():
        return None
    for field, form in forms.items():
        if not form.fullmatch(str(plugin.get(field))):
            raise PluginError(f"{label}: the manifest holds no valid {field}")
    return plugin[f"sha256_{target}"]


def ensure_plugins(
    plugins: dict[str, dict[str, str]], packer: str, directory: pathlib.Path, target: str, fetch: Callable[[str], bytes]
) -> None:
    for plugin in plugins.values():
        label = f"{plugin['source']} {plugin['version']}"
        digest = pinned_digest(plugin, label, target)
        installed = installed_binary(directory, plugin, target)
        if digest is None:
            print(f"{label}: no digest pinned for {target}; left to packer init")
        elif is_installed(installed, digest):
            print(f"{label}: already installed")
        else:
            name, content = fetch_pinned(plugin, target, digest, fetch)
            # Packer writes into existing files, through links and keeping their mode, so both go first.
            installed.unlink(missing_ok=True)
            checksum_file(installed).unlink(missing_ok=True)
            install(packer, directory, plugin["source"], name, content)
            if not is_installed(installed, digest):
                raise PluginError(f"{label}: packer did not install the pinned binary into {directory}")
            print(f"{label}: installed")


def main(argv: list[str] | None = None, fetch: Callable[[str], bytes] = download) -> int:
    parser = argparse.ArgumentParser(description="Install the Packer plugins pinned in versions.json.")
    parser.add_argument("--packer", default="packer")
    parser.add_argument("--manifest", type=pathlib.Path, default=ROOT / "versions.json")
    parser.add_argument("--packer-config", type=pathlib.Path, default=ROOT / "packer" / "versions.pkr.hcl")
    args = parser.parse_args(argv)
    try:
        text = args.manifest.read_text(encoding="utf-8")
        plugins = json.loads(text, object_pairs_hook=refuse_duplicate_keys)["build"]["packer_plugins"]
        check_pins(plugins, args.packer_config.read_text(encoding="utf-8"))
        ensure_plugins(plugins, args.packer, plugin_dir(), current_platform(), fetch)
    except (PluginError, OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
