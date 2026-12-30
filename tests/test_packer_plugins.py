# Copyright 2026 Lusoris
# SPDX-License-Identifier: EUPL-1.2
"""Tests for tools/ci/packer_plugins.py with a planted archive and a stub packer."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import stat
import subprocess
import zipfile
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("packer_plugins", ROOT / "tools" / "ci" / "packer_plugins.py")
assert _spec is not None and _spec.loader is not None
packer_plugins = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(packer_plugins)

BINARY = b"planted plugin"
NAME = "packer-plugin-qemu_v9.8.7_x5.0_linux_amd64"
URL = "https://example.com/9.8.7/qemu_9.8.7.zip"

# Installs like packer: the binary under its source path with a checksum file beside it.
STUB = """#!/bin/sh
[ -n "$PACKER_PLUGIN_PATH" ] || exit 65
echo "$@" >> "$PACKER_PLUGIN_PATH/calls"
[ "$1 $2 $3 $4" = "plugins install --force --path" ] || exit 64
mkdir -p "$PACKER_PLUGIN_PATH/$6"
cp "$5" "$PACKER_PLUGIN_PATH/$6/"
sha256sum "$5" | cut -d" " -f1 | tr -d "\\n" > "$PACKER_PLUGIN_PATH/$6/$(basename "$5")_SHA256SUM"
"""

runs_packer = pytest.mark.skipif(os.name == "nt", reason="Windows starts no #! script, so a stub packer cannot run")


def archive(names: tuple[str, ...] = (NAME,), content: bytes = BINARY) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for name in ("LICENSE", *names):
            bundle.writestr(zipfile.ZipInfo(name), content)  # a fixed date keeps the digest stable
    return buffer.getvalue()


def required(name: str, version: str = "9.8.7") -> str:
    return f'{name} = {{\n  version = "= {version}"\n  source  = "github.com/hashicorp/{name}"\n}}\n'


def packer_config(*requirements: str) -> str:
    plugins = "".join(requirements)
    return f'# comment\npacker {{\nrequired_version = "= 1.2.3"\nrequired_plugins {{\n{plugins}}}\n}}\n'


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    plugins = tmp_path / "plugins"
    plugins.mkdir()
    monkeypatch.setenv("PACKER_PLUGIN_PATH", str(plugins))
    monkeypatch.setattr(packer_plugins, "current_platform", lambda: "linux_amd64")
    packer = tmp_path / "packer"
    packer.write_text(STUB, encoding="utf-8")
    packer.chmod(packer.stat().st_mode | stat.S_IXUSR)
    pin = {
        "source": "github.com/hashicorp/qemu",
        "archive_linux_amd64": "https://example.com/{version}/qemu_{version}.zip",
        "version": "9.8.7",
        "sha256_linux_amd64": hashlib.sha256(BINARY).hexdigest(),
        "zip_sha256_linux_amd64": hashlib.sha256(archive()).hexdigest(),
    }
    manifest = tmp_path / "versions.json"
    manifest.write_text(json.dumps({"build": {"packer_plugins": {"qemu": pin}}}), encoding="utf-8")
    config = tmp_path / "versions.pkr.hcl"
    config.write_text(packer_config(required("qemu")), encoding="utf-8")
    return ["--packer", str(packer), "--packer-config", str(config), "--manifest", str(manifest)], plugins


def refuse(url: str) -> bytes:
    raise AssertionError(f"unexpected download of {url}")


@runs_packer
def test_installs_the_pinned_archive_once(setup, capsys: pytest.CaptureFixture[str]) -> None:
    args, plugins = setup
    asked: list[str] = []

    def fetch(url: str) -> bytes:
        asked.append(url)
        return archive()

    code = packer_plugins.main(args, fetch=fetch)
    assert code == 0
    assert asked == [URL]
    assert (plugins / "github.com/hashicorp/qemu" / NAME).read_bytes() == BINARY
    assert packer_plugins.main(args, fetch=refuse) == 0
    assert "already installed" in capsys.readouterr().out


@runs_packer
def test_names_the_default_directory_to_packer(setup, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    args, _ = setup
    monkeypatch.delenv("PACKER_PLUGIN_PATH")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home" / ".config" / "packer" / "plugins").mkdir(parents=True)
    code = packer_plugins.main(args, fetch=lambda _: archive())
    assert code == 0
    installed = tmp_path / "home" / ".config" / "packer" / "plugins" / "github.com/hashicorp/qemu" / NAME
    assert installed.read_bytes() == BINARY


@pytest.mark.parametrize(
    ("configured", "arguments", "expected"),
    [
        (None, [], "/example/home/.config/packer/plugins"),
        ("", [], "/example/home/.config/packer/plugins"),
        ("/example/p", [], "/example/p"),
        ("/example/p$Z", [], "/example/p$Z"),
        (None, ["PACKER_PLUGIN_PATH="], "/example/home/.config/packer/plugins"),
        (None, ["PACKER_PLUGIN_PATH=/example/q"], "/example/q"),
    ],
)
def test_make_gives_every_packer_call_one_directory(
    configured: str | None, arguments: list[str], expected: str
) -> None:
    env = {k: v for k, v in os.environ.items() if k not in {"PACKER_PLUGIN_PATH", "MAKEFLAGS", "MAKEOVERRIDES"}}
    env["HOME"] = "/example/home"
    if configured is not None:
        env["PACKER_PLUGIN_PATH"] = configured
    command = [
        "make",
        "--no-print-directory",
        "--eval",
        "show-plugin-path:;@printenv PACKER_PLUGIN_PATH",
        "show-plugin-path",
    ]
    shown = subprocess.run(
        [*command, *arguments], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60, check=True
    )
    assert shown.stdout.strip() == expected


@runs_packer
def test_replaces_an_installed_binary_with_another_digest(setup) -> None:
    args, plugins = setup
    assert packer_plugins.main(args, fetch=lambda _: archive()) == 0
    installed = plugins / "github.com/hashicorp/qemu" / NAME
    installed.write_bytes(b"tampered")  # still executable, beside the pinned checksum
    assert packer_plugins.main(args, fetch=lambda _: archive()) == 0
    assert installed.read_bytes() == BINARY


def change_pin(args: list[str], field: str, value: str | None) -> None:
    manifest = Path(args[-1])
    pins = json.loads(manifest.read_text(encoding="utf-8"))
    pins["build"]["packer_plugins"]["qemu"][field] = value
    manifest.write_text(json.dumps(pins), encoding="utf-8")


def test_opens_no_archive_with_another_digest(
    setup, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    args, plugins = setup
    monkeypatch.setattr(packer_plugins.zipfile, "ZipFile", refuse)
    assert packer_plugins.main(args, fetch=lambda _: b"other archive") == 1
    assert f"{URL}: want sha256" in capsys.readouterr().err
    assert not (plugins / "calls").exists()


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (archive(content=b"tampered"), f"{NAME}: want sha256"),
        (archive(names=()), "expected one plugin binary, found 0"),
        (archive(names=(NAME, f"{NAME}_2")), "expected one plugin binary, found 2"),
        (b"no archive", "BadZipFile"),
    ],
)
def test_refuses_a_pinned_archive_without_the_pinned_binary(
    setup, body: bytes, message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    args, plugins = setup
    change_pin(args, "zip_sha256_linux_amd64", hashlib.sha256(body).hexdigest())
    assert packer_plugins.main(args, fetch=lambda _: body) == 1
    assert message in capsys.readouterr().err
    assert not (plugins / "calls").exists()


def test_refuses_a_repeated_manifest_key(setup, capsys: pytest.CaptureFixture[str]) -> None:
    args, _ = setup
    manifest = Path(args[-1])
    text = manifest.read_text(encoding="utf-8")
    manifest.write_text(text.replace('"version":', '"version": "9.8.7", "version":'), encoding="utf-8")
    assert packer_plugins.main(args, fetch=refuse) == 1
    assert "repeats a key" in capsys.readouterr().err


@runs_packer
def test_reports_a_failed_packer_install(setup, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args, _ = setup
    (tmp_path / "packer").write_text("#!/bin/sh\necho planted >&2\nexit 3\n", encoding="utf-8")
    assert packer_plugins.main(args, fetch=lambda _: archive()) == 1
    assert "exited 3: planted" in capsys.readouterr().err


def test_names_a_platform_without_a_pinned_digest(
    setup, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    args, _ = setup
    monkeypatch.setattr(packer_plugins, "current_platform", lambda: "darwin_arm64")
    assert packer_plugins.main(args, fetch=refuse) == 0
    assert "no digest pinned for darwin_arm64; left to packer init" in capsys.readouterr().out


def test_refuses_a_build_platform_without_a_digest(setup, capsys: pytest.CaptureFixture[str]) -> None:
    args, _ = setup
    manifest = Path(args[-1])
    pins = json.loads(manifest.read_text(encoding="utf-8"))
    del pins["build"]["packer_plugins"]["qemu"]["sha256_linux_amd64"]
    manifest.write_text(json.dumps(pins), encoding="utf-8")
    assert packer_plugins.main(args, fetch=refuse) == 1
    assert "holds no valid sha256_linux_amd64" in capsys.readouterr().err


@pytest.mark.parametrize(
    "config",
    [
        packer_config(required("proxmox")),
        packer_config(required("qemu"), required("proxmox")),
        packer_config(required("qemu"), required("qemu")),
        packer_config(required("qemu", version="9.8.6")),
    ],
)
def test_refuses_pins_other_than_the_required_plugins(setup, config: str, capsys: pytest.CaptureFixture[str]) -> None:
    args, _ = setup
    Path(args[3]).write_text(config, encoding="utf-8")
    assert packer_plugins.main(args, fetch=refuse) == 1
    assert "but Packer requires" in capsys.readouterr().err


@pytest.mark.parametrize(
    "config",
    [
        "",
        required("qemu"),
        packer_config(),
        packer_config(required("qemu")) * 2,
        packer_config(required("qemu"), 'docker = { source = "github.com/hashicorp/docker", version = "= 1.0.0" }\n'),
        packer_config(required("qemu").replace('8.7"', '8.6" # version = "= 9.8.7"')),
        packer_config("# ", required("qemu")),
        packer_config("/*\n", required("qemu"), "*/\n"),
    ],
)
def test_refuses_another_form_of_the_packer_version_file(
    setup, config: str, capsys: pytest.CaptureFixture[str]
) -> None:
    args, _ = setup
    Path(args[3]).write_text(config, encoding="utf-8")
    assert packer_plugins.main(args, fetch=refuse) == 1
    assert "differs from the form" in capsys.readouterr().err


@pytest.mark.parametrize("value", [None, "", "A" * 64])
@pytest.mark.parametrize("field", ["sha256_linux_amd64", "zip_sha256_linux_amd64", "archive_linux_amd64"])
@runs_packer
def test_refuses_an_invalid_pin_beside_an_installed_plugin(
    setup, field: str, value: str | None, capsys: pytest.CaptureFixture[str]
) -> None:
    args, _ = setup
    assert packer_plugins.main(args, fetch=lambda _: archive()) == 0
    change_pin(args, field, value)
    assert packer_plugins.main(args, fetch=refuse) == 1
    assert f"holds no valid {field}" in capsys.readouterr().err


@pytest.mark.parametrize("suffix", ["", "_SHA256SUM"])
@runs_packer
def test_replaces_a_linked_file_and_keeps_its_target(setup, tmp_path: Path, suffix: str) -> None:
    args, plugins = setup
    assert packer_plugins.main(args, fetch=lambda _: archive()) == 0
    installed = plugins / "github.com/hashicorp/qemu" / f"{NAME}{suffix}"
    target = installed.rename(tmp_path / "elsewhere")
    content = target.read_bytes()  # unchanged, so only the link itself can cause the replacement
    installed.symlink_to(target)
    assert packer_plugins.main(args, fetch=lambda _: archive()) == 0
    assert not installed.is_symlink()
    assert target.read_bytes() == content


@pytest.mark.skipif(os.name == "nt", reason="Windows creates a symlink only with an extra right")
def test_refuses_a_linked_plugin_folder(setup, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args, plugins = setup
    outside = tmp_path / "outside"
    (outside / "qemu").mkdir(parents=True)
    victim = outside / "qemu" / NAME
    victim.write_bytes(b"other file")
    (plugins / "github.com").mkdir()
    (plugins / "github.com/hashicorp").symlink_to(outside)
    assert packer_plugins.main(args, fetch=lambda _: archive()) == 1
    assert "leads out of the plugin directory" in capsys.readouterr().err
    assert victim.read_bytes() == b"other file"


@pytest.mark.parametrize(
    ("field", "value"),
    [("source", "/etc/qemu"), ("source", "github.com/../qemu"), ("version", "1/../../9.8.7"), ("version", "9.8.7\n")],
)
def test_refuses_a_pin_that_leaves_the_plugin_directory(
    setup, field: str, value: str, capsys: pytest.CaptureFixture[str]
) -> None:
    args, _ = setup
    change_pin(args, field, value)
    assert packer_plugins.main(args, fetch=refuse) == 1
    assert "invalid plugin source or version" in capsys.readouterr().err


@pytest.mark.parametrize(
    "address",
    [
        "http://example.com/{version}.zip",
        "https://:443/{version}.zip",
        "https://example..com/{version}.zip",
        "https://example.com:99999/{version}.zip",
        "https://example.com/plugin.zip",
        "https://example.com/plugin#{version}.zip",
        "https://example.com/[1-2]/{version}.zip",
        "https://example.com/\x00{version}.zip",
    ],
)
@runs_packer
def test_refuses_a_malformed_archive_address(setup, address: str) -> None:
    args, _ = setup
    assert packer_plugins.main(args, fetch=lambda _: archive()) == 0
    change_pin(args, "archive_linux_amd64", address)
    assert packer_plugins.main(args, fetch=refuse) == 1  # also beside an installed plugin
    schema = json.loads((ROOT / "versions.schema.json").read_text(encoding="utf-8"))
    manifest = json.loads((ROOT / "versions.json").read_text(encoding="utf-8"))
    manifest["build"]["packer_plugins"]["qemu"]["archive_linux_amd64"] = address
    with pytest.raises(jsonschema.ValidationError, match="does not match"):
        jsonschema.validate(manifest, schema)


def test_the_repository_pins_the_required_plugins() -> None:
    plugins = json.loads((ROOT / "versions.json").read_text(encoding="utf-8"))["build"]["packer_plugins"]
    packer_plugins.check_pins(plugins, (ROOT / "packer" / "versions.pkr.hcl").read_text(encoding="utf-8"))


@runs_packer
def test_a_failed_download_keeps_the_installed_binary(setup) -> None:
    args, plugins = setup
    assert packer_plugins.main(args, fetch=lambda _: archive()) == 0
    installed = plugins / "github.com/hashicorp/qemu" / NAME
    installed.write_bytes(b"tampered")
    assert packer_plugins.main(args, fetch=lambda _: b"<html>502</html>") == 1
    assert installed.read_bytes() == b"tampered"


def plant_curl(folder: Path, monkeypatch: pytest.MonkeyPatch, then: str) -> None:
    if os.name == "nt":
        pytest.skip("Windows starts no #! script, so a stub curl cannot run")
    stub = folder / "curl"
    stub.write_text(f'#!/bin/sh\necho "$@" > {folder}/args\n{then}\n', encoding="utf-8")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")


def test_download_limits_protocol_redirects_and_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plant_curl(tmp_path, monkeypatch, "printf body")
    assert packer_plugins.download(URL) == b"body"
    asked = (tmp_path / "args").read_text(encoding="utf-8")
    assert asked.startswith("-q --fail ")
    for option in ("--globoff", "--proto =https", "--proto-redir =https", "--max-redirs 5", "--max-time 300"):
        assert option in asked


def test_download_stops_a_body_over_the_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(packer_plugins, "MAX_BYTES", 4)
    plant_curl(tmp_path, monkeypatch, "printf body")
    assert packer_plugins.download(URL) == b"body"
    plant_curl(tmp_path, monkeypatch, "printf longer")
    with pytest.raises(packer_plugins.PluginError, match="larger than 4 bytes"):
        packer_plugins.download(URL)


def test_download_refuses_a_partial_body(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plant_curl(tmp_path, monkeypatch, "printf bo; exit 18")
    with pytest.raises(packer_plugins.PluginError, match="curl exited 18"):
        packer_plugins.download(URL)


def test_download_refuses_plain_http(capfd: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(packer_plugins.PluginError, match="curl exited 1$"):
        packer_plugins.download("http://127.0.0.1:9/plugin.zip")
    assert "rotocol" in capfd.readouterr().err


def test_make_init_installs_the_pins_before_packer_init() -> None:
    recipe = (ROOT / "Makefile").read_text(encoding="utf-8").split("\ninit:", 1)[1].split("\n\n", 1)[0]
    assert recipe.index("tools/ci/packer_plugins.py") < recipe.index("$(PACKER) init .")


def test_the_schema_and_the_installer_share_the_archive_pattern() -> None:
    schema = (ROOT / "versions.schema.json").read_text(encoding="utf-8")
    assert schema.count(json.dumps(packer_plugins.ARCHIVE.pattern)) == 2
