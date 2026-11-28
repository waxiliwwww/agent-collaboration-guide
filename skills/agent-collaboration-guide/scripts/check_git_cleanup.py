#!/usr/bin/env python3
"""Inspect local Git cleanup against an explicit policy. Never delete or switch anything."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys


def git(repo, *args):
    result = subprocess.run(["git", *args], cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace").strip())
    return result.stdout


def canonical(path):
    return os.path.normcase(str(Path(path).resolve()))


def inspect(repo, policy):
    repo = Path(repo).resolve()
    common = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").decode().strip())
    if canonical(policy["gitCommonDir"]) != canonical(common):
        raise ValueError("Policy belongs to a different repository")
    keep = policy["keepBranches"]
    if not isinstance(keep, list) or not keep or not all(isinstance(item, str) and item for item in keep):
        raise ValueError("keepBranches must explicitly name the permanent local branches")
    preserved = policy.get("preservedWorktrees", {})
    if not isinstance(preserved, dict):
        raise ValueError("preservedWorktrees must map exact paths to a reason and expected HEAD")
    by_path = {}
    for path, record in preserved.items():
        if not isinstance(record, dict) or not isinstance(record.get("reason"), str) or not record["reason"].strip():
            raise ValueError("Every preserved worktree needs a concrete reason")
        head = record.get("head")
        if not isinstance(head, str) or len(head) not in (40, 64) or any(c not in "0123456789abcdef" for c in head):
            raise ValueError("Every preserved worktree needs its exact expected HEAD")
        key = canonical(path)
        if key in by_path:
            raise ValueError("Duplicate worktree preservation path")
        by_path[key] = record
    branches = {}
    for row in git(repo, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads").decode().splitlines():
        name, head = row.split(" ", 1)
        branches[name] = head
    findings = []
    for name in sorted(set(branches) - set(keep)):
        findings.append({"kind": "unexpected_branch", "branch": name, "head": branches[name],
                         "action": "Check integration, ownership and recovery before cleanup; never infer deletion from age."})
    for name in sorted(set(keep) - set(branches)):
        findings.append({"kind": "missing_permanent_branch", "branch": name})
    trees = []
    for block in git(repo, "worktree", "list", "--porcelain", "-z").split(b"\0\0"):
        fields = {}
        for row in block.split(b"\0"):
            key, _, value = row.decode().partition(" ")
            if key:
                fields[key] = value
        if "worktree" not in fields:
            continue
        path = fields["worktree"]
        branch = fields.get("branch", "").removeprefix("refs/heads/")
        record = {"path": path, "head": fields.get("HEAD"), "branch": branch or None}
        if branch in keep:
            record["disposition"] = "permanent"
        else:
            preservation = by_path.get(canonical(path))
            if not preservation:
                record["disposition"] = "unaccounted"
                findings.append({"kind": "unaccounted_worktree", "path": path, "head": fields.get("HEAD")})
            elif preservation["head"] != fields.get("HEAD"):
                record["disposition"] = "preservation_outdated"
                findings.append({"kind": "preserved_worktree_advanced", "path": path, "expected": preservation["head"],
                                 "actual": fields.get("HEAD")})
            else:
                record["disposition"] = "preserved"
                record["reason"] = preservation["reason"]
        if Path(path).is_dir():
            try:
                actual_root = git(Path(path), "rev-parse", "--show-toplevel").decode().strip()
                actual_common = git(Path(path), "rev-parse", "--path-format=absolute", "--git-common-dir").decode().strip()
                if canonical(actual_root) != canonical(path) or canonical(actual_common) != canonical(common):
                    record["disposition"] = "identity_mismatch"
                    findings.append({"kind": "worktree_identity_mismatch", "path": path,
                                     "actualRoot": actual_root, "actualGitCommonDir": actual_common})
                else:
                    status = git(Path(path), "status", "--porcelain=v1", "-z", "--untracked-files=normal")
                    record["hasUncommittedFiles"] = bool(status)
            except RuntimeError as error:
                record["disposition"] = "unreadable"
                findings.append({"kind": "unreadable_worktree", "path": path, "error": str(error)})
        else:
            record["missing"] = True
            findings.append({"kind": "missing_worktree", "path": path})
        trees.append(record)
    registered = {canonical(tree["path"]) for tree in trees}
    for path, record in by_path.items():
        if path not in registered:
            findings.append({"kind": "preserved_worktree_missing_registration", "path": path,
                             "directoryExists": Path(path).is_dir(), "expectedHead": record["head"],
                             "action": "Check whether preserved files were moved or intentionally retired before updating the policy."})
    state = {"gitCommonDir": str(common), "branches": branches, "worktrees": trees}
    fingerprint = hashlib.sha256(json.dumps(state, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return {"schemaVersion": 1, "checkedAt": datetime.now(timezone.utc).isoformat(), "clean": not findings, "findings": findings,
            "stateFingerprint": fingerprint, **state,
            "limits": "Checks declared local resources only; it does not verify business completion or authorize deletion."}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--policy", required=True, help="Private JSON policy for this repository")
    parser.add_argument("--report", help="Optional explicit path to save the current result")
    parser.add_argument("--advisory", action="store_true", help="Report findings without failing a Git event")
    args = parser.parse_args(argv)
    try:
        policy = json.loads(Path(args.policy).read_text(encoding="utf-8-sig"))
        result = inspect(args.repo, policy)
        if args.report:
            target = Path(args.report)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        prefix = "PASS" if result["clean"] else "REVIEW"
        print(f"[git-cleanup] {prefix}: {len(result['branches'])} local branches, {len(result['worktrees'])} worktrees, {len(result['findings'])} unresolved resource findings.")
        for item in result["findings"]:
            print("[git-cleanup] " + json.dumps(item, ensure_ascii=False))
        return 0 if result["clean"] or args.advisory else 1
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        print(f"[git-cleanup] ERROR: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
