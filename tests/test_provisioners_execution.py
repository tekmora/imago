# Copyright 2026 Lusoris
"""Automated verification suite executing shell provisioners in a hermetic mock sandbox.

Verifies runtime execution under 'set -euo pipefail', environment variable expansion,
package installation commands, service masking, and generated system configurations.
"""

import contextlib
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from tests.harness import mock_runner
from tests.harness.live import skip_or_fail
from tests.harness.mock_runner import GIT_BASH, MockSandbox
from tests.test_version_pins_consumed import manifest_pin_values

REPO_ROOT = Path(__file__).resolve().parent.parent
PROVISIONERS_DIR = REPO_ROOT / "packer" / "provisioners"
MANIFEST_PINS = manifest_pin_values()


def pin_env(*names: str) -> dict[str, str]:
    return {name: MANIFEST_PINS[name] for name in names}


ROCM_ENV = pin_env("DISTRO_RELEASE", "ROCM_VERSION", "ROCM_REPO", "ROCM_APT_SUITE")
DOCKER_ENV = pin_env("DISTRO_RELEASE")
K8S_ENV = pin_env("K8S_MAJOR_MINOR", "K8S_VERSION", "CRUN_VERSION", "IMG_PAUSE")
K3S_ENV = pin_env("K3S_VERSION")
PODMAN_ENV = pin_env("CRUN_VERSION")
CDEBUG_ENV = pin_env("CDEBUG_VERSION")
STARGZ_ENV = pin_env("STARGZ_VERSION")
ENROOT_ENV = pin_env("ENROOT_VERSION")
CST_ENV = pin_env("CST_VERSION")
NVIDIA_ENV = {
    "33-gpu-nvidia-legacy.sh": pin_env("NVIDIA_LEGACY_DRIVER", "CUDA_LEGACY"),
    "34-gpu-nvidia-mainstream.sh": pin_env("NVIDIA_MAINSTREAM_DRIVER", "CUDA_MAINSTREAM"),
}


def test_fixture_pins_match_versions_manifest() -> None:
    pins = manifest_pin_values()
    fixtures = {
        "ROCM_ENV": ROCM_ENV,
        "DOCKER_ENV": DOCKER_ENV,
        "K8S_ENV": K8S_ENV,
        "K3S_ENV": K3S_ENV,
        "PODMAN_ENV": PODMAN_ENV,
        "CDEBUG_ENV": CDEBUG_ENV,
        "STARGZ_ENV": STARGZ_ENV,
        "ENROOT_ENV": ENROOT_ENV,
        "CST_ENV": CST_ENV,
        **NVIDIA_ENV,
    }
    mismatches = [
        f"{fixture}.{name}: {value!r} != {pins[name]!r}"
        for fixture, env in fixtures.items()
        for name, value in env.items()
        if value != pins[name]
    ]
    assert not mismatches, "\n".join(mismatches)


def check_bash(bash: Path | None) -> None:
    """Skip, or in CI fail, when no bash runs the mock sandbox."""
    if not bash or not bash.exists():
        skip_or_fail(f"Bash required for mock execution tests, not found (got {bash})", os.environ)


@pytest.fixture
def require_bash():
    check_bash(GIT_BASH)


@pytest.fixture
def nvidia_ctk_on_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Stand in for a host executable and leave a marker beyond the sandbox if called."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    executable = bin_dir / "nvidia-ctk"
    executable.write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$*" > "$MOCK_CTK_HOST_WRITE"\n', encoding="utf-8")
    executable.chmod(0o755)
    marker = tmp_path / "nvidia-ctk-host-write"
    monkeypatch.setenv("PATH", str(bin_dir), prepend=os.pathsep)
    monkeypatch.setenv("MOCK_CTK_HOST_WRITE", marker.as_posix())
    return marker


class _FakeProcess:
    _handle = 9

    def __init__(self, pid: object, events: list[object]) -> None:
        self.pid = pid
        self._events = events

    def kill(self) -> None:
        self._events.append("process.kill")


# Information class 9, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE and the size of the structure in winnt.h.
LIMIT_CALL = ("limit", 9, 0x2000, 144 if sys.maxsize > 2**32 else 112)


class _FakeWindows:
    """Record the job calls; the call named by fail reports an error."""

    def __init__(self, events: list[object], fail: str = "") -> None:
        self._events = events
        self._fail = fail

    def CreateJobObjectW(self, _security: None, _name: None) -> int:  # noqa: N802
        self._events.append("create")
        return 77

    def SetInformationJobObject(self, _job: int, info_class: int, limits: Any, size: int) -> int:  # noqa: N802
        self._events.append(("limit", info_class, limits._obj.BasicLimitInformation.LimitFlags, size))
        return int(self._fail != "limit")

    def AssignProcessToJobObject(self, _job: int, _handle: int) -> int:  # noqa: N802
        self._events.append("assign")
        return int(self._fail != "assign")

    def TerminateJobObject(self, _job: int, _code: int) -> int:  # noqa: N802
        self._events.append("end")
        return 1

    def CloseHandle(self, handle: int) -> int:  # noqa: N802
        self._events.append(("close", handle))
        return 1

    def resume(self, _handle: int) -> None:
        self._events.append("resume")
        if self._fail == "resume":
            raise OSError("planted")


