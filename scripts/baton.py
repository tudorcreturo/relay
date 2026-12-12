#!/usr/bin/env python3
"""The baton: build chats hand the work to each other while nobody is at the keyboard.

Why: on one measured day the work stood still 9 hours out of 24, because every build chat ended with
"open a new chat and type /relay" and then waited for the user. One chat died silently and nobody noticed
for 3 hours and 26 minutes. A chat cannot open the next chat by itself, so the handover goes through the
disk: the chat writes here that it passed the baton, and a scheduled task (the watchdog, every 30 minutes)
starts a new chat that asks this script whether to take it.

Words: a shift is one build chat that holds the baton. The watchdog is the scheduled task. A tick is one
run of the watchdog.

Whether a shift is alive is read from files: when its transcript was last written, when its helpers last
wrote, and whether heavy commands still run (slot.py, verify_patch.py, mutate.py, or your own pattern) in the
project folder or in a helper clone.

  baton.py start [--processes REGEX]   the user turns the baton on (creates plan/<slug>/baton.json); it prints the
                                       scheduled task to create, and makes the build chat that holds the session
                                       lock the first shift
  baton.py task                        the settings and the instructions of the scheduled task, with this plan's paths
  baton.py stop --reason "..."         the user's switch: no new shift starts; the current one finishes its work
  baton.py tick                        the watchdog, at every run: WAIT..., WAIT-PUSH... or TAKE...
  baton.py take --title T [--force]    a build chat the user started: OFF..., BUSY... or TAKE...
  baton.py sign --title T              a shift started by the watchdog, after it set its title
  baton.py pulse [--title T]           a sign of life while work is in flight; LOST... if another shift holds
                                       the baton
  baton.py pass --reason "..." [--stop "why"]
                                       closing: PASSED..., PASSED-NO-WATCHDOG... or PASSED-STOPPED...
  baton.py status [--last N] [--json]  for the human: who holds the baton, the last shifts, the link that opens
                                       each one in the Claude desktop app, and whether it shows on the phone

The first printed line is the verdict; the rest explains it. The exit code is 0, except for the refusals
BUSY, LOST and NO-SHIFT: they end with 1, so a chain of commands joined by `&&` stops there.
Every command accepts --plan plan/<slug>.

The shift that runs the script is recognised by CLAUDE_CODE_SESSION_ID, which Claude Code sets for the
commands it runs; the title is for the human. `status` also reads the desktop app's own session records
to find the link of each shift. Those records and the transcripts are not a public interface: if their
format changes, the links and the titles go missing and everything else keeps working.

For tests, these replace the measurements: RELAY_BATON_NOW (seconds), RELAY_BATON_SESSION, RELAY_BATON_BUSY
(0 or 1), RELAY_BATON_FINISHED (a number), RELAY_POWER (ac or battery), RELAY_PROJECTS_DIR, RELAY_APP_SESSIONS.
"""
import argparse
import contextlib
import datetime
import fcntl
import json
import os
import shlex
import subprocess
import time
from pathlib import Path

import relaylib as lib
import state as plan_state
import usage

SILENCE_MAX = 25          # minutes with no write (chat, helpers) and no heavy command: the shift is dead
SILENCE_BUSY_MAX = 100    # minutes of chat silence while heavy commands still run: they hang, the shift is dead
TAKEOVER_MAX = 10         # minutes from TAKE to the signature or the first sign of life
WATCHDOG_MAX = 90         # minutes with no tick: the scheduled task is missing or paused
SHIFTS_PER_DAY_MAX = 16   # more shifts than this in one day: something keeps killing them
IDLE_SHIFTS_MAX = 2       # long shifts in a row that finished no slice
LONG_SHIFT = 30
SHORT_SHIFTS_MAX = 3      # shifts in a row closed in under SHORT_SHIFT minutes: they die at startup
SHORT_SHIFT = 10
HISTORY_MAX = 60
REFUSED = 1               # the exit code of BUSY, LOST and NO-SHIFT: the baton is not with the chat that asked
PROCESSES = r"(slot|verify_patch|mutate)\.py"
# The form of the `link` field that the desktop app gives for a session.
APP_LINK = "claude://claude.ai/epitaxy/%s"
APP_FOLDERS = ("~/Library/Application Support/Claude/claude-code-sessions", "~/.config/Claude/claude-code-sessions")
IGNORED = "baton.json"


