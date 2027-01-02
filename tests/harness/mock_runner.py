# Copyright 2026 Lusoris
"""Hermetic Mock Execution Sandbox for Shell Provisioners.

Executes shell provisioner scripts in an isolated, sandboxed environment using
Git Bash, intercepting system commands (apt-get, systemctl, modprobe, curl, tee, etc.)
and recording execution journals and simulated filesystem mutations.
"""

import contextlib
import ctypes
import os
import shutil
import signal
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

# Win32 constants that Python does not export: a process creation flag, a job limit and its information class.
_CREATE_SUSPENDED = 0x4
_KILL_ON_JOB_CLOSE = 0x2000
_EXTENDED_LIMIT_CLASS = 9


def _find_bash() -> Path | None:
    # Windows keeps the WSL launcher as bash.exe in System32. It sees neither the Windows
    # environment nor these paths, so an installed Git Bash goes first.
    if sys.platform == "win32":
        for cand in [
            Path(r"C:\Program Files\Git\bin\bash.exe"),
            Path(r"C:\Program Files (x86)\Git\bin\bash.exe"),
        ]:
            if cand.exists():
                return cand
    found = shutil.which("bash")
    if found:
        return Path(found)
    for cand in [Path("/bin/bash"), Path("/usr/bin/bash")]:
        if cand.exists():
            return cand
    return None


BASH_BIN = _find_bash()
GIT_BASH = BASH_BIN

