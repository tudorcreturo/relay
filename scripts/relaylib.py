"""Shared helpers for the relay scripts: find the plan folder, lock, read and write state.

Standard library only. Python 3.9+, macOS and Linux (uses fcntl; on Windows, run under WSL).
"""
import contextlib
import datetime
import fcntl
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

VERSION = 3
STATUSES = ("todo", "doing", "review", "blocked", "parked", "dropped", "done")
HOLDING = ("doing", "review")  # these keep their files reserved
CLOSED = ("done", "dropped")
KINDS = ("bug", "feature", "docs", "test", "chore", "user")
VISIBLE = ("bug", "feature")   # what the user sees in the product
PACES = ("solo", "parallel")
BANDS = ("now", "bugs", "planned", "internal", "later")
LINE = "later"                 # the band below the finish line
NAME_MAX = 60
DESCRIPTION_MAX = 400
DEFAULT_CONFIG = {
    "pace": "solo",
    "max_workers": 1,
    "usage_stop": 80,
    "context_continue": 150000,
    "context_close": None,
    "check": None,
    "check_fast": None,
    "commits": False,
    "env_check": None,
    "finish_line": None,
    "milestones": [],
    "handoff_turns": 120,
    "handoff_context": 250000,
    "proof_shots": False,
    "backup_remote": None,
    "mirror_dir": None,
    "clones_dir": None,
}
LOCK_TTL = 2 * 3600       # a session lock older than this is considered abandoned
CACHE_TTL = 50 * 60       # "continue in the same chat" is only worth it this long
DURATIONS_KEPT = 30
BACKUP_MAX_HOURS = {"git": 3.0, "mirror": 26.0}


SESSION = re.compile(r"(relay \d\d/\d\d \d\d:\d\d)\b")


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
    for key in ("queue", "durations", "decisions", "questions", "notes", "parking", "acceptances"):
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


def when(text):
    """A stamp written by stamp() (or any ISO time) as an aware datetime, or None."""
    try:
        moment = datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.astimezone()


def minutes_since(text):
    then = when(text)
    return (now() - then).total_seconds() / 60 if then else 0.0


def git(folder, *args, env=None):
    """Output of a git command, or None if it fails (for example outside a repository)."""
    try:
        result = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True,
                                env={**os.environ, **(env or {})})
    except FileNotFoundError:
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def head(plan):
    return git(project_root(plan), "rev-parse", "--short", "HEAD")