def clock():
    return float(os.environ.get("RELAY_BATON_NOW") or time.time())


def stamp(moment=None):
    moment = clock() if moment is None else moment
    return datetime.datetime.fromtimestamp(moment).astimezone().isoformat(timespec="seconds")


def minutes_since(text):
    then = lib.when(text)
    return (clock() - then.timestamp()) / 60 if then else None


def hour(text, form="%m/%d %H:%M"):
    then = lib.when(text)
    return then.astimezone().strftime(form) if then else "?"


def count(number, word):
    return "%s %s%s" % ("?" if number is None else number, word, "" if number == 1 else "s")


def read(plan):
    data = lib.read_json(plan / "baton.json", None)
    if data is not None:
        data.setdefault("on", False)
        data.setdefault("holder", None)
        data.setdefault("history", [])
    return data


def write(plan, data):
    data["history"] = data["history"][-HISTORY_MAX:]
    lib.write_json(plan / "baton.json", data)


@contextlib.contextmanager
def locked(plan):
    with open(plan / ".baton.lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def session_lock(plan, title):
    """The baton keeps the session lock of the plan (.active), so a shift never needs `state.py lock`."""
    if title:
        lib.write_text(plan / ".active", title + "\n")


# ---------- signs of life ----------

def projects_dir():
    forced = os.environ.get("RELAY_PROJECTS_DIR")
    return Path(forced) if forced else Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser() / "projects"


def age(path):
    try:
        return (clock() - os.path.getmtime(str(path))) / 60
    except OSError:
        return None


my_session = lib.my_session       # the Claude Code session this script runs in


def transcript_of(session):
    found = sorted(projects_dir().glob("*/%s.jsonl" % session)) if session else []
    return str(found[0]) if found else None


def transcript_by_title(title):
    """The newest transcript written in the last 3 hours whose title names the same chat."""
    best = None
    for jsonl in projects_dir().glob("*/*.jsonl"):
        minutes = age(jsonl)
        if minutes is None or minutes > 180:
            continue
        named = usage.session_title(jsonl)
        if named and lib.same_session(named, title) and (best is None or minutes < best[0]):
            best = (minutes, str(jsonl))
    return best[1] if best else None


def other_session(holder):
    """True when the script certainly runs in another session than the one holding the baton."""
    mine = my_session()
    return bool(mine and holder.get("session") and holder["session"] != mine)


def clones_dir(plan):
    """The folder that holds the helper clones of this project."""
    root = lib.project_root(plan)
    return Path(lib.load(plan)["config"].get("clones_dir") or root.parent / (root.name + "-agents")).expanduser()


def newest_helper(plan, holder):
    """Minutes since a helper last wrote: the shift's subagents and the sessions in the helper clones."""
    prefix = usage.encode(clones_dir(plan).resolve())
    found = []
    for folder in projects_dir().glob("*"):
        if folder.name == prefix or folder.name.startswith(prefix + "-"):
            found += [age(path) for path in folder.glob("*.jsonl")]
    transcript = (holder or {}).get("transcript")
    if transcript:
        found += [age(path) for path in Path(transcript[:-len(".jsonl")]).glob("subagents/*.jsonl")]
    found = [minutes for minutes in found if minutes is not None]
    return min(found) if found else None


def folder_of(pid):
    """The folder a process runs in, or None when it cannot be read."""
    try:
        return os.readlink("/proc/%d/cwd" % pid)                # Linux
    except OSError:
        pass
    try:
        out = subprocess.run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"], capture_output=True, text=True,
                             timeout=10).stdout                 # macOS
    except (OSError, subprocess.SubprocessError):
        return None
    return next((row[1:] for row in out.splitlines() if row.startswith("n")), None)


