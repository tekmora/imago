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
BEGIN = "-----BEGIN RSA " + "PRIVATE KEY-----"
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
        ("PGPASS=hunter2", "hunter2"),
        ("WIFI_PSK=hunter2", "hunter2"),
        ("wifipsk=hunter2", "hunter2"),
        ("private key: hunter2", "hunter2"),
        ("passcode: hunter2", "hunter2"),
        ("client_key: hunter2", "hunter2"),
        ("encryption-key=hunter2", "hunter2"),
        ("signing key: hunter2", "hunter2"),
        ("MYSQL_PWD=hunter2", "hunter2"),
        ("+ export SSH_PWD=hunter2", "hunter2"),
        ("db_pwd: hunter2", "hunter2"),
        ("+ echo 'ubuntu:correct horse battery' | chpasswd", "horse"),
        ("+ echo -n ubuntu:hunter2 | chpasswd", "hunter2"),
        (r"+ printf '%s\n' ubuntu:hunter2", "hunter2"),
        (r"+ printf '%s:%s\n' ubuntu hunter2", "hunter2"),
        ("+ printf ubuntu:hunter2", "hunter2"),
        ("mysql --passwd hunter2 db", "hunter2"),
        ("login --secret hunter2", "hunter2"),
        ("+ chpasswd <<< 'ubuntu:correct horse'", "horse"),
        ("ubuntu:correct horse battery", "battery"),
        ("token.path: hunter2", "hunter2"),
        ('{"db.secret.path": "hunter2"}', "hunter2"),
        (r"{\"db.secret.path\": \"hunter2\"}", "hunter2"),
        ("token.path is: hunter2", "hunter2"),
        ("secrets.mount: Hunter2", "Hunter2"),
        ("passwords: running hunter2", "hunter2"),
        ("private_key: hunter2", "hunter2"),
        ("API key: hunter2", "hunter2"),
        ("kubeadm join --token 'correct horse' host", "horse"),
        ('mysql --password "correct horse" db', "horse"),
        ("sshpass -p 'correct horse' ssh host", "horse"),
        ("kubeadm join --token 'hunter2", "hunter2"),
        ("passwd.service: new password: hunter2", "hunter2"),
        ("cc_set_passwords.py[DEBUG]: password=hunter2", "hunter2"),
        ("[   12.3] ubuntu:hunter2", "hunter2"),
        ("DATA=/aGVsbG8d29ybGQaGVsbG8d29ybGQaGVsbG8", "aGVsbG8"),
        ("https://user:" + "abc.def-" * 40 + "hunter2@example.org", "hunter2"),
        ("https://user:12345@example.org", "12345"),
        ("https://user:123/hunter2@example.org", "hunter2"),
        ("https://user:123,hunter2@example.org", "hunter2"),
        ("https://jo@example.org:hunter2@proxy.example.org:3128", "hunter2"),
        ("https://" + "long-user." * 8 + ":hunter2@example.org", "hunter2"),
        ("PASS=hunter2", "hunter2"),
        ("SSHPASS=hunter2 sshpass -e ssh host", "hunter2"),
        ("rootpw: hunter2", "hunter2"),
        ('{"db_pass": "hunter2"}', "hunter2"),
        (r"{\"pass\": \"hunter2\"}", "hunter2"),
        ("+ printf ubuntu:hunter2 | chpasswd", "hunter2"),
        ("client secret: hunter2", "hunter2"),
        ("passphrase: hunter2", "hunter2"),
        ("accessKey: hunter2", "hunter2"),
        ("vault.token.path=hunter2", "hunter2"),
        ("key " + "abcdefghijklmnopqrst" * 2, "abcdefghijklmnopqrst"),
        ("saw dGhpc0-lzQU5-vdGhlc-lNlY3-JldFR-va2Vu-MTIz", "va2Vu"),
        ("read /run/keys/aGVsbG8d29ybGQaGVsbG8d29ybGQaGVsbG8", "aGVsbG8"),
        ("key " + "aGVsbG8+d29ybGQ/" * 3, "aGVsbG8"),
        ("set hash $6$saltsalt$abcDEF./123:19000:0:", "saltsalt"),
        ("clone with ghp_" + "a1B2" * 9, "a1B2"),
        (f"ssh-ed25519 {BODY} root@imago", BODY),
        (BEGIN.replace("RSA", "OPENSSH") + f"\nshort\n{BODY}\n-----END OPENSSH PRIVATE KEY-----", "short"),
        (f"{BEGIN}\nshort", "short"),
    ],
)
def test_credentials_are_removed(tmp_path: Path, line: str, secret: str) -> None:
    before = f"{KERNEL}\n"
    output = run(written(tmp_path, f"{before}{line}\n"))
    assert secret not in output
    assert build_console.MASK in output
    assert KERNEL in output