class TestProvisionersExecution:
    def test_00_base_strip_execution(self, tmp_path: Path, require_bash) -> None:
        """Verify 00-base-strip.sh executes cleanly, purges snapd, and hardens OpenSSH."""
        sandbox = MockSandbox(tmp_path)
        script = PROVISIONERS_DIR / "00-base-strip.sh"

        res = sandbox.run_script(script)
        assert res.returncode == 0, f"Script failed with stderr: {res.stderr}"

        # Assert OpenSSH config generated with dual-stack and CIS baseline
        ssh_conf = res.read_file("etc/ssh/sshd_config.d/00-hardened-sshd.conf")
        assert ssh_conf is not None, "00-hardened-sshd.conf was not created"
        assert "AddressFamily any" in ssh_conf
        assert "PermitRootLogin no" in ssh_conf
        assert "chacha20-poly1305" in ssh_conf

        # Assert package purge command
        apt_cmds = res.find_commands("apt-get")
        assert any("purge" in cmd and "snapd" in cmd for cmd in apt_cmds)
        assert any("purge" in cmd and "lxd" in cmd for cmd in apt_cmds)

    def test_20_kernel_sysctl_execution(self, tmp_path: Path, require_bash) -> None:
        """Verify 20-kernel-sysctl.sh sets BBR, syncookies, and kernel profiles."""
        sandbox = MockSandbox(tmp_path)
        script = PROVISIONERS_DIR / "20-kernel-sysctl.sh"

        res = sandbox.run_script(script, env_vars={"KERNEL_PROFILE": "ai-infer"})
        assert res.returncode == 0, f"Script failed with stderr: {res.stderr}"

        sysctl_conf = res.read_file("etc/sysctl.d/99-imago.conf")
        assert sysctl_conf is not None, "99-imago.conf was not created"
        assert "net.ipv4.tcp_syncookies = 1" in sysctl_conf
        assert "net.ipv4.tcp_congestion_control = bbr" in sysctl_conf
        assert "net.core.default_qdisc = fq" in sysctl_conf

        blacklist_conf = res.read_file("etc/modprobe.d/blacklist-uncommon.conf")
        assert blacklist_conf is not None
        assert "install dccp /bin/true" in blacklist_conf

    def test_25_baremetal_tuning_execution(self, tmp_path: Path, require_bash) -> None:
        """Verify 25-baremetal-tuning.sh requests parted and configures mq-deadline."""
        sandbox = MockSandbox(tmp_path)
        script = PROVISIONERS_DIR / "25-baremetal-tuning.sh"

        res = sandbox.run_script(script)
        assert res.returncode == 0, f"Script failed with stderr: {res.stderr}"

        # Assert parted package is requested, not partprobe
        apt_cmds = res.find_commands("apt-get")
        assert any("parted" in cmd for cmd in apt_cmds)
        assert not any("partprobe" in cmd for cmd in apt_cmds)

        udev_rules = res.read_file("etc/udev/rules.d/60-baremetal-storage.rules")
        assert udev_rules is not None
        assert "mq-deadline" in udev_rules

    def test_32_gpu_amd_rocm_dynamic_architecture(self, tmp_path: Path, require_bash) -> None:
        """Verify 32-gpu-amd-rocm.sh resolves architecture dynamically without hardcoding."""
        sandbox = MockSandbox(tmp_path, arch="arm64")
        script = PROVISIONERS_DIR / "32-gpu-amd-rocm.sh"

        res = sandbox.run_script(script, env_vars=ROCM_ENV)
        assert res.returncode == 0, f"Script failed with stderr: {res.stderr}"

        dpkg_cmds = res.find_commands("dpkg")
        assert any("--print-architecture" in cmd for cmd in dpkg_cmds)

    @pytest.mark.parametrize("unset", sorted(ROCM_ENV))
    def test_32_gpu_amd_rocm_refuses_a_missing_pin(self, tmp_path: Path, require_bash, unset: str) -> None:
        """Without a versions.json value the script stops before it fetches anything."""
        sandbox = MockSandbox(tmp_path)
        res = sandbox.run_script(PROVISIONERS_DIR / "32-gpu-amd-rocm.sh", env_vars={**ROCM_ENV, unset: ""})
        assert res.returncode != 0
        assert unset in res.stderr
        assert not res.find_commands("curl")

    def test_29_gpu_nvidia_toolkit_repository_positive(self, tmp_path: Path, require_bash) -> None:
        """Positive: installs libnvidia-container keyring, writes signed-by apt list, updates indexes."""
        res = MockSandbox(tmp_path).run_script(PROVISIONERS_DIR / "29-gpu-nvidia-toolkit-repository.sh")
        assert res.returncode == 0, f"Script failed with stderr: {res.stderr}"
        assert (res.sandbox_root / "usr/share/keyrings/nvidia-container-toolkit-keyring.gpg").exists()
        assert "/etc/apt/sources.list.d/nvidia-container-toolkit.list" in res.files_created
        keyring = "/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg"
        assert res.find_commands("sed") == [f"sed s#deb https://#deb [signed-by={keyring}] https://#g"]
        curl_cmds = res.find_commands("curl")
        assert any("libnvidia-container/gpgkey" in cmd for cmd in curl_cmds)
        assert any("nvidia-container-toolkit.list" in cmd for cmd in curl_cmds)
        assert "apt-get update" in res.commands_log

    @pytest.mark.parametrize("failing_cmd", ["curl", "apt-get"])
    def test_29_gpu_nvidia_toolkit_repository_negative(self, tmp_path: Path, require_bash, failing_cmd: str) -> None:
        """Negative: curl or apt-get failure aborts repository setup under set -euo pipefail."""
        res = MockSandbox(tmp_path).run_script(
            PROVISIONERS_DIR / "29-gpu-nvidia-toolkit-repository.sh", env_vars={"MOCK_FAIL": failing_cmd}
        )
        assert res.returncode != 0
        if failing_cmd == "curl":
            assert not res.find_commands("apt-get")

    def test_29_gpu_nvidia_toolkit_repository_boundary_rerun(self, tmp_path: Path, require_bash) -> None:
        """Boundary: re-running when keyring and list already exist overwrites cleanly."""
        sandbox = MockSandbox(tmp_path)
        first = sandbox.run_script(PROVISIONERS_DIR / "29-gpu-nvidia-toolkit-repository.sh")
        second = sandbox.run_script(PROVISIONERS_DIR / "29-gpu-nvidia-toolkit-repository.sh")
        assert first.returncode == 0 and second.returncode == 0
        # The sandbox journal accumulates, so the first run's entries are cut off here.
        rerun = second.commands_log[len(first.commands_log) :]
        gpg = [cmd for cmd in rerun if cmd.startswith("gpg ")]
        assert len(gpg) == 1 and "--yes" in gpg[0].split()

    @pytest.mark.parametrize(("script", "env"), sorted(NVIDIA_ENV.items()))
    def test_nvidia_driver_branch_logs_its_cuda_label(
        self, tmp_path: Path, require_bash, nvidia_ctk_on_path: Path, script: str, env: dict[str, str]
    ) -> None:
        """The legacy and mainstream branches read their CUDA pin and log it with the driver branch."""
        sandbox = MockSandbox(tmp_path)
        res = sandbox.run_script(PROVISIONERS_DIR / script, env_vars=env)
        assert res.returncode == 0, f"Script failed with stderr: {res.stderr}"
        branch = next(value for name, value in env.items() if name.startswith("NVIDIA_"))
        cuda = next(value for name, value in env.items() if name.startswith("CUDA_"))
        assert f"branch {branch} (CUDA {cuda})" in res.stdout
        assert any(f"nvidia-headless-{branch}" in cmd for cmd in res.find_commands("apt-get"))

        res_cdi = sandbox.run_script(PROVISIONERS_DIR / "38-gpu-nvidia-cdi.sh")
        assert res_cdi.returncode == 0, f"CDI script failed with stderr: {res_cdi.stderr}"
        assert res_cdi.find_commands("nvidia-ctk") == ["nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml"]
        assert "usermod -aG render,video ubuntu" in res_cdi.commands_log

    def test_nvidia_cdi_failure_warns_without_running_the_path_executable(
        self, tmp_path: Path, require_bash, nvidia_ctk_on_path: Path
    ) -> None:
        """An executable on PATH cannot escape the sandbox, even when the mock fails."""
        res = MockSandbox(tmp_path).run_script(
            PROVISIONERS_DIR / "38-gpu-nvidia-cdi.sh", env_vars={"MOCK_FAIL": "nvidia-ctk"}
        )

        assert not nvidia_ctk_on_path.exists(), "The executable on PATH wrote outside the sandbox"
        assert res.find_commands("nvidia-ctk") == ["nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml"]
        assert "nvidia-ctk cdi generate returned non-zero" in res.stderr
        assert res.returncode == 0, res.stderr

    def test_38_gpu_nvidia_cdi_boundary_without_nvidia_ctk(self, tmp_path: Path, require_bash) -> None:
        """Boundary: when nvidia-ctk is absent, 38 skips CDI generation and still configures groups."""
        res = MockSandbox(tmp_path).run_script(
            PROVISIONERS_DIR / "38-gpu-nvidia-cdi.sh",
            env_vars={"MOCK_NO_NVIDIA_CTK": "1", "PATH": str(tmp_path)},
        )
        assert res.returncode == 0, res.stderr
        assert not res.find_commands("nvidia-ctk")
        assert "nvidia-ctk" not in res.stderr, "38 tried to run a missing nvidia-ctk"
        assert "usermod -aG render,video ubuntu" in res.commands_log

    @pytest.mark.parametrize(
        ("script", "unset"), [(script, name) for script, env in sorted(NVIDIA_ENV.items()) for name in sorted(env)]
    )
    def test_nvidia_driver_branch_refuses_a_missing_pin(
        self, tmp_path: Path, require_bash, script: str, unset: str
    ) -> None:
        """Without a versions.json value the script stops before it installs a package."""
        env = {**NVIDIA_ENV[script], unset: ""}
        res = MockSandbox(tmp_path).run_script(PROVISIONERS_DIR / script, env_vars=env)
        assert res.returncode != 0
        assert unset in res.stderr
        assert not res.find_commands("apt-get")

    def test_40_docker_runtime_execution(self, tmp_path: Path, require_bash) -> None:
        """Verify 40-docker-runtime.sh generates daemon.json and uses dynamic arch."""
        sandbox = MockSandbox(tmp_path, arch="amd64")
        script = PROVISIONERS_DIR / "40-docker-runtime.sh"

        res = sandbox.run_script(script, env_vars=DOCKER_ENV)
        assert res.returncode == 0, f"Script failed with stderr: {res.stderr}"

        daemon_json = res.read_file("etc/docker/daemon.json")
        assert daemon_json is not None
        assert "log-driver" in daemon_json
        assert "max-size" in daemon_json

    @pytest.mark.parametrize(("mock_arch", "asset_arch"), [("amd64", "amd64"), ("arm64", "arm64")])
    def test_45_cdebug_positive(self, tmp_path: Path, require_bash, mock_arch: str, asset_arch: str) -> None:
        """Positive: 45-cdebug.sh downloads the pinned release tarball for amd64 and arm64."""
        res = MockSandbox(tmp_path, arch=mock_arch).run_script(PROVISIONERS_DIR / "45-cdebug.sh", env_vars=CDEBUG_ENV)
        assert res.returncode == 0, f"Script failed with stderr: {res.stderr}"
        ver = CDEBUG_ENV["CDEBUG_VERSION"]
        assert any(f"v{ver}/cdebug_linux_{asset_arch}.tar.gz" in cmd for cmd in res.find_commands("curl"))
        assert any("-xz -C /usr/local/bin cdebug" in cmd for cmd in res.find_commands("tar"))
        assert "chmod 755 /usr/local/bin/cdebug" in res.commands_log

    def test_45_cdebug_negative_download_failure(self, tmp_path: Path, require_bash) -> None:
        """Negative: a failed cdebug download exits nonzero and never runs chmod."""
        res = MockSandbox(tmp_path).run_script(
            PROVISIONERS_DIR / "45-cdebug.sh", env_vars={**CDEBUG_ENV, "MOCK_FAIL": "curl"}
        )
        assert res.returncode != 0
        assert "could not be installed" in res.stderr
        assert not res.find_commands("chmod")

    def test_45_cdebug_boundary_unsupported_arch(self, tmp_path: Path, require_bash) -> None:
        """Boundary: unsupported architecture returns 0 without downloading anything."""
        res = MockSandbox(tmp_path, arch="riscv64").run_script(PROVISIONERS_DIR / "45-cdebug.sh", env_vars=CDEBUG_ENV)
        assert res.returncode == 0, res.stderr
        assert not res.find_commands("curl")
        assert not res.find_commands("tar")
        assert not res.find_commands("chmod")

    @pytest.mark.parametrize("unset", sorted(K8S_ENV))
    def test_50_k8s_runtime_refuses_a_missing_pin(self, tmp_path: Path, require_bash, unset: str) -> None:
        """Without a versions.json pin the script stops before it installs anything."""
        res = MockSandbox(tmp_path).run_script(PROVISIONERS_DIR / "50-k8s-runtime.sh", env_vars={**K8S_ENV, unset: ""})
        assert res.returncode != 0
        assert unset in res.stderr
        assert not res.find_commands("apt-get")

    @pytest.mark.parametrize(
        ("script", "env", "unset"),
        [
            pytest.param("40-docker-runtime.sh", DOCKER_ENV, "DISTRO_RELEASE", id="docker-release"),
            pytest.param("41-podman-runtime.sh", PODMAN_ENV, "CRUN_VERSION", id="podman-crun"),
            pytest.param("45-cdebug.sh", CDEBUG_ENV, "CDEBUG_VERSION", id="cdebug-version"),
            pytest.param("52-k3s-runtime.sh", K3S_ENV, "K3S_VERSION", id="k3s-version"),
        ],
    )
    @pytest.mark.usefixtures("require_bash")
    def test_container_runtimes_refuse_missing_pins(
        self, tmp_path: Path, script: str, env: dict[str, str], unset: str
    ) -> None:
        res = MockSandbox(tmp_path).run_script(PROVISIONERS_DIR / script, env_vars={**env, unset: ""})
        assert res.returncode != 0
        assert f"{unset} must come from versions.json" in res.stderr
        assert not res.find_commands("curl")

    def test_50_k8s_runtime_pins_the_kubernetes_patch_release(self, tmp_path: Path, require_bash) -> None:
        """kubelet, kubeadm and kubectl install at the K8S_VERSION patch release, not the channel head."""
        res = MockSandbox(tmp_path).run_script(PROVISIONERS_DIR / "50-k8s-runtime.sh", env_vars=K8S_ENV)
        assert res.returncode == 0, f"Script failed with stderr: {res.stderr}"
        installs = [cmd for cmd in res.find_commands("apt-get") if "kubeadm" in cmd]
        assert len(installs) == 1
        for package in ("kubelet", "kubeadm", "kubectl"):
            assert f"{package}={K8S_ENV['K8S_VERSION']}-*" in installs[0]

    @pytest.mark.parametrize(
        ("script", "env"),
        [("50-k8s-runtime.sh", K8S_ENV), ("41-podman-runtime.sh", PODMAN_ENV)],
    )
    @pytest.mark.parametrize("relation", ["older", "equal", "newer"])
    @pytest.mark.usefixtures("require_bash")
    def test_crun_archive_release_meets_the_pin(
        self, tmp_path: Path, script: str, env: dict[str, str], relation: str
    ) -> None:
        """An archive crun older than CRUN_VERSION fails the build; the pin itself and newer pass."""
        pin = env["CRUN_VERSION"]
        archive = {"older": f"0~{pin}", "equal": pin, "newer": f"{pin}+test"}[relation]
        res = MockSandbox(tmp_path).run_script(
            PROVISIONERS_DIR / script, env_vars={**env, "MOCK_CRUN_VERSION": archive}
        )
        assert (res.returncode == 0) == (relation != "older"), res.stderr
        if relation == "older":
            assert f"crun {archive} from the archive is older than the pinned {pin}" in res.stderr

    def test_50_k8s_runtime_containerd2_cri(self, tmp_path: Path, require_bash) -> None:
        """Verify 50-k8s-runtime.sh generates containerd 2.x CRI runtime schema with crun."""
        sandbox = MockSandbox(tmp_path)
        script = PROVISIONERS_DIR / "50-k8s-runtime.sh"

        res = sandbox.run_script(script, env_vars=K8S_ENV)
        assert res.returncode == 0, f"Script failed with stderr: {res.stderr}"

        containerd_conf = res.read_file("etc/containerd/config.toml")
        assert containerd_conf is not None
        assert "crun" in containerd_conf
        assert 'plugins."io.containerd.cri.v1.runtime".containerd.runtimes.crun' in containerd_conf

    def test_51_stargz_snapshotter_execution(self, tmp_path: Path, require_bash) -> None:
        """Verify 51-stargz-snapshotter.sh configures service and containerd proxy plugin idempotently."""
        sandbox = MockSandbox(tmp_path)
        script = PROVISIONERS_DIR / "51-stargz-snapshotter.sh"

        res = sandbox.run_script(script, env_vars=STARGZ_ENV)
        assert res.returncode == 0, f"Script failed with stderr: {res.stderr}"

        # containerd config has proxy plugin block
        containerd_conf = res.read_file("etc/containerd/config.toml")
        assert containerd_conf is not None
        assert "[proxy_plugins.stargz]" in containerd_conf
        assert 'type = "snapshot"' in containerd_conf
        assert 'address = "/run/containerd-stargz-grpc/containerd-stargz-grpc.sock"' in containerd_conf

        # Systemd service and config created
        svc = res.read_file("etc/systemd/system/stargz-snapshotter.service")
        assert svc is not None
        assert "ExecStart=/usr/local/bin/containerd-stargz-grpc" in svc
        assert "--log-level=info" in svc

        cfg = res.read_file("etc/containerd-stargz-grpc/config.toml")
        assert cfg is not None

        sys_cmds = res.find_commands("systemctl")
        assert any("enable" in cmd and "stargz-snapshotter" in cmd for cmd in sys_cmds)

        # Idempotency check: second run should not duplicate the proxy plugin block
        res2 = sandbox.run_script(script, env_vars=STARGZ_ENV)
        assert res2.returncode == 0
        containerd_conf2 = res2.read_file("etc/containerd/config.toml")
        assert containerd_conf2.count("[proxy_plugins.stargz]") == 1

    def test_51_stargz_snapshotter_checksum_mismatch(self, tmp_path: Path, require_bash) -> None:
        """Negative: checksum mismatch must fail closed and install nothing."""
        sandbox = MockSandbox(tmp_path)
        script = PROVISIONERS_DIR / "51-stargz-snapshotter.sh"

        res = sandbox.run_script(script, env_vars={**STARGZ_ENV, "MOCK_MISMATCH_SHA": "1"})
        assert res.returncode != 0
        assert "Checksum verification failed" in res.stderr
        assert res.read_file("etc/containerd/config.toml") is None
        assert res.read_file("etc/systemd/system/stargz-snapshotter.service") is None

    def test_51_stargz_snapshotter_boundaries(self, tmp_path: Path, require_bash) -> None:
        """Boundary: unknown architecture and missing STARGZ_VERSION must fail nonzero."""
        script = PROVISIONERS_DIR / "51-stargz-snapshotter.sh"

        # Boundary 1: unknown arch
        sandbox_mips = MockSandbox(tmp_path / "mips", arch="mips64")
        res_mips = sandbox_mips.run_script(script, env_vars=STARGZ_ENV)
        assert res_mips.returncode != 0
        assert "Unsupported architecture" in res_mips.stderr

        # Boundary 2: missing STARGZ_VERSION
        sandbox_no_ver = MockSandbox(tmp_path / "no_ver")
        res_no_ver = sandbox_no_ver.run_script(script, env_vars={"STARGZ_VERSION": ""})
        assert res_no_ver.returncode != 0

    def test_62_hpc_enroot_execution(self, tmp_path: Path, require_bash) -> None:
        """Positive: apt-get called with both ./debs and version verification succeeds."""
        sandbox = MockSandbox(tmp_path)
        script = PROVISIONERS_DIR / "62-hpc-enroot.sh"

        res = sandbox.run_script(script, env_vars=ENROOT_ENV)
        assert res.returncode == 0, f"Script failed with stderr: {res.stderr}"

        apt_cmds = res.find_commands("apt-get")
        pin = ENROOT_ENV["ENROOT_VERSION"]
        assert any(
            "install" in cmd and f"enroot_{pin}-1_amd64.deb" in cmd and f"enroot+caps_{pin}-1_amd64.deb" in cmd
            for cmd in apt_cmds
        )

    def test_62_hpc_enroot_version_mismatch(self, tmp_path: Path, require_bash) -> None:
        """Negative: version mismatch fails closed."""
        sandbox = MockSandbox(tmp_path)
        script = PROVISIONERS_DIR / "62-hpc-enroot.sh"

        res = sandbox.run_script(script, env_vars={**ENROOT_ENV, "MOCK_ENROOT_VERSION": "1.0.0"})
        assert res.returncode != 0
        assert "enroot version check failed" in res.stderr

    def test_62_hpc_enroot_boundaries(self, tmp_path: Path, require_bash) -> None:
        """Boundary: missing ENROOT_VERSION must fail nonzero."""
        sandbox = MockSandbox(tmp_path)
        script = PROVISIONERS_DIR / "62-hpc-enroot.sh"

        res = sandbox.run_script(script, env_vars={"ENROOT_VERSION": ""})
        assert res.returncode != 0

    @pytest.mark.parametrize(("role", "unit"), [("server", "k3s.service"), ("agent", "k3s-agent.service")])
    def test_52_k3s_installs_the_unit_disabled(self, tmp_path: Path, require_bash, role: str, unit: str) -> None:
        """The installer never enables the unit; a disabled unit passes the check (systemctl is-enabled fails)."""
        sandbox = MockSandbox(tmp_path)
        res = sandbox.run_script(
            PROVISIONERS_DIR / "52-k3s-runtime.sh",
            env_vars={**K3S_ENV, "K3S_ROLE": role, "MOCK_FAIL": "systemctl"},
        )
        assert res.returncode == 0, f"Script failed with stderr: {res.stderr}"
        installs = res.find_commands("sh")
        assert len(installs) == 1, installs
        assert "SKIP_ENABLE=true" in installs[0]
        assert "SKIP_START=true" in installs[0]
        assert f"systemctl is-enabled --quiet {unit}" in res.commands_log

    @pytest.mark.parametrize(("role", "unit"), [("server", "k3s.service"), ("agent", "k3s-agent.service")])
    def test_52_k3s_refuses_an_enabled_unit(self, tmp_path: Path, require_bash, role: str, unit: str) -> None:
        """Negative: the mocked systemctl reports the unit enabled, so the build stops (run 39140519699)."""
        sandbox = MockSandbox(tmp_path)
        res = sandbox.run_script(PROVISIONERS_DIR / "52-k3s-runtime.sh", env_vars={**K3S_ENV, "K3S_ROLE": role})
        assert res.returncode != 0, "an enabled k3s unit passed the provisioner"
        assert f"{unit} is enabled" in res.stderr

    def test_75_appliance_vision_cdi_version(self, tmp_path: Path, require_bash) -> None:
        """Verify 75-appliance-vision.sh writes CDI specification with version '0.6.0'."""
        sandbox = MockSandbox(tmp_path)
        script = PROVISIONERS_DIR / "75-appliance-vision.sh"

        res = sandbox.run_script(script)
        assert res.returncode == 0, f"Script failed with stderr: {res.stderr}"

        cdi_spec = res.read_file("etc/cdi/coral.yaml")
        assert cdi_spec is not None
        assert 'cdiVersion: "0.6.0"' in cdi_spec

    def test_79_appliance_game_architecture_guard(self, tmp_path: Path, require_bash) -> None:
        """Verify 79-appliance-game.sh only adds i386 on amd64 and bypasses on arm64."""
        # Scenario 1: amd64 host
        sandbox_amd64 = MockSandbox(tmp_path / "amd64", arch="amd64")
        script = PROVISIONERS_DIR / "79-appliance-game.sh"
        res_amd64 = sandbox_amd64.run_script(script)
        assert res_amd64.returncode == 0
        dpkg_cmds_amd64 = res_amd64.find_commands("dpkg")
        assert any("--add-architecture i386" in cmd for cmd in dpkg_cmds_amd64)

        # Scenario 2: arm64 host
        sandbox_arm64 = MockSandbox(tmp_path / "arm64", arch="arm64")
        res_arm64 = sandbox_arm64.run_script(script)
        assert res_arm64.returncode == 0
        dpkg_cmds_arm64 = res_arm64.find_commands("dpkg")
        assert not any("--add-architecture i386" in cmd for cmd in dpkg_cmds_arm64)

    def test_80_netboot_initrd_execution(self, tmp_path: Path, require_bash) -> None:
        """Verify 80-netboot-initrd.sh installs imago-netroot module and runs dracut."""
        sandbox = MockSandbox(tmp_path)
        script = PROVISIONERS_DIR / "80-netboot-initrd.sh"
        res = sandbox.run_script(script)
        assert res.returncode == 0, f"Script failed with stderr: {res.stderr}"

        setup_sh = res.read_file("usr/lib/dracut/modules.d/95imago-netroot/module-setup.sh")
        assert setup_sh is not None, "module-setup.sh was not installed"
        assert "dmsquash-live" in setup_sh

        verify_sh = res.read_file("usr/lib/dracut/modules.d/95imago-netroot/imago-netroot-verify.sh")
        assert verify_sh is not None, "imago-netroot-verify.sh was not installed"
        assert "imago.root-sha256=" in verify_sh

        dracut_cmds = res.find_commands("dracut")
        assert len(dracut_cmds) >= 1
        assert any("--no-hostonly" in cmd and "imago-netboot" in cmd for cmd in dracut_cmds)

        assert any("lsinitrd /boot/imago-netboot.initrd" in cmd for cmd in res.find_commands("lsinitrd"))
        links = [c for c in res.find_commands("ln") if c.endswith(" /boot/imago-netboot.vmlinuz")]
        assert links == ["ln -sfn vmlinuz-6.10-test /boot/imago-netboot.vmlinuz"]
        assert any(cmd.endswith(" 6.10-test") for cmd in dracut_cmds)

    def test_sandbox_hides_host_system_paths(self, tmp_path: Path, require_bash) -> None:
        """A path every Linux host carries is absent for a provisioner until the sandbox holds it."""
        script = tmp_path / "probe.sh"
        script.write_text(
            "if [ -f /etc/hosts ]; then echo bracket; fi\n"
            "if test -f /etc/hosts; then echo test; fi\n"
            "find /etc -maxdepth 1 -name hosts\n",
            encoding="utf-8",
            newline="\n",
        )
        sandbox = MockSandbox(tmp_path / "sandbox")
        (sandbox.sandbox_root / "etc").mkdir()

        hidden = sandbox.run_script(script)
        assert (hidden.returncode, hidden.stdout) == (0, ""), hidden.stderr

        (sandbox.sandbox_root / "etc/hosts").write_text("sandbox\n", encoding="utf-8")
        seen = sandbox.run_script(script)
        assert seen.stdout.splitlines()[:2] == ["bracket", "test"], seen.stderr
        assert seen.stdout.splitlines()[2].endswith("/rootfs/etc/hosts")

    def test_sandbox_deletes_and_truncates_only_its_own_tree(self, tmp_path: Path, require_bash) -> None:
        """The probe directory exists in no host tree, so a missed redirect fails instead of writing."""
        script = tmp_path / "probe.sh"
        script.write_text(
            "sudo truncate -s 0 /etc/imago-sandbox-probe/keep.id\n"
            "sudo find /etc/imago-sandbox-probe -maxdepth 1 -type f -name '*.sources' -delete\n",
            encoding="utf-8",
            newline="\n",
        )
        sandbox = MockSandbox(tmp_path / "sandbox")
        probe = sandbox.sandbox_root / "etc/imago-sandbox-probe"
        probe.mkdir(parents=True)
        (probe / "stale.sources").write_text("pool\n", encoding="utf-8")
        (probe / "keep.id").write_text("id\n", encoding="utf-8")

        res = sandbox.run_script(script)

        assert res.returncode == 0, res.stderr
        assert sorted(entry.name for entry in probe.iterdir()) == ["keep.id"]
        assert (probe / "keep.id").read_bytes() == b""

    def test_sandbox_delete_and_truncate_preserve_host_canary(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, require_bash
    ) -> None:
        """Canary under tmp_path catches unredirected /etc find/truncate without touching real /etc."""
        host_canary = tmp_path / "host-canary"
        host_canary.mkdir()
        host_file = host_canary / "canary.conf"
        host_file.write_bytes(b"host-canary\n")

        # sandbox_path passes tmp_path through by design (for mktemp), so PATH wrappers map any
        # unredirected /etc/imago-sandbox-canary call to host_canary instead of real /etc.
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        for tool in ("find", "truncate"):
            wrapper = bin_dir / tool
            wrapper.write_text(
                "#!/usr/bin/env bash\n"
                "args=()\n"
                'for arg in "$@"; do\n'
                '  case "$arg" in\n'
                '    /etc/imago-sandbox-canary*) args+=("${MOCK_CANARY_DIR}${arg#/etc/imago-sandbox-canary}") ;;\n'
                '    *) args+=("$arg") ;;\n'
                "  esac\n"
                "done\n"
                f'PATH="${{PATH#*:}}" exec {tool} "${{args[@]}}"\n',
                encoding="utf-8",
                newline="\n",
            )
            wrapper.chmod(0o755)
        monkeypatch.setenv("PATH", str(bin_dir), prepend=os.pathsep)
        monkeypatch.setenv("MOCK_CANARY_DIR", host_canary.as_posix())

        sandbox = MockSandbox(tmp_path / "sandbox")
        sandbox_dir = sandbox.sandbox_root / "etc/imago-sandbox-canary"
        sandbox_dir.mkdir(parents=True)
        sandbox_file = sandbox_dir / "canary.conf"
        sandbox_file.write_bytes(b"sandbox-copy\n")

        truncate_probe = tmp_path / "truncate-probe.sh"
        truncate_probe.write_text("sudo truncate -s 0 /etc/imago-sandbox-canary/canary.conf\n", encoding="utf-8")
        res_trunc = sandbox.run_script(truncate_probe)
        assert res_trunc.returncode == 0, res_trunc.stderr
        assert sandbox_file.read_bytes() == b""
        assert host_file.read_bytes() == b"host-canary\n"

        delete_probe = tmp_path / "delete-probe.sh"
        delete_probe.write_text(
            "sudo find /etc/imago-sandbox-canary -maxdepth 1 -type f -name 'canary.conf' -delete\n",
            encoding="utf-8",
        )
        res_del = sandbox.run_script(delete_probe)
        assert res_del.returncode == 0, res_del.stderr
        assert not sandbox_file.exists()
        assert host_file.read_bytes() == b"host-canary\n"

    @pytest.mark.skipif(not hasattr(os, "killpg"), reason="POSIX process-group signal requires os.killpg")
    def test_sandbox_timeout_kills_child_processes(self, tmp_path: Path, require_bash) -> None:
        """On timeout the sandbox signals the whole session so background children do not survive."""
        pid_file = tmp_path / "child.pid"
        script = tmp_path / "blocking.sh"
        script.write_text(
            f'sleep 30 &\nchild=$!\nprintf "%s\\n" "$child" > "{pid_file.as_posix()}"\nwait "$child"\n',
            encoding="utf-8",
            newline="\n",
        )
        sandbox = MockSandbox(tmp_path / "sandbox")
        child_pid: int | None = None
        try:
            # A loaded host can need longer than the first bound to start the child at all.
            for bound in (3, 20):
                with pytest.raises(subprocess.TimeoutExpired):
                    sandbox.run_script(script, timeout=bound)
                if pid_file.is_file() and pid_file.read_text(encoding="utf-8").strip():
                    break
            child_pid = int(pid_file.read_text(encoding="utf-8").strip())
            gone = False
            for _ in range(50):
                try:
                    os.kill(child_pid, 0)
                except ProcessLookupError:
                    gone = True
                    break
                time.sleep(0.05)
            assert gone, f"child pid {child_pid} survived sandbox timeout"
        finally:
            if child_pid is not None and child_pid > 1:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(child_pid, signal.SIGKILL)

    @pytest.mark.skipif(sys.platform != "win32", reason="job objects exist only on Windows")
    def test_win32_sandbox_timeout_ends_orphaned_children(self, tmp_path: Path, require_bash) -> None:
        """Git Bash children have no living parent; the timeout must end them and must not wait for them."""
        started, late = tmp_path / "started", tmp_path / "late"
        script = tmp_path / "blocking.sh"
        child = f'echo started > "{started.as_posix()}"; sleep 8; echo late > "{late.as_posix()}"'
        script.write_text(f"({child}) &\nsleep 30\n", encoding="utf-8", newline="\n")
        start = time.monotonic()
        with pytest.raises(subprocess.TimeoutExpired):
            MockSandbox(tmp_path / "sandbox").run_script(script, timeout=4)
        assert time.monotonic() - start < 7, "a surviving child kept the output pipes open"
        assert started.exists(), "the background child never ran, so its end proves nothing"
        time.sleep(max(0.0, start + 14 - time.monotonic()))
        assert not late.exists(), "a background child survived the sandbox timeout"

    @pytest.mark.parametrize(("job", "expected"), [(77, [("job", 77), "process.kill"]), (None, ["process.kill"])])
    def test_kill_without_process_groups_ends_the_job_first(
        self, monkeypatch: pytest.MonkeyPatch, job: int | None, expected: list[object]
    ) -> None:
        events: list[object] = []
        monkeypatch.delattr(mock_runner.os, "killpg", raising=False)
        monkeypatch.setattr(mock_runner, "_end_windows_job", lambda handle: events.append(("job", handle)))

        assert mock_runner._kill_process_group(_FakeProcess(4321, events), job) is False  # type: ignore[arg-type]
        assert events == expected

    def test_failed_job_end_still_kills_the_process_and_is_reported(self, monkeypatch: pytest.MonkeyPatch) -> None:
        events: list[object] = []

        def failing_end(_job: int) -> None:
            raise OSError("planted")

        monkeypatch.delattr(mock_runner.os, "killpg", raising=False)
        monkeypatch.setattr(mock_runner, "_end_windows_job", failing_end)

        with pytest.raises(OSError, match="planted"):
            mock_runner._kill_process_group(_FakeProcess(4321, events), 77)  # type: ignore[arg-type]
        assert events == ["process.kill"]

    @pytest.mark.parametrize("original", [subprocess.TimeoutExpired("bash", 1), KeyboardInterrupt()])
    @pytest.mark.parametrize("stage", ["job", "wait"])
    def test_failed_cleanup_is_a_note_on_the_original_exception(
        self, monkeypatch: pytest.MonkeyPatch, original: BaseException, stage: str
    ) -> None:
        """A cleanup that fails must not hide why the sandbox ended."""
        events: list[object] = []
        kernel32 = _FakeWindows(events)
        monkeypatch.setattr(mock_runner.sys, "platform", "win32")
        monkeypatch.delattr(mock_runner.os, "killpg", raising=False)
        monkeypatch.setattr(mock_runner, "_kernel32", lambda: kernel32)
        monkeypatch.setattr(mock_runner, "_open_windows_job", lambda _process: 77)
        monkeypatch.setattr(mock_runner, "_resume_windows_process", lambda _handle: None)

        def end_job(_job: int) -> None:
            if stage == "job":
                raise OSError("planted")

        monkeypatch.setattr(mock_runner, "_end_windows_job", end_job)
        process = _FakeProcess(4321, events)
        outcomes: list[BaseException] = [original, subprocess.TimeoutExpired("planted", 5)]

        def ended(timeout: float) -> tuple[str, str]:
            raise outcomes.pop(0)

        process.communicate = process.wait = ended  # type: ignore[attr-defined]
        with pytest.raises(type(original)) as caught:
            mock_runner._communicate(process, 1)  # type: ignore[arg-type]
        assert caught.value is original
        assert len(original.__notes__) == 1
        assert "cleanup failed" in original.__notes__[0]
        assert "planted" in original.__notes__[0]
        assert events == ["process.kill", ("close", 77)]
        del original.__notes__

    @pytest.mark.parametrize(
        ("fail", "expected"),
        [
            ("", ["create", LIMIT_CALL, "assign", "resume", "communicate", ("close", 77)]),
            ("limit", ["create", LIMIT_CALL, ("close", 77), "process.kill", ("wait", 5)]),
            ("assign", ["create", LIMIT_CALL, "assign", ("close", 77), "process.kill", ("wait", 5)]),
            ("resume", ["create", LIMIT_CALL, "assign", "resume", "end", "process.kill", ("wait", 5), ("close", 77)]),
        ],
    )
    def test_process_runs_only_once_the_caller_holds_its_job(
        self, monkeypatch: pytest.MonkeyPatch, fail: str, expected: list[object]
    ) -> None:
        events: list[object] = []
        windows = _FakeWindows(events, fail)
        monkeypatch.setattr(mock_runner.sys, "platform", "win32")
        monkeypatch.delattr(mock_runner.os, "killpg", raising=False)
        monkeypatch.setattr(mock_runner, "_kernel32", lambda: windows)
        monkeypatch.setattr(mock_runner, "_resume_windows_process", windows.resume)
        monkeypatch.setattr(mock_runner.ctypes, "get_last_error", lambda: 5, raising=False)
        monkeypatch.setattr(mock_runner.ctypes, "WinError", lambda code: OSError(code, "planted"), raising=False)
        process: Any = _FakeProcess(4321, events)
        process.wait = lambda timeout: events.append(("wait", timeout))
        process.communicate = lambda timeout: events.append("communicate")
        with pytest.raises(OSError, match="planted") if fail else contextlib.nullcontext():
            mock_runner._communicate(process, 1)
        assert events == expected

    def test_failed_kill_is_reported(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def failing_kill() -> None:
            raise PermissionError("planted")

        monkeypatch.delattr(mock_runner.os, "killpg", raising=False)
        process = _FakeProcess(4321, [])
        process.kill = failing_kill  # type: ignore[method-assign]
        original = KeyboardInterrupt()
        mock_runner._end_after(original, process, None)  # type: ignore[arg-type]
        assert original.__notes__ == ["cleanup failed: PermissionError('planted')"]

    @pytest.mark.parametrize(("platform", "flags"), [("win32", 0x4), ("linux", 0)])
    def test_only_windows_starts_the_shell_suspended(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str, flags: int
    ) -> None:
        started: list[object] = []

        def record(_cmd: list[str], **kwargs: object) -> None:
            started.append(kwargs["creationflags"])
            raise OSError("planted")

        sandbox = MockSandbox(tmp_path)
        monkeypatch.setattr(mock_runner, "BASH_BIN", Path(__file__))
        monkeypatch.setattr(mock_runner.sys, "platform", platform)
        monkeypatch.setattr(mock_runner.subprocess, "Popen", record)
        with pytest.raises(OSError, match="planted"):
            sandbox.run_script(tmp_path / "script.sh")
        assert started == [flags]

    @pytest.mark.skipif(not hasattr(os, "killpg"), reason="POSIX process-group signal requires os.killpg")
    def test_linux_kill_process_group_never_ends_a_job(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """On Linux no job is ended, whether os.killpg signals a group or falls back to process.kill()."""
        events: list[object] = []
        monkeypatch.setattr(mock_runner.sys, "platform", "linux")
        monkeypatch.setattr(mock_runner, "_end_windows_job", lambda handle: events.append(("job", handle)))
        monkeypatch.setattr(mock_runner.os, "getpgrp", lambda: 9999, raising=False)
        monkeypatch.setattr(
            mock_runner.os, "killpg", lambda pgid, sig: events.append(("killpg", pgid, sig)), raising=False
        )

        assert mock_runner._kill_process_group(_FakeProcess(4321, events)) is True  # type: ignore[arg-type]
        assert events == [("killpg", 4321, signal.SIGKILL)]

        events.clear()
        monkeypatch.delattr(mock_runner.os, "killpg", raising=False)
        assert mock_runner._kill_process_group(_FakeProcess(4321, events)) is False  # type: ignore[arg-type]
        assert events == ["process.kill"]

    def test_netboot_without_a_kernel_stops_before_dracut(self, tmp_path: Path, require_bash) -> None:
        sandbox = MockSandbox(tmp_path)
        modules = sandbox.sandbox_root / "lib/modules"
        for kernel in modules.iterdir():
            kernel.rmdir()
        res = sandbox.run_script(PROVISIONERS_DIR / "80-netboot-initrd.sh")
        assert res.returncode != 0
        assert "no kernel under /lib/modules" in res.stderr
        assert not res.has_command("dracut")

    @pytest.mark.parametrize(
        "listing",
        [
            "dracut modules:\\nimago-netroot\\nusr/sbin/dmsquash-live-root",
            "dracut modules:\\nlivenet\\nusr/sbin/dmsquash-live-root\\nusr/sbin/dmsquash-live-root.orig",
        ],
        ids=["original-not-renamed", "module-missing"],
    )
    def test_80_netboot_initrd_refuses_an_unwrapped_initrd(self, tmp_path: Path, require_bash, listing: str) -> None:
        """dracut ignores a failing module install(); the read-back of the built initrd does not."""
        sandbox = MockSandbox(tmp_path)
        res = sandbox.run_script(PROVISIONERS_DIR / "80-netboot-initrd.sh", env_vars={"MOCK_LSINITRD_LISTING": listing})
        assert res.returncode != 0

    def _run_98_structure_test(self, tmp_path: Path, **extra_env: str) -> mock_runner.ExecutionResult:
        sandbox = MockSandbox(tmp_path)
        cfg_dir = sandbox.sandbox_root / "tmp" / "structure-tests"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "common.yaml").write_text("schemaVersion: 2.0.0\n", encoding="utf-8")
        return sandbox.run_script(
            PROVISIONERS_DIR / "98-structure-test.sh",
            env_vars={**CST_ENV, "FLAVOR": "base-generic", **extra_env},
        )

    def test_98_structure_test_execution_positive(self, tmp_path: Path, require_bash) -> None:
        """Positive: downloads CST, verifies checksum, executes host driver, cleans up."""
        res = self._run_98_structure_test(tmp_path)
        assert res.returncode == 0, f"Script failed with stderr: {res.stderr}"

        curl_cmds = res.find_commands("curl")
        assert any("container-structure-test-linux-amd64" in cmd for cmd in curl_cmds)
        assert any("checksums.txt" in cmd for cmd in curl_cmds)

        cst_cmds = res.find_commands("container-structure-test")
        assert len(cst_cmds) == 1
        assert "--driver host" in cst_cmds[0]
        assert "--force" in cst_cmds[0]
        assert "--config /tmp/structure-tests/common.yaml" in cst_cmds[0]
        assert "k8s.yaml" not in cst_cmds[0]
        assert "enroot.yaml" not in cst_cmds[0]

        rm_cmds = res.find_commands("rm")
        assert any("/usr/local/bin/container-structure-test" in cmd for cmd in rm_cmds)
        assert any("/tmp/structure-tests" in cmd for cmd in rm_cmds)

    def test_98_structure_test_checksum_mismatch(self, tmp_path: Path, require_bash) -> None:
        """Negative: checksum mismatch must fail closed and never run CST."""
        res = self._run_98_structure_test(tmp_path, MOCK_MISMATCH_SHA="1")
        assert res.returncode != 0
        assert "Checksum verification failed" in res.stderr
        assert not res.has_command("container-structure-test")

    def test_98_structure_test_missing_checksum_line(self, tmp_path: Path, require_bash) -> None:
        """Negative: checksums.txt lacking the asset line must fail closed."""
        res = self._run_98_structure_test(tmp_path, MOCK_CST_MISSING_LINE="1")
        assert res.returncode != 0
        assert "Asset container-structure-test-linux-amd64 not found in checksums.txt" in res.stderr
        assert not res.has_command("container-structure-test")

    def test_98_structure_test_cst_nonzero_exit_fails(self, tmp_path: Path, require_bash) -> None:
        """Negative: nonzero exit from CST must fail the provisioner script."""
        res = self._run_98_structure_test(tmp_path, MOCK_CST_FAIL="assertion-failed")
        assert res.returncode != 0
        assert "Container structure tests failed for flavor 'base-generic'" in res.stderr

    def test_98_structure_test_unknown_architecture(self, tmp_path: Path, require_bash) -> None:
        """Boundary: unsupported architecture must fail closed."""
        sandbox = MockSandbox(tmp_path, arch="mips64")
        script = PROVISIONERS_DIR / "98-structure-test.sh"

        res = sandbox.run_script(script, env_vars={**CST_ENV, "FLAVOR": "base-generic"})
        assert res.returncode != 0
        assert "Unsupported architecture" in res.stderr

    def test_98_structure_test_config_selection(self, tmp_path: Path, require_bash) -> None:
        """Verify dynamic config selection via filesystem and binary markers."""
        # Scenario 1: k8s marker present -> k8s.yaml included
        sandbox_k8s = MockSandbox(tmp_path / "k8s")
        cfg_dir_k8s = sandbox_k8s.sandbox_root / "tmp" / "structure-tests"
        cfg_dir_k8s.mkdir(parents=True, exist_ok=True)
        (cfg_dir_k8s / "common.yaml").write_text("schemaVersion: 2.0.0\n", encoding="utf-8")
        (cfg_dir_k8s / "k8s.yaml").write_text("schemaVersion: 2.0.0\n", encoding="utf-8")

        marker_k8s = sandbox_k8s.sandbox_root / "etc" / "systemd" / "system"
        marker_k8s.mkdir(parents=True, exist_ok=True)
        (marker_k8s / "stargz-snapshotter.service").touch()

        script = PROVISIONERS_DIR / "98-structure-test.sh"
        res_k8s = sandbox_k8s.run_script(script, env_vars={**CST_ENV, "FLAVOR": "k8s-node-generic"})
        assert res_k8s.returncode == 0, f"k8s selection failed: {res_k8s.stderr}"
        cst_cmds_k8s = res_k8s.find_commands("container-structure-test")
        assert len(cst_cmds_k8s) == 1
        assert "--config /tmp/structure-tests/common.yaml" in cst_cmds_k8s[0]
        assert "--config /tmp/structure-tests/k8s.yaml" in cst_cmds_k8s[0]
        assert "enroot.yaml" not in cst_cmds_k8s[0]

        # Scenario 2: enroot marker present -> enroot.yaml included
        sandbox_enroot = MockSandbox(tmp_path / "enroot")
        cfg_dir_enroot = sandbox_enroot.sandbox_root / "tmp" / "structure-tests"
        cfg_dir_enroot.mkdir(parents=True, exist_ok=True)
        (cfg_dir_enroot / "common.yaml").write_text("schemaVersion: 2.0.0\n", encoding="utf-8")
        (cfg_dir_enroot / "enroot.yaml").write_text("schemaVersion: 2.0.0\n", encoding="utf-8")

        res_enroot = sandbox_enroot.run_script(
            script,
            env_vars={**CST_ENV, "FLAVOR": "ai-infer-nvidia", "MOCK_HAS_ENROOT": "1"},
        )
        assert res_enroot.returncode == 0, f"enroot selection failed: {res_enroot.stderr}"
        cst_cmds_enroot = res_enroot.find_commands("container-structure-test")
        assert len(cst_cmds_enroot) == 1
        assert "--config /tmp/structure-tests/common.yaml" in cst_cmds_enroot[0]
        assert "--config /tmp/structure-tests/enroot.yaml" in cst_cmds_enroot[0]
        assert "k8s.yaml" not in cst_cmds_enroot[0]

    def test_98_structure_test_boundaries(self, tmp_path: Path, require_bash) -> None:
        """Boundary: missing required environment variables must fail nonzero."""
        sandbox = MockSandbox(tmp_path)
        script = PROVISIONERS_DIR / "98-structure-test.sh"

        res_no_cst = sandbox.run_script(script, env_vars={"CST_VERSION": "", "FLAVOR": "base-generic"})
        assert res_no_cst.returncode != 0

        res_no_flv = sandbox.run_script(script, env_vars={**CST_ENV, "FLAVOR": ""})
        assert res_no_flv.returncode != 0


class TestProvisionersFailClosed:
    """A provisioner step that fails must fail the build instead of being swallowed."""

    @pytest.mark.parametrize(
        ("script_name", "failing_command"),
        [
            ("00-base-strip.sh", "apt-mark"),
            ("29-gpu-nvidia-toolkit-repository.sh", "apt-get"),
            ("32-gpu-amd-rocm.sh", "usermod"),
            ("38-gpu-nvidia-cdi.sh", "usermod"),
            ("40-docker-runtime.sh", "usermod"),
            ("75-appliance-vision.sh", "usermod"),
            ("79-appliance-game.sh", "debconf-set-selections"),
            ("80-netboot-initrd.sh", "dracut"),
            ("80-netboot-initrd.sh", "lsinitrd"),
        ],
    )
    def test_failed_step_fails_the_script(
        self, tmp_path: Path, require_bash, script_name: str, failing_command: str
    ) -> None:
        sandbox = MockSandbox(tmp_path)
        res = sandbox.run_script(
            PROVISIONERS_DIR / script_name, env_vars={**ROCM_ENV, **DOCKER_ENV, "MOCK_FAIL": failing_command}
        )
        assert res.returncode != 0, f"{script_name} ignored a failed {failing_command}"
        assert res.has_command(failing_command), f"{failing_command} was never reached"

    @pytest.mark.parametrize(
        "command", ["debconf-set-selections", "tar -xz -C /usr/local/bin cdebug", "tar -xzf - -C /opt", "tar -xzf-"]
    )
    def test_mock_reads_its_input_like_the_real_command(self, tmp_path: Path, require_bash, command: str) -> None:
        """A mock that left its input unread would end the writer with SIGPIPE (141) now and then.

        1 MiB is more than a pipe holds, so the writer always fails if nothing reads.
        """
        script = tmp_path / "pipe.sh"
        script.write_text(f"head -c 1048576 /dev/zero | sudo {command}\n", encoding="utf-8", newline="\n")
        res = MockSandbox(tmp_path).run_script(script)
        assert res.returncode == 0, f"Script failed with stderr: {res.stderr}"
        assert command in res.commands_log

    @pytest.mark.parametrize(
        "command",
        [
            "debconf-set-selections answers",
            "tar -czf - etc",
            "tar -C / -czf - etc",
            "tar -C / -zcf - etc",
            "tar -C / --create --file=- etc",
            "tar czf - etc",
            "tar -c etc",
            "tar -xzf a.tgz",
        ],
    )
    def test_mock_leaves_input_alone_that_the_real_command_does_not_read(
        self, tmp_path: Path, require_bash, command: str
    ) -> None:
        script = tmp_path / "pipe.sh"
        script.write_text(f"echo kept | {{ sudo {command}; cat; }}\n", encoding="utf-8", newline="\n")
        res = MockSandbox(tmp_path).run_script(script)
        assert res.returncode == 0, f"Script failed with stderr: {res.stderr}"
        assert "kept" in res.stdout

    def test_group_membership_is_requested(self, tmp_path: Path, require_bash) -> None:
        """The mocked usermod records the call, so it never reaches the host's real usermod."""
        sandbox = MockSandbox(tmp_path)
        res = sandbox.run_script(PROVISIONERS_DIR / "40-docker-runtime.sh", env_vars=DOCKER_ENV)
        assert res.returncode == 0, f"Script failed with stderr: {res.stderr}"
        assert "usermod -aG docker ubuntu" in res.commands_log

    def test_unloadable_module_is_reported_not_fatal(self, tmp_path: Path, require_bash) -> None:
        """Boundary: a module the build kernel cannot load is reported and the build goes on."""
        sandbox = MockSandbox(tmp_path)
        res = sandbox.run_script(
            PROVISIONERS_DIR / "20-kernel-sysctl.sh",
            env_vars={"KERNEL_PROFILE": "ai-infer", "MOCK_FAIL": "modprobe"},
        )
        assert res.returncode == 0, f"Script failed with stderr: {res.stderr}"
        assert "Module overlay did not load" in res.stderr