def busy(plan, pattern):
    """True while a heavy command of this project still runs: one started in the project or in a helper clone.
    Other projects on the same computer run scripts with the same names; they say nothing about this shift.
    A process whose folder cannot be read counts, so a doubt keeps the shift alive."""
    forced = os.environ.get("RELAY_BATON_BUSY")
    if forced is not None:
        return forced == "1"
    try:
        out = subprocess.run(["pgrep", "-f", pattern or PROCESSES], capture_output=True, text=True, timeout=10).stdout
        pids = [int(pid) for pid in out.split() if pid.strip() and int(pid) != os.getpid()]
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    own = [os.path.realpath(str(folder)) for folder in (lib.project_root(plan), clones_dir(plan))]
    for pid in pids:
        where = folder_of(pid)
        if where is None or any(usage.under(os.path.realpath(where), folder) for folder in own):
            return True
    return False


def signs(plan, data, holder):
    """(alive, why) for the shift that holds the baton."""
    chat = age(holder["transcript"]) if holder.get("transcript") else None
    start = minutes_since(holder.get("since")) or 0
    last = min(value for value in (chat, minutes_since(holder.get("pulse")), start) if value is not None)
    helper = newest_helper(plan, holder)
    working = busy(plan, data.get("processes"))
    parts = ["the chat wrote %.0f min ago" % last]
    if helper is not None and helper < 600:
        parts.append("a helper %.0f min ago" % helper)
    parts.append("heavy commands still run" if working else "no heavy command runs")
    text = ", ".join(parts)
    quiet_helpers = helper is None or helper > SILENCE_MAX
    if not holder.get("signed") and chat is None and start > TAKEOVER_MAX and not working and quiet_helpers:
        return False, "the shift gave no sign after it took the baton (%s)" % text
    if last <= SILENCE_MAX or not quiet_helpers:
        return True, text
    if working and last <= SILENCE_BUSY_MAX:
        return True, text
    if working:
        return False, "the chat is silent for %.0f min while commands run: probably a hung command (%s)" % (last, text)
    return False, "nothing moves any more (%s)" % text


# ---------- measurements ----------

def finished_since(plan, holder):
    """Slices finished since the shift began: its progress, with or without commits."""
    forced = os.environ.get("RELAY_BATON_FINISHED")
    if forced is not None:
        return int(forced)
    since = lib.when(holder.get("since"))
    if not since:
        return None
    done = 0
    for item in lib.load(plan)["queue"] + lib.archived(plan):
        finished = lib.when(item.get("finished")) if item.get("status") == "done" else None
        done += bool(finished and finished >= since)
    return done


def work_waiting(plan):
    """Slices above the line that a shift can still work on."""
    return sum(1 for item in lib.load(plan)["queue"]
               if item["status"] in ("todo", "doing", "review") and item.get("band") != lib.LINE
               and item.get("kind") != "user")


def close(plan, data, end, reason):
    holder = data.get("holder")
    if not holder:
        return None
    row = {"shift": holder.get("shift"), "title": holder.get("title"), "origin": holder.get("origin"),
           "session": holder.get("session"), "since": holder.get("since"), "until": stamp(),
           "minutes": round(minutes_since(holder.get("since")) or 0), "finished": finished_since(plan, holder),
           "end": end, "reason": reason}
    data["history"].append(row)
    data["holder"] = None
    return row


def new_shift(data, origin, title=None, transcript=None):
    number = max([row.get("shift") or 0 for row in data["history"]] + [0]) + 1
    mine = my_session()
    data["holder"] = {"shift": number, "title": title, "session": mine, "transcript": transcript_of(mine) or transcript,
                      "since": stamp(), "origin": origin, "signed": bool(title)}
    return data["holder"]


def stop(data, who, reason):
    data.update(on=False, stopped_by=who, stopped_why=reason, stopped_at=stamp())


def restart(data):
    data["on"] = True
    for key in ("stopped_by", "stopped_why", "stopped_at", "push"):
        data.pop(key, None)


