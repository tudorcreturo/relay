#!/usr/bin/env python3
"""Verify a worker's patch on clean clones, without touching your working tree.

1. Identity (with --worker): patch applied on the base commit == the worker's clone, file by file.
   Catches forgotten files and files changed outside the patch.
2. Result: the patch applies cleanly on today's HEAD, and the check command passes there.

  verify_patch.py --patch plan/x/handoffs/F1/F1.patch --base a1b2c3d --worker ../project-agents/F1
  verify_patch.py --patch F1.patch --check "npm ci && npm test"

The check command defaults to config.check of the plan and runs in a fresh clone, so it must
install whatever it needs. Exit code 0 means verified. Nothing is committed.
"""
import argparse
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import relaylib as lib


def run(folder, *args, env=None):
    result = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True,
                            env={**os.environ, **(env or {})})
    return result.returncode, result.stdout.strip(), result.stderr.strip()


def must(folder, *args, env=None):
    code, out, err = run(folder, *args, env=env)
    if code:
        lib.die("git %s failed in %s:\n%s" % (" ".join(args), folder, err))
    return out


def clone(repo, rev, target):
    must(repo, "clone", "-q", "--no-hardlinks", str(repo), str(target))
    must(target, "checkout", "-q", "--detach", rev)


def files(folder, rev, ignore, env=None):
    """{path: "mode blob"} of everything staged in the index, after resetting ignored paths to rev."""
    for path in ignore:
        run(folder, "reset", "-q", rev, "--", path, env=env)
    out = must(folder, "ls-files", "-s", "-z", env=env)
    rows = (row.split("\t", 1) for row in out.split("\0") if row)
    return {path: meta for meta, path in rows}


def apply(folder, patch):
    code, _, err = run(folder, "apply", "--index", "--binary", str(patch))
    return None if code == 0 else err


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--patch", required=True)
    parser.add_argument("--plan")
    parser.add_argument("--repo", help="default: the project that holds the plan, else the current repository")
    parser.add_argument("--base", help="commit the worker started from (needed with --worker)")
    parser.add_argument("--worker", help="the worker's clone")
    parser.add_argument("--check")
    parser.add_argument("--no-check", action="store_true", help="only verify that the patch applies")
    parser.add_argument("--ignore", action="append", help="paths left out of the identity check (default: plan)")
    parser.add_argument("--keep", action="store_true", help="keep the temporary clones")
    args = parser.parse_args()

    patch = Path(args.patch).resolve()
    if not patch.is_file() or not patch.stat().st_size:
        lib.die("Missing or empty patch: %s" % patch)
    check = args.check
    folder = args.repo
    if not folder or (not check and not args.no_check):
        plan = None
        here = Path.cwd().resolve()
        if args.plan or os.environ.get("RELAY_PLAN") or any(
                any(p.glob("plan/*/state.json")) for p in (here, *here.parents)):
            plan = lib.find_plan(args.plan)
        if plan:
            folder = folder or lib.project_root(plan)
            check = check or lib.load(plan)["config"]["check"]
    repo = lib.git(folder or ".", "rev-parse", "--show-toplevel")
    if not repo:
        lib.die("Not a git repository: %s" % (folder or Path.cwd()))
    if not check and not args.no_check:
        lib.die("No check command: pass --check, set it with state.py config check CMD, or use --no-check.", 2)
    if args.worker and not args.base:
        lib.die("--worker needs --base, the commit the worker started from.")

    temp = Path(tempfile.mkdtemp(prefix="relay-verify-"))
    try:
        if args.worker:
            ignore = args.ignore or ["plan"]
            base = must(repo, "rev-parse", args.base)
            clone(repo, base, temp / "identity")
            error = apply(temp / "identity", patch)
            if error:
                lib.die("FAIL identity: the patch does not apply on its own base.\n%s" % error)
            patched = files(temp / "identity", base, ignore)
            index = {"GIT_INDEX_FILE": str(temp / "worker.index")}
            must(args.worker, "read-tree", base, env=index)
            must(args.worker, "add", "-A", env=index)
            worker = files(args.worker, base, ignore, env=index)
            different = sorted(p for p in set(patched) | set(worker) if patched.get(p) != worker.get(p))
            if different:
                lib.die("FAIL identity: patch and worker clone differ in:\n" + "\n".join("  " + p for p in different))
            print("ok identity: patch == worker clone (%d files)" % len(worker))

        head = must(repo, "rev-parse", "HEAD")
        clone(repo, head, temp / "result")
        error = apply(temp / "result", patch)
        if error:
            lib.die("FAIL apply: not clean on HEAD %s. Send it back to the worker.\n%s" % (head[:8], error))
        print("ok apply: clean on HEAD %s" % head[:8])
        if args.no_check:
            print("check skipped (--no-check): the patch is NOT verified to work")
            return
        result = subprocess.run(check, shell=True, cwd=str(temp / "result"))
        if result.returncode:
            lib.die("FAIL check: '%s' exited %d" % (check, result.returncode))
        print("ok check: %s" % check)
    finally:
        if args.keep:
            print("clones kept in %s" % temp)
        else:
            shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    main()
