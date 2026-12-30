# Copyright 2026 Lusoris
"""Verification of the required-checks wait clocks (ADR-0036).

tools/ci/wait_gate_checks.py polls the check runs of a commit. The tests feed it a
simulated forge and a simulated clock: a gate check that sits queued for 40 minutes and
then succeeds must pass, a gate check that never starts must fail at the 120-minute outer
bound, and a check that runs past its own 30-minute bound or ends in any conclusion other
than success must fail, except a skipped review of the two review bots (ADR-0041).
"""

from __future__ import annotations

import datetime
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "tools" / "ci" / "wait_gate_checks.py"
WORKFLOW = ROOT / ".github" / "workflows" / "required-aggregator.yml"
# The outer bound the order sets (ADR-0036); the script must end its wait there.
OUTER_MINUTES = 120

_spec = importlib.util.spec_from_file_location("wait_gate_checks", SCRIPT)
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)

START = datetime.datetime(2026, 10, 19, 3, 0, tzinfo=datetime.UTC)
KEEP = re.compile(r"^(?!Build Image \()")
OWN = "required-checks"


class SimClock:
    """A clock that moves only when the wait sleeps."""

    def __init__(self) -> None:
        self.elapsed = 0.0

    def monotonic(self) -> float:
        return self.elapsed

    def now(self) -> datetime.datetime:
        return START + datetime.timedelta(seconds=self.elapsed)

    def sleep(self, seconds: float) -> None:
        self.elapsed += seconds


def stamp(minutes: float) -> str:
    return (START + datetime.timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def check(
    name: str,
    clock: SimClock,
    queued: float,
    runs: float | None,
    *,
    conclusion: str = "success",
    run_id: int = 1,
    app_id: int | None = None,
):
    """One check run as the forge reports it at the clock's time.

    It is queued until minute `queued`, then runs for `runs` minutes (None = never ends).
    While queued, the forge already reports its creation time (minute 0) as `started_at`.
    """
    minute = clock.elapsed / 60
    if minute < queued:
        run: dict[str, object] = {
            "id": run_id,
            "name": name,
            "status": "queued",
            "conclusion": None,
            "started_at": stamp(0),
        }
    elif runs is None or minute < queued + runs:
        run = {"id": run_id, "name": name, "status": "in_progress", "conclusion": None, "started_at": stamp(queued)}
    else:
        run = {
            "id": run_id,
            "name": name,
            "status": "completed",
            "conclusion": conclusion,
            "started_at": stamp(queued),
        }
    if app_id is not None:
        run["app"] = {"id": app_id}
    return run


def run_wait(forge) -> tuple[int, float]:
    clock = SimClock()
    code = gate.wait(lambda: forge(clock), KEEP, OWN, clock)
    return code, clock.elapsed / 60


def test_gate_queued_40_minutes_then_green_passes():
    """Planted: the #182 shape, a gate check waiting for a runner past the old 30-min bound."""
    code, minutes = run_wait(lambda c: [check("Go Build & Unit Tests", c, 0, 3), check("Pytest", c, 40, 4)])
    assert code == 0
    assert 44 <= minutes < 46


def test_gate_never_started_fails_at_outer_bound():
    code, minutes = run_wait(lambda c: [check("Go Build & Unit Tests", c, 0, 3), check("Pytest", c, 10**6, 4)])
    assert code == 1
    assert OUTER_MINUTES - 1 <= minutes <= OUTER_MINUTES


def test_gate_running_past_its_own_bound_fails():
    code, minutes = run_wait(lambda c: [check("Pytest", c, 50, None)])
    assert code == 1
    assert 50 + gate.GATE_RUN_MINUTES <= minutes < 50 + gate.GATE_RUN_MINUTES + 1


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "skipped", "neutral", "timed_out"])
def test_gate_with_other_conclusion_fails(conclusion):
    code, _ = run_wait(lambda c: [check("Pytest", c, 0, 2, conclusion=conclusion)])
    assert code == 1