def guards(plan, data):
    """Why no new shift starts now: (verdict, text) or None. WAIT-PUSH is given once per reason."""
    def push(key, text):
        if (data.get("push") or {}).get("key") == key:
            return "WAIT", text
        data["push"] = {"key": key, "at": stamp()}
        return "WAIT-PUSH", text

    if plan_state.power() == "battery":
        return "WAIT", "the computer runs on battery; a shift starts on mains power"
    if not work_waiting(plan):
        return push("empty", "relay: the queue above the line is empty, the baton waits. Report new work with "
                             "/relay report, or move a slice above the line.")
    history = data["history"]
    today = stamp()[:10]
    started = sum(1 for row in history if str(row.get("since", ""))[:10] == today)
    if started >= SHIFTS_PER_DAY_MAX:
        return push("many-" + today, "relay: %d shifts today, over the limit; the baton waits until tomorrow. "
                                     "Look at why they close." % started)
    last = history[-IDLE_SHIFTS_MAX:]
    if len(last) == IDLE_SHIFTS_MAX and all((row.get("minutes") or 0) >= LONG_SHIFT and row.get("finished") == 0
                                            for row in last):
        stop(data, "guard", "%d shifts in a row finished no slice" % IDLE_SHIFTS_MAX)
        return push("idle-%s" % last[-1].get("shift"),
                    "relay: %d shifts in a row finished no slice. The baton is stopped; look at the last shift, "
                    "then type /relay." % IDLE_SHIFTS_MAX)
    last = history[-SHORT_SHIFTS_MAX:]
    if len(last) == SHORT_SHIFTS_MAX and all((row.get("minutes") or 0) < SHORT_SHIFT for row in last):
        stop(data, "guard", "%d shifts in a row closed in under %d minutes" % (SHORT_SHIFTS_MAX, SHORT_SHIFT))
        return push("short-%s" % last[-1].get("shift"),
                    "relay: %d shifts in a row died at startup. The baton is stopped; look at the last shift, "
                    "then type /relay." % SHORT_SHIFTS_MAX)
    return None


def shift_row(row):
    return "shift %s, %s, %s-%s, %s min, %s finished, %s%s" % (
        row.get("shift"), row.get("origin") or "?", hour(row.get("since")), hour(row.get("until"), "%H:%M"),
        row.get("minutes"), count(row.get("finished"), "slice"), row.get("end"),
        ": " + str(row["reason"]) if row.get("reason") else "")


OFF = "OFF: this plan has no baton. Work as a normal build chat; `baton.py start` turns it on when the user asks."
# What a chat does when the baton turned out to be with another shift. The other shift works in the same plan,
# and in solo pace in the same folder: anything this chat still writes there collides with it.
LOST = ("Stop here. Start nothing, finish nothing, commit nothing, install nothing, and change nothing in the plan: "
        "no `slices.py`, no `state.py close`, no `baton.py pass`. Add one entry to LOG.md with `state.py log` (what "
        "this chat has in flight: the slice, the files it changed, the clone, the patch), tell the user in one line, "
        "and end the chat. The other shift decides what to do with what is left.")

# The instructions of the scheduled task. references/baton.md shows the same text; a test keeps the two equal.
TASK = """You are the watchdog of the relay baton for this project.

At every start, run exactly one command and read its first printed line:

%s

- It starts with "WAIT:": answer with that line and stop. Read nothing, start nothing, run no other command.
- It starts with "WAIT-PUSH:": send one push notification with the text after "WAIT-PUSH: " (if you have a tool for that), answer with the same line and stop.
- It starts with "TAKE:": you are the next shift of the build chat. Invoke the skill `relay` with the words "scheduled shift" and follow it: set your title, then run `baton.py sign`, not `baton.py take`.
- Anything else (an error, a missing script): answer with what the command printed and stop."""
RULE = "-" * 20


def task(plan):
    """The scheduled task, ready to give to the user: its settings and its instructions, with the paths filled in."""
    command = "python3 %s tick --plan %s" % (shlex.quote(str(Path(__file__).resolve())), shlex.quote(str(plan)))
    return "\n".join([
        "The scheduled task (the watchdog). The user creates it once, in the Claude desktop app: Scheduled, New task.",
        "Put the four settings and the instructions in your message to them, word for word. A pointer to a file is "
        "not enough.",
        "  Folder: %s" % lib.project_root(plan),
        "  Schedule: every 30 minutes",
        "  Permission mode: the same as in the chats where the user builds (a shift that has to ask for permission "
        "stands still until someone answers)",
        "  Instructions: the text between the two lines",
        RULE, TASK % command, RULE,
        "Create the task for them only if they say so in words."])


