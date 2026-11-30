"""Shared helpers for the relay scripts: find the plan folder, lock, read and write state.

Standard library only. Python 3.9+, macOS and Linux (uses fcntl; on Windows, run under WSL).
"""
import contextlib
import datetime
import fcntl
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

STATUSES = ("todo", "doing", "review", "blocked", "parked", "done")
HOLDING = ("doing", "review")  # these keep their files reserved
KINDS = ("bug", "feature", "chore")
PACES = ("solo", "parallel")
DEFAULT_CONFIG = {
    "pace": "solo",
    "max_workers": 1,
    "usage_stop": 80,
    "context_continue": 150000,
    "check": None,
}
LOCK_TTL = 2 * 3600       # a session lock older than this is considered abandoned
CACHE_TTL = 50 * 60       # "continue in the same chat" is only worth it this long
DURATIONS_KEPT = 30


def die(message, code=1):
    print(message, file=sys.stderr)
    sys.exit(code)


def find_plan(arg=None):
    """Return the plan folder (plan/<slug>/) from --plan, RELAY_PLAN or the current directory."""
    explicit = arg or os.environ.get("RELAY_PLAN")
    if explicit:
        plan = Path(explicit).expanduser().resolve()
        if not (plan / "state.json").is_file():
            die("No state.json in %s. Create it with: state.py init <slug>" % plan)
        return plan
    here = Path.cwd().resolve()
    for folder in (here, *here.parents):
        if (folder / "state.json").is_file() and folder.parent.name == "plan":
            return folder
        found = sorted(p.parent for p in folder.glob("plan/*/state.json"))
        if len(found) == 1:
            return found[0]
        if found:
            die("Several plans here, pass --plan:\n" + "\n".join("  %s" % p for p in found))
    die("No plan found. Create one with: state.py init <slug>")


def project_root(plan):
    return plan.parent.parent


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except ValueError as error:
        die("%s is not valid JSON: %s" % (path, error))


def write_text(path, text):
    """Atomic write: a reader sees the old file or the new one, never half of it."""
    path = Path(path)
    handle, tmp = tempfile.mkstemp(dir=str(path.parent), prefix="." + path.name, suffix=".tmp")
    with os.fdopen(handle, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, str(path))


def write_json(path, data):
    write_text(path, json.dumps(data, ensure_ascii=False, indent=1) + "\n")


@contextlib.contextmanager
def state_lock(plan):
    with open(plan / ".state.lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def load(plan):
    state = read_json(plan / "state.json", None)
    if state is None:
        die("No state.json in %s" % plan)
    state["config"] = {**DEFAULT_CONFIG, **state.get("config", {})}
    for key in ("queue", "durations", "decisions", "questions", "notes", "parking"):
        state.setdefault(key, [])
    state.setdefault("resume", None)
    state.setdefault("head", None)
    return state


@contextlib.contextmanager
def edit(plan):
    """Read, change and save state.json under one lock. Nothing is saved if the block fails."""
    with state_lock(plan):
        state = load(plan)
        yield state
        write_json(plan / "state.json", state)


def archived(plan):
    return read_json(plan / "archive.json", {}).get("queue", [])


def find_item(state, item_id):
    for item in state["queue"]:
        if item["id"] == item_id:
            return item
    die("No slice with id %s in the queue." % item_id)


def now():
    return datetime.datetime.now().astimezone()


def stamp():
    return now().isoformat(timespec="seconds")


def minutes_since(text):
    then = datetime.datetime.fromisoformat(text)
    return (now() - then).total_seconds() / 60


def git(folder, *args, env=None):
    """Output of a git command, or None if it fails (for example outside a repository)."""
    try:
        result = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True,
                                env={**os.environ, **(env or {})})
    except FileNotFoundError:
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def clean_path(path):
    path = path.strip().rstrip("*").rstrip("/")
    while path.startswith("./"):
        path = path[2:]
    return path or "."


def overlaps(first, second):
    """True if two lists of files or folders touch each other."""
    for a in map(clean_path, first):
        for b in map(clean_path, second):
            if "." in (a, b) or a == b or a.startswith(b + "/") or b.startswith(a + "/"):
                return True
    return False


def handoff_path(plan, item_id):
    found = sorted((plan / "handoffs").glob("**/%s-handoff.md" % item_id), key=os.path.getmtime)
    return found[-1] if found else None