def test_conclusion_is_judged_only_when_every_check_completed():
    """Planted: the CodeQL check of code scanning reads non-success while other checks still run."""

    def forge(c):
        codeql = check("CodeQL", c, 0, 1, conclusion="neutral" if c.elapsed < 600 else "success")
        return [codeql, check("Pytest", c, 0, 12)]

    code, minutes = run_wait(forge)
    assert code == 0
    assert minutes >= 12


def test_failure_is_reported_once_every_check_completed():
    code, minutes = run_wait(lambda c: [check("Go", c, 0, 1, conclusion="failure"), check("Pytest", c, 0, 12)])
    assert code == 1
    assert minutes >= 12


def test_own_check_and_excluded_names_do_not_hold_the_wait():
    code, _ = run_wait(
        lambda c: [
            check("Pytest", c, 0, 2),
            check(OWN, c, 0, None),
            check("Build Image (base-generic)", c, 0, None),
        ]
    )
    assert code == 0


def test_newest_run_per_name_decides():
    code, _ = run_wait(
        lambda c: [check("Pytest", c, 0, 1, conclusion="cancelled", run_id=1), check("Pytest", c, 0, 2, run_id=2)]
    )
    assert code == 0


def test_no_gate_check_yet_waits_and_then_passes():
    code, minutes = run_wait(lambda c: [] if c.elapsed < 120 else [check("Pytest", c, 2, 1)])
    assert code == 0
    assert minutes >= 3


def test_repeated_read_errors_fail():
    def forge(_clock):
        raise TimeoutError("read timed out")

    code, minutes = run_wait(forge)
    assert code == 1
    assert minutes < 2


def test_poll_count_covers_the_outer_bound():
    assert gate.MAX_POLLS * gate.POLL_S >= gate.OUTER_MINUTES * 60


def test_job_bound_sits_just_above_the_outer_bound():
    """The job bound must not cut the wait short, nor leave a stuck wait running for long."""
    job = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["required-checks"]
    assert OUTER_MINUTES < job["timeout-minutes"] <= OUTER_MINUTES + 10


CODERABBIT = (347564, "CodeRabbit")
SOURCERY = (48477, "Sourcery review")
BOTS = [CODERABBIT, SOURCERY]


@pytest.mark.parametrize(("app_id", "bot_name"), BOTS)
def test_skipped_bot_review_passes_and_logs_skip(app_id: int, bot_name: str, capsys: pytest.CaptureFixture[str]):
    """Planted (ADR-0041): a skipped review from CodeRabbit or Sourcery passes and is named in the log."""
    code, _ = run_wait(
        lambda c: [
            check("Pytest", c, 0, 2, run_id=1),
            check(bot_name, c, 0, 1, conclusion="skipped", run_id=2, app_id=app_id),
        ]
    )
    assert code == 0
    assert f"pass: 1 gate checks succeeded; skipped: {bot_name}" in capsys.readouterr().out


def test_both_bots_skipped_passes_and_names_both(capsys: pytest.CaptureFixture[str]):
    code, _ = run_wait(
        lambda c: [
            check("Pytest", c, 0, 2, run_id=1),
            check("Sourcery review", c, 0, 1, conclusion="skipped", run_id=2, app_id=48477),
            check("CodeRabbit", c, 0, 1, conclusion="skipped", run_id=3, app_id=347564),
        ]
    )
    assert code == 0
    assert "pass: 1 gate checks succeeded; skipped: CodeRabbit, Sourcery review" in capsys.readouterr().out


@pytest.mark.parametrize(("app_id", "bot_name"), BOTS)
def test_succeeded_bot_review_passes(app_id: int, bot_name: str, capsys: pytest.CaptureFixture[str]):
    code, _ = run_wait(
        lambda c: [
            check("Pytest", c, 0, 2, run_id=1),
            check(bot_name, c, 0, 1, conclusion="success", run_id=2, app_id=app_id),
        ]
    )
    assert code == 0
    assert "pass: 1 gate checks succeeded\n" in capsys.readouterr().out


