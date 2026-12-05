#!/usr/bin/env python3
"""A second copy of the work: the code on a private git remote, the plan folder in a mirror (zero tokens).

Why: after two weeks of building, the code, the helpers' handoffs and the process state of one
project existed in a single copy, on one laptop, and nothing warned about it.

Two parts, each optional:
  --git      push every local branch and tag to the remote named in config backup_remote.
             Fast-forward only, never --force. The lines about to leave are searched first for
             secret patterns (API keys, tokens, private keys); on a match nothing is pushed.
             It is meant for a scheduled job, or for you. Helpers and the build chat never push.
  --mirror   copy plan/<slug>/ (state, handoffs, evidence) into config mirror_dir, for example a
             folder that a cloud drive keeps in sync. Nothing is ever deleted there: what
             disappears from this machine stays in the mirror.

  backup.py              both parts that are set up
  backup.py --git        only the code
  backup.py --mirror     only the mirror
  backup.py --status     the last run of each part and its age, without running anything; exit
                         code 1 if a part failed, never ran, or is older than its limit
                         (the code 3 hours, the mirror 26 hours)
  backup.py --schedule   print a crontab line and a macOS launchd file for an hourly --git job;
                         nothing is installed

Set up once:
  git remote add backup <the address of a PRIVATE repository>
  state.py config backup_remote backup
  state.py config mirror_dir "~/CloudDrive/relay-backup"

The remote must be private: this script cannot check that for you. The record of the last run
(.backup-last.json) and the log (.backup.log) stay out of git, so a backup does not create a
commit every hour. On macOS a scheduled job may not be allowed to write into a cloud-drive
folder; in that case run --mirror from the build chat, at the end of each cycle.
"""
import argparse
import fcntl
import fnmatch
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import relaylib as lib

SKIP = (".DS_Store", "__pycache__", ".git", "*.lock", "*.tmp", ".active", ".backup.log", ".backup-last.json",
        "node_modules", ".build")
IGNORE_LINES = (".backup-last.json", ".backup.log")
SECRET = re.compile(
    rb"gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{22,}|sk-ant-[A-Za-z0-9_-]{20,}"
    rb"|sk-(proj-)?[A-Za-z0-9]{32,}|AKIA[0-9A-Z]{16}|xox[abprs]-[0-9A-Za-z-]{10,}|AIza[0-9A-Za-z_-]{35}"
    rb"|(sk|rk)_live_[0-9A-Za-z]{20,}|-----BEGIN ([A-Z]+ )?PRIVATE KEY-----")
QUIET = dict(os.environ, GIT_TERMINAL_PROMPT="0")      # never wait for a password
README = """# relay backup

A mirror made by relay's backup.py: the plan folder of a project (state, handoffs, evidence).
It is a safety copy. Nothing is deleted here, so what disappears from the computer stays.
Do not work in this folder. The code itself lives in the project's git repository.
"""


def git(repo, *args, limit=300):
    try:
        result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, env=QUIET, timeout=limit)
    except subprocess.TimeoutExpired:
        return 1, "", "stopped after %d seconds" % limit
    return (result.returncode, result.stdout.decode("utf-8", "replace").strip(),
            result.stderr.decode("utf-8", "replace").strip())


def last_row(text):
    rows = text.strip().splitlines()
    return rows[-1][:120] if rows else "no message"


def files_with_secrets(repo, revisions):
    """Names of files whose added lines match a secret pattern in these commits. Never the content."""
    process = subprocess.Popen(["git", "-C", str(repo), "log", "-p", "--no-color", "--format=commit %h", *revisions],
                               stdout=subprocess.PIPE, env=QUIET)
    name, found = "?", set()
    for row in process.stdout:
        if row.startswith(b"+++ b/"):
            name = row[6:].strip().decode("utf-8", "replace")
        elif row.startswith(b"+") and not row.startswith(b"+++") and SECRET.search(row):
            found.add(name)
    process.wait()
    return sorted(found)


def part_git(repo, remote):
    """(ok, message)."""
    if git(repo, "remote", "get-url", remote)[0]:
        return False, "the remote `%s` is missing in %s" % (remote, repo)
    code, _, error = git(repo, "fetch", remote, "--quiet", limit=180)
    if code:
        return False, "fetch failed (%s)" % last_row(error)
    _, branches, _ = git(repo, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads")
    to_push, problems = [], []
    for row in branches.splitlines():
        branch, here = row.split()
        code, there, _ = git(repo, "rev-parse", "--verify", "-q", "refs/remotes/%s/%s" % (remote, branch))
        if code:
            revisions, size = [branch, "--not", "--remotes=%s" % remote], "new branch"
        elif there == here:
            continue
        elif git(repo, "merge-base", "--is-ancestor", there, here)[0]:
            problems.append("%s does not continue the remote's history (not forcing)" % branch)
            continue
        else:
            revisions = ["%s..%s" % (there, here)]
            size = "%s commits" % git(repo, "rev-list", "--count", revisions[0])[1]
        leaking = files_with_secrets(repo, revisions)
        if leaking:
            return False, "secret pattern in %s (%s); nothing was pushed" % (branch, ", ".join(leaking[:5]))
        to_push.append((branch, size))
    pushed = []
    for branch, size in to_push:
        code, _, error = git(repo, "push", remote, branch, limit=600)
        if code:
            problems.append("push of %s failed (%s)" % (branch, last_row(error)))
        else:
            pushed.append("%s (%s)" % (branch, size))
    code, _, error = git(repo, "push", remote, "--tags")
    if code:
        problems.append("push of tags failed (%s)" % last_row(error))
    message = ("pushed " + ", ".join(pushed) if pushed else "up to date") + ", HEAD %s" % git(repo, "log", "-1", "--format=%h")[1]
    return (False, message + "; " + "; ".join(problems)) if problems else (True, message)


def skipped(name):
    return any(fnmatch.fnmatch(name, pattern) for pattern in SKIP)


def part_mirror(plan, target):
    """(ok, message). Copies new and changed files; never deletes."""
    try:
        target.mkdir(parents=True, exist_ok=True)
        if not (target / "README.md").exists():
            (target / "README.md").write_text(README, encoding="utf-8")
    except OSError as error:
        return False, "cannot write to %s (%s)" % (target, error.strerror or error)
    copied = failed = 0
    for folder, folders, names in os.walk(str(plan)):
        folders[:] = [name for name in folders if not skipped(name)]
        relative = Path(folder).relative_to(plan)
        for name in names:
            if skipped(name):
                continue
            source, copy = Path(folder) / name, target / relative / name
            try:
                seen = source.stat()
                if copy.exists() and copy.stat().st_size == seen.st_size and copy.stat().st_mtime >= seen.st_mtime:
                    continue
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(source), str(copy))
                copied += 1
            except OSError:
                failed += 1
    message = "mirrored %s: %d files copied" % (plan.name, copied)
    return (False, message + ", %d could not be copied" % failed) if failed else (True, message)


