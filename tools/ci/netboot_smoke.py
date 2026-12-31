#!/usr/bin/env python3
# Copyright 2026 Lusoris
# SPDX-License-Identifier: EUPL-1.2
"""Boot a built netboot flavor over iPXE and fail unless integrity verification passes.

In a normal run, serves netboot assets (<flavor>-netboot.vmlinuz, <flavor>-netboot.initrd,
<flavor>-root.squashfs, <flavor>.ipxe) on loopback, boots diskless QEMU with iPXE, fetches
the root squashfs, checks sha256 integrity via imago-netroot, and validates that cloud-init
reaches the multi-user marker on the serial console.

In a negative run (--expect-mismatch), verifies that a wrong imago.root-sha256 digest
triggers an immediate 'imago-netroot: root sha256 mismatch' error and refuses to mount.

RAM allocation: 4096 MiB (4 GiB). Netboot operates completely diskless: the unpacked initrd,
the fetched root squashfs (1.4 GiB for base-generic, 2.0 GiB for docker-nvidia) and the writable
overlay share the RAM. The generated script passes kho=off, without which the kernel reserves
memory for kexec handover that the root download cannot use (issue #310). With it, the largest
flavor measured, docker-nvidia, booted at 2816 MiB and ran out of memory at 2560 MiB.

All networking uses 192.0.2.x (RFC 5737 TEST-NET-1 documentation range), never RFC 1918.

Usage:
  python3 -I tools/ci/netboot_smoke.py --assets ASSET_DIR --flavor FLAVOR [--accel tcg] [--timeout 1500] [--expect-mismatch]
"""

from __future__ import annotations

import argparse
import functools
import http.server
import pathlib
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time

try:
    from tools.ci.boot_smoke import (
        ACCELERATORS,
        LOG_TAIL_LINES,
        POLL_S,
        TOOL_TIMEOUT_S,
        BootError,
        marker_line,
        read_log,
        signal_group,
        stop,
        user_data,
        watch,
    )
except ImportError:
    # The workflow runs this file with python3 -I, which leaves the script's own directory
    # off sys.path; add only that directory of the checkout, so boot_smoke is the sibling file.
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    from boot_smoke import (  # type: ignore[no-redef]
        ACCELERATORS,
        LOG_TAIL_LINES,
        POLL_S,
        TOOL_TIMEOUT_S,
        BootError,
        marker_line,
        read_log,
        signal_group,
        stop,
        user_data,
        watch,
    )

MISMATCH_MARKER = "imago-netroot: root sha256 mismatch"
NETBOOT_RAM_MB = "4096"
NET_NETWORK = "192.0.2.0/24"
NET_HOST = "192.0.2.2"


class AssetServer:
    """Bounded-lifetime HTTP server serving netboot assets on loopback."""

    def __init__(self, directory: pathlib.Path) -> None:
        self.directory = directory
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(directory))
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def start(self) -> None:
        self.thread.start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def __enter__(self) -> AssetServer:
        self.start()
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def mismatch_line(log: str) -> str:
    """Return the root sha256 mismatch error line from the serial log, or an empty string."""
    for line in log.splitlines():
        if MISMATCH_MARKER in line:
            return line.strip()
    return ""


def inject_cmdline(ipxe_script: str, extra: str) -> str:
    """Append extra kernel command line options to the kernel line in an iPXE script."""
    lines = []
    for line in ipxe_script.splitlines():
        if line.startswith("kernel ") and extra not in line:
            lines.append(f"{line} {extra}")
        else:
            lines.append(line)
    return "\n".join(lines) + "\n"


def command(
    qemu: str,
    port: int,
    flavor: str,
    serial: pathlib.Path,
    accel: str,
) -> list[str]:
    """Build QEMU command for diskless iPXE network boot."""
    cpu = "host" if accel == "kvm" else "max"
    bootfile_url = f"http://{NET_HOST}:{port}/{flavor}.ipxe"
    netdev_arg = f"user,id=n0,net={NET_NETWORK},host={NET_HOST},bootfile={bootfile_url}"
    return [
        qemu,
        "-machine",
        f"pc,accel={accel}",
        "-cpu",
        cpu,
        "-smp",
        "2",
        "-m",
        NETBOOT_RAM_MB,
        "-display",
        "none",
        "-monitor",
        "none",
        "-no-reboot",
        "-serial",
        f"file:{serial}",
        "-netdev",
        netdev_arg,
        "-device",
        "virtio-net-pci,netdev=n0",
        "-boot",
        "n",
    ]


def kill_process_group(process: subprocess.Popen) -> None:
    """Kill the QEMU process group, then reap QEMU itself.

    QEMU starts with `start_new_session=True`, so its pid is its group id; the pid is passed
    to the guard directly. `os.getpgid()` is never asked: a pid that was already reused would
    name another process's group, and a mock pid would name group 1.
    """
    # Cleanup runs on every exit, so a failure here is reported, never raised over the result.
    try:
        signal_group(process.pid)
    except ProcessLookupError:
        pass  # The group already exited; nothing is left to signal.
    except OSError as error:
        print(f"::warning::could not signal QEMU group {process.pid}: {error}", file=sys.stderr)
    try:
        process.kill()
        process.wait(timeout=TOOL_TIMEOUT_S)
    except ProcessLookupError:
        pass  # QEMU already exited and was reaped.
    except (subprocess.TimeoutExpired, OSError) as error:
        print(f"::warning::QEMU pid {process.pid} not reaped: {error}", file=sys.stderr)


