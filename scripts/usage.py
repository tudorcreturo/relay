#!/usr/bin/env python3
"""What a build chat and its helpers consumed, measured from Claude Code's own transcripts (zero tokens, read only).

Why: on one measured day the helpers carried about 91% of the usage, 6 of 16 went past
250,000 tokens of context, and 22 turns rewrote a whole context after a pause longer than
their cache. None of it was visible. A "minutes" field mixed work with waiting, and helpers
cannot run /context. This script replaces both guesses with a measurement.

What it reads from ~/.claude/projects/: the `usage` numbers of each turn, its time, the model,
the session title, the helper's description and the paths of the instruction files loaded at
startup. The text of the conversations is not kept and never printed. The transcript format
belongs to Claude Code and is not a public interface: if it changes, fields show as "?".

For every helper of a build chat (its subagents, and the sessions started in clones while it worked):
  start      time of the first entry
  min        minutes from the first to the last entry (waiting included)
  turns      answers of the model
  ctx0       context of the first turn: input + read from cache + written to cache
  ctxmax     the largest context reached
  cold       turns with a cold cache: context over 60,000, more than half of it written again
  rewritten  tokens written again on the cold turns
  cache      how long the helper's cache lives (5m for subagents, 1h for sessions, as measured)
  extra      YES if it loaded instruction files from outside the project at startup:
             it was started in the wrong folder, or the project sits inside a bigger workspace
  <<         over the handoff threshold (context or turns), and the pauses before the cold turns

  usage.py                        the last build chat, with all its helpers
  usage.py "12/04 20:16"          the chat with that text in its title (or the start of its session id)
  usage.py --last 3               the last 3 build chats that had helpers (for the estimate)
  usage.py --day 2026-12-04       the build chats started that day
  usage.py --slice F3             only the helpers of that slice, from the last 3 days
  usage.py --slice F3 --short     one line for the helper itself: where it stands against the threshold
  usage.py --until "2026-12-04 22:20"   ignore what was written later (repeat an old measurement)
  usage.py --days 14              tokens per day, in millions, for the last 14 days (today included)
  usage.py --days 14 --recount    count the kept days again, from the transcripts that still exist

Tokens per day (--days): a usage limit is a percentage of a plan, so it cannot be compared between plans
or told to someone else. Millions of tokens can. Every answer of the model found in the transcripts is
counted once, on the local day it was given:
  all        every token that went through the model: input, cache writes, cache reads, output
  weighted   input + 1.25 x written for 5 minutes + 2 x written for 1 hour + 0.1 x read from cache
             + 5 x output: the ratios between API prices, as a relative measure of effort, not a bill
  project    the part of "all" spent by this project (its chats, their subagents, its helper clones)
It is an estimate: cloud sessions, the chat app and other computers are missing, and a deleted transcript
cannot be counted. That is why finished days are kept in plan/<slug>/usage-days.json and not counted again.

A build chat is a session opened in the project whose title starts with "relay MM/DD".
A helper belongs to a slice when the slice id is a word in its description or title, or is
the name of its clone. Without a plan, pass --root (the project) and --clones (their folder).

Limits: a clone session counts for a chat if it started while the chat was working, so two
overlapping build chats both show it. "Cold turn" is a convention (the two numbers above).
"""
import argparse
import datetime
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path

import relaylib as lib

COLD_CONTEXT = 60_000     # below it a rewrite does not count: that is a helper starting up
COLD_SHARE = 0.5          # the share of the context written to the cache again
SLICE_DAYS = 3
TITLE = re.compile(r"relay \d\d/\d\d ")
ROW = "  %5s %4s %5s %9s %9s %4s %11s %5s %5s  %-12s %s"
HEADER = ROW % ("start", "min", "turns", "ctx0", "ctxmax", "cold", "rewritten", "cache", "extra", "model", "helper")