# ---------- the desktop app's view of a shift ----------

def app_records(wanted):
    """{key: record} for shifts wanted as {key: (session id, title)}, from the desktop app's session files."""
    forced = os.environ.get("RELAY_APP_SESSIONS")
    folders = [Path(forced)] if forced else [Path(f).expanduser() for f in APP_FOLDERS]
    paths = [path for folder in folders if folder.is_dir() for path in folder.glob("*/*/local_*.json")]
    found = {}
    for path in sorted(paths, key=lambda p: age(p) or 0):          # the newest first
        missing = {key: value for key, value in wanted.items() if key not in found}
        if not missing:
            break
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if not any((session and session in text) or (not session and title and lib.SESSION.match(title)
                                                      and lib.SESSION.match(title).group(1) in text)
                   for session, title in missing.values()):
            continue
        try:
            record = json.loads(text)
        except ValueError:
            continue
        if not isinstance(record, dict) or not str(record.get("sessionId") or "").startswith("local_"):
            continue
        titles = [t for t in [record.get("title")] + list(record.get("previousTitles") or []) if isinstance(t, str)]
        for key, (session, title) in missing.items():
            if session:
                if record.get("cliSessionId") == session:
                    found[key] = record
            elif title and any(lib.same_session(t, title) for t in titles) and "-agents" not in str(record.get("cwd")):
                found[key] = record                                 # helper sessions carry "relay ..." titles too
    return found


def in_app(record):
    if not record:
        return {"link": None, "app_title": None, "phone": None}
    return {"link": APP_LINK % record["sessionId"],
            "app_title": record.get("title") if isinstance(record.get("title"), str) else None,
            # linked to Remote Control: it shows in the phone app and on claude.ai/code
            "phone": bool(record.get("bridgeSessionIds")) and record.get("remoteControlUserEnabled") is not False}


def view(plan, data, last):
    """What `status` shows: the shift in progress and the last ones, the newest first."""
    holder, history = data.get("holder"), list(reversed(data["history"][-last:]))
    rows = ([holder] if holder else []) + history
    records = app_records({index: (row.get("session"), row.get("title")) for index, row in enumerate(rows)})
    shown = []
    for index, row in enumerate(rows):
        extra = in_app(records.get(index))
        shown.append({**{key: row.get(key) for key in ("shift", "origin", "since", "until", "minutes", "finished",
                                                       "end", "reason")},
                      "title": extra["app_title"] or row.get("title"), "link": extra["link"], "phone": extra["phone"]})
    current = None
    if holder:
        current = shown.pop(0)
        alive, why = signs(plan, data, holder)
        current.update(alive=alive, signs=why, minutes=round(minutes_since(holder.get("since")) or 0),
                       finished=finished_since(plan, holder))
    tick = minutes_since(data.get("last_tick"))
    return {"on": data["on"], "stopped_by": data.get("stopped_by"), "stopped_why": data.get("stopped_why"),
            "stopped_at": data.get("stopped_at"), "watchdog_minutes": None if tick is None else round(tick),
            "current": current, "history": shown}


def app_line(row):
    if not row.get("link"):
        return None
    return "  open it: %s (%s)" % (row["link"], "it shows on the phone" if row["phone"]
                                  else "not on the phone: Remote Control is off for it")


def lost(holder):
    """The verdict for a chat that asks about a baton another shift holds."""
    shown = in_app(app_records({0: (holder.get("session"), holder.get("title"))}).get(0))
    print('LOST: the baton is with shift %s ("%s", since %s), not with this chat. If this chat held it, it was '
          "counted as dead while it was silent." % (
              holder.get("shift"), shown["app_title"] or holder.get("title") or "no title yet",
              hour(holder.get("since"))))
    if app_line(shown):
        print(app_line(shown))
    print(LOST)
    raise SystemExit(REFUSED)


# ---------- the commands ----------

def adopt(plan, data):
    """The build chat that holds the session lock when the baton is turned on becomes the first shift.
    Without this it would go on working with no baton, and the next tick would start a second chat on the plan."""
    info = plan_state.lock_info(plan)
    if data.get("holder") or not info or info[1] >= lib.LOCK_TTL:
        return None
    transcript = transcript_by_title(info[0])
    holder = new_shift(data, "user", info[0])
    # The lock may belong to another chat than the one that runs `start`: its transcript tells which chat it is.
    holder.update(session=Path(transcript).stem if transcript else None, transcript=transcript)
    return holder


