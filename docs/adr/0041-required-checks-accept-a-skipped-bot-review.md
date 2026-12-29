# 41. Required Checks Accept a Skipped Bot Review

Date: 2026-12-29

## Status

Accepted. Amends the no-skip rule of [ADR-0027](0027-pull-request-jobs-never-skip-path-filter-per-job.md) and [ADR-0035](0035-required-checks-wait-only-for-gate-workflows.md) for the `CodeRabbit` and `Sourcery review` check runs only; every other check waited for by `required-checks` still requires `success`. Amends [ADR-0036](0036-required-checks-clock-starts-at-check-start.md) for every check: the newest run counts per app and check name instead of per check name.

## Context

Under [ADR-0027](0027-pull-request-jobs-never-skip-path-filter-per-job.md) (which superseded [ADR-0026](0026-required-checks-accept-only-detector-decided-skips.md)) and [ADR-0036](0036-required-checks-clock-starts-at-check-start.md), `verdict()` in `tools/ci/wait_gate_checks.py` fails the `required-checks` gate on every completed check conclusion except `success`.

Two review applications post check runs on commits of this repository since December 2026: CodeRabbit (check name `CodeRabbit`, app slug `coderabbitai`, app id `347564`) and Sourcery (check name `Sourcery review`, app slug `sourcery-ai`, app id `48477`). Check run objects returned by the forge check-runs API carry `app: {id, slug}`; both application ids were read from the check-runs API on 2026-12-29.

Both bots can complete their check run with conclusion `skipped` when they do not review a pull request, for example when the author is a bot (CodeRabbit) or the monthly line quota is used up (Sourcery). CodeRabbit reports `neutral` instead when its review rate limit is reached; the decision below does not accept that conclusion. On 2026-12-29, 18 of 19 open pull requests carried such a skip, and none could pass `required-checks`.

## Decision

1. **Two paired bot skips may pass.** `tools/ci/wait_gate_checks.py` defines one constant mapping GitHub App id to check name for the two review bots (`347564` -> `CodeRabbit`, `48477` -> `Sourcery review`). A completed check run passes when its conclusion is `success`, or when its conclusion is `skipped` and its `app.id` and `name` both match that constant. A check run without `app` (missing or `null`) is never treated as a bot. A review by these bots is not a gate check that ran: while only their reviews are reported and none of them failed, the wait stays open, whether they succeeded or were skipped. Runs are grouped by app and check name, so a result of one identified app never replaces that of another; runs without a usable app id share one group per check name.
2. **All other checks and conclusions keep their existing rules.** For those two bots, `failure`, `cancelled`, `neutral`, `timed_out`, `action_required`, and `stale` still fail `required-checks`, and `queued` or `in_progress` runs still hold the wait under the clocks of [ADR-0036](0036-required-checks-clock-starts-at-check-start.md). Every other gate check still requires `success`, and every pull request workflow job still follows the no-skip shape of [ADR-0027](0027-pull-request-jobs-never-skip-path-filter-per-job.md).
3. **Accepted skips are logged and review threads still gate merges.** When `required-checks` passes with one or both bot checks `skipped`, the pass reason names the accepted skips so the job log shows which review did not run. Review threads that are posted must still be answered and resolved before a merge (`required_review_thread_resolution: true` in `.github/rulesets/main.json`).
4. **Tests hold the identity and conclusion rules.** `tests/test_wait_gate_checks.py` verifies that a `skipped` run of each bot passes, every other non-success conclusion of each bot fails, a `skipped` run of another check fails (including a bot check name with another app id, a bot app id with another check name, and `app` missing or `null`), a pending bot check holds the wait until the outer bound and then fails, a bot skip beside a failed check fails, bot reviews alone keep the wait open whether they succeeded or were skipped, and a newer success or skip of a bot does not hide a failed check of another app with the same name.

## Consequences

- **Positive**: pull requests that CodeRabbit or Sourcery skips can pass `required-checks` once every repository gate check succeeds, while binding each check name to its GitHub App id prevents a workflow job or another app from passing on `skipped` under that name.
- **Positive**: review threads from any review that runs must still be answered and resolved before a merge, and the `required-checks` log records every accepted skip by check name.
- **Negative**: a skipped review does not stop a merge, so a pull request skipped by one or both bots can merge without automated review from the skipped bot.
- **Positive**: a bot review that succeeds before a workflow creates its first check can no longer pass the gate alone.
- **Neutral**: if either bot changes its GitHub App id or check run name, its `skipped` check runs block `required-checks` again, and its `success` counts as a gate check, until the mapping in `tools/ci/wait_gate_checks.py` is updated.
- **Negative**: a commit on which CodeRabbit is rate limited stays blocked until CodeRabbit is asked again after its limit resets and reports `success` or `skipped`.
- **Neutral**: the gate now keeps the newest run per app and check name, where ADR-0036 kept it per check name. A failed check stays a failure when another app reports the same name; only a retry by the same app replaces it.

## References

- [ADR-0026](0026-required-checks-accept-only-detector-decided-skips.md), [ADR-0027](0027-pull-request-jobs-never-skip-path-filter-per-job.md), [ADR-0035](0035-required-checks-wait-only-for-gate-workflows.md), and [ADR-0036](0036-required-checks-clock-starts-at-check-start.md).
- `tools/ci/wait_gate_checks.py`, `tests/test_wait_gate_checks.py`, `.github/workflows/required-aggregator.yml`, `.github/rulesets/main.json`.
- GitHub REST API, "List check runs for a Git reference" (`GET /repos/{owner}/{repo}/commits/{ref}/check-runs`).