def encode(path):
    """The folder name Claude Code gives a working directory under projects/."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def moment(text):
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))


def local(text, form="%H:%M"):
    return moment(text).astimezone().strftime(form) if text else "?"


def num(value):
    return format(int(value), ",")


def count(value, word):
    return "%s %s%s" % (num(value), word, "" if value == 1 else "s")


def under(path, folder):
    path, folder = os.path.normpath(str(path)), os.path.normpath(str(folder))
    return path == folder or path.startswith(folder + os.sep)


class Scope:
    """Where this project's transcripts are, and which folders count as its own."""

    def __init__(self, projects, root, clones, turns, context):
        self.projects, self.root, self.clones = Path(projects), Path(root), Path(clones)
        self.config = self.projects.parent
        self.turns, self.context = turns, context
        self.own = (encode(self.root), encode(self.clones))

    def mine(self, name):
        return any(name == prefix or name.startswith(prefix + "-") for prefix in self.own)

    def folders(self, clones):
        """Transcript folders of the project itself (clones=False) or of its helper clones (True)."""
        prefix = self.own[1]
        for folder in sorted(self.projects.glob("*")):
            is_clone = folder.name == prefix or folder.name.startswith(prefix + "-")
            if folder.is_dir() and self.mine(folder.name) and is_clone == clones:
                yield folder

    def foreign(self, instructions):
        """True if an instruction file loaded at startup comes from outside the project."""
        if instructions is None:
            return None
        for path in filter(None, instructions):
            if under(path, self.root) or under(path, self.clones):
                continue
            if under(path, self.config):
                parts = Path(os.path.normpath(path)).relative_to(self.config).parts
                if len(parts) > 2 and parts[0] == "projects" and not self.mine(parts[1]):
                    return True     # the memory of another project
                continue
            return True
        return False


def measure(path, until=None, no_sidechains=False):
    """One transcript -> its numbers, or None if it has no turn with `usage`."""
    turns, order = {}, []                 # message id -> [time, usage, model]
    first = last = cwd = None
    instructions = None                   # None: no instruction entry seen at startup
    try:
        handle = open(path, errors="replace")
    except OSError:
        return None
    with handle:
        for row in handle:
            try:
                entry = json.loads(row)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            stamp, kind = entry.get("timestamp"), entry.get("type")
            if until and stamp and moment(stamp) > until:
                continue
            cwd = cwd or entry.get("cwd")
            if kind == "attachment" and not order:
                attached = entry.get("attachment") or {}
                if attached.get("type") == "instructions":
                    instructions = (instructions or []) + [str(f.get("path") or "") for f in attached.get("files") or []
                                                           if isinstance(f, dict)]
            if kind in ("user", "assistant") and stamp:
                first, last = first or stamp, stamp
            if kind != "assistant" or (no_sidechains and entry.get("isSidechain")):
                continue
            message = entry.get("message") if isinstance(entry.get("message"), dict) else {}
            usage = message.get("usage")
            if usage and message.get("id"):
                if message["id"] not in turns:
                    order.append(message["id"])
                turns[message["id"]] = [stamp, usage, message.get("model")]
    if not order:
        return None
    result = {"turns": len(order), "first": first, "last": last, "read": 0, "written": 0, "generated": 0,
              "cold": 0, "rewritten": 0, "pauses": [], "written_5m": 0, "written_1h": 0, "name": "", "clone": "",
              "cwd": cwd, "instructions": instructions}
    contexts, models, before = [], set(), None
    for position, key in enumerate(order):
        stamp, usage, model = turns[key]
        read, written = usage.get("cache_read_input_tokens") or 0, usage.get("cache_creation_input_tokens") or 0
        context = (usage.get("input_tokens") or 0) + read + written
        contexts.append(context)
        result["read"] += read
        result["written"] += written
        result["generated"] += usage.get("output_tokens") or 0
        lifetimes = usage.get("cache_creation") if isinstance(usage.get("cache_creation"), dict) else {}
        result["written_5m"] += lifetimes.get("ephemeral_5m_input_tokens") or 0
        result["written_1h"] += lifetimes.get("ephemeral_1h_input_tokens") or 0
        if model and model != "<synthetic>":
            models.add(model.replace("claude-", ""))
        # The first turn writes the cache for the first time: that is not a cold turn.
        if position and context > COLD_CONTEXT and written > COLD_SHARE * context:
            result["cold"] += 1
            result["rewritten"] += written
            result["pauses"].append(round((moment(stamp) - moment(before)).total_seconds() / 60)
                                    if stamp and before else 0)
        before = stamp or before
    result["ctx0"], result["ctxmax"], result["ctxnow"] = contexts[0], max(contexts), contexts[-1]
    result["minutes"] = round((moment(last) - moment(first)).total_seconds() / 60) if first and last else 0
    result["model"] = ",".join(sorted(models)) or "?"
    written = (result["written_5m"], result["written_1h"])
    result["cache"] = "-" if not any(written) else "1h" if written[1] >= written[0] else "5m"
    return result


