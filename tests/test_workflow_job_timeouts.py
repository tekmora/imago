# Copyright 2026 Lusoris
"""Every workflow job that runs steps declares a bounded integer timeout-minutes.

A job without timeout-minutes inherits the GitHub default of 360 minutes, so a hung step
holds a runner for six hours before the run fails. The praetor job-timeout gate warns about
such jobs (`praetorctl audit`) and judges the declared value against measured durations; this
test is the repository's own check, so the rule holds without the engine. Reusable-workflow
calls (`uses:`) take the callee's timeouts and are skipped, as the engine skips them.

The floor of 5 minutes keeps a short job's bound above a slow runner or one retried download:
doubling a p95 of a few seconds gives 1 minute, while single successful runs of the Ruff and
MkDocs jobs took 1.53 and 1.45 minutes (25 push runs, measured 2026-12-29).
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
PLATFORM_DEFAULT_MINUTES = 360  # GitHub's per-job default; a declared bound must be tighter
MIN_BOUND_MINUTES = 5  # a tighter bound cancels healthy runs, see above
MAX_JOBS_PER_WORKFLOW = 256


def timeout_findings(workflow: dict, name: str) -> list[str]:
    """Jobs of one parsed workflow that run steps without an integer bound below the default."""
    findings = []
    jobs = (workflow or {}).get("jobs") or {}
    for job_id, job in list(jobs.items())[:MAX_JOBS_PER_WORKFLOW]:
        if not isinstance(job, dict) or "uses" in job or not job.get("steps"):
            continue
        bound = job.get("timeout-minutes")
        if isinstance(bound, bool) or not isinstance(bound, int):
            findings.append(f"{name} job {job_id}: timeout-minutes {bound!r} is not an integer")
        elif not MIN_BOUND_MINUTES <= bound < PLATFORM_DEFAULT_MINUTES:
            allowed = f"{MIN_BOUND_MINUTES}..{PLATFORM_DEFAULT_MINUTES - 1}"
            findings.append(f"{name} job {job_id}: timeout-minutes {bound} not in {allowed}")
    return findings


def workflow_files() -> list[Path]:
    return sorted([*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")])


def test_workflows_are_found() -> None:
    """The check reads real workflows; an empty glob would pass every job vacuously."""
    assert len(workflow_files()) >= 10


@pytest.mark.parametrize("path", workflow_files(), ids=lambda p: p.name)
def test_every_job_declares_a_bounded_timeout(path: Path) -> None:
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert timeout_findings(workflow, path.name) == []


@pytest.mark.parametrize(
    ("job", "expected"),
    [
        ({"runs-on": "ubuntu-26.04", "steps": [{"run": "true"}]}, "is not an integer"),
        ({"runs-on": "ubuntu-26.04", "timeout-minutes": None, "steps": [{"run": "true"}]}, "is not an integer"),
        ({"runs-on": "ubuntu-26.04", "timeout-minutes": "5", "steps": [{"run": "true"}]}, "is not an integer"),
        ({"runs-on": "ubuntu-26.04", "timeout-minutes": True, "steps": [{"run": "true"}]}, "is not an integer"),
        ({"runs-on": "ubuntu-26.04", "timeout-minutes": 5.5, "steps": [{"run": "true"}]}, "is not an integer"),
        ({"runs-on": "ubuntu-26.04", "timeout-minutes": "${{ vars.T }}", "steps": [{"run": "x"}]}, "is not an integer"),
        ({"runs-on": "ubuntu-26.04", "timeout-minutes": -1, "steps": [{"run": "true"}]}, "not in 5..359"),
        ({"runs-on": "ubuntu-26.04", "timeout-minutes": 4, "steps": [{"run": "true"}]}, "not in 5..359"),
        ({"runs-on": "ubuntu-26.04", "timeout-minutes": 0, "steps": [{"run": "true"}]}, "not in 5..359"),
        ({"runs-on": "ubuntu-26.04", "timeout-minutes": 360, "steps": [{"run": "true"}]}, "not in 5..359"),
    ],
)
def test_planted_unbounded_job_is_reported(job: dict, expected: str) -> None:
    """Negative cases: a missing, null, quoted, boolean, zero or default-sized bound is reported."""
    findings = timeout_findings({"jobs": {"planted": job}}, "planted.yml")
    assert len(findings) == 1
    assert expected in findings[0]


@pytest.mark.parametrize("bound", [MIN_BOUND_MINUTES, PLATFORM_DEFAULT_MINUTES - 1])
def test_boundary_bounds_pass(bound: int) -> None:
    """Boundary cases: the smallest and the largest accepted bound pass."""
    job = {"runs-on": "ubuntu-26.04", "timeout-minutes": bound, "steps": [{"run": "true"}]}
    assert timeout_findings({"jobs": {"edge": job}}, "edge.yml") == []


def test_reusable_calls_and_stepless_jobs_are_skipped() -> None:
    """A `uses:` call takes the callee's timeouts; a job without steps runs nothing to bound."""
    jobs = {"call": {"uses": "./.github/workflows/other.yml"}, "empty": {"runs-on": "ubuntu-26.04"}}
    assert timeout_findings({"jobs": jobs}, "skip.yml") == []
