#!/usr/bin/env python3
"""Create a plan, show it compactly, lock it, and hand it from one session to the next.

  state.py init <slug> [--title T] [--pace solo|parallel] [--check CMD]
  state.py status                          what a new session reads instead of whole files
  state.py resume                          exit code 10: go back to the previous chat
  state.py lock --owner "relay 11/23 18:51"
  state.py unlock --owner "relay 11/23 18:51"
  state.py close --session NAME --next "one sentence" [--context TOKENS] [--usage-limit]
  state.py park "an idea that surfaced mid-slice"
  state.py config <key> <value>

Every command except init accepts --plan plan/<slug>.
"""
import argparse
import json
import os
import re
import time
from pathlib import Path

import relaylib as lib

PLAN_TEMPLATE = """# {title}

**Goal:** (one or two sentences)

## Decisions

## Standing agreements
- Local commits: not agreed yet. Nothing is published without an explicit request in that round.
"""


def cmd_init(args):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", args.slug):
        lib.die("The slug is one folder name: letters, digits, dot, dash, underscore.")
    plan = Path(args.dir).resolve() / "plan" / args.slug
    if (plan / "state.json").exists():
        lib.die("%s already exists." % (plan / "state.json"))
    (plan / "handoffs").mkdir(parents=True, exist_ok=True)
    config = dict(lib.DEFAULT_CONFIG)
    config["pace"] = args.pace
    config["max_workers"] = 4 if args.pace == "parallel" else 1
    if args.pace == "parallel":
        config["usage_stop"] = None
        config["context_close"] = 400000
    config["check"] = args.check
    title = args.title or args.slug
    lib.write_json(plan / "state.json", {
        "version": 2, "title": title, "config": config, "head": None, "queue": [], "durations": [],
        "decisions": [], "questions": [], "notes": [], "parking": [], "resume": None,
    })
    for name, text in (("PLAN.md", PLAN_TEMPLATE.format(title=title)), ("LOG.md", "# Log\n"),
                       (".gitignore", ".active\n*.lock\n*.tmp\n")):
        if not (plan / name).exists():
            lib.write_text(plan / name, text)
    print("Created %s (pace: %s)" % (plan, args.pace))


def lock_info(plan):
    """(owner, age in seconds) of the session lock, or None."""
    path = plan / ".active"
    try:
        return path.read_text(encoding="utf-8").strip(), time.time() - path.stat().st_mtime
    except FileNotFoundError:
        return None


def cmd_status(args, plan):
    state = lib.load(plan)
    config = state["config"]
    print("# %s (%s)" % (state.get("title", plan.name), plan))
    stop = ("stop at %s%% usage" % config["usage_stop"] if config["usage_stop"]
            else "close at %s context tokens" % config.get("context_close"))
    print("pace: %s, workers: %s, %s, check: %s" % (config["pace"], config["max_workers"], stop,
                                                   config["check"] or "none"))
    counts = {s: sum(i["status"] == s for i in state["queue"]) for s in lib.STATUSES}
    print("slices: " + ", ".join("%s %d" % (s, n) for s, n in counts.items() if n) if state["queue"]
          else "slices: none yet")
    for item in state["queue"]:
        if item["status"] in ("doing", "review", "blocked"):
            extra = " (%s)" % item["reason"] if item.get("reason") else ""
            print("- %s [%s] %s%s" % (item["id"], item["status"], item["title"], extra))
    todo = [i for i in state["queue"] if i["status"] == "todo"]
    for item in todo[:3]:
        print("- %s [todo] %s" % (item["id"], item["title"]))
    if len(todo) > 3:
        print("- and %d more todo" % (len(todo) - 3))
    open_questions = len(state["questions"]) + sum(len(i.get("questions", [])) for i in state["queue"])
    if open_questions:
        print("open questions: %d (answer them with /relay questions, in another chat)" % open_questions)
    if state["resume"]:
        print("next step: %s" % state["resume"].get("next_step"))
    for note in state["notes"][-2:]:
        print("note: %s" % note)
    root = lib.project_root(plan)
    head = lib.git(root, "rev-parse", "--short", "HEAD")
    if head:
        dirty = lib.git(root, "status", "--porcelain", "--", ".", ":(exclude)plan")
        if state["head"] and state["head"] != head:
            print("STALE: HEAD is %s, state was closed at %s. Work happened outside relay." % (head, state["head"]))
        if dirty:
            print("DIRTY: %d uncommitted paths outside plan/." % len(dirty.splitlines()))
    info = lock_info(plan)
    if info and info[1] < lib.LOCK_TTL:
        print("lock: held by '%s', %d min ago" % (info[0], info[1] / 60))