def cmd_start(args, plan):
    with locked(plan):
        data = read(plan) or {"on": False, "holder": None, "history": []}
        restart(data)
        if args.processes:
            data["processes"] = args.processes
        adopted = adopt(plan, data)
        write(plan, data)
        ignore = plan / ".gitignore"
        listed = ignore.read_text(encoding="utf-8") if ignore.exists() else ""
        if IGNORED not in listed.split():
            lib.write_text(ignore, listed + ("" if listed.endswith("\n") or not listed else "\n") + IGNORED + "\n")
    print("ON: the next shift starts at the next tick of the watchdog (the scheduled task).")
    if adopted:
        print('Shift %s is the build chat that holds the session lock ("%s"). If that is this chat, go on building '
              "under references/baton.md: wait for nothing from the user, and end with `baton.py pass`."
              % (adopted["shift"], adopted["title"]))
    tick = minutes_since(data.get("last_tick"))
    if tick is None or tick > WATCHDOG_MAX:
        print("%s: without the scheduled task nothing will start."
              % ("No tick seen yet" if tick is None else "The last tick was %.0f min ago" % tick))
        print(task(plan))


def cmd_task(args, plan):
    print(task(plan))


def cmd_stop(args, plan):
    with locked(plan):
        data = read(plan)
        if data is None:
            print(OFF)
            return
        stop(data, "user", args.reason or "no reason given")
        write(plan, data)
    print("STOPPED: no new shift starts by itself. The shift in progress, if there is one, finishes its work. "
          "`baton.py start` turns it on again.")


def cmd_tick(args, plan):
    with locked(plan):
        data = read(plan)
        if data is None:
            print("WAIT: " + OFF[5:])
            return
        data["last_tick"] = stamp()
        try:
            if not data["on"]:
                # Only a stop made by a guard is lifted by a /relay of the user (cmd_take).
                again = ("`baton.py start` or a /relay typed by the user turns it on"
                         if data.get("stopped_by") == "guard"
                         else "`baton.py start` turns it on, when the user asks for unattended work again")
                print("WAIT: the baton is stopped (%s, %s: %s). %s." % (
                    data.get("stopped_by") or "?", hour(data.get("stopped_at")),
                    data.get("stopped_why") or "no reason", again))
                return
            holder, before = data.get("holder"), "no shift before"
            if holder:
                alive, why = signs(plan, data, holder)
                if alive:
                    print('WAIT: shift %s ("%s") is alive: %s.' % (holder.get("shift"),
                                                                 holder.get("title") or "no title yet", why))
                    return
                row = close(plan, data, "dead", why)
                before = 'shift %s ("%s") died without closing: %s' % (row["shift"], row["title"] or "no title", why)
            elif data["history"]:
                row = data["history"][-1]
                before = "shift %s closed at %s (%s%s)" % (row.get("shift"), hour(row.get("until")), row.get("end"),
                                                           ": " + str(row["reason"]) if row.get("reason") else "")
            blocked = guards(plan, data)
            if blocked:
                print("%s: %s" % blocked)
                return
            data.pop("push", None)
            taken = new_shift(data, "scheduled")
            print("TAKE: shift %s. Before: %s." % (taken["shift"], before))
            print('You are the scheduled shift of this plan: follow the skill /relay as a build chat ("B. Resume") '
                  "with references/baton.md.")
            print('After you set the session title: baton.py sign --title "<the title>".')
            if data["history"] and data["history"][-1].get("end") == "dead":
                print("The shift before died: first look at what it left (hung commands, `git status --short`, "
                      "slices still `doing`, handoffs newer than the state).")
        finally:
            write(plan, data)


