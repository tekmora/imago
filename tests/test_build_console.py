# Copyright 2026 Lusoris
"""A build machine that never reaches SSH leaves its serial console in the job log.

`packer/sources.pkr.hcl` writes the console to a file that survives Packer's cleanup, and
`release-build.yml` prints its end with `tools/ci/build_console.py` when the build failed.
The job log is public, so the tests plant credentials in a console and require that none of
them is printed, and that no guest line can act as a workflow command.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_regression_guards import build_steps, hcl_attribute, qemu_source, step_running, variable_default
from tools.ci import build_console

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "tools" / "ci" / "build_console.py"
KERNEL = "[    2.101010] EXT4-fs (vda1): mounted filesystem with ordered data mode"
BODY = "b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAAB"


def run(log: Path) -> str:
    result = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), str(log)], capture_output=True, encoding="utf-8", timeout=60, check=False
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def written(tmp_path: Path, text: str) -> Path:
    log = tmp_path / "base-generic-console.log"
    log.write_bytes(text.encode("utf-8"))
    return log


# --- the console is written, kept and shown ----------------------------------------------


def test_packer_writes_the_console_beside_the_directory_it_deletes() -> None:
    expected = '[["-serial", "file:${var.output_dir}/${var.flavor}-console.log"]]'
    assert hcl_attribute(qemu_source(), "qemuargs") == expected


def test_workflow_shows_the_console_only_after_a_failed_build() -> None:
    steps = build_steps()
    build_at, build = step_running(steps, "make build")
    show_at, show = step_running(steps, "build_console.py")
    assert show_at == build_at + 1
    assert show["if"] == f"failure() && steps.{build['id']}.outcome == 'failure'"
    assert show["env"] == {"FLAVOR": "${{ matrix.flavor }}"}
    path = f"packer/{variable_default('output_dir')}/${{FLAVOR}}-console.log"
    assert show["run"] == f'python3 -I tools/ci/build_console.py "{path}"'


# --- what is printed ---------------------------------------------------------------------


def test_kernel_lines_are_printed(tmp_path: Path) -> None:
    output = run(written(tmp_path, f"{KERNEL}\r\n\x1b[0;32m  OK  \x1b[0m Reached target network.target\r\n"))
    assert f"| {KERNEL}\n" in output
    assert "|   OK   Reached target network.target\n" in output
    assert "\x1b" not in output


@pytest.mark.parametrize(
    ("line", "secret"),
    [
        ("plain_text_passwd: build pass phrase", "pass phrase"),
        ('{"ssh_password": "hunter2"}', "hunter2"),
        ("PKR_VAR_ssh_password=hunter2", "hunter2"),
        ("api-key = hunter2", "hunter2"),
        ("GITHUB_TOKEN=ghx_short", "ghx_short"),
        ("Authorization: Basic YTpi", "YTpi"),
        ("sent bearer abc.def-ghi", "abc.def-ghi"),
        ("ubuntu:hunter2", "hunter2"),
        ("[   12.3] cloud-init[800]: ubuntu:hunter2", "hunter2"),
        ("+ echo ubuntu:hunter2 | chpasswd", "hunter2"),
        ("ubuntu:hunter2 trailing", "hunter2"),
        ("fetch https://user:hunter2@example.org/x", "hunter2"),
        ("Password for ubuntu: hunter2", "hunter2"),
        ("The password is: hunter2", "hunter2"),
        ("pwd=hunter2", "hunter2"),
        ("sshpass -p hunter2 ssh host", "hunter2"),
        ("sshpass -v -p hunter2 ssh host", "hunter2"),
        ("kubeadm join --token hunter2", "hunter2"),
        ("john.doe:hunter2", "hunter2"),
        ("https://user:pa/hunter2@example.org", "hunter2"),
        ("digest " + "0a1b2c3d" * 8, "0a1b2c3d"),
        ("DB_PASS: hunter2", "hunter2"),
        ("PASS=hunter2", "hunter2"),
        ("saw dGhpc0-lzQU5-vdGhlc-lNlY3-JldFR-va2Vu-MTIz", "va2Vu"),
        ("read /run/keys/aGVsbG8d29ybGQaGVsbG8d29ybGQaGVsbG8", "aGVsbG8"),
        ("key " + "aGVsbG8+d29ybGQ/" * 3, "aGVsbG8"),
        ("set hash $6$saltsalt$abcDEF./123:19000:0:", "saltsalt"),
        ("clone with ghp_" + "a1B2" * 9, "a1B2"),
        (f"ssh-ed25519 {BODY} root@imago", BODY),
        (f"-----BEGIN OPENSSH PRIVATE KEY-----\nshort\n{BODY}\n-----END OPENSSH PRIVATE KEY-----", "short"),
        ("-----BEGIN RSA PRIVATE KEY-----\nshort", "short"),
    ],
)
def test_credentials_are_removed(tmp_path: Path, line: str, secret: str) -> None:
    before = f"{KERNEL}\n"
    output = run(written(tmp_path, f"{before}{line}\n"))
    assert secret not in output
    assert build_console.MASK in output
    assert KERNEL in output


@pytest.mark.parametrize(
    "line",
    [
        "[  OK  ] Reached target basic.target - Basic System.",
        "[    1.2] pci 0000:00:01.0: [8086:7000] type 00 class 0x060100",
        "[    1.3] systemd[1]: Started ssh.service - OpenBSD Secure Shell server.",
        "[    1.4] cloud-init[800]: Get:1 https://archive.example.org/ubuntu resolute InRelease",
        "[    1.5] cloud-init[800]: fetch failed: https://archive.example.org/ubuntu",
        "[  123.4]  entry_SYSCALL_64_after_hwframe+0x76/0x7e",
        "[    0.0] BIOS-e820: [mem 0x0000000000000000-0x000000000009fbff]  System RAM",
        "[  123.4]  ? __x64_sys_finit_module+0x1f/0x30",
        "[  123.4]  asm_sysvec_apic_timer_interrupt+0x1a/0x20",
        "cloud-init[800]: Failed running /var/lib/cloud/instance/scripts/runcmd [1]",
        'File "/usr/lib/python3/dist-packages/cloudinit/sources/DataSourceNoCloud.py", line 120, in _get_data',
        "read /var/lib/NetworkManager/NetworkManager-intern.conf",
        "systemd[1]: Dependency failed for systemd-networkd-wait-online.service - Wait for Network.",
        "passwd: Authentication token manipulation error",
        "chpasswd: (user ubuntu) pam_chauthtok() failed, error:",
        "Failed to open /etc/passwd: No such file or directory",
        "sudo: root : TTY=console ; PWD=/root ; USER=root ; COMMAND=/usr/sbin/sshd",
        "Cloud-init v. 26.2 running 'modules:final' at Thu, 31 Dec 2026 20:11:01 +0000.",
    ],
)
def test_ordinary_boot_lines_stay_whole(tmp_path: Path, line: str) -> None:
    assert f"| {line}\n" in run(written(tmp_path, f"{line}\n"))


def test_a_long_wait_does_not_push_out_its_cause(tmp_path: Path) -> None:
    waiting = [f"\x1b[K[ \x1b[31m***\x1b[0m  ] Job x.service/start running ({n}s / no limit)\r" for n in range(1800)]
    output = run(written(tmp_path, f"{KERNEL}\n" + "\n".join(waiting) + "\n[  OK  ] Finished x.service.\n"))
    assert KERNEL in output
    assert "(1799s / no limit)" in output
    assert "(1798s / no limit)" not in output


def test_a_bare_carriage_return_ends_a_line(tmp_path: Path) -> None:
    assert f"| first\n| {KERNEL}\n" in run(written(tmp_path, f"first\r{KERNEL}\r"))


def test_only_the_tail_of_a_large_log_is_read(tmp_path: Path) -> None:
    log = tmp_path / "large.log"
    with log.open("wb") as handle:
        handle.write(b"first line\n")
        handle.truncate(8 * build_console.MAX_BYTES)
        handle.seek(0, 2)
        handle.write(f"\n{KERNEL}\n".encode())
    assert len(build_console.read_tail(log)) <= build_console.MAX_BYTES
    assert KERNEL in run(log)


@pytest.mark.parametrize("split", ["\x1b[1m", "\x1b(B", "\x1b]0;title\x07", "\x1bM", "\x00", "\x07"])
def test_control_characters_cannot_hide_a_credential(tmp_path: Path, split: str) -> None:
    assert "hunter2" not in run(written(tmp_path, f"pass{split}word: hunter2\n"))


GAP = " " * 200


@pytest.mark.parametrize(
    "secret",
    [
        f"password:{GAP}hunter2\n",
        f"-----BEGIN RSA PRIVATE KEY-----\n{GAP}\nhunter2\n-----END RSA PRIVATE KEY-----\n",
    ],
)
def test_a_credential_cut_by_the_tail_is_removed(tmp_path: Path, secret: str) -> None:
    # The tail starts 100 characters in: after the name of the value, before the value.
    end = f"\n{KERNEL}\n"
    text = secret + "x" * (build_console.MAX_BYTES + 100 - len(secret) - len(end)) + end
    output = run(written(tmp_path, text))
    assert "hunter2" not in output
    assert KERNEL in output


def test_an_open_terminal_title_hides_no_later_line(tmp_path: Path) -> None:
    assert KERNEL in run(written(tmp_path, f"\x1b]0;title\n{KERNEL}\n"))


def test_guest_lines_cannot_be_workflow_commands(tmp_path: Path) -> None:
    output = run(written(tmp_path, "::error::planted\n  ::add-mask::x\nboot ##[error]planted\n"))
    assert not [line for line in output.splitlines() if line.lstrip().startswith("::")]
    assert "##[" not in output


def test_output_is_bounded(tmp_path: Path) -> None:
    lines = [f"line {number} " + "x y " * 300 for number in range(3000)]
    output = run(written(tmp_path, "\n".join(lines) + "\n")).splitlines()
    printed = [line for line in output if line.startswith("| ")]
    assert len(printed) == build_console.MAX_LINES
    assert max(map(len, printed)) <= build_console.MAX_WIDTH + 2
    assert printed[-1].startswith("| line 2999 ")


@pytest.mark.parametrize(
    "unit",
    [
        "x",
        "token",
        "bearer ",
        "pwd ",
        "sshpass -p",
        "sshpass ",
        "--token ",
        "PWD=/",
        "/usr/",
        "pass ",
        "echo ",
        "a_",
        "://a:",
        "a-",
        " ",
        "\n",
        "\x1b[1",
        "$1$",
        "a:",
        "-----BEGIN ",
    ],
)
def test_repetitive_guest_text_is_filtered_in_linear_time(tmp_path: Path, unit: str) -> None:
    log = written(tmp_path, unit * (build_console.MAX_BYTES // len(unit)))
    command = [sys.executable, "-I", str(SCRIPT), str(log)]
    # Milliseconds when linear, minutes when quadratic.
    assert subprocess.run(command, capture_output=True, timeout=20, check=False).returncode == 0


def test_missing_and_empty_logs_are_named(tmp_path: Path) -> None:
    assert "no serial console log" in run(tmp_path / "absent.log")
    assert "log is empty" in run(written(tmp_path, ""))


def test_a_log_that_cannot_be_read_is_not_called_missing(tmp_path: Path) -> None:
    assert "cannot be read" in run(tmp_path)


def test_one_endless_line_is_not_called_an_empty_log(tmp_path: Path) -> None:
    output = run(written(tmp_path, "x" * (build_console.MAX_BYTES + 100) + "\n"))
    assert "longer than the part that is read" in output
