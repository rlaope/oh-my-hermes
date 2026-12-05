#!/usr/bin/env python3
"""Read back push and PR claims without changing the repository.

Usage: verify_landed.py REPO BRANCH [--claimed-sha SHA] [--pr N] [--base BRANCH]

Exit codes: 0 verified, 1 claim mismatch, 2 not checked, 3 usage/read error.
The JSON report separates disproved claims (mismatches) from unavailable
evidence (not_checked) and includes a SHA-256 digest over the observed facts.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

SHA_RE = re.compile(r"^[0-9a-f]{7,64}$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")
GH_TIMEOUT_S = 30


def git(repo: Path, *args: str, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        check=check,
    )


def github_slug(repo: Path) -> str | None:
    done = git(repo, "remote", "get-url", "origin")
    if done.returncode != 0:
        return None
    match = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$", done.stdout.strip())
    if not match:
        return None
    return f"{match.group(1)}/{match.group(2)}"


def read_pr(repo: Path, number: int) -> tuple[dict | None, str | None]:
    slug = github_slug(repo)
    if not slug:
        return None, "github_origin_unreadable"
    try:
        done = subprocess.run(
            ["gh", "pr", "view", str(number), "--repo", slug, "--json", "state,headRefOid,baseRefName"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=GH_TIMEOUT_S,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None, "pr_read_failed"
    if done.returncode != 0:
        return None, "pr_read_failed"
    try:
        data = json.loads(done.stdout)
    except ValueError:
        return None, "pr_output_not_json"
    if not isinstance(data, dict):
        return None, "pr_output_not_object"
    return data, None


def base_contains_head(repo: Path, base: str, head: str) -> tuple[bool | None, str | None]:
    done = git(repo, "rev-parse", "--verify", f"origin/{base}")
    if done.returncode != 0:
        return None, "base_remote_ref_unreadable"
    ancestry = git(repo, "merge-base", "--is-ancestor", head, f"origin/{base}")
    if ancestry.returncode == 0:
        return True, None
    if ancestry.returncode == 1:
        return False, None
    return None, "base_ancestry_unreadable"


def verify(repo: Path, branch: str, claimed: str | None, pr_number: int | None,
           base: str | None) -> tuple[int, dict]:
    facts: dict = {
        "repo": str(repo),
        "branch": branch,
        "local_head": None,
        "remote_head": None,
        "worktree_clean": None,
        "pr": None,
    }
    mismatches: list[str] = []
    not_checked: list[str] = []
    follow_up_needed = False

    if not repo.is_dir():
        return 3, {"verdict": "usage_error", "error": "repository directory not found"}

    status = git(repo, "status", "--porcelain")
    if status.returncode != 0:
        return 3, {"verdict": "usage_error", "error": "not a git worktree"}
    facts["worktree_clean"] = status.stdout == ""
    if not facts["worktree_clean"]:
        mismatches.append("worktree_not_clean")

    local = git(repo, "rev-parse", "--verify", "HEAD")
    if local.returncode == 0:
        facts["local_head"] = local.stdout.strip()
    else:
        not_checked.append("local_head_unreadable")

    remote = git(repo, "rev-parse", "--verify", f"origin/{branch}")
    if remote.returncode == 0:
        facts["remote_head"] = remote.stdout.strip()
    else:
        mismatches.append("branch_not_pushed")

    local_head = facts["local_head"]
    remote_head = facts["remote_head"]
    if local_head and remote_head and local_head != remote_head:
        mismatches.append("local_and_remote_heads_differ")

    if claimed and local_head:
        expected = claimed.lower()
        if not (local_head == expected or local_head.startswith(expected)):
            mismatches.append("claimed_sha_mismatch")

    if pr_number is not None and local_head:
        pr, error = read_pr(repo, pr_number)
        if error:
            not_checked.append(error)
        else:
            state = str(pr.get("state", "")).upper()
            pr_head = pr.get("headRefOid") if isinstance(pr.get("headRefOid"), str) else None
            pr_base = pr.get("baseRefName") if isinstance(pr.get("baseRefName"), str) else None
            facts["pr"] = {"number": pr_number, "state": state, "head": pr_head, "base": pr_base}
            if state == "OPEN":
                if pr_head != local_head:
                    mismatches.append("pr_head_mismatch")
            elif state == "MERGED":
                contained = local_head == pr_head
                if base and not contained:
                    contained, error = base_contains_head(repo, base, local_head)
                    if error:
                        not_checked.append(error)
                if contained is False:
                    follow_up_needed = True
                    mismatches.append("merged_pr_does_not_contain_latest_head")
                elif contained is None and not error:
                    not_checked.append("merged_containment_unverified")
            elif state == "CLOSED":
                mismatches.append("pr_closed_unmerged")
            else:
                not_checked.append("pr_state_unrecognized")

    canonical = json.dumps(facts, sort_keys=True, separators=(",", ":")).encode("utf-8")
    report = {
        "verdict": "failed" if mismatches else ("not_checked" if not_checked else "verified"),
        "facts": facts,
        "mismatches": mismatches,
        "not_checked": not_checked,
        "follow_up_needed": follow_up_needed,
        "digest_algorithm": "sha256",
        "digest": hashlib.sha256(canonical).hexdigest(),
    }
    if mismatches:
        return 1, report
    if not_checked:
        return 2, report
    return 0, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path, help="local git worktree")
    parser.add_argument("branch")
    parser.add_argument("--claimed-sha")
    parser.add_argument("--pr", type=int)
    parser.add_argument("--base")
    args = parser.parse_args(argv)

    if not BRANCH_RE.fullmatch(args.branch) or ".." in args.branch:
        parser.error("invalid branch")
    if args.claimed_sha and not SHA_RE.fullmatch(args.claimed_sha):
        parser.error("claimed SHA must contain 7-64 hexadecimal characters")
    if args.pr is not None and not 1 <= args.pr <= 10**9:
        parser.error("invalid PR number")
    if args.base and (not BRANCH_RE.fullmatch(args.base) or ".." in args.base):
        parser.error("invalid base branch")

    code, report = verify(args.repo, args.branch, args.claimed_sha, args.pr, args.base)
    print(json.dumps(report, indent=2, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
