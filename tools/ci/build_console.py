#!/usr/bin/env python3
# Copyright 2026 Lusoris
# SPDX-License-Identifier: EUPL-1.2
"""Print the end of a build machine's serial console, safe for a public job log.

packer/sources.pkr.hcl writes the console to <output_dir>/<flavor>-console.log, beside the
flavor's directory: Packer deletes that directory when a build fails. The release build runs
this tool only after a failed build, so a machine that never reached SSH leaves its reason.

At most MAX_LINES lines of MAX_WIDTH characters are printed. Values that look like a credential
are replaced, control characters are dropped, and every line gets a prefix so that no line the
guest wrote can act as a workflow command. A missing or empty log is reported, not an error:
the build has already failed.

Usage:
  python3 -I tools/ci/build_console.py packer/output-images/FLAVOR-console.log
"""

from __future__ import annotations

import argparse
import os
import pathlib
import re
import sys

# Redrawn lines fill 256 KiB in 13 minutes, so they are dropped from a larger part first.
READ_BYTES = 4 * 1024 * 1024
MAX_BYTES = 256 * 1024
MAX_LINES = 200
MAX_WIDTH = 400
# systemd shows each job it waits for three times in turn, so this covers ten jobs.
MAX_REDRAWS = 30
MASK = "[removed]"

ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b\n]*(?:\x07|\x1b\\)?|[ -/]+[0-~]|[@-Z\\^_])")
# Only printable ASCII stays: an invisible character could split the name of a credential.
CONTROL = re.compile(r"[^\t\n\x20-\x7e]")
# systemd redraws "[ ***  ] Job x/start running (41s / no limit)" up to three times a second while it waits.
WAITING = re.compile(r"\[[ *]{6}\] ")
KEY_BLOCK = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|\Z)", re.S
)
# An end without a beginning, once whole keys are gone: the first line lies before the tail.
KEY_REST = re.compile(r"\A.*-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----", re.S)
# The start of a line up to its text, behind what the kernel and a service put before it.
PREFIX = r"(?:\[[ \d.]{1,20}\] )?(?:[\w.-]{1,64}\[\d{1,10}\]: )?"
# A YAML list may stand as deep as its name, so its dash counts as one more step.
INDENT = re.compile(PREFIX + r"(?P<depth>[ \t]*(?:-(?=[ \t]))?)")
NESTED_REST = re.compile(r"\A(?:(?:" + PREFIX + r"(?:[ \t]|- )[^\n]*)?\n)+(?:" + PREFIX + r"(?:[ \t]|- )[^\n]*\Z)?")
VALUE = r"""(?:'[^'\n]*'|"[^"\n]*"|\S+)"""
# A unit, a Python file or a cloud-init stage with such a word in its name reports a state, no value.
# Only the known forms of these messages count: "token.path: x" can be a setting as well.
UNIT_STATE = (
    r"(?:Failed (?:with result '|at step |to )|(?:Main|Control|Mount|Swap) process exited, |Deactivated successfully"
    r"|Consumed \d|Scheduled restart job, |Start request repeated |State '[\w-]{1,32}' timed out|Killing process \d"
    r"|[Ss]tart operation timed out|(?:Unm|M)ounting timed out|Found left-over process \d|Watchdog timeout "
    r"|A process of this unit |Job [\w@.\\-]{1,128}/[a-z-]{1,32} failed )"
)
REPORTER = (
    r"(?![\w@.\\-]{0,64}(?:"
    r"\.(?:service|socket|device|mount|automount|swap|target|path|timer|slice|scope)"
    r"(?: - |/(?:start|stop|restart|reload|verify-active)\b|: " + UNIT_STATE + r")"
    r"|\.py(?:\[[A-Z]{1,16}\]: |\", line \d))"
    r"|s: (?:(?:SUCCESS|WARN|FAIL): |running (?:modules|config)-))"
)
# password: x, "api_token": "x", Password for root: x. The two messages are what passwd and chpasswd
# say when they fail. "Bypass:" is a kernel message.
NAMED = r"(?:authorization|(?<!/etc/)passw(?:or)?d(?!: (?:Authentication token manipulation error|\(user ))|(?<!by)(?:pass|pw)(?=[\\\"' \t]{0,8}[:=])|pwd(?!=/[^;\n]{0,200} ; USER=)|passphrase|passcode|psk|secret|token|(?:access|api|client|encryption|private|signing)[ _-]?key)" + REPORTER + r"[^\n:=]{0,128}[:=]"  # fmt: skip
NAMED_LINE = re.compile("(?i)" + NAMED)
# Each pattern keeps its first group, which names the value, and loses the rest. The guest
# chooses the text, so no pattern may scan a long line again from each of its characters.
CREDENTIALS = (
    # To the end of the line: a passphrase has spaces.
    re.compile("(?im)(" + NAMED + ").+$"),
    re.compile(r"(?i)(\bbearer\s+)\S+"),
    re.compile(r"(\bsshpass\b[^\n]{0,64}?[ \t]-p)[ \t]*" + VALUE),
    re.compile(r"(?i)(--(?:password|passwd|token|secret)[ \t]+)" + VALUE),
    # What chpasswd reads and cloud-init prints for a generated password: user:password, at the start
    # of a line, with or without a kernel timestamp, behind "program: " or behind a traced echo.
    # Elsewhere "name:text" is a message.
    # To the end of the line as well: this password may have spaces.
    re.compile(r"(?m)((?:^(?:\[[ \d.]{1,20}\] )?[ \t]*|: |\becho (?:-\w{1,8} ){0,3})[\"']?[a-z_][a-z0-9_.-]{0,64}:)(?!//)\S.*$"),
    # printf takes its values behind a format, in any number of arguments.
    re.compile(r"(?m)(\bprintf )\S.*$"),
    # user:password in an address. A port stays: digits, and no "@" before the next space or
    # double quote. An address in brackets has no user.
    re.compile(r"""(?m)(://(?!\[)[^\s/:"]{0,200}:)(?!\d{1,5}(?!\w)[^\s@"]{0,200}(?:[\s"]|$))\S+"""),
    # A crypt(3) hash.
    re.compile(r"()\$[0-9a-z]{1,8}\$[^\s:]+"),
)  # fmt: skip
# Key material, tokens and digests are long unbroken runs. So are paths and kernel symbols, which
# name the cause of a hang. A path starts at a directory of the root file system, and each of its
# names is judged alone. A symbol consists of short words in one case, with an optional capital;
# the kernel also prints ranges of addresses.
LONG = re.compile(
    r"(?P<path>(?<![\w+])(?:(?<=:)//)?/(?:bin|boot|dev|etc|home|lib|mnt|opt|proc|root|run|sbin|snap|srv|sys|tmp|usr|var)"
    r"(?:/[\w.+@%~-]+)+)|[A-Za-z0-9+/_-]{32,}={0,2}"
)
NAME = re.compile(r"[\w+-]{32,}")
WORD = re.compile(r"[A-Z]?[a-z0-9]{0,15}|[A-Z0-9]{1,16}|0x[0-9a-f]{1,16}")