# Bash prelude sourced through BASH_ENV before a provisioner runs. It replaces the system
# commands a provisioner calls with functions that journal the call instead of executing it.
_PRELUDE = r"""# Mock Prelude
# mock_status is the exit status of a mocked command: 1 when MOCK_FAIL names the command,
# 0 otherwise. A test sets MOCK_FAIL to prove that a provisioner stops on that failure.
mock_status() {
  case " ${MOCK_FAIL:-} " in
    *" $1 "*) return 1 ;;
  esac
  return 0
}
export -f mock_status

# sandbox_path maps a path below a system directory into the sandbox, present there or not,
# so no result depends on the host's tree and no mocked command writes into it. Temporary
# directories and every other path pass through.
sandbox_path() {
  case "$1" in
    "${SANDBOX_ROOT}"* | /var/tmp/*) printf '%s' "$1" ;;
    /boot | /boot/* | /etc | /etc/* | /lib | /lib/* | /opt | /opt/* | /run | /run/* | /sys | /sys/* | /usr | /usr/* | /var | /var/*)
      printf '%s%s' "${SANDBOX_ROOT}" "$1"
      ;;
    *) printf '%s' "$1" ;;
  esac
}
export -f sandbox_path

# [ is a builtin of its own and never calls a function named test, so both are mocked. A
# system path is read from the sandbox; another absolute path is read from there when present.
sandbox_test_arg() {
  local mapped
  mapped="$(sandbox_path "$1")"
  if [[ "$mapped" == "$1" && "$1" == /* && -e "${SANDBOX_ROOT}$1" ]]; then
    mapped="${SANDBOX_ROOT}$1"
  fi
  printf '%s' "$mapped"
}
export -f sandbox_test_arg

[() {
  local arg
  local args=()
  for arg in "$@"; do
    args+=("$(sandbox_test_arg "$arg")")
  done
  builtin [ "${args[@]}"
}
export -f [

test() {
  local arg
  local args=()
  for arg in "$@"; do
    args+=("$(sandbox_test_arg "$arg")")
  done
  builtin test "${args[@]}"
}
export -f test

# find and truncate run for real, against the sandbox copy of every system path.
find() {
  local arg
  local args=()
  for arg in "$@"; do
    args+=("$(sandbox_path "$arg")")
  done
  command find "${args[@]}"
}
export -f find

truncate() {
  local arg
  local args=()
  for arg in "$@"; do
    args+=("$(sandbox_path "$arg")")
  done
  command truncate "${args[@]}"
}
export -f truncate

sudo() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      -E|-u|-i|-s|--preserve-env|--) shift ;;
      -*) shift ;;
      *=* ) export "$1"; shift ;;
      *) break ;;
    esac
  done
  "$@"
}
export -f sudo

tee() {
  local append=""
  local target=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      -a|--append) append="1"; shift ;;
      -*) shift ;;
      *) target="$1"; shift ;;
    esac
  done
  if [ -n "$target" ] && [ -n "$SANDBOX_ROOT" ]; then
    local clean="${target#/}"
    local dest="$SANDBOX_ROOT/$clean"
    command mkdir -p "$(dirname "$dest")" 2>/dev/null || true
    if [ -n "$append" ]; then
      cat >> "$dest"
    else
      cat > "$dest"
    fi
    echo "$target" >> "$SANDBOX_ROOT/journal_files.log"
  else
    cat >/dev/null
  fi
}
export -f tee

mkdir() {
  echo "mkdir $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  for arg in "$@"; do
    case "$arg" in
      -*) ;;
      /*)
        local clean="${arg#/}"
        command mkdir -p "$SANDBOX_ROOT/$clean" 2>/dev/null || true
        ;;
      *)
        command mkdir -p "$arg" 2>/dev/null || true
        ;;
    esac
  done
  return 0
}
export -f mkdir

touch() {
  echo "touch $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  for arg in "$@"; do
    case "$arg" in
      -*) ;;
      /*)
        local clean="${arg#/}"
        command mkdir -p "$(dirname "$SANDBOX_ROOT/$clean")" 2>/dev/null || true
        command touch "$SANDBOX_ROOT/$clean" 2>/dev/null || true
        ;;
      *)
        command touch "$arg" 2>/dev/null || true
        ;;
    esac
  done
  return 0
}
export -f touch

gpg() {
  echo "gpg $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  while [[ $# -gt 0 ]]; do
    case "$1" in
      -o|--output)
        shift
        local target="$1"
        if [ -n "$target" ] && [ -n "$SANDBOX_ROOT" ]; then
          local clean="${target#/}"
          command mkdir -p "$(dirname "$SANDBOX_ROOT/$clean")" 2>/dev/null || true
          command touch "$SANDBOX_ROOT/$clean" 2>/dev/null || true
        fi
        ;;
      *) ;;
    esac
    shift
  done
  return 0
}
export -f gpg

grep() {
  local args=()
  for arg in "$@"; do
    case "$arg" in
      /*)
        local clean="${arg#/}"
        if [ -f "$SANDBOX_ROOT/$clean" ]; then
          args+=("$SANDBOX_ROOT/$clean")
        else
          args+=("$arg")
        fi
        ;;
      *)
        args+=("$arg")
        ;;
    esac
  done
  command grep "${args[@]}"
}
export -f grep

apt-get() {
  echo "apt-get $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  mock_status apt-get
}
export -f apt-get

apt-mark() {
  echo "apt-mark $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  mock_status apt-mark
}
export -f apt-mark

apt-key() {
  echo "apt-key $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  return 0
}
export -f apt-key

debconf-set-selections() {
  echo "debconf-set-selections $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  # The real command reads its input unless it gets a file; unread input ends the writer with SIGPIPE.
  if [[ $# -eq 0 || "${*: -1}" == -* ]]; then
    cat >/dev/null
  fi
  mock_status debconf-set-selections
}
export -f debconf-set-selections

dpkg() {
  echo "dpkg $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  if [ "$1" = "--print-architecture" ]; then
    echo "${MOCK_ARCH}"
    return 0
  fi
  # --compare-versions A ge B: sort -V stands in for the Debian ordering of plain releases.
  if [ "$1" = "--compare-versions" ] && [ "$3" = "ge" ]; then
    [ "$(printf '%s\n%s\n' "$2" "$4" | sort -V | head -n1)" = "$4" ]
    return
  fi
  return 0
}
export -f dpkg

# dpkg-query -W -f='${Version}' reports MOCK_CRUN_VERSION, the release the archive serves.
dpkg-query() {
  echo "dpkg-query $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  printf '%s' "${MOCK_CRUN_VERSION:-1.21-1ubuntu3}"
}
export -f dpkg-query

uname() {
  if [ "$1" = "-m" ]; then
    case "${MOCK_ARCH:-x86_64}" in
      amd64) echo "x86_64" ;;
      arm64) echo "aarch64" ;;
      *) echo "${MOCK_ARCH:-x86_64}" ;;
    esac
    return 0
  fi
  command uname "$@"
}
export -f uname

systemctl() {
  echo "systemctl $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  mock_status systemctl
}
export -f systemctl

# sh records the installer switches a provisioner passes to a fetched install script.
sh() {
  echo "sh $* SKIP_ENABLE=${INSTALL_K3S_SKIP_ENABLE:-} SKIP_START=${INSTALL_K3S_SKIP_START:-} EXEC=${INSTALL_K3S_EXEC:-}" >> "$SANDBOX_ROOT/journal_cmds.log"
  mock_status sh
}
export -f sh

modprobe() {
  echo "modprobe $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  mock_status modprobe
}
export -f modprobe

if [ -z "${MOCK_NO_NVIDIA_CTK:-}" ]; then
  nvidia-ctk() {
    echo "nvidia-ctk $*" >> "$SANDBOX_ROOT/journal_cmds.log"
    mock_status nvidia-ctk
  }
  export -f nvidia-ctk
fi

containerd() {
  echo "containerd $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  if [ "$1" = "config" ] && [ "$2" = "default" ]; then
    cat <<'EOF'
version = 3
[plugins."io.containerd.cri.v1.runtime".containerd.runtimes.runc]
  runtime_type = "io.containerd.runc.v2"
EOF
    return 0
  fi
  return 0
}
export -f containerd

update-grub() {
  echo "update-grub $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  return 0
}
export -f update-grub

swapoff() {
  echo "swapoff $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  return 0
}
export -f swapoff

sed() {
  echo "sed $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  return 0
}
export -f sed

curl() {
  echo "curl $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  local output=""
  local args=("$@")
  local i=0
  while [ $i -lt ${#args[@]} ]; do
    if [ "${args[$i]}" = "-o" ]; then
      output="${args[$((i+1))]}"
      break
    fi
    i=$((i+1))
  done
  if [ -n "$output" ]; then
    if [[ "$output" == *.tar.gz ]]; then
      printf "mock-tarball\n" > "$output"
    elif [[ "$output" == *.sha256sum ]]; then
      local base="${output%.sha256sum}"
      local fname
      fname=$(basename "$base")
      if [ -n "${MOCK_MISMATCH_SHA:-}" ]; then
        printf "0000000000000000000000000000000000000000000000000000000000000000  %s\n" "$fname" > "$output"
      else
        local hash
        hash=$(sha256sum "$base" | awk '{print $1}')
        printf "%s  %s\n" "$hash" "$fname" > "$output"
      fi
    elif [[ "$output" == *container-structure-test-linux-* ]]; then
      printf "mock-binary\n" > "$output"
    elif [[ "$output" == *checksums.txt ]]; then
      if [ -n "${MOCK_MISMATCH_SHA:-}" ]; then
        printf "0000000000000000000000000000000000000000000000000000000000000000  container-structure-test-linux-amd64\n0000000000000000000000000000000000000000000000000000000000000000  container-structure-test-linux-arm64\n" > "$output"
      elif [ -n "${MOCK_CST_MISSING_LINE:-}" ]; then
        printf "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  unrelated-file\n" > "$output"
      else
        local hash
        hash=$(printf "mock-binary\n" | sha256sum | awk '{print $1}')
        printf "%s  container-structure-test-linux-amd64\n%s  container-structure-test-linux-arm64\n" "$hash" "$hash" > "$output"
      fi
    else
      touch "$output" 2>/dev/null || true
    fi
  fi
  mock_status curl
}
export -f curl

if [ -n "${MOCK_HAS_ENROOT:-}" ] || [ -n "${ENROOT_VERSION:-}" ]; then
  enroot() {
    echo "enroot $*" >> "$SANDBOX_ROOT/journal_cmds.log"
    if [ "$1" = "version" ]; then
      if [ -n "${MOCK_ENROOT_VERSION:-}" ]; then
        echo "${MOCK_ENROOT_VERSION}"
      else
        echo "${ENROOT_VERSION:-3.4.1}"
      fi
      return 0
    fi
    mock_status enroot
  }
  export -f enroot
fi

container-structure-test() {
  echo "container-structure-test $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  if [ -n "${MOCK_CST_FAIL:-}" ]; then
    echo "mock cst failure: ${MOCK_CST_FAIL}" >&2
    return 1
  fi
  mock_status container-structure-test
}
export -f container-structure-test

udevadm() {
  echo "udevadm $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  return 0
}
export -f udevadm

partprobe() {
  echo "partprobe $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  return 0
}
export -f partprobe

parted() {
  echo "parted $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  return 0
}
export -f parted

fstrim() {
  echo "fstrim $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  return 0
}
export -f fstrim

install() {
  echo "install $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  return 0
}
export -f install

tar() {
  echo "tar $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  # Like the real command, read the archive from a pipe unless it is created or the options name a file.
  case "$1" in
    c* | [!-]*c*) return 0 ;;
  esac
  local arg
  for arg in "$@"; do
    case "$arg" in
      --create | -[!-]*c* | -c*) return 0 ;;
    esac
  done
  case " $* " in
    *"f - "* | *" -"*"f- "* | *" --file=- "* | *" --file - "*) cat >/dev/null; return 0 ;;
  esac
  case "$1" in
    f* | [!-]*f*) return 0 ;;
  esac
  for arg in "$@"; do
    case "$arg" in
      -[!-]*f* | -f* | --file*) return 0 ;;
    esac
  done
  cat >/dev/null
  return 0
}
export -f tar

chown() {
  echo "chown $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  return 0
}
export -f chown

chmod() {
  echo "chmod $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  return 0
}
export -f chmod

rm() {
  echo "rm $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  for arg in "$@"; do
    case "$arg" in
      -*) ;;
      /*)
        local clean="${arg#/}"
        if [ -e "$SANDBOX_ROOT/$clean" ]; then
          command rm -rf "$SANDBOX_ROOT/$clean" 2>/dev/null || true
        fi
        ;;
      *)
        if [ -e "$arg" ]; then
          command rm -rf "$arg" 2>/dev/null || true
        fi
        ;;
    esac
  done
  return 0
}
export -f rm

ln() {
  echo "ln $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  return 0
}
export -f ln

usermod() {
  echo "usermod $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  mock_status usermod
}
export -f usermod

# ctr also fails when its arguments contain MOCK_FAIL_IMAGE, so a test can fail one pull.
ctr() {
  echo "ctr $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  case " $* " in
    *" ${MOCK_FAIL_IMAGE:-mock-fail-image-unset} "*) return 1 ;;
  esac
  mock_status ctr
}
export -f ctr

dracut() {
  echo "dracut $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  local target=""
  for arg in "$@"; do
    case "$arg" in
      -*) ;;
      /*)
        target="$arg"
        break
        ;;
    esac
  done
  if [ -n "$target" ] && [ -n "$SANDBOX_ROOT" ]; then
    local clean="${target#/}"
    command mkdir -p "$(dirname "$SANDBOX_ROOT/$clean")" 2>/dev/null || true
    command touch "$SANDBOX_ROOT/$clean" 2>/dev/null || true
  fi
  mock_status dracut
}
export -f dracut

# lsinitrd prints a listing of a built netboot initrd; MOCK_LSINITRD_LISTING replaces it,
# so a test can hand the provisioner an initrd that lacks the imago-netroot wrap.
lsinitrd() {
  echo "lsinitrd $*" >> "$SANDBOX_ROOT/journal_cmds.log"
  printf '%b\n' "${MOCK_LSINITRD_LISTING:-dracut modules:\nimago-netroot\nusr/sbin/dmsquash-live-root\nusr/sbin/dmsquash-live-root.orig}"
  mock_status lsinitrd
}
export -f lsinitrd
"""