def cmd_resume(args, plan):
    resume = lib.load(plan)["resume"]
    if not resume:
        print("Nothing to resume: start from the queue.")
        return
    age = lib.minutes_since(resume["at"])
    if resume["mode"] == "continue_here" and age * 60 < lib.CACHE_TTL:
        print("Go back to the chat '%s' (closed %d min ago, history still cached)." % (resume["session"], age))
        raise SystemExit(10)
    print("Resume here. Next step: %s" % resume["next_step"])


def cmd_lock(args, plan):
    with lib.state_lock(plan):
        info = lock_info(plan)
        if info and info[1] < lib.LOCK_TTL and info[0] != args.owner and not args.force:
            lib.die("Locked by '%s' %d min ago. Another chat may be working on this plan." % (info[0], info[1] / 60))
        lib.write_text(plan / ".active", args.owner + "\n")
    print("locked: %s" % args.owner)


def release(plan, owner, force=False):
    info = lock_info(plan)
    if info is None:
        return True
    if not force and info[0] != owner and info[1] < lib.LOCK_TTL:
        return False
    os.remove(str(plan / ".active"))
    return True


def cmd_unlock(args, plan):
    with lib.state_lock(plan):
        if not release(plan, args.owner, args.force):
            lib.die("The lock belongs to another session; left in place.")
    print("unlocked")


def cmd_close(args, plan):
    with lib.edit(plan) as state:
        limit = state["config"]["context_continue"]
        keep = not args.usage_limit and args.context is not None and args.context < limit
        mode = "continue_here" if keep else "new_chat"
        state["resume"] = {"mode": mode, "session": args.session, "at": lib.stamp(),
                           "context_tokens": args.context, "next_step": args.next}
        state["head"] = lib.git(lib.project_root(plan), "rev-parse", "--short", "HEAD")
    release(plan, args.session)
    open_questions = len(state["questions"]) + sum(len(i.get("questions", [])) for i in state["queue"])
    if open_questions:
        print("Open questions: %d. Answer them with /relay questions, in another chat." % open_questions)
    print("Continue in this chat." if keep else "Open a new chat and type /relay.")


def cmd_park(args, plan):
    with lib.edit(plan) as state:
        state["parking"].append(args.text)
    print("parked")


def cmd_config(args, plan):
    if args.key not in (*lib.DEFAULT_CONFIG, "context_close"):
        lib.die("Unknown key. One of: %s, context_close" % ", ".join(lib.DEFAULT_CONFIG))
    if args.key == "check":
        value = args.value
    else:
        try:
            value = json.loads(args.value)
        except ValueError:
            value = args.value
    if args.key == "pace" and value not in lib.PACES:
        lib.die("pace is one of: %s" % ", ".join(lib.PACES))
    if args.key == "max_workers" and not (isinstance(value, int) and value >= 1):
        lib.die("max_workers is a number, at least 1")
    with lib.edit(plan) as state:
        state["config"][args.key] = value
    print("%s = %r" % (args.key, value))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init")
    init.add_argument("slug")
    init.add_argument("--title")
    init.add_argument("--dir", default=".")
    init.add_argument("--pace", choices=lib.PACES, default="solo")
    init.add_argument("--check")
    commands = {}
    for name, handler in (("status", cmd_status), ("resume", cmd_resume), ("lock", cmd_lock),
                          ("unlock", cmd_unlock), ("close", cmd_close), ("park", cmd_park), ("config", cmd_config)):
        commands[name] = sub.add_parser(name)
        commands[name].add_argument("--plan")
        commands[name].set_defaults(handler=handler)
    for name in ("lock", "unlock"):
        commands[name].add_argument("--owner", required=True)
        commands[name].add_argument("--force", action="store_true")
    commands["close"].add_argument("--session", required=True)
    commands["close"].add_argument("--next", required=True)
    commands["close"].add_argument("--context", type=int)
    commands["close"].add_argument("--usage-limit", action="store_true")
    commands["park"].add_argument("text")
    commands["config"].add_argument("key")
    commands["config"].add_argument("value")
    args = parser.parse_args()
    if args.command == "init":
        cmd_init(args)
    else:
        args.handler(args, lib.find_plan(args.plan))


if __name__ == "__main__":
    main()