def session_title(jsonl):
    """The title given to the session: <id>/custom-title.json, else the transcript's custom-title entries."""
    try:
        with open(os.path.join(str(jsonl)[:-len(".jsonl")], "custom-title.json"), encoding="utf-8") as handle:
            return str(json.load(handle).get("customTitle") or "")
    except (OSError, ValueError):
        pass
    title = ""
    try:
        with open(jsonl, errors="replace") as handle:
            for row in handle:
                if '"custom-title"' in row:
                    try:
                        title = str(json.loads(row).get("customTitle") or title)
                    except ValueError:
                        pass
    except OSError:
        pass
    return title


def peek(jsonl, key, limit=400):
    """The first value of a top-level field in the first lines of a transcript."""
    try:
        with open(jsonl, errors="replace") as handle:
            for position, row in enumerate(handle):
                if position > limit:
                    break
                if '"%s"' % key in row:
                    try:
                        value = json.loads(row).get(key)
                    except (ValueError, AttributeError):
                        continue
                    if value:
                        return value
    except OSError:
        pass
    return None


def build_chats(scope):
    """The build chats of the project, the last one started first: [(jsonl, title, first time)]."""
    found = []
    for folder in scope.folders(clones=False):
        for jsonl in folder.glob("*.jsonl"):
            title = session_title(jsonl)
            if not TITLE.match(title):
                continue
            cwd, first = peek(jsonl, "cwd"), peek(jsonl, "timestamp")
            if first and (not cwd or under(cwd, scope.root)):
                found.append((moment(first), str(jsonl), title, first))
    return [(jsonl, title, first) for _, jsonl, title, first in sorted(found, reverse=True)]


def belongs(name, clone, slice_id):
    """The helper works on the slice: the id is a word in its description, or the name of its clone."""
    if clone and encode(clone).lower() == encode(slice_id).lower():
        return True
    return re.search(r"(?<![\w.])%s(?![\w.])" % re.escape(slice_id), name, re.I) is not None