@pytest.mark.parametrize(
    "block",
    [
        "password: |\n  hunter2\n",
        "password: >-\n  correct\n\n  hunter2\n",
        "password:\n  hunter2\n",
        "password: correct\n  hunter2\n",
        "  - name: a\n    token: |\n      correct\n        hunter2\n",
        "[   12.3] cloud-init[800]: password: |\n[   12.3] cloud-init[800]:   hunter2\n",
        "cloud-init[800]: password: |\n  hunter2\n",
        "passwords:\n- correct\n- hunter2\n",
    ],
)
def test_an_indented_value_goes_with_its_name(tmp_path: Path, block: str) -> None:
    output = run(written(tmp_path, f"{block}[   13.0] Run /init as init process\n"))
    assert "hunter2" not in output
    assert "correct" not in output
    assert "| [   13.0] Run /init as init process\n" in output


def test_a_line_of_the_same_depth_as_a_name_stays(tmp_path: Path) -> None:
    output = run(written(tmp_path, "  password: x\n  shell: /bin/sh\nusers:\n  - default\n"))
    assert "|   shell: /bin/sh\n| users:\n|   - default\n" in output


@pytest.mark.parametrize("start", ["  ", "- ", "[   12.3] cloud-init[800]:   "])
def test_an_indented_value_cut_from_its_name_is_removed(tmp_path: Path, start: str) -> None:
    filler = f"{start}correct horse\n" * 20000
    output = run(written(tmp_path, f"password: |\n{filler}{start}hunter2\n{KERNEL}\n"))
    assert "hunter2" not in output
    assert f"| {KERNEL}\n" in output