def first_line(command, folder, timeout=60):
    """First output line of a shell command, or None if it fails or prints nothing."""
    if not command:
        return None
    try:
        result = subprocess.run(command, shell=True, cwd=str(folder), capture_output=True, text=True,
                                timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = [row.strip() for row in result.stdout.splitlines() if row.strip()]
    return lines[0][:200] if result.returncode == 0 and lines else None


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-") or "x"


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


def same_session(first, second):
    """True if two titles name the same build chat. Only the last part of a title changes
    while a chat works ("relay 12/05 16:11 state" becomes "relay 12/05 16:11 F3")."""
    if first == second:
        return True
    a, b = SESSION.match(first or ""), SESSION.match(second or "")
    return bool(a and b and a.group(1) == b.group(1))


def eta_line(state):
    """HH:MM - ~N min left: F3 (helper), B2 (check). Rough by design: it leans on logged durations."""
    durations = state["durations"]
    checks = [d["check"] for d in durations if d.get("check")]
    measured = len(checks) >= 3
    check = statistics.median(checks) if measured else 15
    worker = "helper" if state["config"]["pace"] == "parallel" else "this chat"
    flying = []
    for item in state["queue"]:
        if item["status"] == "doing":
            samples = [d["minutes"] for d in durations if d.get("model") == item.get("model")]
            if len(samples) < 3:
                samples = [d["minutes"] for d in durations]
            measured = measured and len(samples) >= 3
            total = statistics.median(samples) if len(samples) >= 3 else 45
            flying.append((max(5, total - minutes_since(item["started"])), "%s (%s)" % (item["id"], worker)))
        elif item["status"] == "review":
            flying.append((check, "%s (check)" % item["id"]))
    clock = now().strftime("%H:%M")
    if not flying:
        return "%s - nothing in progress" % clock
    # Workers run side by side; verification is one at a time.
    left = max(minutes for minutes, _ in flying) + check * (len(flying) - 1)
    return "%s - ~%d min left: %s%s" % (clock, max(5, int(5 * round(left / 5))),
                                        ", ".join(name for _, name in flying),
                                        "" if measured else " (a guess: fewer than 3 slices measured)")


def baton(plan):
    """(on, holder) of the plan's baton, which baton.py keeps: (False, None) when the plan has none.
    The holder is the shift in progress: its number, title, session, origin and start."""
    try:
        with open(plan / "baton.json", encoding="utf-8") as f:
            data = json.load(f)
        return bool(data.get("on")), data.get("holder") or None
    except (OSError, ValueError, AttributeError):
        return False, None


def baton_on(plan):
    """True when the user turned the baton on for this plan (baton.py): build chats hand over by themselves."""
    return baton(plan)[0]


def my_session():
    """The Claude Code session a script runs in (Claude Code sets it for the commands it runs), or None."""
    if "RELAY_BATON_SESSION" in os.environ:        # tests only
        return os.environ["RELAY_BATON_SESSION"] or None
    return os.environ.get("CLAUDE_CODE_SESSION_ID") or None


def holds_baton(holder, title):
    """True when the chat that runs the script is the shift `holder`: by its session where both are known,
    else by the title."""
    if not holder:
        return False
    mine = my_session()
    if mine and holder.get("session"):
        return holder["session"] == mine
    return bool(holder.get("title") and title and same_session(holder["title"], title))


def baton_line(plan):
    """One line about the baton for `state.py resume` and `state.py status`, or None while it is off.
    It names the next step, because the lock step of a resume comes before anything else is read."""
    on, holder = baton(plan)
    if not on:
        return None
    if not holder:
        return ("baton: on, no shift in progress. The baton replaces the session lock: read references/baton.md, "
                "then `baton.py take --title` in place of `state.py lock`.")
    if my_session() and holder.get("session") == my_session():
        if not holder.get("signed"):
            return ("baton: on, this chat holds it (shift %s, not signed yet): read references/baton.md, set the "
                    "title, then `baton.py sign --title`." % holder.get("shift"))
        return ("baton: on, this chat holds it (shift %s): `baton.py pulse --title` at every cycle, `baton.py pass` "
                "as the last command." % holder.get("shift"))
    return ('baton: on, shift %s holds it ("%s", started by %s). Read references/baton.md, then ask with '
            "`baton.py take --title` in place of `state.py lock`: it answers BUSY while that shift is alive."
            % (holder.get("shift"), holder.get("title") or "no title yet",
               "the watchdog" if holder.get("origin") == "scheduled" else "the user"))


def open_questions(state):
    return len(state["questions"]) + sum(len(i.get("questions", [])) for i in state["queue"])


def finish_line(state):
    """(milestones, accepted ones, open bugs above the line): what the finish line is measured on."""
    names = list(state["config"].get("milestones") or [])
    accepted = [a["milestone"] for a in state.get("acceptances", [])]
    bugs = [i["id"] for i in state["queue"]
            if i["kind"] == "bug" and i.get("band") != LINE and i["status"] not in CLOSED]
    return names, accepted, bugs


def backup_report(plan, config):
    """[(part, ok, text)] for each backup part that is set up, from the record of its last run."""
    last = read_json(plan / ".backup-last.json", {})
    remote = config.get("backup_remote")
    parts = [("git", remote and remote != "off"), ("mirror", config.get("mirror_dir"))]
    report = []
    for part, wanted in parts:
        if not wanted:
            continue
        entry = last.get(part)
        if not entry:
            report.append((part, False, "never ran"))
            continue
        hours = minutes_since(entry["at"]) / 60
        old = hours > BACKUP_MAX_HOURS[part]
        text = "%s, %.1f hours ago%s (%s)" % ("ok" if entry["ok"] else "FAILED", hours,
                                             ", older than %g hours" % BACKUP_MAX_HOURS[part] if old else "",
                                             entry["text"])
        report.append((part, entry["ok"] and not old, text))
    return report