@dataclass
class ExecutionResult:
    returncode: int
    stdout: str
    stderr: str
    commands_log: list[str] = field(default_factory=list)
    files_created: list[str] = field(default_factory=list)
    sandbox_root: Path | None = None

    def read_file(self, rel_path: str) -> str | None:
        """Read content of a file created in the sandbox (e.g. 'etc/sysctl.d/99-imago.conf')."""
        if not self.sandbox_root:
            return None
        target = self.sandbox_root / rel_path.lstrip("/\\")
        if target.exists():
            return target.read_text(encoding="utf-8", errors="replace")
        return None

    def has_command(self, cmd_prefix: str) -> bool:
        """Check if any logged command starts with cmd_prefix."""
        return any(c.startswith(cmd_prefix) for c in self.commands_log)

    def find_commands(self, cmd_name: str) -> list[str]:
        """Return all logged commands matching cmd_name."""
        return [c for c in self.commands_log if c.startswith(cmd_name + " ") or c == cmd_name]


def posix_path(path: Path) -> str:
    """Return the absolute path as bash names it: C:\\work is /c/work in Git Bash."""
    if sys.platform == "win32" and path.drive:
        return f"/{path.drive.rstrip(':').lower()}{path.as_posix()[2:]}"
    return str(path.resolve())


