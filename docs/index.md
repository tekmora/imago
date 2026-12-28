# imago

Imago builds Ubuntu disk images for virtual machines and bare metal with [Packer](https://developer.hashicorp.com/packer).

[![CI Gates](https://github.com/tekmora/imago/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/tekmora/imago/actions/workflows/ci.yml)
[![Scorecard](https://github.com/tekmora/imago/actions/workflows/scorecard.yml/badge.svg?branch=main)](https://github.com/tekmora/imago/actions/workflows/scorecard.yml)
[![Release Matrix](https://github.com/tekmora/imago/actions/workflows/release-matrix.yml/badge.svg?branch=main)](https://github.com/tekmora/imago/actions/workflows/release-matrix.yml)

![A press stamps a stack of disk images](assets/brand/hero.png)

[Compare images](flavors/matrix.md) · [Deploy on Proxmox VE](platforms/proxmox.md) · [Install on bare metal](platforms/baremetal.md) · [Check release assets](https://github.com/tekmora/imago/releases)

## Try the CLI

With [Go](https://go.dev/) installed, build the CLI from the repository. These commands check the [image manifest](https://github.com/tekmora/imago/blob/main/versions.json), list base images and generate a cloud-init configuration without starting a virtual machine.

```bash
git clone https://github.com/tekmora/imago.git
cd imago
make build-cli

./bin/imago manifest validate
./bin/imago flavors list --tier base
./bin/imago cloud-init generate --flavor base-generic --hostname node-01 --platform proxmox
```

## Build or deploy an image

For a general-purpose machine, start with a [base image](flavors/base.md). For a specific workload, compare [container hosts](flavors/containers.md), [Kubernetes nodes](flavors/kubernetes.md) and [inference servers](flavors/ai-infer.md).

### 1. Check for a published image

The [releases page](https://github.com/tekmora/imago/releases) lists assets by tag. The Aegis OS prerelease is a test build for a separate project. For a specific Ubuntu flavor, check the [matrix](flavors/matrix.md) and use the local build below if the release has no matching image.

### 2. Build and Boot-Test Any Flavor Locally

Local image builds require [Packer](https://developer.hashicorp.com/packer) `= 1.16.1` with plugins `hashicorp/qemu = 1.1.7` and `hashicorp/proxmox = 1.2.4` (exact pins declared in [`packer/versions.pkr.hcl`](https://github.com/tekmora/imago/blob/main/packer/versions.pkr.hcl)), `qemu-system-x86_64` with `/dev/kvm` (or `PKR_VAR_accelerator=tcg` for emulation), `qemu-img`, `xorriso`, and `zstd`:

```bash
make init
PKR_VAR_flavor=docker-generic make build FLAVOR=docker-generic
python3 -I tools/ci/boot_smoke.py \
  --image packer/output-images/docker-generic/imago-cloud-docker-generic.qcow2 \
  --accel kvm
```

`PKR_VAR_flavor` sets Packer's `var.flavor` so artifacts land under `packer/output-images/<flavor>/` rather than the `base-generic` default. Alternatively, `./bin/imago build --backend local --flavor docker-generic` sets `-var=flavor=docker-generic` automatically and verifies your installed `packer` version and `hashicorp/qemu` plugin SHA-256 against [`versions.json`](https://github.com/tekmora/imago/blob/main/versions.json) before starting Packer, writing artifacts and logs under `./output-images/` ([CLI Build Guide](tools/cli-mcp.md#24-local-builds-and-plan-validation-build), [Boot Smoke Test](tools/boot-smoke.md)).

### 3. Automate with the CLI & MCP Server

The `imago` binary serves both operators and coding agents (Codex, Gemini, Antigravity, opencode, Claude Code, and MCP-capable editors) over JSON-RPC stdio or streamable HTTP:

```bash
./bin/imago standards get k8s-node-cilium
./bin/imago build --flavor k8s-node-cilium --backend github --dry-run
./bin/imago mcp --transport stdio
```

See the complete subcommand and 14-tool schema reference in [Imago CLI & MCP](tools/cli-mcp.md).

## How the build works

Imago (pronounced *ih-MAH-go*) takes its name from the Latin *imāgō*, meaning image. A single manifest supplies the versions for disk images and iPXE network boot files.

```mermaid
flowchart TD
    subgraph Inputs["1. Declarative Source of Truth"]
        Upstream["Ubuntu 26.04 Cloud Image (amd64)"]
        SSOT[("versions.json & versions.schema.json")]
    end

    subgraph Foundation["2. Hardened Foundation (Provisioners 00–25)"]
        S0["00-base-strip: purge snapd & telemetry, harden sshd"]
        S1["05-hypervisor-agents: QEMU + VMware + virtiofs/9p"]
        S2["10-network-time: Cloudflare Anycast & Stratum-1 NTS"]
        S3["20-kernel-sysctl: CIS sysctl baseline & TCP BBR"]
        S4["25-baremetal-tuning: microcode, IOMMU, imago-install-to-disk"]
        S0 --> S1 --> S2 --> S3 --> S4
    end

    subgraph Matrix["3. Workload & Hardware Provisioners (44 Flavors)"]
        GPU["Stages 30–37: Intel Xe · AMD Mesa/ROCm 7.2.4 · NVIDIA 580/595/615"]
        Run["Stages 40–79: Docker 29.8 · Podman · K8s 1.37.0 · K3s · ZFS · AI · Homelab"]
        Tail["Stages 80–99: imago-netroot dracut initrd · structure tests · account seal"]
        GPU --> Run --> Tail
    end

    subgraph Outputs["4. Verified Artifacts & Tooling"]
        Images[".qcow2.zst · .raw.zst · iPXE netboot · Syft SBOMs · Cosign & SLSA L3"]
        CLI["imago Go CLI & MCP Server: catalog · cloud-init · local build · standards"]
    end

    Inputs --> Foundation
    Foundation --> Matrix
    Tail --> Images
    SSOT --> CLI
```

## 44 Flavors Across 7 Workload Tiers

Explore every flavor interactively in the [4D Flavor Matrix & Explorer](flavors/matrix.md) or browse [`FLAVORS.md`](https://github.com/tekmora/imago/blob/main/FLAVORS.md):

| Tier | Count | Hardware Acceleration | Pinned Runtime & Stack Highlights | Tier Guide |
| :--- | :---: | :--- | :--- | :--- |
| **1. Base Cloud OS** | 8 | VirtIO, Intel Xe/Arc, AMD Mesa, NVIDIA 580/595/615 | Hardened Ubuntu 26.04, Anycast NTS, QEMU + VMware agents, Enroot (`3.4.1`, datacenter) | [Base OS](flavors/base.md) |
| **2. Container Hosts** | 7 | VirtIO, Intel QuickSync, AMD ROCm `7.2.4`, NVIDIA CDI | Docker CE `29.8`, Docker Compose v2, Podman 5.x, CDI device specs | [Docker & Podman](flavors/containers.md) |
| **3. Kubernetes Nodes** | 9 | VirtIO, Intel Arc, AMD ROCm `7.2.4`, NVIDIA 595/615 | containerd `2.4.2`, kubelet/kubeadm `1.37.0`, optional Cilium/Calico/Flannel preheat | [Kubernetes Nodes](flavors/kubernetes.md) |
| **4. K3s Edge Fleet** | 5 | VirtIO, Intel QuickSync, AMD ROCm `7.2.4`, NVIDIA 595 | K3s `v1.36.4+k3s1` lightweight agents and standalone SQLite control plane | [K3s Edge Fleet](flavors/k3s.md) |
| **5. Cloud-Native & Storage** | 4 | VirtIO, NVMe-oF TCP, OpenZFS 2.3 | Read-only root immutability, OpenZFS, iSCSI/multipath, CloudNativePG kernel tuning | [Cloud-Native & Storage](flavors/cloudnative.md) |
| **6. AI & LLM Inference** | 6 | CPU AMX/AVX-512, Intel Xe2, AMD ROCm `7.2.4`, NVIDIA 595/615 | Transparent Hugepages, NUMA tuning, OpenVINO/Level Zero, CUDA `13.2`/`13.4` | [AI & LLM Inference](flavors/ai-infer.md) |
| **7. Homelab Appliances** | 5 | Coral Edge TPU, QuickSync, VA-API, ARM64 binfmt, `i386` | Vision NVR, WireGuard/DNS gateway, media transcoding, Buildx CI runner, SteamCMD | [Homelab Appliances](flavors/homelab-appliances.md) |

## Caveats & Current Scope

- **Active base OS and CPU architecture**: Packer builds currently target `amd64` Ubuntu `26.04` (`resolute`). Debian, Alpine ([ADR-0009](adr/0009-multi-distribution-base-roadmap.md)), and `arm64`/`riscv64` image pipelines ([ADR-0012](adr/0012-universal-arch-containerd2-and-dualstack-hardening.md)) are roadmap specifications, not active Packer targets.
- **Release cadence vs full 44-flavor catalog**: Automated release and weekly workflows build `base-generic`, `docker-generic`, and `k8s-node-generic`; the other 41 flavors run via manual `release-matrix.yml` dispatch or local KVM builds.
- **Fail-closed remote build backends**: `imago build` executes only `--backend local`; remote backends support `--dry-run` plan validation and refuse execution ([ADR-0031](adr/0031-fail-closed-build-dispatch.md), [ADR-0032](adr/0032-local-packer-executor.md)). MCP `trigger_build` refuses all execution backends, including `local`, to prevent unattended KVM builds on shared hosts.
- **Imageless helpers & VMware VMDK conversion**: `imago apply` emits a bash script referencing `packer/provisioners/*.sh` in a local checkout, `imago boot` emits a POSIX-quoted `qemu-system-x86_64` direct-kernel command, and VMware `.vmdk` files are converted from `.qcow2` via `qemu-img convert -O vmdk` ([VMware Guide](platforms/vmware.md)).
- **Go module path & ownership history**: Hosted at [`tekmora/imago`](https://github.com/tekmora/imago) (formerly `cordanaLLM/imago` and `lusoris/lusoris-cloud-images`; see [ADR-0019](adr/0019-imago-fleet-migration-praetor-golusoris-planning-graph.md)). Because [`go.mod`](https://github.com/tekmora/imago/blob/main/go.mod) still declares `module github.com/cordanaLLM/imago`, compile the CLI from a git checkout (`make build-cli`).

## Documentation Map & Upstream Ecosystem

- **Hardware Acceleration**: [Architectures & Form Factors](hardware/architectures-and-form-factors.md) · [NVIDIA Generational CUDA](hardware/nvidia.md) · [Intel Arc, Xe & Flex](hardware/intel.md) · [AMD Radeon & ROCm](hardware/amd.md)
- **Security & Standards**: [Engineering Principles](principles.md) · [CIS Benchmark Baseline](security/cis-baseline.md) · [Global Anycast NTS Time](security/time-nts.md) · [Supply Chain & Attestation](security/supply-chain.md) · [Flavor Hardening Standards](standards/flavor-hardening-standards.md) · [Image Optimization & Slimming](standards/image-optimization-and-hardening.md) · [Open Standards Architecture](standards/open-standards-architecture.md)
- **Operations & Connected Stack**: [Aegis OS Build & Release](operations/aegis-build.md) (**Aegis-OS**, `/ˈiːdʒɪs/`, Greek *aigís*, "protective shield") · [Sister Kernel Forge Blueprint](operations/sister-repo-kernel-forge-blueprint.md) (**nucleus**, `/ˈnjuːkliəs/`, Latin *nucleus*, "kernel") · [Maintenance Cadences](operations/maintenance-cadence.md) · [Planning Graph](tools/planning-graph.md) · [Hook Refusal Proof](tools/hook-proof.md)
- **Governance & Records**: [ADR Index (`0001`–`0037`)](adr/README.md) · [Contributing Guide](community/contributing.md) · [Security Policy & Audits](community/security.md) · [Governance](community/governance.md) · [Repository Rule Crosswalk](repository-rule-crosswalk.md)
- **Upstream Projects**: [Ubuntu Cloud Images](https://cloud-images.ubuntu.com/) · [HashiCorp Packer](https://www.packer.io/) · [QEMU](https://www.qemu.org/) · [Kubernetes](https://kubernetes.io/) · [K3s](https://k3s.io/) · [containerd](https://containerd.io/) · [Docker Engine](https://docs.docker.com/engine/) · [Podman](https://podman.io/) · [chrony](https://chrony-project.org/) · [systemd mkosi](https://github.com/systemd/mkosi) · [Sigstore Cosign](https://github.com/sigstore/cosign) · [Anchore Syft](https://github.com/anchore/syft) · [golusoris](https://github.com/plurano/golusoris) · **Praetor** (`/ˈpriːtɔːr/`, Latin *praetor*, "magistrate", [`tekmora/praetor`](https://github.com/tekmora/praetor))
- **License**: [European Union Public Licence 1.2 (`EUPL-1.2`)](https://github.com/tekmora/imago/blob/main/LICENSE) for every revision after commit [`44a6bfa`](https://github.com/tekmora/imago/commit/44a6bfa239ee33ef209e3f25035905b1bc0716c5) ([ADR-0023](adr/0023-eupl-1.2-licence-and-reuse-annotations.md)).