def watch_mismatch(process: subprocess.Popen, serial: pathlib.Path, nonce: str, timeout_s: float) -> str:
    """Poll serial log until the mismatch error appears, failing if multi-user marker is reached."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        log = read_log(serial)
        if marker_line(log, nonce):
            stop(process)
            raise BootError("image booted to multi-user marker despite wrong digest")
        found = mismatch_line(log)
        if found:
            stop(process)
            return found
        if process.poll() is not None:
            log = read_log(serial)
            if marker_line(log, nonce):
                raise BootError("image booted to multi-user marker despite wrong digest")
            found = mismatch_line(log)
            if found:
                return found
            raise BootError(f"QEMU exited {process.returncode} before mismatch line was printed")
        time.sleep(POLL_S)
    kill_process_group(process)
    raise BootError(f"no mismatch error line on serial console within {timeout_s:.0f} s")


def prepare_seed(serve_dir: pathlib.Path, nonce: str) -> None:
    """Write NoCloud metadata and userdata to be served over HTTP."""
    seed_dir = serve_dir / "seed"
    seed_dir.mkdir(parents=True, exist_ok=True)
    (seed_dir / "meta-data").write_text(
        f"instance-id: imago-smoke-{nonce}\nlocal-hostname: imago-smoke\n",
        encoding="utf-8",
    )
    (seed_dir / "user-data").write_text(user_data(nonce), encoding="utf-8")


def boot_script(original: str, seed_arg: str, *, expect_mismatch: bool) -> str:
    """Return the script this run serves: the seed added and, for a negative run, a wrong digest."""
    script = inject_cmdline(original, seed_arg)
    if not expect_mismatch:
        return script
    wrong, count = re.subn(r"imago\.root-sha256=[0-9a-f]{64}", "imago.root-sha256=" + "0" * 64, script)
    if count != 1 or wrong == script:
        raise BootError("the iPXE script carries no imago.root-sha256 digest to replace")
    return wrong


def stage(asset_dir: pathlib.Path, staging: pathlib.Path, flavor: str) -> str:
    """Link the three binary assets into the staging directory and return the script text.

    The run serves the staging directory, so the published script and the asset directory
    are never written, even when the run is killed.
    """
    script_path = asset_dir / f"{flavor}.ipxe"
    if not script_path.is_file():
        raise BootError(f"iPXE script {script_path} does not exist")
    for name in (f"{flavor}-netboot.vmlinuz", f"{flavor}-netboot.initrd", f"{flavor}-root.squashfs"):
        source = asset_dir / name
        if not source.is_file():
            raise BootError(f"netboot asset {source} does not exist")
        (staging / name).symlink_to(source.resolve())
    return script_path.read_text(encoding="utf-8")


def boot_and_watch(cmd: list[str], serial: pathlib.Path, nonce: str, timeout_s: float, expect_mismatch: bool) -> str:
    errors = serial.with_name("qemu.err")
    with errors.open("w", encoding="utf-8") as sink:
        process = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=sink,
            start_new_session=True,
        )
        try:
            if expect_mismatch:
                return watch_mismatch(process, serial, nonce, timeout_s)
            return watch(process, serial, nonce, timeout_s)
        except BootError:
            tail = (read_log(errors) + read_log(serial)).splitlines()[-LOG_TAIL_LINES:]
            print("\n".join(["--- QEMU and serial console tail ---", *tail, "---"]), file=sys.stderr)
            raise
        finally:
            kill_process_group(process)


def run_boot(
    asset_dir: pathlib.Path,
    flavor: str,
    accel: str,
    timeout_s: float,
    *,
    expect_mismatch: bool = False,
    qemu: str = "qemu-system-x86_64",
) -> str:
    if accel not in ACCELERATORS:
        raise BootError(f"unknown accelerator {accel}; known: {', '.join(ACCELERATORS)}")
    nonce = secrets.token_hex(8)
    with tempfile.TemporaryDirectory(prefix="imago-netboot-") as tmp:
        staging = pathlib.Path(tmp)
        original = stage(asset_dir, staging, flavor)
        with AssetServer(staging) as server:
            prepare_seed(staging, nonce)
            seed_arg = f"ds=nocloud;s=http://{NET_HOST}:{server.port}/seed/"
            script = boot_script(original, seed_arg, expect_mismatch=expect_mismatch)
            (staging / f"{flavor}.ipxe").write_text(script, encoding="utf-8")
            cmd = command(qemu, server.port, flavor, staging / "serial.log", accel)
            return boot_and_watch(cmd, staging / "serial.log", nonce, timeout_s, expect_mismatch)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--dir", "--assets", dest="dir", required=True, type=pathlib.Path, help="directory holding netboot assets"
    )
    parser.add_argument("--flavor", required=True, help="flavor name to netboot")
    parser.add_argument("--accel", default="tcg", help="QEMU accelerator: kvm or tcg")
    parser.add_argument("--timeout", type=float, default=1500, help="seconds until marker must appear")
    parser.add_argument("--expect-mismatch", action="store_true", help="verify rejection of wrong root digest")
    parser.add_argument("--qemu", default="qemu-system-x86_64")
    args = parser.parse_args(argv)

    try:
        line = run_boot(
            args.dir,
            args.flavor,
            args.accel,
            args.timeout,
            expect_mismatch=args.expect_mismatch,
            qemu=args.qemu,
        )
    except (BootError, OSError, subprocess.TimeoutExpired) as error:
        print(f"::error::netboot smoke test failed for {args.flavor}: {error}", file=sys.stderr)
        return 1
    print(f"netboot smoke test passed: {line}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
