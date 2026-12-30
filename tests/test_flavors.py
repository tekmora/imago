"""Automated verification suite for the 4-Dimensional Flavor Matrix.

Verifies completeness, pipeline chaining, naming conventions, Makefile targets,
and documentation synchronization across all 44 production flavors.
Complies with NASA/JPL Power of 10: short functions (<= 60 lines), checked assertions.
"""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
PACKER_DIR = REPO_ROOT / "packer"
BUILDS_PKR = PACKER_DIR / "builds.pkr.hcl"
MAKEFILE_PATH = REPO_ROOT / "Makefile"
FLAVORS_MD = REPO_ROOT / "FLAVORS.md"
MATRIX_MD = REPO_ROOT / "docs" / "flavors" / "matrix.md"

EXPECTED_FLAVORS = [
    # Tier 1: Base Cloud OS (8)
    "base-generic",
    "base-intel",
    "base-amd",
    "base-nvidia-legacy",
    "base-nvidia-mainstream",
    "base-nvidia-modern",
    "base-nvidia-bleeding",
    "base-nvidia-datacenter",
    # Tier 2: Container Hosts (7)
    "docker-generic",
    "docker-intel",
    "docker-amd",
    "docker-nvidia",
    "docker-nvidia-modern",
    "docker-nvidia-bleeding",
    "podman-generic",
    # Tier 3: Enterprise Kubernetes Nodes (9)
    "k8s-node-generic",
    "k8s-node-cilium",
    "k8s-node-calico",
    "k8s-node-flannel",
    "k8s-node-intel",
    "k8s-node-amd",
    "k8s-node-nvidia",
    "k8s-node-nvidia-modern",
    "k8s-node-nvidia-bleeding",
    # Tier 4: K3s Edge Fleet (5)
    "k3s-agent-generic",
    "k3s-agent-intel",
    "k3s-agent-amd",
    "k3s-agent-nvidia",
    "k3s-server-generic",
    # Tier 5: Cloud-Native Immutable & Storage (4)
    "cloudnative-generic",
    "cloudnative-k8s",
    "cloudnative-storage",
    "cloudnative-pg",
    # Tier 6: AI Inference Appliances (6)
    "ai-infer-generic",
    "ai-infer-intel",
    "ai-infer-amd",
    "ai-infer-nvidia",
    "ai-infer-nvidia-modern",
    "ai-infer-nvidia-bleeding",
    # Tier 7: Specialized Homelab Appliances (5)
    "appliance-vision-nvr",
    "appliance-gateway-dns",
    "appliance-media-server",
    "appliance-ci-runner",
    "appliance-game-server",
]


GO_FLAVORS = REPO_ROOT / "pkg" / "flavors" / "flavors.go"
# A quoted string comes first in each pattern, so a comment marker inside one stays.
HCL_TOKENS = re.compile(r'"(?:\\.|[^"\\\n])*"|#[^\n]*|//[^\n]*|/\*.*?\*/', re.DOTALL)
GO_TOKENS = re.compile(r'"(?:\\.|[^"\\\n])*"|`[^`]*`|//[^\n]*|/\*.*?\*/', re.DOTALL)


def strip_comments(content: str, tokens: re.Pattern[str]) -> str:
    """The content without comments; quoted strings stay as they are."""
    return tokens.sub(lambda m: m.group(0) if m.group(0)[0] in '"`' else " ", content)


def build_scripts(content: str) -> list[tuple[str, str]]:
    """(name, scripts list text) per top-level build block; blocks start at a `build {` line."""
    found = []
    for block in re.split(r"(?m)^build\s*\{", strip_comments(content, HCL_TOKENS))[1:]:
        name = re.search(r'^\s*name\s*=\s*"([^"]+)"', block, re.MULTILINE)
        scripts = re.search(r"scripts\s*=\s*\[(.*?)\]", block, re.DOTALL)
        if name and scripts:
            found.append((name.group(1), scripts.group(1)))
    return found


CDEBUG_RUNTIMES = frozenset({"40-docker-runtime.sh", "41-podman-runtime.sh", "50-k8s-runtime.sh"})
NVIDIA_DRIVERS = frozenset(
    {
        "33-gpu-nvidia-legacy.sh",
        "34-gpu-nvidia-mainstream.sh",
        "35-gpu-nvidia-datacenter.sh",
        "36-gpu-nvidia-bleeding.sh",
        "37-gpu-nvidia-modern.sh",
    }
)
NVIDIA_SHARED_CDI_DRIVERS = frozenset(
    {
        "33-gpu-nvidia-legacy.sh",
        "34-gpu-nvidia-mainstream.sh",
        "35-gpu-nvidia-datacenter.sh",
    }
)
PACKER_ONLY_PROVISIONERS = frozenset(
    {
        "51-stargz-snapshotter.sh",
        "62-hpc-enroot.sh",
        "80-netboot-initrd.sh",
        "98-structure-test.sh",
    }
)


