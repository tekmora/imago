---
name: prep-release
description: Validate repository readiness, manifests, and quality gates prior to publishing a release.
---

# Prepare Release Checklist

Execute this checklist before merging release pull request or cutting new tag.

## Pre-Release Verification

1. **Manifest Integrity**:
   Verify that `versions.json` is valid JSON and conforms to expected schema:

   ```bash
   pytest tests/test_manifest.py::TestManifestIntegrity::test_schema_conformance
   ```

2. **Quality Gates Clean**:
   Ensure all local gates pass without warnings:

   ```bash
   export PACKER_PLUGIN_PATH="${PACKER_PLUGIN_PATH:-$HOME/.config/packer/plugins}"
   make init && make lint && make test
   ```

3. **Packer Validation Across Flavors**:

   ```bash
   (cd packer && packer validate .)
   ```

4. **Documentation Freshness**:
   Verify strict MkDocs build:

   ```bash
   mkdocs build --strict
   ```

5. **`release-please` Status**:
   New release pull requests and #58 merge wait on release app migration, issue #256.
   List open pull requests labeled `autorelease: pending`.

   ```bash
   gh pr list --label "autorelease: pending"
   ```

## Post-Release Verification

After publication, follow [monthly release procedure](../../../docs/operations/maintenance-cadence.md#31-tasks-procedures).
Check asset list per release flavor, split-asset parts included; run `cosign verify-blob` on `SHA256SUMS`.