def test_an_indented_value_cut_from_its_name_by_the_read_is_removed(tmp_path: Path) -> None:
    """The redrawn lines behind the value are dropped, so the second cut does not remove it."""
    redraw = "[ ***  ] Job x.service/start running (41s / no limit)\n"
    redraws = redraw * ((build_console.READ_BYTES - build_console.MAX_BYTES // 2) // len(redraw))
    filler = "  correct horse\n" * (build_console.MAX_BYTES // 14)
    output = run(written(tmp_path, f"password: |\n{filler}  hunter2\n{redraws}{KERNEL}\n"))
    assert "hunter2" not in output
    assert "correct horse" not in output
    assert f"| {KERNEL}\n" in output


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
        'File "/usr/lib/python3/dist-packages/cloudinit/config/cc_set_passwords.py", line 120, in handle: failed',
        "read /var/lib/NetworkManager/NetworkManager-intern.conf",
        "name=/var/lib/NetworkManager/NetworkManager-intern.conf",
        "Failed to load file:///var/lib/NetworkManager/NetworkManager-intern.conf",
        "dial tcp://registry.example.org:5000/v2/ refused, then http://registry.example.org:80",
        "systemd[1]: systemd-ask-password-console.service: Failed with result 'exit-code'.",
        "systemd[1]: passwd.mount: Failed with result 'exit-code'.",
        "systemd[1]: run-secrets.mount: Mount process exited, code=exited, status=32/n/a",
        r"systemd[1]: dev-disk-by\x2dlabel-secret\x2ddata.device: Job dev-x.device/start failed with result 'timeout'.",
        "systemd[1]: dev-mapper-token.swap: Swap process exited, code=exited, status=255/EXCEPTION",
        "systemd[1]: secrets.automount: Failed with result 'resources'.",
        "systemd[1]: user-password.slice: Consumed 1.2s CPU time.",
        "systemd[1]: session-token.scope: Deactivated successfully.",
        "systemd[1]: secret.socket: Failed with result 'resources'.",
        "systemd[1]: secret.path: Failed with result 'resources'.",
        "systemd[1]: secret.target: Job secret.target/start failed with result 'dependency'.",
        "Dependency failed for secret.service - Storage: Secrets.",
        "finish: modules-config/config-set_passwords: WARN: running config-set_passwords",
        "systemd[1]: token.timer: Failed to queue unit startup job: Unit not found.",
        "Job passwd.service/start running (41s / 5min): Loading",
        "start: modules-config/config-set_passwords: running config-set_passwords with frequency once",
        "systemd[1]: passwd.service: Main process exited, code=exited, status=1/FAILURE",
        "cloud-init[800]: cc_set_passwords.py[WARNING]: Failed to restart the SSH daemon",
        "finish: modules-config/config-set_passwords: FAIL: running config-set_passwords",
        "systemd[1]: Dependency failed for systemd-networkd-wait-online.service - Wait for Network.",
        "passwd: Authentication token manipulation error",
        "[    0.1] Spec Store Bypass: Mitigation: Speculative Store Bypass disabled via prctl",
        "proxy (http://proxy.example.org:3128), next",
        "connect to http://proxy.example.org:3128: Connection refused",
        '{"url":"http://example.org","error":"timeout"}',
        "connect to http://[2001:db8::1]:80/x failed",
        '{"url":"http://proxy.example.org:80","user":"a@example.org","error":"timeout"}',
        "chpasswd: (user ubuntu) pam_chauthtok() failed, error:",
        "Failed to open /etc/passwd: No such file or directory",
        "sudo: root : TTY=console ; PWD=/root ; USER=root ; COMMAND=/usr/sbin/sshd",
        "Cloud-init v. 26.2 running 'modules:final' at Thu, 31 Dec 2026 20:11:01 +0000.",
    ],
)
def test_ordinary_boot_lines_stay_whole(tmp_path: Path, line: str) -> None:
    assert f"| {line}\n" in run(written(tmp_path, f"{line}\n"))


@pytest.mark.parametrize(
    "state",
    [
        "Failed with result 'timeout'.",
        "Failed at step EXEC spawning /usr/bin/x: No such file or directory",
        "Failed to set up mount namespacing: No such file or directory",
        "Main process exited, code=exited, status=1/FAILURE",
        "Control process exited, code=exited, status=1/FAILURE",
        "Mount process exited, code=exited, status=32/n/a",
        "Swap process exited, code=exited, status=255/EXCEPTION",
        "Deactivated successfully.",
        "Consumed 1.2s CPU time.",
        "Scheduled restart job, restart counter is at 5.",
        "Start request repeated too quickly.",
        "State 'stop-sigterm' timed out. Killing.",
        "Killing process 812 (sshd) with signal SIGKILL.",
        "start operation timed out. Terminating.",
        "Mounting timed out. Terminating.",
        "Unmounting timed out. Terminating.",
        "Found left-over process 812 (sshd) in control group while starting unit.",
        "Watchdog timeout (limit 3min)!",
        "A process of this unit has been killed by the OOM killer.",
        "Job secret.service/start failed with result 'dependency'.",
    ],
)
def test_the_state_of_a_unit_named_like_a_credential_stays_readable(state: str) -> None:
    line = f"systemd[1]: secret.service: {state}"
    assert build_console.clean(line) == [line]


@pytest.mark.parametrize(
    "line",
    [
        "Job x.service/start running ({n}s / no limit)",
        "({n} of 1800) A start job is running for Disk ({n}s / no limit)",
        "Job x.service/start running ({n}s / 5min): Loading ({n}/1800)",
        "Job x.service/start running ({n}s /... the network to come up on all links",
    ],
)
def test_a_long_wait_does_not_push_out_its_cause(tmp_path: Path, line: str) -> None:
    waiting = [f"\x1b[K[ \x1b[31m***\x1b[0m  ] {line.format(n=n)}\r" for n in range(1800)]
    output = run(written(tmp_path, f"{KERNEL}\n" + "\n".join(waiting) + "\n[  OK  ] Finished x.service.\n"))
    assert KERNEL in output
    assert "Finished x.service." in output
    assert line.format(n=1799) in output
    assert output.count("[ ***  ]") == build_console.MAX_REDRAWS


def test_a_wait_until_the_ssh_timeout_does_not_push_out_its_cause(tmp_path: Path) -> None:
    # 15 minutes, three redraws a second, with the escape sequences of a real console.
    redraw = (
        "\x1bM\r\x1b[K[ \x1b[0;31m*\x1b[0;1;31m*\x1b[0m\x1b[0;31m*  \x1b[0m] "
        "Job systemd-networkd-wait-online.service/start running ({n}s / no limit)\r\r\n"
    )
    log = written(tmp_path, f"{KERNEL}\n" + "".join(redraw.format(n=n // 3) for n in range(15 * 60 * 3)))
    assert log.stat().st_size > build_console.MAX_BYTES
    output = run(log)
    assert KERNEL in output
    assert "(899s / no limit)" in output


def test_lines_between_redraws_are_kept(tmp_path: Path) -> None:
    lines = [f"[ ***  ] Job x ({n}s / no limit)\n{KERNEL} [ ***  ] {n}." for n in range(90)]
    output = run(written(tmp_path, "\n".join(lines) + "\n"))
    assert output.count(KERNEL) == 90
    assert output.count("| [ ***  ]") == build_console.MAX_REDRAWS


def test_ten_waiting_jobs_are_named(tmp_path: Path) -> None:
    jobs = [f"[ ***  ] ({n // 3 % 10 + 1} of 10) Job j{n // 3 % 10}.service/start running" for n in range(300)]
    output = run(written(tmp_path, "\n".join(jobs) + "\n"))
    assert all(output.count(f"Job j{n}.service") == 3 for n in range(10))


def test_a_shortened_unit_name_stays_readable(tmp_path: Path) -> None:
    line = "[FAILED] Failed to start \x1b[0;1;39msystemd-networkd-persistent-sto\u2026\x1b[0mEnable Persistent Storage."
    expected = "| [FAILED] Failed to start systemd-networkd-persistent-sto... Enable Persistent Storage.\n"
    assert expected in run(written(tmp_path, f"{line}\n"))


def test_a_bare_carriage_return_ends_a_line(tmp_path: Path) -> None:
    assert f"| first\n| {KERNEL}\n" in run(written(tmp_path, f"first\r{KERNEL}\r"))


def test_a_cut_log_without_line_feeds_keeps_its_end(tmp_path: Path) -> None:
    line = "systemd[1]: one more line\r"
    log = written(tmp_path, line * (build_console.READ_BYTES // len(line) + 9) + f"{KERNEL}\r")
    assert log.stat().st_size > build_console.READ_BYTES
    output = run(log)
    assert KERNEL in output
    assert output.count("one more line") == build_console.MAX_LINES - 1


def test_only_the_tail_of_a_large_log_is_read(tmp_path: Path) -> None:
    log = tmp_path / "large.log"
    with log.open("wb") as handle:
        handle.write(b"first line\n")
        handle.truncate(2 * build_console.READ_BYTES)
        handle.seek(0, 2)
        handle.write(f"\n{KERNEL}\n".encode())
    assert len(build_console.read_tail(log)) <= build_console.READ_BYTES
    assert KERNEL in run(log)


@pytest.mark.parametrize(
    "split", ["\x1b[1m", "\x1b(B", "\x1b]0;title\x07", "\x1bM", "\x00", "\x07", "\u200b", "\u202e", "\u3164"]
)
def test_control_characters_cannot_hide_a_credential(tmp_path: Path, split: str) -> None:
    assert "hunter2" not in run(written(tmp_path, f"pass{split}word: hunter2\n"))


GAP = " " * 200


def test_a_credential_cut_by_the_read_is_removed(tmp_path: Path) -> None:
    # Only redrawn lines follow, so the second, smaller cut does not apply.
    redraw = "[ ***  ] Job x\n"
    fill = redraw * (build_console.READ_BYTES // len(redraw))
    secret = f"password:{GAP}hunter2\n"
    pad = "y" * (build_console.READ_BYTES + 100 - len(secret) - len(fill) - 1 + len(redraw) * 20) + "\n"
    output = run(written(tmp_path, secret + pad + fill[len(redraw) * 20 :]))
    assert "hunter2" not in output
    assert "Job x" in output


@pytest.mark.parametrize(
    "secret",
    [
        f"password:{GAP}hunter2\n",
        f"{BEGIN}\n{GAP}\nhunter2\n-----END RSA PRIVATE KEY-----\n",
    ],
)
def test_a_credential_cut_by_the_tail_is_removed(tmp_path: Path, secret: str) -> None:
    # The tail starts 100 characters in: after the name of the value, before the value.
    end = f"\n{KERNEL}\n"
    text = secret + "x" * (build_console.MAX_BYTES + 100 - len(secret) - len(end)) + end
    output = run(written(tmp_path, text))
    assert "hunter2" not in output
    assert KERNEL in output


@pytest.mark.parametrize(
    "before", ["", "-----BEGIN CERTIFICATE-----\n", f"{BEGIN}\nx\n{BEGIN.replace('BEGIN', 'END')}\n"]
)
def test_a_key_without_its_first_line_is_removed(tmp_path: Path, before: str) -> None:
    output = run(written(tmp_path, f"{before}short\n{BEGIN.replace('BEGIN', 'END')}\n{KERNEL}\n"))
    assert "short" not in output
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
        "--token '",
        "token.service",
        "file:///usr",
        "://a:1/",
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
        "-----END ",
        "pwd",
        "Job a.b/",
        "token.service: Job ",
        "<<<",
        "echo -n ",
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


@pytest.mark.parametrize("text", ["\x00\x00", "\x1b[1m\x1b[0m", "\n\n"])
def test_a_log_without_readable_text_is_not_called_empty(tmp_path: Path, text: str) -> None:
    assert "holds no readable text" in run(written(tmp_path, text))


def test_a_log_that_cannot_be_read_is_not_called_missing(tmp_path: Path) -> None:
    assert "cannot be read" in run(tmp_path)


def test_one_endless_line_is_not_called_an_empty_log(tmp_path: Path) -> None:
    output = run(written(tmp_path, "x" * (build_console.MAX_BYTES + 100) + "\n"))
    assert "nothing is left behind the cut: one long line" in output