def record(plan, results):
    """results: {"git": (ok, message), "mirror": (ok, message)}. Parts that did not run keep their record."""
    last = lib.read_json(plan / ".backup-last.json", {})
    for part, (ok, message) in results.items():
        last[part] = {"at": lib.stamp(), "ok": ok, "text": message}
    lib.write_json(plan / ".backup-last.json", last)
    with open(plan / ".backup.log", "a", encoding="utf-8") as log:
        log.write("[%s] %s\n" % (lib.stamp(), " | ".join(
            "%s %s: %s" % (part, "ok" if ok else "FAILED", message) for part, (ok, message) in results.items())))


def keep_out_of_git(plan):
    """A plan made by an older relay does not ignore the backup record yet."""
    path = plan / ".gitignore"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    missing = [row for row in IGNORE_LINES if row not in text.split()]
    if missing:
        lib.write_text(path, text + ("" if text.endswith("\n") or not text else "\n") + "\n".join(missing) + "\n")


def mirror_target(plan, config):
    return Path(config["mirror_dir"]).expanduser() / ("%s-%s" % (lib.project_root(plan).name, plan.name))


def status(plan, config):
    report = lib.backup_report(plan, config)
    if not report:
        print("No backup part is set up for this plan (see backup.py --help).")
        print("If this repository already has a remote that you push to, that is your second copy.")
        return 0
    names = {"git": "the code on the remote", "mirror": "the mirror of the plan folder"}
    for part, ok, text in report:
        print("Backup, %s: %s" % (names[part], text))
    return 0 if all(ok for _, ok, _ in report) else 1


def schedule(plan):
    command = [sys.executable, str(Path(__file__).resolve()), "--git", "--plan", str(plan)]
    label = "relay.backup.%s" % lib.slug(lib.project_root(plan).name)
    log = plan / ".backup.log"
    print("# crontab (Linux, macOS): run `crontab -e` and add this line. Minute 30 of every hour.")
    print("30 * * * * %s >> %s 2>&1" % (" ".join("'%s'" % part for part in command), "'%s'" % log))
    print()
    print("# macOS launchd: save as ~/Library/LaunchAgents/%s.plist, then run" % label)
    print("#   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/%s.plist" % label)
    print("""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>%s</string>
    <key>ProgramArguments</key>
    <array>
%s
    </array>
    <key>StartCalendarInterval</key>
    <dict>
        <key>Minute</key>
        <integer>30</integer>
    </dict>
    <key>StandardOutPath</key>
    <string>%s</string>
    <key>StandardErrorPath</key>
    <string>%s</string>
</dict>
</plist>""" % (label, "\n".join("        <string>%s</string>" % part for part in command), log, log))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--plan")
    parser.add_argument("--git", action="store_true")
    parser.add_argument("--mirror", action="store_true")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--schedule", action="store_true")
    args = parser.parse_args()
    plan = lib.find_plan(args.plan)
    config = lib.load(plan)["config"]
    if args.status:
        raise SystemExit(status(plan, config))
    if args.schedule:
        return schedule(plan)
    remote = config.get("backup_remote")
    wanted = {"git": bool(remote and remote != "off"), "mirror": bool(config.get("mirror_dir"))}
    asked = [part for part in ("git", "mirror") if getattr(args, part)] or [p for p in wanted if wanted[p]]
    missing = [part for part in asked if not wanted[part]]
    if missing or not asked:
        lib.die("Not set up: %s. See backup.py --help (state.py config backup_remote / mirror_dir)."
                % (", ".join(missing) or "no backup part"))
    keep_out_of_git(plan)
    with open(plan / ".backup.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("Backup: another run is in progress, stopping.")
            return
        results = {}
        if "git" in asked:
            repo = lib.git(lib.project_root(plan), "rev-parse", "--show-toplevel")
            results["git"] = part_git(repo, remote) if repo else (False, "not a git repository")
        if "mirror" in asked:
            results["mirror"] = part_mirror(plan, mirror_target(plan, config))
        record(plan, results)
    ok = all(good for good, _ in results.values())
    print("Backup %s: %s" % ("ok" if ok else "FAILED", " | ".join("%s: %s" % (p, m) for p, (_, m) in results.items())))
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