def cmd_take(args, plan):
    with locked(plan):
        data = read(plan)
        if data is None:
            print(OFF)
            return
        holder, mine = data.get("holder"), my_session()
        same_chat = holder and ((mine and holder.get("session") == mine)
                                or (not other_session(holder) and holder.get("title")
                                    and lib.same_session(holder["title"], args.title)))
        if same_chat:
            holder.update(title=args.title, signed=True, pulse=stamp())
            session_lock(plan, args.title)
            write(plan, data)
            print('TAKE: shift %s is already yours ("%s").' % (holder.get("shift"), args.title))
            return
        if holder:
            alive, why = signs(plan, data, holder)
            if alive and not args.force:
                shown = in_app(app_records({0: (holder.get("session"), holder.get("title"))}).get(0))
                print('BUSY: shift %s ("%s", %s, since %s) is alive: %s.' % (
                    holder.get("shift"), shown["app_title"] or holder.get("title") or "no title yet",
                    holder.get("origin"), hour(holder.get("since")), why))
                if app_line(shown):
                    print(app_line(shown))
                print("Give the user its title%s, then stop; take it only if the user's words ask for it (--force)."
                      % (" and that link" if shown["link"] else ""))
                if not holder.get("signed"):
                    print("That shift was just started by the watchdog and has not signed yet. If you are that "
                          'scheduled shift, run `baton.py sign --title "<the title>"`, not `take`.')
                raise SystemExit(REFUSED)
            close(plan, data, "taken by the user" if alive else "dead", why)
        was_guard = not data["on"] and data.get("stopped_by") == "guard"
        if was_guard:
            restart(data)
        taken = new_shift(data, "user", args.title, transcript_by_title(args.title))
        session_lock(plan, args.title)
        write(plan, data)
        print('TAKE: shift %s ("%s"), started by the user.%s' % (
            taken["shift"], args.title, " The baton was stopped by a guard; it is on again." if was_guard else ""))
        if not data["on"]:
            print("The baton is stopped (%s): nothing starts after this shift. Close it like any shift, with "
                  "`baton.py pass`: the verdict will be PASSED-STOPPED." % (data.get("stopped_why") or "by the user"))
        if not taken["transcript"]:
            print('The transcript was not found by its title yet: run `baton.py sign --title "%s"` in a minute.'
                  % args.title)


def cmd_sign(args, plan):
    with locked(plan):
        data = read(plan)
        holder = data.get("holder") if data else None
        if not holder:
            print('NO-SHIFT: no shift holds the baton; take it with `baton.py take --title "%s"`.' % args.title)
            raise SystemExit(REFUSED)
        foreign_title = (not holder.get("session") and holder.get("signed") and holder.get("title")
                         and not lib.same_session(holder["title"], args.title))
        if not args.force and (other_session(holder) or foreign_title):
            print('BUSY: the baton is with shift %s ("%s"), not with you.' % (holder.get("shift"),
                                                                           holder.get("title") or "no title yet"))
            raise SystemExit(REFUSED)
        holder.update(title=args.title, signed=True, pulse=stamp())
        holder["session"] = holder.get("session") or my_session()
        holder["transcript"] = (transcript_of(holder.get("session")) or transcript_by_title(args.title)
                                or holder.get("transcript"))
        session_lock(plan, args.title)
        write(plan, data)
        print('SIGNED: shift %s, "%s"%s.' % (holder["shift"], args.title, "" if holder["transcript"] else
              " (no transcript found: the shift is judged by `baton.py pulse`, helpers and commands)"))


def cmd_pulse(args, plan):
    with locked(plan):
        data = read(plan)
        holder = data.get("holder") if data else None
        if not holder:
            print("NO-SHIFT: no shift holds the baton.")
            raise SystemExit(REFUSED)
        foreign_title = (not (my_session() and holder.get("session")) and args.title and holder.get("title")
                         and not lib.same_session(holder["title"], args.title))
        if other_session(holder) or foreign_title:
            lost(holder)
        holder["pulse"] = stamp()
        if args.title:                      # the last part of a title changes with the slice: keep the newest
            holder.update(title=args.title, signed=True)
        if not holder.get("transcript"):
            holder["transcript"] = transcript_of(holder.get("session")) or (
                transcript_by_title(holder["title"]) if holder.get("title") else None)
        session_lock(plan, holder.get("title"))
        write(plan, data)
        print("PULSE: shift %s, %s." % (holder.get("shift"), hour(stamp(), "%H:%M")))