@pytest.mark.parametrize(("app_id", "bot_name"), BOTS)
@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "neutral", "timed_out", "action_required", "stale"])
def test_bot_other_conclusion_fails(app_id: int, bot_name: str, conclusion: str):
    """Planted: every non-success conclusion of each bot other than skipped still blocks."""
    code, _ = run_wait(
        lambda c: [
            check("Pytest", c, 0, 2, run_id=1),
            check(bot_name, c, 0, 1, conclusion=conclusion, run_id=2, app_id=app_id),
        ]
    )
    assert code == 1


@pytest.mark.parametrize(
    ("name", "app_field"),
    [
        ("Pytest", None),
        ("Pytest", {"id": 15368}),
        ("CodeRabbit", {"id": 15368}),
        ("CodeRabbit", {"id": 48477}),
        ("Sourcery review", {"id": 15368}),
        ("Sourcery review", {"id": 347564}),
        ("Pytest", {"id": 347564}),
        ("CodeRabbit review", {"id": 347564}),
        ("Pytest", {"id": 48477}),
        ("Sourcery", {"id": 48477}),
        ("CodeRabbit", None),
        ("Sourcery review", None),
        ("CodeRabbit", {"id": "347564"}),
        ("Sourcery review", {"id": 48477.0}),
    ],
    ids=[
        "other-check-app-null",
        "other-check-actions-app",
        "coderabbit-name-wrong-app",
        "coderabbit-name-sourcery-app",
        "sourcery-name-wrong-app",
        "sourcery-name-coderabbit-app",
        "coderabbit-app-other-name",
        "coderabbit-app-near-name",
        "sourcery-app-other-name",
        "sourcery-app-near-name",
        "coderabbit-app-null",
        "sourcery-app-null",
        "coderabbit-app-id-text",
        "sourcery-app-id-float",
    ],
)
def test_unmatched_skipped_check_fails(name: str, app_field: dict[str, object] | None):
    """Planted: skip fails for other checks, mismatched app id or name, and explicit null app."""
    code, _ = run_wait(
        lambda c: [
            check("Go Build & Unit Tests", c, 0, 2, run_id=1),
            {**check(name, c, 0, 1, conclusion="skipped", run_id=2), "app": app_field},
        ]
    )
    assert code == 1


@pytest.mark.parametrize(("_app_id", "bot_name"), BOTS)
def test_bot_name_without_app_key_skipped_fails(_app_id: int, bot_name: str):
    """Planted: a skipped check with a bot name and missing app field is never a bot."""
    code, _ = run_wait(
        lambda c: [
            check("Go Build & Unit Tests", c, 0, 2, run_id=1),
            check(bot_name, c, 0, 1, conclusion="skipped", run_id=2),
        ]
    )
    assert code == 1


@pytest.mark.parametrize(("app_id", "bot_name"), BOTS)
@pytest.mark.parametrize(
    ("queued", "runs"),
    [(10**6, 1), (100, None)],
    ids=["queued", "in_progress"],
)
def test_pending_bot_check_holds_wait_until_outer_bound_then_fails(
    app_id: int, bot_name: str, queued: float, runs: float | None
):
    """Planted: queued or in-progress bot checks hold the wait until the 120-min outer bound, then fail."""
    code, minutes = run_wait(
        lambda c: [
            check("Pytest", c, 0, 2, run_id=1),
            check(bot_name, c, queued, runs, conclusion="skipped", run_id=2, app_id=app_id),
        ]
    )
    assert code == 1
    assert OUTER_MINUTES - 1 <= minutes <= OUTER_MINUTES


@pytest.mark.parametrize(("app_id", "bot_name"), BOTS)
def test_bot_skip_next_to_failed_check_fails(app_id: int, bot_name: str):
    """Planted: an accepted bot skip never masks another check that failed."""
    code, _ = run_wait(
        lambda c: [
            check(bot_name, c, 0, 1, conclusion="skipped", run_id=1, app_id=app_id),
            check("Pytest", c, 0, 2, conclusion="failure", run_id=2),
        ]
    )
    assert code == 1


