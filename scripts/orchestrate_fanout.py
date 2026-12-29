#!/usr/bin/env python3
# Copyright 2026 Lusoris
# SPDX-License-Identifier: EUPL-1.2
"""
Multi-Agent Fan-Out & Git Worktree Orchestrator for imago.
Enforces Rule 11 (Worktree Hygiene) by fanning out specialized background agents
into isolated git worktrees outside the checkout: the workstation's central
worktrees folder, two levels above the main checkout, or the folder that
IMAGO_WORKTREES_DIR names. Run it from the main checkout.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
REPOSITORY = "imago"
WORKTREES_ENV = "IMAGO_WORKTREES_DIR"
# `git worktree add` checks out the whole tree; the other calls finish in well under a second.
GIT_TIMEOUT_SECONDS = 120


def worktrees_dir(repo_root: Path, override: str | None) -> Path:
    """Return the folder that holds the agent worktrees.

    The default is the worktrees folder beside the organisation folders, two
    levels above the main checkout. A nested worktree is read by scans that do
    not honour ignore rules, so the folder is never inside the checkout.
    """
    if override:
        return Path(override)
    return repo_root.parent.parent / "worktrees"


def worktree_path(role: str) -> Path:
    """Return the worktree of one agent role; the name carries the repository."""
    return WORKTREES_DIR / f"{REPOSITORY}-agent-{role}"


WORKTREES_DIR = worktrees_dir(REPO_ROOT, os.environ.get(WORKTREES_ENV))


def run_cmd(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=GIT_TIMEOUT_SECONDS,
    )


def list_worktrees() -> None:
    res = run_cmd(["git", "worktree", "list"])
    print(res.stdout.strip())


def _git_lines(cwd: Path, *args: str) -> list[str]:
    """Return the output lines of one git call in `cwd`, or no lines when git refuses."""
    res = run_cmd(["git", "-C", str(cwd), *args])
    return res.stdout.splitlines() if res.returncode == 0 else []


def _validate_existing_worktree(target_path: Path, branch_name: str) -> None:
    """Refuse an existing path that is not this repository's finished worktree on the asked branch.

    The path is judged by what git finds in it. The list of worktrees still names a
    path whose folder was deleted and replaced, so it is no proof.
    """
    query = ["rev-parse", "--path-format=absolute", "--git-common-dir", "--show-toplevel", "--git-path", "index"]
    own = _git_lines(REPO_ROOT, *query)
    found = _git_lines(target_path, *query) if target_path.is_dir() and not target_path.is_symlink() else []
    same_repository = len(own) == len(found) == 3 and own[0] == found[0]
    if not same_repository or Path(found[1]).resolve() != target_path.resolve():
        raise RuntimeError(f"Existing path is not a git worktree of this repository: {target_path}")
    # git writes the index last, so a checkout that was cut short has none. Files deleted later do not count.
    if not Path(found[2]).is_file():
        raise RuntimeError(f"Existing worktree has an incomplete checkout (no index): {target_path}")
    current = _git_lines(target_path, "branch", "--show-current")
    if current != [branch_name]:
        raise RuntimeError(
            f"Existing worktree is on {current or 'a detached HEAD'}, not on '{branch_name}': {target_path}"
        )


def spawn_agent_worktree(role: str, branch_name: str) -> Path:
    WORKTREES_DIR.mkdir(parents=True, exist_ok=True)
    target_path = worktree_path(role)

    try:
        if target_path.exists() or target_path.is_symlink():
            _validate_existing_worktree(target_path, branch_name)
            print(f"Worktree for agent '{role}' already exists at {target_path}")
            return target_path

        print(f"Spawning isolated worktree for agent '{role}' on branch '{branch_name}'...")
        res = run_cmd(["git", "worktree", "add", "-b", branch_name, str(target_path), "HEAD"])
        if res.returncode != 0 and not target_path.exists():
            # If branch already exists, checkout without -b
            res = run_cmd(["git", "worktree", "add", str(target_path), branch_name])
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            f"Timed out after {exc.timeout}s creating or inspecting worktree; partial path may remain at {target_path}"
        ) from exc

    if res.returncode != 0:
        raise RuntimeError(f"Failed to create worktree at {target_path}: {res.stderr.strip()}")

    print(f"  [OK] Agent '{role}' assigned worktree: {target_path}")
    return target_path


def remove_agent_worktree(role: str) -> None:
    target_path = worktree_path(role)
    if not target_path.exists():
        print(f"Worktree for agent '{role}' not found.")
        return

    print(f"Pruning worktree for agent '{role}'...")
    res = run_cmd(["git", "worktree", "remove", "--force", str(target_path)])
    if res.returncode == 0:
        print(f"  [OK] Removed worktree {target_path}")
    else:
        print(f"Warning: {res.stderr}", file=sys.stderr)


def main() -> None:
    parser = argparse.ArgumentParser(description="Multi-Agent Worktree Fan-Out Orchestrator")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    subparsers.add_parser("list", help="List active worktrees")

    spawn_parser = subparsers.add_parser("spawn", help="Spawn an isolated worktree for an agent")
    spawn_parser.add_argument("role", help="Role identifier (e.g. infra-forge, security-compliance)")
    spawn_parser.add_argument("branch", help="Branch name for the worktree")

    prune_parser = subparsers.add_parser("prune", help="Prune an agent worktree")
    prune_parser.add_argument("role", help="Role identifier to prune")

    args = parser.parse_args()

    if args.subcommand == "list":
        list_worktrees()
    elif args.subcommand == "spawn":
        try:
            spawn_agent_worktree(args.role, args.branch)
        except RuntimeError as err:
            print(err, file=sys.stderr)
            sys.exit(1)
    elif args.subcommand == "prune":
        remove_agent_worktree(args.role)


if __name__ == "__main__":
    main()