def packer_pipelines(content: str) -> dict[str, list[str]]:
    return {
        name: [Path(s.strip().strip('"')).name for s in raw.split(",") if s.strip()]
        for name, raw in build_scripts(content)
    }


def go_catalog_pipelines(content: str) -> dict[str, list[str]]:
    pipelines: dict[str, list[str]] = {}
    for block in strip_comments(content, GO_TOKENS).split("var allFlavors = []Flavor{", 1)[1].split("\n\t{"):
        flavor_id = re.search(r'ID:\s*"([^"]+)"', block)
        prov = re.search(r"Provisioners:\s*\[\]string\{([^}]+)\}", block)
        if flavor_id and prov:
            pipelines[flavor_id.group(1)] = [s.strip().strip('"') for s in prov.group(1).split(",") if s.strip()]
    return pipelines


def _check_cdebug_order(label: str, scripts: list[str]) -> list[str]:
    runtimes = [i for i, s in enumerate(scripts) if s in CDEBUG_RUNTIMES]
    cdebug = [i for i, s in enumerate(scripts) if s == "45-cdebug.sh"]
    if not runtimes:
        return [f"{label}: unexpected 45-cdebug.sh without 40/41/50"] if cdebug else []
    want = [runtimes[-1] + 1]
    return [] if cdebug == want else [f"{label}: expected 45-cdebug.sh at {want}, found {cdebug}"]


def _check_nvidia_order(label: str, scripts: list[str]) -> list[str]:
    errors: list[str] = []
    drivers = [i for i, s in enumerate(scripts) if s in NVIDIA_DRIVERS]
    repos = [i for i, s in enumerate(scripts) if s == "29-gpu-nvidia-toolkit-repository.sh"]
    if repos != [i - 1 for i in drivers]:
        errors.append(f"{label}: 29-gpu-nvidia-toolkit-repository.sh at {repos}, drivers at {drivers}")
    shared_cdi = [i for i, s in enumerate(scripts) if s in NVIDIA_SHARED_CDI_DRIVERS]
    cdi_scripts = [i for i, s in enumerate(scripts) if s == "38-gpu-nvidia-cdi.sh"]
    if cdi_scripts != [i + 1 for i in shared_cdi]:
        errors.append(f"{label}: 38-gpu-nvidia-cdi.sh at {cdi_scripts}, legacy/mainstream/datacenter at {shared_cdi}")
    return errors


def check_shared_provisioner_wiring(pipelines: dict[str, list[str]], source: str) -> list[str]:
    errors: list[str] = []
    for flavor, scripts in pipelines.items():
        label = f"{source}:{flavor}"
        errors.extend(_check_cdebug_order(label, scripts))
        errors.extend(_check_nvidia_order(label, scripts))
    return errors


