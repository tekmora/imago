# imago

Imago builds Ubuntu disk images for virtual machines and bare metal with [Packer](https://developer.hashicorp.com/packer).

[![Release: prerelease only](https://img.shields.io/badge/release-prerelease_only-64748b?style=for-the-badge)](https://github.com/tekmora/imago/releases)
[![Checks](https://img.shields.io/github/actions/workflow/status/tekmora/imago/ci.yml?branch=main&style=for-the-badge&label=checks)](https://github.com/tekmora/imago/actions/workflows/ci.yml)
[![Licence: EUPL 1.2](https://img.shields.io/badge/licence-EUPL_1.2-blue?style=for-the-badge)](LICENSE)

![A press stamps a stack of disk images](docs/assets/brand/readme.png)

[Compare flavors](https://tekmora.github.io/imago/flavors/matrix/) · [Build guide](https://tekmora.github.io/imago/) · [Releases](https://github.com/tekmora/imago/releases)

## Try the CLI

Use [Go](https://go.dev/) to check the image manifest, list base images and generate a cloud-init configuration without starting a virtual machine.

```bash
git clone https://github.com/tekmora/imago.git
cd imago
make build-cli

./bin/imago manifest validate
./bin/imago flavors list --tier base
./bin/imago cloud-init generate --flavor base-generic --hostname node-01 --platform proxmox
```

## Choose an image

Start with [the base flavors](docs/flavors/base.md) for a general-purpose machine. For a container host, compare the [container](docs/flavors/containers.md) and [Kubernetes](docs/flavors/kubernetes.md) recipes. The [full matrix](docs/flavors/matrix.md) lists the available targets.

The catalog describes build recipes. Check the assets on each release before planning a deployment. The Aegis OS prerelease contains test artifacts for that project.

## License

imago is licensed under the [European Union Public Licence 1.2](LICENSE) (`EUPL-1.2`) — Copyright &copy; 2026 The Lusoris Authors.

- **From which revision on**: every revision after commit [`44a6bfa`](https://github.com/tekmora/imago/commit/44a6bfa239ee33ef209e3f25035905b1bc0716c5) is EUPL-1.2, and so is every release.
- **Earlier revisions**: every revision up to and including `44a6bfa` was published under Apache-2.0 and stays available under it. No release was tagged in that time, and the repository carried no `NOTICE` file.
- **Per-file information**: [`REUSE.toml`](REUSE.toml) names the licence and the copyright holder of every file, and [`LICENSES/`](LICENSES/) holds each licence text. Bundled third-party files keep their MIT licence.

[ADR-0023](docs/adr/0023-eupl-1.2-licence-and-reuse-annotations.md) records the decision.

## Name

Imago (ih-MAH-go) is Latin for “image” and also means the adult form of an insect.

## Standards and governance

- **Security Advisories**: report vulnerabilities privately through [GitHub Security Advisories](https://github.com/tekmora/imago/security/advisories/new) (see [`SECURITY.md`](SECURITY.md) and [`docs/community/security.md`](docs/community/security.md)).
- **Engineering Standards**: contributions follow [`docs/principles.md`](docs/principles.md), [`CONTRIBUTING.md`](CONTRIBUTING.md), and [`docs/repository-rule-crosswalk.md`](docs/repository-rule-crosswalk.md).

[![Security scans](https://github.com/tekmora/imago/actions/workflows/security-scans.yml/badge.svg?branch=main)](https://github.com/tekmora/imago/actions/workflows/security-scans.yml)
[![Image builds](https://github.com/tekmora/imago/actions/workflows/release-matrix.yml/badge.svg?branch=main)](https://github.com/tekmora/imago/actions/workflows/release-matrix.yml)
[![Scorecard](https://github.com/tekmora/imago/actions/workflows/scorecard.yml/badge.svg?branch=main)](https://github.com/tekmora/imago/actions/workflows/scorecard.yml)
[![Pages](https://github.com/tekmora/imago/actions/workflows/pages.yml/badge.svg?branch=main)](https://tekmora.github.io/imago/)

<!-- praetor:readme-governance:start -->
[![HISS Adopted][praetor-hiss-badge]][praetor-hiss-agents]
[![Documentation Governance][praetor-docs-badge]][praetor-docs-runs]

Praetor manages this repository's declared governance policy. This managed
block records adoption state; it is not a verification certificate.

**Verification**: `make verify-all` runs the repository's configured
verification cascade.

**HISS Audit**: `praetorctl audit` enforces policy, generated-surface
integrity, and the debt ratchet.

**Context Sync**: `praetorctl compile-context --verify` verifies every
generated agent context against `AGENTS.md`.

**Documentation**: `make docs-lint` enforces locked Markdown style and the
private scratch-link policy.

**Debt Baseline**: `.standards-baseline.json` anchors the debt ratchet at
0 recorded infractions; audit forbids growth.

[praetor-hiss-badge]: https://img.shields.io/badge/Standards-HISS%20Adopted-blue
[praetor-hiss-agents]: https://github.com/tekmora/imago/blob/HEAD/AGENTS.md
[praetor-docs-badge]: https://github.com/tekmora/imago/actions/workflows/praetor-docs.yml/badge.svg
[praetor-docs-runs]: https://github.com/tekmora/imago/actions/workflows/praetor-docs.yml
<!-- praetor:readme-governance:end -->
