# Copyright 2026 Lusoris
# SPDX-License-Identifier: EUPL-1.2
"""The suite collects without the names Python lacks on Windows.

No CI job runs on Windows, so `os.killpg` in `tests/conftest.py` once stopped every test there
unnoticed. A child pytest drops those names before it loads a conftest and collects the suite.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
COLLECT_TIMEOUT_S = 120
# The names go after the installed plugins load and before the first conftest does, so only
# this repository's code meets the gap.
COLLECT = """
import os, signal, sys
import pytest

class WithoutPosix:
    @pytest.hookimpl(tryfirst=True)
    def pytest_load_initial_conftests(self):
        for module, names in (
            (os, ("killpg", "getpgrp", "getpgid", "getuid", "geteuid", "getgid", "setsid")),
            (signal, ("SIGKILL",)),
        ):
            for name in names:
                if hasattr(module, name):
                    delattr(module, name)

sys.exit(pytest.main(["--collect-only", "-q", "-p", "no:cacheprovider"], plugins=[WithoutPosix()]))
"""


def collect(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", COLLECT],
        cwd=root,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=COLLECT_TIMEOUT_S,
        check=False,
    )


def test_suite_collects_without_posix_names() -> None:
    done = collect(ROOT)
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    assert "test_kill_guard" in done.stdout


def plant(root: Path, text: str) -> None:
    """Write one test file with its own pytest.ini, so pytest never walks the shared temp directory."""
    (root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (root / "test_planted.py").write_text(text, encoding="utf-8")


@pytest.mark.parametrize("name", ["os.killpg", "os.getuid", "signal.SIGKILL"])
def test_planted_posix_name_at_import_is_reported(tmp_path: Path, name: str) -> None:
    plant(tmp_path, f"import os, signal\nVALUE = {name}\ndef test_it(): pass\n")
    done = collect(tmp_path)
    assert done.returncode == pytest.ExitCode.INTERRUPTED
    assert f"has no attribute '{name.split('.')[1]}'" in done.stdout


def test_boundary_posix_name_inside_a_function_collects(tmp_path: Path) -> None:
    plant(tmp_path, "import os\ndef test_it(): os.killpg(4242, 9)\n")
    done = collect(tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