class TestFlavorsIntegrity:
    def test_expected_flavors_count(self) -> None:
        """Verify the exact count of active production flavors."""
        assert len(EXPECTED_FLAVORS) == 44, f"Expected 44 flavors, got {len(EXPECTED_FLAVORS)}"

    def test_naming_convention(self) -> None:
        """Verify all flavor targets conform to the canonical naming regex."""
        pattern = re.compile(
            r"^(base|docker|podman|k8s-node|k3s-agent|k3s-server|cloudnative|ai-infer|appliance)-[a-z0-9-]+$"
        )
        for flavor in EXPECTED_FLAVORS:
            assert pattern.match(flavor), f"Flavor '{flavor}' violates naming convention"

    def test_all_flavors_defined_in_builds(self) -> None:
        """Verify every flavor has a build block in builds.pkr.hcl."""
        content = strip_comments(BUILDS_PKR.read_text(encoding="utf-8"), HCL_TOKENS)
        for flavor in EXPECTED_FLAVORS:
            assert f'name    = "{flavor}"' in content, f"Missing build definition for {flavor}"

    def test_all_flavors_have_make_targets(self) -> None:
        """Verify every flavor has a corresponding build-<flavor> target in Makefile."""
        makefile_content = MAKEFILE_PATH.read_text(encoding="utf-8")
        for flavor in EXPECTED_FLAVORS:
            # Check for direct or alias targets (e.g., build-base-generic or build-k8s-generic)
            target = f"build-{flavor}:"
            # Allow common k8s-node short aliases (build-k8s-*)
            short_k8s = target.replace("build-k8s-node-", "build-k8s-")
            assert target in makefile_content or short_k8s in makefile_content, (
                f"Missing Makefile target for flavor: {flavor}"
            )

    def test_all_flavors_in_catalog_and_matrix(self) -> None:
        """Verify every flavor is documented in both FLAVORS.md and docs/flavors/matrix.md."""
        flavors_content = FLAVORS_MD.read_text(encoding="utf-8")
        matrix_content = MATRIX_MD.read_text(encoding="utf-8")
        for flavor in EXPECTED_FLAVORS:
            assert f"`{flavor}`" in flavors_content, f"Flavor {flavor} missing from FLAVORS.md"
            assert f"`{flavor}`" in matrix_content, f"Flavor {flavor} missing from matrix.md"

    def test_pipeline_chain_invariants(self) -> None:
        """Verify all build blocks start with 00-base-strip and terminate with 99-cleanup."""
        content = BUILDS_PKR.read_text(encoding="utf-8")
        build_blocks = build_scripts(content)
        assert len(build_blocks) >= 44, "Failed to parse build blocks from builds.pkr.hcl"

        for name, scripts_raw in build_blocks:
            scripts = [s.strip().strip('"').strip("'") for s in scripts_raw.split(",") if s.strip()]
            assert len(scripts) >= 4, f"Build {name} has fewer than 4 provisioner steps"
            assert "00-base-strip.sh" in scripts[0], f"Build {name} must start with 00-base-strip.sh"
            assert "99-cleanup.sh" in scripts[-1], f"Build {name} must end with 99-cleanup.sh"
            assert "98-structure-test.sh" in scripts[-2], (
                f"Build {name} must run 98-structure-test.sh immediately before 99-cleanup.sh"
            )
            assert "80-netboot-initrd.sh" in scripts[-3], (
                f"Build {name} must run 80-netboot-initrd.sh immediately before 98-structure-test.sh"
            )

    def test_every_build_lists_netboot_initrd_provisioner(self) -> None:
        """Verify all 44 build definitions list 80-netboot-initrd.sh."""
        content = BUILDS_PKR.read_text(encoding="utf-8")
        build_blocks = build_scripts(content)
        assert len(build_blocks) >= 44, "Failed to parse build blocks from builds.pkr.hcl"
        for name, scripts_raw in build_blocks:
            assert "80-netboot-initrd.sh" in scripts_raw, (
                f"Build {name} is missing 80-netboot-initrd.sh in its provisioners list"
            )

    def test_no_orphan_provisioner_scripts(self) -> None:
        """Verify every provisioner script in packer/provisioners/ is utilized in builds."""
        content = strip_comments(BUILDS_PKR.read_text(encoding="utf-8"), HCL_TOKENS)
        provisioner_files = (PACKER_DIR / "provisioners").glob("*.sh")
        for p_file in provisioner_files:
            assert p_file.name in content, f"Provisioner script {p_file.name} is not referenced in builds.pkr.hcl"

    def test_go_catalog_provisioners_synchrony(self) -> None:
        """Verify every provisioner in pkg/flavors/flavors.go exists in packer/provisioners/."""
        assert GO_FLAVORS.is_file(), "pkg/flavors/flavors.go must exist"
        pipelines = go_catalog_pipelines(GO_FLAVORS.read_text(encoding="utf-8"))
        assert set(pipelines) == set(EXPECTED_FLAVORS)
        all_go_provisioners = {script for scripts in pipelines.values() for script in scripts}

        actual_provisioners = {p.name for p in (PACKER_DIR / "provisioners").glob("*.sh")}
        diff = all_go_provisioners - actual_provisioners
        assert not diff, f"Provisioner scripts in Go catalog not found in packer/provisioners/: {diff}"

    def test_shared_provisioner_wiring_and_pipeline_parity(self) -> None:
        """Verify 29, 38, and 45 wiring and exact Packer-to-Go pipeline parity across all 44 flavors."""
        packer_map = packer_pipelines(BUILDS_PKR.read_text(encoding="utf-8"))
        go_map = go_catalog_pipelines(GO_FLAVORS.read_text(encoding="utf-8"))
        assert set(packer_map) == set(EXPECTED_FLAVORS)
        assert set(go_map) == set(EXPECTED_FLAVORS)

        errors = check_shared_provisioner_wiring(packer_map, "builds.pkr.hcl")
        errors.extend(check_shared_provisioner_wiring(go_map, "flavors.go"))
        for flavor in EXPECTED_FLAVORS:
            filtered = [s for s in packer_map[flavor] if s not in PACKER_ONLY_PROVISIONERS]
            if filtered != go_map[flavor]:
                errors.append(f"{flavor}: builds.pkr.hcl {filtered} != flavors.go {go_map[flavor]}")
        assert not errors, "\n".join(errors)

    @pytest.mark.parametrize(
        ("scripts", "expected_fragment"),
        [
            (["00-base-strip.sh", "40-docker-runtime.sh", "99-cleanup.sh"], "expected 45-cdebug.sh"),
            (
                ["00-base-strip.sh", "40-docker-runtime.sh", "45-cdebug.sh", "45-cdebug.sh", "99-cleanup.sh"],
                "expected 45-cdebug.sh",
            ),
            (["00-base-strip.sh", "45-cdebug.sh", "50-k8s-runtime.sh", "99-cleanup.sh"], "expected 45-cdebug.sh"),
            (["00-base-strip.sh", "45-cdebug.sh", "99-cleanup.sh"], "unexpected 45-cdebug.sh"),
            (
                ["00-base-strip.sh", "34-gpu-nvidia-mainstream.sh", "38-gpu-nvidia-cdi.sh", "99-cleanup.sh"],
                "29-gpu-nvidia-toolkit-repository.sh",
            ),
            (["00-base-strip.sh", "29-gpu-nvidia-toolkit-repository.sh", "99-cleanup.sh"], "29-gpu-nvidia-toolkit"),
            (
                [
                    "00-base-strip.sh",
                    "29-gpu-nvidia-toolkit-repository.sh",
                    "35-gpu-nvidia-datacenter.sh",
                    "99-cleanup.sh",
                ],
                "38-gpu-nvidia-cdi.sh",
            ),
            (
                [
                    "00-base-strip.sh",
                    "29-gpu-nvidia-toolkit-repository.sh",
                    "36-gpu-nvidia-bleeding.sh",
                    "38-gpu-nvidia-cdi.sh",
                    "99-cleanup.sh",
                ],
                "38-gpu-nvidia-cdi.sh",
            ),
        ],
    )
    def test_shared_provisioner_wiring_refuses_planted_drift(self, scripts: list[str], expected_fragment: str) -> None:
        """Negative: planted pipeline wiring defects fail check_shared_provisioner_wiring."""
        errors = check_shared_provisioner_wiring({"planted-flavor": scripts}, "planted")
        assert any(expected_fragment in err for err in errors), f"Expected {expected_fragment!r} in {errors}"

    @pytest.mark.parametrize("marker", ["# {}", "// {}", "/* {} */"])
    def test_commented_packer_entry_is_not_active(self, marker: str) -> None:
        """Negative: a commented-out 45-cdebug.sh entry of docker-generic fails the wiring check."""
        head, name, block = BUILDS_PKR.read_text(encoding="utf-8").partition('name    = "docker-generic"')
        entry = '"${path.root}/provisioners/45-cdebug.sh",'
        assert entry in block.split("\nbuild {", 1)[0]
        pipelines = packer_pipelines(head + name + block.replace(entry, marker.format(entry), 1))
        active = packer_pipelines(BUILDS_PKR.read_text(encoding="utf-8"))
        want = active | {"docker-generic": [s for s in active["docker-generic"] if s != "45-cdebug.sh"]}
        assert pipelines == want != active
        errors = check_shared_provisioner_wiring(pipelines, "planted")
        assert len(errors) == 1 and errors[0].startswith("planted:docker-generic: expected 45-cdebug.sh at")

    @pytest.mark.parametrize("marker", ["// {}", "/* {} */"])
    def test_commented_go_provisioners_line_is_not_active(self, marker: str) -> None:
        """Negative: a commented Provisioners line does not hide an active list without 45-cdebug.sh."""
        head, flavor_id, block = GO_FLAVORS.read_text(encoding="utf-8").partition('"docker-generic"')
        line = re.search(r"Provisioners:\s*\[\]string\{[^}]+\},", block)
        assert line and '"45-cdebug.sh", ' in line.group(0)
        planted = marker.format(line.group(0)) + "\n" + line.group(0).replace('"45-cdebug.sh", ', "")
        pipelines = go_catalog_pipelines(head + flavor_id + block.replace(line.group(0), planted, 1))
        active = go_catalog_pipelines(GO_FLAVORS.read_text(encoding="utf-8"))
        want = active | {"docker-generic": [s for s in active["docker-generic"] if s != "45-cdebug.sh"]}
        assert pipelines == want != active
        errors = check_shared_provisioner_wiring(pipelines, "planted")
        assert len(errors) == 1 and errors[0].startswith("planted:docker-generic: expected 45-cdebug.sh at")

    def test_comment_markers_inside_strings_stay(self) -> None:
        """Boundary: a marker inside a quoted string is no comment, also after an escaped quote."""
        text = 'a = "https://x/#y" # gone\nb = "q\\"/* in */" /* gone */'
        assert strip_comments(text, HCL_TOKENS).split() == [
            "a",
            "=",
            '"https://x/#y"',
            "b",
            "=",
            '"q\\"/*',
            "in",
            '*/"',
        ]
        assert strip_comments("`// raw` // gone", GO_TOKENS).strip() == "`// raw`"
