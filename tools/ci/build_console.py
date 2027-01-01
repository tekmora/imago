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
import itertools
import os
import pathlib
import re
import sys

MAX_BYTES = 256 * 1024
MAX_LINES = 200
MAX_WIDTH = 400
MASK = "[removed]"

ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b\n]*(?:\x07|\x1b\\)?|[ -/]+[0-~]|[@-Z\\^_])")
CONTROL = re.compile(r"[^\t\n\x20-\x7e\xa0-\U0010ffff]")
# systemd redraws "[ ***  ] Job x/start running (41s / no limit)" twice a second while it waits.
WAITING = re.compile(r"\[[ *]{6}\] ")
KEY_BLOCK = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|\Z)", re.S
)
# The end of a key whose first line lies before the tail.
KEY_REST = re.compile(r"\A(?:(?!-----BEGIN ).)*?-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----", re.S)
# Each pattern keeps its first group, which names the value, and loses the rest. The guest
# chooses the text, so no pattern may scan a long line again from each of its characters.
CREDENTIALS = (
    # password: x, "api_token": "x", Password for root: x; to the end of the line, a passphrase has spaces.
    # The two messages are what passwd and chpasswd say when they fail.
    re.compile(r"(?im)((?:authorization|(?<!/etc/)passw(?:or)?d(?!: (?:Authentication token manipulation error|\(user ))|\b(?:\w{1,32}_)?pass(?=[ \t]*[:=])|\bpwd(?!=/[^;\n]{0,200} ; USER=)|passphrase|secret|token|api[_-]?key|private[_-]?key)[^\n:=]{0,128}[:=]).+$"),
    re.compile(r"(?i)(\bbearer\s+)\S+"),
    re.compile(r"(\bsshpass\b[^\n]{0,64}?[ \t]-p)[ \t]*\S+"),
    re.compile(r"(?i)(--(?:password|passwd|token|secret)[ \t]+)\S+"),
    # What chpasswd reads and cloud-init prints for a generated password: user:password, at the start
    # of a line, behind a log prefix or behind a traced echo. Elsewhere "name:text" is a message.
    re.compile(r"(?m)((?:^[ \t]*|: |\b(?:echo|printf) )[\"']?[a-z_][a-z0-9_.-]{0,64}:)(?!//)\S+"),
    re.compile(r"(://[^\s/:@]{0,64}:)\S{1,128}(?=@)"),
    # A crypt(3) hash.
    re.compile(r"()\$[0-9a-z]{1,8}\$[^\s:]+"),
)  # fmt: skip
# Key material, tokens and digests are long unbroken runs. So are paths and kernel symbols, which
# name the cause of a hang. A path starts at a directory of the root file system, and each of its
# names is judged alone. A symbol consists of short words in one case, with an optional capital;
# the kernel also prints ranges of addresses.
LONG = re.compile(
    r"(?P<path>(?<![\w+=])/(?:bin|boot|dev|etc|home|lib|mnt|opt|proc|root|run|sbin|snap|srv|sys|tmp|usr|var)"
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


def read_tail(log: pathlib.Path) -> str:
    """Return the last MAX_BYTES of the log, without the line the cut goes through."""
    with log.open("rb") as handle:
        size = handle.seek(0, os.SEEK_END)
        handle.seek(max(0, size - MAX_BYTES))
        tail = handle.read(MAX_BYTES)
    if size > MAX_BYTES:
        # The name that marks a value as a credential may lie before the cut.
        tail = tail.partition(b"\n")[2] or b"(the last line is longer than the part that is read)"
    return tail.decode("utf-8", errors="replace")


def clean(text: str) -> list[str]:
    """Return the last lines of a console without control characters and credentials."""
    text = ESCAPE.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    text = CONTROL.sub("", text)
    text = KEY_BLOCK.sub(MASK, KEY_REST.sub(MASK, text))
    for pattern in CREDENTIALS:
        text = pattern.sub(lambda match: match[1] + MASK, text)
    text = LONG.sub(mask_long, text)
    # The runner also acts on "##[command]" in the middle of a line.
    text = text.replace("##[", "## [")
    lines = [line[:MAX_WIDTH].rstrip() for line in text.split("\n") if line.strip()]
    # Of a run of redrawn lines only the last counts; a long hang would push out its own cause.
    pairs = itertools.zip_longest(lines, lines[1:], fillvalue="")
    kept = [line for line, after in pairs if not (WAITING.match(line) and WAITING.match(after))]
    return kept[-MAX_LINES:]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("log", type=pathlib.Path, help="serial console log of the build machine")
    args = parser.parse_args(argv)
    try:
        lines = clean(read_tail(args.log))
    except FileNotFoundError:
        print(f"no serial console log: {args.log}; the build stopped before QEMU started")
        return 0
    except OSError as error:
        print(f"the serial console log cannot be read: {error.strerror}: {args.log}")
        return 0
    if not lines:
        print(f"the serial console log is empty: {args.log}; the machine wrote nothing")
        return 0
    print(f"--- last {len(lines)} lines of the build machine's serial console ---")
    for line in lines:
        print(f"| {line}")
    print("---")
    return 0


if __name__ == "__main__":
    sys.exit(main())