def cmd_pass(args, plan):
    with locked(plan):
        data = read(plan)
        holder = data.get("holder") if data else None
        if not holder:
            print("NO-SHIFT: no shift holds the baton, so there is nothing to pass.")
            raise SystemExit(REFUSED)
        if other_session(holder):
            lost(holder)
        was_on = data["on"]
        row = close(plan, data, "passed", args.reason)
        if args.stop:
            stop(data, "shift %s" % row["shift"], args.stop)
        write(plan, data)
        with contextlib.suppress(FileNotFoundError):
            os.remove(str(plan / ".active"))
        tick = minutes_since(data.get("last_tick"))
        tail = "shift %s, %s min, %s finished" % (row["shift"], row["minutes"], count(row["finished"], "slice"))
        if args.stop or not was_on:
            print("PASSED-STOPPED: %s. The baton is stopped (%s): tell the user why, with a push notification "
                  "if you can send one. They continue with /relay." % (tail, data.get("stopped_why")))
            print('Last line of your message: why the baton stopped, then "Open a new chat and type /relay."')
        elif tick is None or tick > WATCHDOG_MAX:
            print("PASSED-NO-WATCHDOG: %s. The scheduled task ticked %s: nobody takes the baton. Tell the user "
                  '"Open a new chat and type /relay", with a push notification if you can send one.'
                  % (tail, "never" if tick is None else "%.0f min ago" % tick))
            print('Last line of your message: "Open a new chat and type /relay."')
        else:
            print("PASSED: %s. The next shift starts by itself at the next tick of the watchdog." % tail)
            print('Last line of your message: "The baton is passed: the next shift starts by itself."')


def cmd_status(args, plan):
    data = read(plan)
    if data is None:
        print(json.dumps({"on": False, "current": None, "history": []}) if args.json else OFF)
        return
    shown = view(plan, data, args.last or 6)
    if args.json:
        print(json.dumps(shown, ensure_ascii=False, indent=1))
        return
    tick = shown["watchdog_minutes"]
    print("BATON: %s; the watchdog ticked %s." % (
        "on" if shown["on"] else "STOPPED (%s, %s: %s)" % (shown["stopped_by"], hour(shown["stopped_at"]),
                                                          shown["stopped_why"]),
        "never (the scheduled task is missing)" if tick is None else "%d min ago" % tick))
    current = shown["current"]
    if current:
        print('Shift %s ("%s", %s, since %s): %s; %s; %s finished.' % (
            current["shift"], current["title"] or "no title yet", current["origin"], hour(current["since"]),
            "alive" if current["alive"] else "DEAD", current["signs"], count(current["finished"], "slice")))
        if app_line(current):
            print(app_line(current))
    else:
        print("No shift in progress.")
    for row in shown["history"]:
        print("  " + shift_row(row) + (' ("%s")' % row["title"] if row.get("title") else ""))
        if app_line(row):
            print("  " + app_line(row))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    commands = {}
    for name, handler in (("start", cmd_start), ("task", cmd_task), ("stop", cmd_stop), ("tick", cmd_tick),
                          ("take", cmd_take), ("sign", cmd_sign), ("pulse", cmd_pulse), ("pass", cmd_pass),
                          ("status", cmd_status)):
        commands[name] = sub.add_parser(name)
        commands[name].add_argument("--plan")
        commands[name].set_defaults(handler=handler)
    commands["start"].add_argument("--processes", metavar="REGEX",
                                   help="what a heavy command of this project looks like in the process list")
    commands["stop"].add_argument("--reason")
    commands["take"].add_argument("--title", required=True)
    commands["take"].add_argument("--force", action="store_true")
    commands["sign"].add_argument("--title", required=True)
    commands["sign"].add_argument("--force", action="store_true")
    commands["pulse"].add_argument("--title")
    commands["pass"].add_argument("--reason", required=True)
    commands["pass"].add_argument("--stop")
    commands["status"].add_argument("--last", type=int, metavar="N")
    commands["status"].add_argument("--json", action="store_true")
    args = parser.parse_args()
    args.handler(args, lib.find_plan(args.plan))


if __name__ == "__main__":
    main()