def subagents(session_folder, until=None, slice_id=None):
    """The subagents of a session (<session>/subagents/agent-*.jsonl), named by their description."""
    found = []
    for path in sorted(Path(session_folder).glob("subagents/agent-*.jsonl")):
        try:
            meta = json.loads(Path(str(path)[:-len(".jsonl")] + ".meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
        name = str(meta.get("description") or meta.get("agentType") or path.name[:14])
        if slice_id and not belongs(name, "", slice_id):
            continue
        measured = measure(path, until)
        if measured:
            measured["name"] = name
            found.append(measured)
    return found


def clone_sessions(scope, until=None, slice_id=None, interval=None, since=0):
    """Helper sessions started in clones. With `interval` (start, end): only those started in it."""
    found = []
    for folder in scope.folders(clones=True):
        if folder.stat().st_mtime < since:
            continue
        for jsonl in folder.glob("*.jsonl"):
            if jsonl.stat().st_mtime < since:
                continue
            cwd = peek(jsonl, "cwd")
            if cwd and under(cwd, scope.clones) and os.path.normpath(cwd) != os.path.normpath(str(scope.clones)):
                clone = Path(os.path.normpath(cwd)).relative_to(scope.clones).parts[0]
            else:
                clone = folder.name[len(scope.own[1]) + 1:]
            clone = re.sub(r"-\d{4}-\d{4}$", "", clone)      # an optional -MMDD-HHMM at the end
            title = session_title(jsonl)
            if slice_id and not belongs(title, clone, slice_id):
                continue
            if interval:
                first = peek(jsonl, "timestamp")
                if not first or not (interval[0] <= moment(first) <= interval[1]):
                    continue
            measured = measure(jsonl, until, no_sidechains=True)
            if measured:
                measured["name"], measured["clone"] = "%s (session in a clone)" % (title or clone), clone
                found.append(measured)
    return found


def flags(scope, measured):
    found = []
    if measured["ctxmax"] > scope.context:
        found.append("over %s" % count(scope.context, "token"))
    if measured["turns"] > scope.turns:
        found.append("over %s" % count(scope.turns, "turn"))
    if measured["pauses"]:
        found.append("cold after %s min" % ", ".join(map(str, measured["pauses"])))
    return "  << " + "; ".join(found) if found else ""


def row(scope, measured):
    extra = scope.foreign(measured["instructions"])
    return ROW % (local(measured["first"]), measured["minutes"], measured["turns"], num(measured["ctx0"]),
                  num(measured["ctxmax"]), measured["cold"], num(measured["rewritten"]), measured["cache"],
                  "?" if extra is None else "YES" if extra else "no", measured["model"],
                  measured["name"] + flags(scope, measured))


def short(scope, measured):
    text = "%s: turn %d of %d, context %s of %s" % (measured["name"], measured["turns"], scope.turns,
                                                   num(measured["ctxnow"]), num(scope.context))
    if measured["turns"] >= scope.turns or measured["ctxmax"] >= scope.context:
        text += " | threshold reached: hand off now (the patch, what is left, the next steps)"
    return text


def summary(scope, helpers):
    known = [scope.foreign(m["instructions"]) for m in helpers]
    known = [value for value in known if value is not None]
    minutes = sorted(m["minutes"] for m in helpers)
    return [
        "Total: %s, %s, %s (%s rewritten); read from cache %s, written to cache %s, generated %s"
        % (count(len(helpers), "helper"), count(sum(m["turns"] for m in helpers), "turn"),
           count(sum(m["cold"] for m in helpers), "cold turn"), count(sum(m["rewritten"] for m in helpers), "token"),
           num(sum(m["read"] for m in helpers)), num(sum(m["written"] for m in helpers)),
           num(sum(m["generated"] for m in helpers))),
        "Over the threshold: %d on context (%s), %d on turns (%d). Extra instructions at startup: %d of %d. "
        "Minutes per helper: median %d (%d-%d)."
        % (sum(1 for m in helpers if m["ctxmax"] > scope.context), num(scope.context),
           sum(1 for m in helpers if m["turns"] > scope.turns), scope.turns, sum(1 for value in known if value),
           len(known), round(statistics.median(minutes)), minutes[0], minutes[-1]),
    ]


def chat_with_helpers(scope, jsonl, until):
    """(the numbers of the chat, its helpers in starting order) or (None, [])."""
    chat = measure(jsonl, until, no_sidechains=True)
    if not chat:
        return None, []
    start, end = moment(chat["first"]), moment(chat["last"])
    helpers = subagents(jsonl[:-len(".jsonl")], until)
    helpers += clone_sessions(scope, until, interval=(start, end), since=start.timestamp() - 60)
    return chat, sorted(helpers, key=lambda m: m["first"] or "")


# ---------- tokens per day ----------

KINDS = ("input", "written_5m", "written_1h", "read", "generated")
WEIGHTS = {"input": 1.0, "written_5m": 1.25, "written_1h": 2.0, "read": 0.1, "generated": 5.0}


def answers(path):
    """One transcript -> {message id: (time, input, written for 5 minutes, written for 1 hour, read, generated)}.

    An answer is written on several rows (one per block), all with the same message id: the last one stays."""
    found = {}
    try:
        handle = open(path, "rb")
    except OSError:
        return found
    with handle:
        for row in handle:
            if b'"usage"' not in row or b'"assistant"' not in row:
                continue
            try:
                entry = json.loads(row)
            except ValueError:
                continue
            if not isinstance(entry, dict) or entry.get("type") != "assistant":
                continue
            message = entry.get("message") if isinstance(entry.get("message"), dict) else {}
            usage = message.get("usage")
            if not isinstance(usage, dict) or not message.get("id"):
                continue
            try:
                at = moment(entry.get("timestamp") or "")
            except ValueError:
                continue
            written = usage.get("cache_creation_input_tokens") or 0
            lifetimes = usage.get("cache_creation") if isinstance(usage.get("cache_creation"), dict) else {}
            hour = lifetimes.get("ephemeral_1h_input_tokens") or 0
            five = lifetimes.get("ephemeral_5m_input_tokens") or 0
            if hour + five != written:          # no split by lifetime: count it all as written for 5 minutes
                five, hour = written, 0
            found[message["id"]] = (at, usage.get("input_tokens") or 0, five, hour,
                                    usage.get("cache_read_input_tokens") or 0, usage.get("output_tokens") or 0)
    return found


def empty_day():
    return {"all": dict.fromkeys(KINDS, 0), "project": dict.fromkeys(KINDS, 0), "answers": 0}


def tokens_by_day(scope, since, until=None):
    """{day: {"all": {kind: tokens}, "project": {kind: tokens}, "answers": n}} from the local day `since` on."""
    start = datetime.datetime.combine(since, datetime.time()).astimezone()
    paths = []
    for pattern, sub in (("*/*.jsonl", False), ("*/*/subagents/*.jsonl", True)):
        for path in scope.projects.glob(pattern):
            try:
                if path.stat().st_mtime >= start.timestamp():
                    paths.append((sub, str(path)))
            except OSError:
                pass
    days, seen = {}, set()
    for sub, path in sorted(paths):             # a session before its subagents: an answer is counted once
        folder = Path(path).parents[2].name if sub else Path(path).parent.name
        mine = scope.mine(folder)
        for key, (at, *numbers) in answers(path).items():
            if key in seen or at < start or (until and at > until):
                continue
            seen.add(key)
            day = days.setdefault(at.astimezone().date().isoformat(), empty_day())
            day["answers"] += 1
            for where in ("all", "project") if mine else ("all",):
                for kind, value in zip(KINDS, numbers):
                    day[where][kind] += value
    return days


def every(numbers):
    return sum(numbers.get(kind) or 0 for kind in KINDS)


def weighted(numbers):
    return sum(WEIGHTS[kind] * (numbers.get(kind) or 0) for kind in KINDS)


def show_days(scope, args, until):
    if args.days < 1:
        sys.exit("--days takes a number of days, at least 1")
    today = datetime.date.today()
    wanted = [(today - datetime.timedelta(days=back)).isoformat() for back in range(args.days - 1, -1, -1)]
    kept_path = scope.plan / "usage-days.json" if scope.plan else None
    kept = lib.read_json(kept_path, {}).get("days", {}) if kept_path else {}
    running = today.isoformat()                 # today is still running: it is counted again every time
    days = {} if args.recount else {day: kept[day] for day in wanted if day in kept and day != running}
    missing = [day for day in wanted if day not in days]
    if missing:
        counted = tokens_by_day(scope, datetime.date.fromisoformat(missing[0]), until)
        for day in missing:
            fresh = counted.get(day)
            if fresh and fresh["answers"]:
                days[day] = fresh
            elif day != running and day in kept:
                days[day] = kept[day]           # its transcripts are gone: the numbers it had stay
            else:
                days[day] = empty_day()
        if kept_path and not until:
            kept.update({day: days[day] for day in missing if day != running})
            lib.write_json(kept_path, {"written": lib.stamp(), "days": dict(sorted(kept.items()))})
    million = lambda value: "%.1f" % (value / 1e6)
    form = "  %-11s %9s %9s %9s %8s"
    print("Tokens per day, in millions, estimated from the Claude Code transcripts on this computer:")
    print(form % ("day", "all", "weighted", "project", "answers"))
    full = []
    for day in wanted:
        numbers = days[day]
        if not numbers["answers"]:
            print(form % (day, "-", "-", "-", 0))
            continue
        mark = "*" if day == today.isoformat() else ""
        print(form % (day + mark, million(every(numbers["all"])), million(weighted(numbers["all"])),
                      million(every(numbers["project"])), numbers["answers"]))
        if not mark:
            full.append(numbers)
    if full:
        print(form % ("median", million(statistics.median(every(n["all"]) for n in full)),
                      million(statistics.median(weighted(n["all"]) for n in full)),
                      million(statistics.median(every(n["project"]) for n in full)), ""))
        print(form % ("total", million(sum(every(n["all"]) for n in full)), million(sum(weighted(n["all"]) for n in full)),
                      million(sum(every(n["project"]) for n in full)), sum(n["answers"] for n in full)))
    print("all: every token that went through the model. weighted: by API price ratios (cache read 0.1, cache "
          "write 1.25 or 2, output 5). project: this project and its helpers. * today, still running.")


def show_slice(scope, args, until):
    since = time.time() - SLICE_DAYS * 86400
    helpers = []
    for folder in scope.folders(clones=False):
        for session in folder.glob("*/subagents"):
            if session.stat().st_mtime >= since:
                helpers += subagents(session.parent, until, args.slice)
    helpers += clone_sessions(scope, until, slice_id=args.slice, since=since)
    if not helpers:
        sys.exit("no helper found for slice %s in the last %d days" % (args.slice, SLICE_DAYS))
    helpers.sort(key=lambda m: m["last"] or "")
    if args.short:
        print(short(scope, helpers[-1]))
        return
    print(HEADER)
    for measured in helpers:
        print(row(scope, measured))
    if len(helpers) > 1:
        print("\n".join(summary(scope, helpers)))


def make_scope(args):
    here = Path.cwd().resolve()
    plan, config = None, dict(lib.DEFAULT_CONFIG)
    if args.plan or os.environ.get("RELAY_PLAN") or any(any(p.glob("plan/*/state.json")) for p in (here, *here.parents)):
        plan = lib.find_plan(args.plan)
        config = lib.load(plan)["config"]
    if args.root:
        root = Path(args.root).expanduser().resolve()
    elif plan:
        root = lib.project_root(plan)
    else:
        root = Path(lib.git(here, "rev-parse", "--show-toplevel") or here)
    clones = args.clones or config.get("clones_dir") or root.parent / (root.name + "-agents")
    projects = args.projects_dir or Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser() / "projects"
    scope = Scope(Path(projects).expanduser(), root, Path(clones).expanduser().resolve(), config["handoff_turns"],
                  config["handoff_context"])
    scope.plan = plan           # None without a plan: then the days are counted every time and not kept
    return scope


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("chat", nargs="?", help="text in the chat's title, or the start of its session id")
    parser.add_argument("--last", type=int, metavar="N", help="the last N build chats that had helpers")
    parser.add_argument("--day", metavar="YYYY-MM-DD", help="the build chats started that day")
    parser.add_argument("--slice", metavar="ID", help="only the helpers of that slice, last %d days" % SLICE_DAYS)
    parser.add_argument("--short", action="store_true", help="with --slice: one line, the newest helper")
    parser.add_argument("--until", metavar='"YYYY-MM-DD HH:MM[:SS]"', help="ignore what was written after that local time")
    parser.add_argument("--days", type=int, metavar="N", help="tokens per day, in millions, for the last N days")
    parser.add_argument("--recount", action="store_true", help="with --days: count the kept days again")
    parser.add_argument("--plan")
    parser.add_argument("--root", help="the project folder (default: the one that holds the plan)")
    parser.add_argument("--clones", help="the folder that holds the helper clones (default: ../<project>-agents)")
    parser.add_argument("--projects-dir", help="Claude Code's transcript folder (default: ~/.claude/projects)")
    args = parser.parse_args()

    until = None
    if args.until:
        for form in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                until = datetime.datetime.strptime(args.until, form).astimezone()
                break
            except ValueError:
                continue
        if until is None:
            sys.exit('--until takes "YYYY-MM-DD HH:MM" or "YYYY-MM-DD HH:MM:SS", not: ' + args.until)
    if args.short and not args.slice:
        sys.exit("--short only works with --slice <id>")
    scope = make_scope(args)
    if not scope.projects.is_dir():
        sys.exit("No transcripts in %s (pass --projects-dir)." % scope.projects)
    if args.days is not None:
        return show_days(scope, args, until)
    if args.slice:
        return show_slice(scope, args, until)

    chats = build_chats(scope)            # the last one started first
    if args.chat:
        wanted = args.chat.lower()
        chats = [c for c in chats if wanted in c[1].lower() or os.path.basename(c[0]).lower().startswith(wanted)]
    elif args.day:
        chats = [c for c in chats if local(c[2], "%Y-%m-%d") == args.day]
    elif not args.last:
        chats = chats[:1]
    blocks = []
    for jsonl, title, _ in chats:
        chat, helpers = chat_with_helpers(scope, jsonl, until)
        if not chat or (args.last and not helpers):
            continue
        blocks.append((jsonl, title, chat, helpers))
        if args.last and len(blocks) >= args.last:
            break
    if not blocks:
        sys.exit("no build chat found%s" % (' for "%s"' % (args.chat or args.day) if args.chat or args.day else ""))
    for jsonl, title, chat, helpers in reversed(blocks):           # in the order they worked
        print("%s (%s): %s-%s, %s, context %s at start, %s max, %s now, %s"
              % (title, os.path.basename(jsonl)[:8], local(chat["first"]), local(chat["last"]),
                 count(chat["turns"], "turn"), num(chat["ctx0"]), num(chat["ctxmax"]), num(chat["ctxnow"]),
                 count(chat["cold"], "cold turn")))
        if not helpers:
            print("  no helpers")
            continue
        print(HEADER)
        for measured in helpers:
            print(row(scope, measured))
        if len(blocks) == 1 or len(helpers) > 1:
            for text in summary(scope, helpers):
                print(("" if len(blocks) == 1 else "  ") + text)
    everyone = [m for _, _, _, helpers in blocks for m in helpers]
    if len(blocks) > 1 and everyone:
        print("All %d chats:" % len(blocks))
        print("\n".join(summary(scope, everyone)))


if __name__ == "__main__":
    main()
