# 40. A Release Stays a Draft Until Its Assets Are Signed

Date: 2026-12-28

## Status

Accepted. Implements the `release-own-publisher` part of issue #258 and builds on [ADR-0037](0037-release-build-in-reusable-workflow-with-provenance.md).

## Context

`release-please` published the GitHub release as soon as its pull request merged. `release-matrix.yml` then started on the `release: published` event and `release-build.yml` attached the images and the signed `SHA256SUMS` afterwards. A flavor builds for up to 116 minutes (measured 2026-11-13), so a release would be public without its assets for that long, and would stay public without signed checksums when one flavor failed.

The `release-own-publisher` audit of the governance engine refuses this layout. Where a repository's own workflow publishes assets, it requires `release-please` either to skip the release or to create it as a draft together with its tag.

## Decision

1. **Draft with a tag.** `release-please-config.json` sets `draft` and `force-tag-creation`. GitHub creates the tag of a draft release only at publication, and `release-please` needs the tag to find the previous release.
2. **The tag starts the build.** `release-matrix.yml` runs on a push of a `vX.Y.Z` tag in place of the `release` event, because a draft fires no `published` event. The pre-release tags of `aegis-build.yml` (`aegis-<cid>`) do not match the filter.
3. **Publication comes last.** The `sign` job of `release-build.yml` runs after every flavor built. It signs, verifies and uploads `SHA256SUMS`, and its last step runs `gh release edit --draft=false`.

## Consequences

- **Positive**: a public release always carries every asset and its signed checksums. A failed flavor or signature leaves a draft that only maintainers see, and re-running the failed jobs completes it.
- **Neutral**: the cosign certificate identity stays `release-build.yml@refs/tags/<tag>`, since a tag push and a release event carry the same ref.
- **Negative**: a tag pushed with `GITHUB_TOKEN` starts no workflow, so a release stays a draft without assets until `release-please` acts through the release app (issue #256). A hand-pushed `vX.Y.Z` tag starts a build that fails at its upload step when no release carries that tag.
- **Open**: no release has run this path yet. `tests/test_release_assets.py` covers the wiring only; the first release is the end-to-end proof.

## Alternatives

- **`skip-github-release`:** rejected, because the workflow would then have to create the tag and the release notes that `release-please` already writes.
- **Build before the release pull request merges:** rejected, because the signing certificate must name the release tag.

## References

- `release-please` configuration schema: `draft` and `force-tag-creation`.
- GitHub documentation: "Triggering a workflow" and "Events that trigger workflows" (`release`).
- `.github/workflows/release-matrix.yml`, `.github/workflows/release-build.yml`, `release-please-config.json`.