def mask_run(match: re.Match[str]) -> str:
    """Keep a long run that consists of short words, mask any other."""
    return match[0] if all(map(WORD.fullmatch, re.split(r"[+/_-]", match[0]))) else MASK


def mask_long(match: re.Match[str]) -> str:
    """Judge a path name by name and any other run as a whole."""
    return NAME.sub(mask_run, match[0]) if match["path"] else mask_run(match)


def mask_nested(text: str) -> str:
    """Mask the lines below a named credential that are indented deeper: YAML puts long values there."""
    lines = text.split("\n")
    limit = None
    for number, line in enumerate(lines):
        if not line.strip():
            continue
        start = INDENT.match(line)
        depth = len(start["depth"])
        if limit is not None and depth > limit:
            lines[number] = start[0] + MASK
        else:
            limit = depth if NAMED_LINE.search(line) else None
    return "\n".join(lines)


def after_cut(text: str) -> str:
    """Drop the line a cut went through and its indented rest: the name of a credential may lie before it."""
    return (
        NESTED_REST.sub("", text.partition("\n")[2])
        or "(nothing is left behind the cut: one long line, or only indented lines)"
    )


def read_tail(log: pathlib.Path) -> str:
    """Return the last READ_BYTES of the log, without the line the cut goes through."""
    with log.open("rb") as handle:
        size = handle.seek(0, os.SEEK_END)
        handle.seek(max(0, size - READ_BYTES))
        tail = handle.read(READ_BYTES).decode("utf-8", errors="replace")
    tail = tail.replace("\r\n", "\n").replace("\r", "\n")
    return after_cut(tail) if size > READ_BYTES else tail


def last_redraws(text: str) -> str:
    """Drop all but the last MAX_REDRAWS redrawn lines: a long hang would push out its own cause."""
    lines = text.split("\n")
    redraws = [number for number, line in enumerate(lines) if WAITING.match(line)]
    dropped = set(redraws[:-MAX_REDRAWS])
    return "\n".join(line for number, line in enumerate(lines) if number not in dropped)


def clean(text: str) -> list[str]:
    """Return the last lines of a console without control characters and credentials."""
    text = ESCAPE.sub("", text)
    # systemd shortens a unit name with an ellipsis and puts the description right behind it.
    text = last_redraws(CONTROL.sub("", text.replace("\u2026", "... ")))
    if len(text) > MAX_BYTES:
        text = after_cut(text[-MAX_BYTES:])
    text = KEY_REST.sub(MASK, KEY_BLOCK.sub(MASK, text))
    text = mask_nested(text)
    for pattern in CREDENTIALS:
        text = pattern.sub(lambda match: match[1] + MASK, text)
    text = LONG.sub(mask_long, text)
    # The runner also acts on "##[command]" in the middle of a line.
    text = text.replace("##[", "## [")
    lines = [line[:MAX_WIDTH].rstrip() for line in text.split("\n") if line.strip()]
    return lines[-MAX_LINES:]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("log", type=pathlib.Path, help="serial console log of the build machine")
    args = parser.parse_args(argv)
    try:
        text = read_tail(args.log)
    except FileNotFoundError:
        print(f"no serial console log: {args.log}; the build stopped before QEMU started")
        return 0
    except OSError as error:
        print(f"the serial console log cannot be read: {error.strerror}: {args.log}")
        return 0
    if not text:
        print(f"the serial console log is empty: {args.log}; the machine wrote nothing")
        return 0
    lines = clean(text)
    if not lines:
        print(f"the serial console log holds no readable text: {args.log}")
        return 0
    print(f"--- last {len(lines)} lines of the build machine's serial console ---")
    for line in lines:
        print(f"| {line}")
    print("---")
    return 0


if __name__ == "__main__":
    sys.exit(main())