class _BasicLimits(ctypes.Structure):
    """JOBOBJECT_BASIC_LIMIT_INFORMATION of winnt.h."""

    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", ctypes.c_uint32),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", ctypes.c_uint32),
        ("SchedulingClass", ctypes.c_uint32),
    ]


class _ExtendedLimits(ctypes.Structure):
    """JOBOBJECT_EXTENDED_LIMIT_INFORMATION of winnt.h."""

    _fields_ = [
        ("BasicLimitInformation", _BasicLimits),
        ("IoInfo", ctypes.c_uint64 * 6),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def _kernel32() -> ctypes.CDLL:
    """Load kernel32 with the signatures of the job calls, so a 64-bit handle is not cut to 32 bits."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    kernel32.CreateJobObjectW.restype = ctypes.c_void_p
    kernel32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    kernel32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    return kernel32


def _open_windows_job(process: subprocess.Popen[str]) -> int:
    """Put the suspended process in a new job object, which every child inherits.

    Git Bash starts a command through a helper process that exits at once. The command's parent
    is then gone, so `taskkill /T` does not find it, and it keeps the output pipes open. Its
    bash.exe is itself a launcher, so a process that already runs could start a child outside the job.
    Closing the handle ends every process in the job, so no way out of the caller leaves one behind.
    """
    kernel32 = _kernel32()
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = _ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
    try:
        if not kernel32.SetInformationJobObject(
            job, _EXTENDED_LIMIT_CLASS, ctypes.byref(limits), ctypes.sizeof(limits)
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        if not kernel32.AssignProcessToJobObject(job, int(process._handle)):
            raise ctypes.WinError(ctypes.get_last_error())
    except BaseException:
        kernel32.CloseHandle(job)
        raise
    return job


def _resume_windows_process(handle: int) -> None:
    """Resume a process started suspended; Popen closes the thread handle that ResumeThread needs."""
    ntdll = ctypes.WinDLL("ntdll")
    ntdll.NtResumeProcess.argtypes = [ctypes.c_void_p]
    ntdll.NtResumeProcess.restype = ctypes.c_long
    status = ntdll.NtResumeProcess(handle)
    if status < 0:
        raise OSError(f"NtResumeProcess failed with status {status & 0xFFFFFFFF:#010x}")


def _end_windows_job(job: int) -> None:
    """End every process in the job."""
    if not _kernel32().TerminateJobObject(job, 1):
        raise ctypes.WinError(ctypes.get_last_error())


def _kill_process_group(process: subprocess.Popen[str], job: int | None = None) -> bool:
    """Signal the process group on POSIX when pgid > 1, or kill the process directly.

    Windows has no process groups to signal; there the job object ends the process and its children.
    """
    pgid = process.pid
    if (
        hasattr(os, "killpg")
        and isinstance(pgid, int)
        and not isinstance(pgid, bool)
        and pgid > 1
        and pgid != os.getpgrp()
    ):
        with contextlib.suppress(ProcessLookupError):
            os.killpg(pgid, signal.SIGKILL)
        return True
    try:
        if job is not None:
            _end_windows_job(job)
    finally:
        process.kill()
    return False


def _end_after(exc: BaseException, proc: subprocess.Popen[str], job: int | None) -> None:
    """End proc with its children because of exc; a failed cleanup becomes a note on exc, never replaces it."""
    try:
        grouped = _kill_process_group(proc, job)
        if isinstance(exc, subprocess.TimeoutExpired) and not grouped and sys.platform == "win32":
            exc.stdout, exc.stderr = proc.communicate(timeout=5)
        else:
            proc.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired) as failure:
        exc.add_note(f"cleanup failed: {failure!r}")


def _communicate(proc: subprocess.Popen[str], timeout: float) -> tuple[str, str]:
    """Return the output of proc; on a timeout or an interrupt end it with its children and raise."""
    job: int | None = None
    try:
        if sys.platform == "win32":
            job = _open_windows_job(proc)
            # Only now can the shell start children, and an interrupt from here on finds the job.
            _resume_windows_process(int(proc._handle))
        return proc.communicate(timeout=timeout)
    except BaseException as exc:
        _end_after(exc, proc, job)
        raise
    finally:
        if job is not None:
            _kernel32().CloseHandle(job)


def _read_journal_lines(path: Path) -> list[str]:
    if not path.exists():
        return []
    return [line.strip() for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]


class MockSandbox:
    def __init__(self, tmp_path: Path, arch: str = "amd64"):
        self.tmp_path = tmp_path
        self.arch = arch
        self.sandbox_root = tmp_path / "rootfs"
        self.prelude_file = tmp_path / "prelude.sh"
        self.setup_sandbox()

    def setup_sandbox(self) -> None:
        self.sandbox_root.mkdir(parents=True, exist_ok=True)
        for version in ("6.9-test", "6.10-test"):
            (self.sandbox_root / "lib/modules" / version).mkdir(parents=True, exist_ok=True)
        self.prelude_file.write_text(_PRELUDE, encoding="utf-8", newline="\n")

    def run_script(
        self,
        script_path: Path,
        env_vars: dict[str, str] | None = None,
        timeout: float = 120,
    ) -> ExecutionResult:
        if not BASH_BIN or not BASH_BIN.exists():
            raise RuntimeError("Bash executable not found")

        sandbox_posix = posix_path(self.sandbox_root)
        prelude_posix = posix_path(self.prelude_file)
        script_posix = posix_path(script_path)

        run_env = os.environ.copy()
        run_env["SANDBOX_ROOT"] = sandbox_posix
        run_env["MOCK_ARCH"] = self.arch
        run_env["BASH_ENV"] = prelude_posix
        if env_vars:
            run_env.update(env_vars)

        cmd = [str(BASH_BIN), "-euo", "pipefail", script_posix]
        with subprocess.Popen(
            cmd,
            env=run_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=str(self.sandbox_root),
            start_new_session=hasattr(os, "killpg"),
            creationflags=_CREATE_SUSPENDED if sys.platform == "win32" else 0,
        ) as proc:
            stdout, stderr = _communicate(proc, timeout)

        return ExecutionResult(
            returncode=proc.returncode,
            stdout=stdout,
            stderr=stderr,
            commands_log=_read_journal_lines(self.sandbox_root / "journal_cmds.log"),
            files_created=_read_journal_lines(self.sandbox_root / "journal_files.log"),
            sandbox_root=self.sandbox_root,
        )