@pytest.mark.parametrize(("app_id", "bot_name"), BOTS)
def test_bot_running_past_its_own_bound_fails(app_id: int, bot_name: str):
    code, minutes = run_wait(lambda c: [check("Pytest", c, 0, 2), check(bot_name, c, 0, None, app_id=app_id)])
    assert code == 1
    assert gate.GATE_RUN_MINUTES <= minutes < gate.GATE_RUN_MINUTES + 1


def bots_before_late_failure(conclusions: dict[int, str]):
    def forge(c: SimClock) -> list[dict[str, object]]:
        bots = [
            check(name, c, 0, 0, conclusion=conclusions[i], run_id=n, app_id=i)
            for n, (i, name) in enumerate(BOTS, start=2)
        ]
        return bots if c.elapsed < 300 else [*bots, check("Pytest", c, 5, 2, conclusion="failure")]

    return forge


def test_bot_skips_alone_hold_the_wait():
    """Planted: both bots skip before a workflow created its first check; the gate must not pass."""
    code, minutes = run_wait(bots_before_late_failure({i: "skipped" for i, _ in BOTS}))
    assert code == 1
    assert 7 <= minutes < 8


@pytest.mark.parametrize("other_conclusion", ["success", "skipped"])
@pytest.mark.parametrize(("app_id", "bot_name"), BOTS)
def test_bot_success_without_a_gate_check_holds_the_wait(app_id: int, bot_name: str, other_conclusion: str):
    """Planted: a bot succeeds before any other check exists; the gate must not pass."""
    conclusions = {i: "success" if i == app_id else other_conclusion for i, _ in BOTS}
    code, minutes = run_wait(bots_before_late_failure(conclusions))
    assert code == 1
    assert 7 <= minutes < 8


@pytest.mark.parametrize(("app_id", "bot_name"), BOTS)
def test_failed_bot_review_without_a_gate_check_fails(app_id: int, bot_name: str):
    """The failure ends the wait at once instead of holding it to the outer bound."""
    code, minutes = run_wait(lambda c: [check(bot_name, c, 0, 1, conclusion="failure", run_id=2, app_id=app_id)])
    assert code == 1
    assert minutes < 2


def test_other_app_success_never_hides_a_failure_outside_the_review_bots():
    """Planted: two apps that are no review bots report the same name; the failed one still blocks."""
    code, _ = run_wait(
        lambda c: [
            check("Scan", c, 0, 1, conclusion="failure", run_id=1, app_id=1234),
            check("Scan", c, 0, 2, conclusion="success", run_id=2, app_id=5678),
        ]
    )
    assert code == 1


@pytest.mark.parametrize(("app_id", "bot_name"), BOTS)
@pytest.mark.parametrize("conclusion", ["success", "skipped"])
def test_other_app_failure_survives_newer_bot_result(app_id: int, bot_name: str, conclusion: str):
    """Two apps can report the same name. The second app cannot replace the first one's result."""
    code, _ = run_wait(
        lambda c: [
            check("Pytest", c, 0, 1, run_id=3),
            check(bot_name, c, 0, 1, conclusion="failure", run_id=1, app_id=1234),
            check(bot_name, c, 0, 2, conclusion=conclusion, run_id=2, app_id=app_id),
        ]
    )
    assert code == 1


@pytest.mark.parametrize(("app_id", "bot_name"), BOTS)
def test_successful_retry_by_same_app_replaces_failure(app_id: int, bot_name: str):
    code, _ = run_wait(
        lambda c: [
            check(bot_name, c, 0, 1, conclusion="failure", run_id=1, app_id=app_id),
            check(bot_name, c, 0, 2, conclusion="success", run_id=2, app_id=app_id),
            check("Pytest", c, 0, 2, run_id=3),
        ]
    )
    assert code == 0


@pytest.mark.parametrize("flags", [[], ["-I"]], ids=["plain", "isolated"])
def test_wait_gate_checks_runs_as_plain_script_from_repo_root(flags: list[str]) -> None:
    res = subprocess.run(
        [sys.executable, *flags, "tools/ci/wait_gate_checks.py", "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert "--keep" in res.stdout
