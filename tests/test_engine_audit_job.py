# Copyright 2026 Lusoris
# SPDX-License-Identifier: EUPL-1.2
"""Verification of the `engine-audit` CI job in `.github/workflows/ci.yml` (#334).

`engine-audit` (`Praetor Engine Audit`) runs `compile-context --verify` and `audit --offline`
through `.config/lefthook/engine.sh` on every push to `main` and every pull request without a
path filter, so a `PRAETOR_REF` bump that leaves an engine-managed file stale fails in CI.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Callable

import pytest

from tests.test_required_aggregator import DRAFT_STEP, WORKFLOWS, job_findings, load

CI_WORKFLOW = WORKFLOWS / "ci.yml"
JOB_ID = "engine-audit"
JOB_NAME = "Praetor Engine Audit"
GO_JOB_ID = "test-go"
CHECKOUT_PREFIX = "actions/checkout@"
SETUP_GO_PREFIX = "actions/setup-go@"
COMPILE_CMD = "sh .config/lefthook/engine.sh compile-context --verify"
AUDIT_CMD = "sh .config/lefthook/engine.sh audit --offline"
EXPECTED_COMMANDS = [COMPILE_CMD, AUDIT_CMD]
HEX_COMMIT = re.compile(r"^[0-9a-f]{40}$")
SHELL_SWALLOW = re.compile(r"\|\||;\s*(?:true|:)\b|\bset\s+\+e\b|&\s*$", re.MULTILINE)
STALE_PIN_COMMENT = "no job in this workflow uses it"


def _reference_go_step(workflow: dict) -> dict:
    steps = ((workflow.get("jobs") or {}).get(GO_JOB_ID) or {}).get("steps") or []
    for step in steps:
        if isinstance(step, dict) and str(step.get("uses", "")).startswith(SETUP_GO_PREFIX):
            return {"uses": step.get("uses"), "with": step.get("with")}
    return {}


def _job_header_findings(job: dict) -> list[str]:
    findings = list(job_findings(job))
    if job.get("name") != JOB_NAME:
        findings.append(f"job name {job.get('name')!r} != {JOB_NAME!r}")
    perms = job.get("permissions")
    if perms is not None and perms != {"contents": "read"}:
        findings.append(f"job permissions {perms!r} exceed contents: read")
    for forbidden in ("continue-on-error", "env", "secrets", "defaults"):
        if forbidden in job:
            findings.append(f"job declares {forbidden!r}")
    return findings


def _step_guard_findings(steps: list[dict]) -> list[str]:
    findings = []
    for index, step in enumerate(steps[1:], start=2):
        if "if" in step:
            findings.append(f"step {index} has condition {step['if']!r} that could skip on a pull request")
        if "continue-on-error" in step:
            findings.append(f"step {index} sets continue-on-error: {step['continue-on-error']!r}")
        if "working-directory" in step:
            findings.append(f"step {index} changes working-directory to {step['working-directory']!r}")
        if "env" in step:
            findings.append(f"step {index} declares extra env {step['env']!r}")
    return findings


def _setup_step_findings(steps: list[dict], expected_go: dict) -> list[str]:
    later = steps[1:]
    first_run = next((i for i, step in enumerate(later) if "run" in step), len(later))
    checkouts = [i for i, s in enumerate(later) if str(s.get("uses", "")).startswith(CHECKOUT_PREFIX)]
    setups = [i for i, s in enumerate(later) if str(s.get("uses", "")).startswith(SETUP_GO_PREFIX)]
    findings = []
    if len(checkouts) != 1 or checkouts[0] >= first_run:
        findings.append("missing single checkout step before run steps")
    elif (later[checkouts[0]].get("with") or {}).get("persist-credentials") is not False:
        findings.append("checkout does not set persist-credentials: false")
    if not expected_go:
        findings.append(f"missing reference setup-go step in {GO_JOB_ID}")
    elif len(setups) != 1 or setups[0] >= first_run or (checkouts and setups[0] <= checkouts[0]):
        findings.append("missing single setup-go step after checkout and before run steps")
    elif {"uses": later[setups[0]].get("uses"), "with": later[setups[0]].get("with")} != expected_go:
        findings.append("setup-go step does not match test-go pin and configuration")
    return findings


def _command_findings(steps: list[dict]) -> list[str]:
    findings = []
    commands = []
    for index, step in enumerate(steps[1:], start=2):
        if "run" not in step:
            continue
        script = str(step["run"])
        if SHELL_SWALLOW.search(script):
            findings.append(f"step {index} run script can swallow errors: {script!r}")
        for line in script.splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                commands.append(stripped)
    if commands != EXPECTED_COMMANDS:
        findings.append(f"expected commands {EXPECTED_COMMANDS}, got {commands}")
    return findings


def engine_audit_findings(workflow: dict) -> list[str]:
    env = workflow.get("env") or {}
    pin = env.get("PRAETOR_REF")
    findings = []
    if not isinstance(pin, str) or not HEX_COMMIT.match(pin):
        findings.append(f"workflow env PRAETOR_REF {pin!r} is not a 40-hex commit SHA")
    jobs = workflow.get("jobs") or {}
    job = jobs.get(JOB_ID)
    if not isinstance(job, dict):
        return [*findings, f"missing job {JOB_ID!r}"]
    steps = job.get("steps") or []
    return [
        *findings,
        *_job_header_findings(job),
        *_step_guard_findings(steps),
        *_setup_step_findings(steps, _reference_go_step(workflow)),
        *_command_findings(steps),
    ]


def _good_workflow() -> dict:
    go_step = {
        "uses": "actions/setup-go@d8cbb8045d7f43706b9177cceb36c1f91a6644d5",
        "with": {"go-version-file": "go.mod", "check-latest": True},
    }
    return {
        "env": {"PRAETOR_REF": "96e1051bef58722a0ad7fa675a58c47a0b92a88c"},
        "jobs": {
            GO_JOB_ID: {"steps": [copy.deepcopy(DRAFT_STEP), copy.deepcopy(go_step)]},
            JOB_ID: {
                "name": JOB_NAME,
                "runs-on": "ubuntu-26.04",
                "timeout-minutes": 10,
                "steps": [
                    copy.deepcopy(DRAFT_STEP),
                    {
                        "uses": "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1",
                        "with": {"persist-credentials": False},
                    },
                    copy.deepcopy(go_step),
                    {"name": "Verify Agent Context Sync", "run": COMPILE_CMD},
                    {"name": "Run Praetor Engine Audit", "run": AUDIT_CMD},
                ],
            },
        },
    }


def _planted(mutate: Callable[[dict], None]) -> dict:
    workflow = _good_workflow()
    mutate(workflow)
    return workflow


def test_ci_workflow_runs_pinned_engine_audit() -> None:
    assert engine_audit_findings(load(CI_WORKFLOW)) == []
    assert STALE_PIN_COMMENT not in CI_WORKFLOW.read_text(encoding="utf-8")


def test_good_engine_audit_workflow_passes() -> None:
    assert engine_audit_findings(_good_workflow()) == []


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda w: w["jobs"].pop(JOB_ID), "missing job 'engine-audit'"),
        (lambda w: w["jobs"][JOB_ID].update({"name": "Wrong Name"}), "job name"),
        (lambda w: w["env"].pop("PRAETOR_REF"), "PRAETOR_REF"),
        (lambda w: w["env"].update({"PRAETOR_REF": "main"}), "PRAETOR_REF"),
        (lambda w: w["jobs"][JOB_ID]["steps"].pop(0), "first step is not the draft step"),
        (lambda w: w["jobs"][JOB_ID].update({"if": "github.event_name == 'push'"}), "job condition"),
        (lambda w: w["jobs"][JOB_ID].update({"needs": "lint-workflows"}), "needs"),
        (lambda w: w["jobs"][JOB_ID].update({"continue-on-error": True}), "job declares 'continue-on-error'"),
        (lambda w: w["jobs"][JOB_ID].update({"permissions": {"contents": "write"}}), "exceed contents: read"),
        (lambda w: w["jobs"][JOB_ID].update({"env": {"GH_TOKEN": "x"}}), "job declares 'env'"),
        (lambda w: w["jobs"][JOB_ID].update({"defaults": {"run": {"working-directory": "cmd"}}}), "declares 'defaults'"),
        (lambda w: w["jobs"][JOB_ID]["steps"][-1].update({"continue-on-error": True}), "continue-on-error"),
        (lambda w: w["jobs"][JOB_ID]["steps"][-1].update({"continue-on-error": "${{ true }}"}), "continue-on-error"),
        (
            lambda w: w["jobs"][JOB_ID]["steps"][-1].update(
                {"if": "github.event_name != 'pull_request' || steps.filter.outputs.engine-audit == 'true'"}
            ),
            "could skip on a pull request",
        ),
        (
            lambda w: w["jobs"][JOB_ID]["steps"][-1].update({"if": "github.event_name == 'push'"}),
            "could skip on a pull request",
        ),
        (lambda w: w["jobs"][JOB_ID]["steps"][-1].update({"working-directory": "cmd"}), "working-directory"),
        (lambda w: w["jobs"][JOB_ID]["steps"][-1].update({"env": {"GH_TOKEN": "x"}}), "extra env"),
        (lambda w: w["jobs"][JOB_ID]["steps"][-1].update({"run": f"{AUDIT_CMD} || true"}), "swallow errors"),
        (lambda w: w["jobs"][JOB_ID]["steps"][-2].update({"run": f"{COMPILE_CMD} || :"}), "swallow errors"),
        (lambda w: w["jobs"][JOB_ID]["steps"][-1].update({"run": f"set +e\n{AUDIT_CMD}"}), "swallow errors"),
        (lambda w: w["jobs"][JOB_ID]["steps"].pop(-2), "expected commands"),
        (lambda w: w["jobs"][JOB_ID]["steps"].pop(-1), "expected commands"),
        (
            lambda w: w["jobs"][JOB_ID]["steps"][-1].update({"run": "sh .config/lefthook/engine.sh audit"}),
            "expected commands",
        ),
        (
            lambda w: (
                w["jobs"][JOB_ID]["steps"].__setitem__(
                    slice(-2, None), [w["jobs"][JOB_ID]["steps"][-1], w["jobs"][JOB_ID]["steps"][-2]]
                )
            ),
            "expected commands",
        ),
        (
            lambda w: w["jobs"][JOB_ID]["steps"][1]["with"].update({"persist-credentials": True}),
            "persist-credentials: false",
        ),
        (
            lambda w: w["jobs"][JOB_ID]["steps"][2].update(
                {"uses": "actions/setup-go@0000000000000000000000000000000000000000"}
            ),
            "setup-go step does not match test-go",
        ),
        (
            lambda w: w["jobs"][JOB_ID]["steps"][2].update({"with": {"go-version": "1.27"}}),
            "setup-go step does not match test-go",
        ),
    ],
    ids=[
        "missing-job",
        "wrong-name",
        "missing-praetor-ref",
        "unpinned-praetor-ref",
        "no-draft-step",
        "job-if",
        "job-needs",
        "job-continue-on-error",
        "write-permission",
        "extra-job-env",
        "job-working-directory",
        "step-continue-on-error-true",
        "step-continue-on-error-expr",
        "step-if-path-filter",
        "step-if-push-only",
        "step-working-directory",
        "extra-step-env",
        "or-true-audit",
        "or-colon-compile",
        "set-plus-e",
        "missing-compile-context",
        "missing-audit-offline",
        "audit-without-offline",
        "reversed-commands",
        "checkout-persists-credentials",
        "wrong-setup-go-pin",
        "wrong-setup-go-with",
    ],
)
def test_planted_defects_are_refused(mutate: Callable[[dict], None], expected: str) -> None:
    findings = engine_audit_findings(_planted(mutate))
    assert any(expected in finding for finding in findings), findings
