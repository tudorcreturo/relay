#!/usr/bin/env python3
"""Create a plan, show it compactly, lock it, and hand it from one session to the next.

  state.py init <slug> [--title T] [--pace solo|parallel] [--check CMD] [--goal TEXT] [--finish-line TEXT]
  state.py status                          what a new session reads instead of whole files
  state.py resume                          exit code 10: go back to the previous chat
  state.py lock --owner "relay 11/23 18:51"
  state.py unlock --owner "relay 11/23 18:51"
  state.py close --session NAME --next "one sentence" [--context TOKENS] [--usage-limit]
  state.py log --session "relay 11/23 18:51 F3" "first line" "second line"
                                           a new entry on top of LOG.md, with the time taken from the clock
  state.py park "an idea that surfaced mid-slice"
  state.py config <key> [<value>]          without a value it prints the current one; for example:
                                           config commits true   (the user agreed to local commits)
                                           config milestones '["Sign up", "Checkout"]'
  state.py accept "Checkout" [--what "bought a book on the installed site"] [--tag]
                                           the user says a milestone works: recorded with the exact commit,
                                           and tagged when local commits are agreed (or with --tag)
  state.py env                             one line: the commit, and what the user actually runs
  state.py power                           ac, battery or unknown (on battery, only preparation starts)

Every command except init accepts --plan plan/<slug>.
"""
import argparse
import glob
import json
import os
import re
import subprocess
import time
from pathlib import Path

import relaylib as lib

PLAN_TEMPLATE = """# {title}

**Goal:** {goal}

**Finish line:** {finish}

## Decisions

## Standing agreements
- Local commits: not agreed yet. Nothing is published without an explicit request in that round.
"""
RULES_FALLBACK = "# Rules for helpers\n\nWork only in your clone. Decide, write it down, hand off on disk.\n"
IGNORED = ".active\n*.lock\n*.tmp\n.backup-last.json\n.backup.log\nbaton.json\n"
PRODUCT = (".", ":(exclude)plan", ":(exclude).claude")      # git paths: everything but the plan and Claude's folder
LISTS = ("milestones",)
FLAGS = ("proof_shots", "commits")


def cmd_init(args):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", args.slug):
        lib.die("The slug is one folder name: letters, digits, dot, dash, underscore.")
    plan = Path(args.dir).resolve() / "plan" / args.slug
    if (plan / "state.json").exists():
        lib.die("%s already exists." % (plan / "state.json"))
    (plan / "handoffs" / "reports").mkdir(parents=True, exist_ok=True)
    config = dict(lib.DEFAULT_CONFIG)
    config["pace"] = args.pace
    config["max_workers"] = 4 if args.pace == "parallel" else 1
    if args.pace == "parallel":
        config["usage_stop"] = None
        config["context_close"] = 250000
    config["check"] = args.check
    config["finish_line"] = args.finish_line
    title = args.title or args.slug
    lib.write_json(plan / "state.json", {
        "version": lib.VERSION, "title": title, "config": config, "head": None, "queue": [], "durations": [],
        "decisions": [], "questions": [], "notes": [], "parking": [], "acceptances": [], "resume": None,
    })
    template = Path(__file__).resolve().parent.parent / "references" / "helper-rules.md"
    rules = template.read_text(encoding="utf-8") if template.is_file() else RULES_FALLBACK
    finish = args.finish_line or "(when is this done? what the user must be able to do, in their own setup)"
    goal = args.goal or "(one or two sentences)"
    for name, text in (("PLAN.md", PLAN_TEMPLATE.format(title=title, goal=goal, finish=finish)), ("LOG.md", "# Log\n"),
                       ("RULES.md", rules), (".gitignore", IGNORED)):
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


def finish_text(state):
    """One line about the finish line, or None if the plan has none."""
    names, accepted, bugs = lib.finish_line(state)
    goal = state["config"].get("finish_line")
    if not goal and not names:
        return None
    parts = [goal.rstrip(". ")] if goal else []
    if names:
        parts.append("milestones accepted %d of %d" % (len(set(accepted) & set(names)), len(names)))
    parts.append("open bugs %d" % len(bugs))
    return "; ".join(parts)


def cmd_status(args, plan):
    state = lib.load(plan)
    config = state["config"]
    print("# %s (%s)" % (state.get("title", plan.name), plan))
    stop = ("stop at %s%% usage" % config["usage_stop"] if config["usage_stop"]
            else "close at %s context tokens" % config.get("context_close"))
    print("pace: %s, workers: %s, %s, check: %s, local commits: %s"
          % (config["pace"], config["max_workers"], stop, config["check"] or "none",
             "agreed" if config.get("commits") else "not agreed"))
    finish = finish_text(state)
    if finish:
        print("finish line: %s" % finish)
    names, accepted, _ = lib.finish_line(state)
    if names:
        print("milestones: " + "; ".join("[%s] %s" % ("x" if name in accepted else " ", name) for name in names))
    counts = {s: sum(i["status"] == s for i in state["queue"]) for s in lib.STATUSES}
    print("slices: " + ", ".join("%s %d" % (s, n) for s, n in counts.items() if n) if state["queue"]
          else "slices: none yet")
    for item in state["queue"]:
        if item["status"] in ("doing", "review", "blocked"):
            extra = " (%s)" % item["reason"] if item.get("reason") else ""
            print("- %s [%s] %s%s" % (item["id"], item["status"], item["title"], extra))
    todo = [i for i in state["queue"] if i["status"] == "todo"]
    above = [i for i in todo if i.get("band") != lib.LINE]
    for item in above[:3]:
        print("- %s [todo] %s" % (item["id"], item["title"]))
    if len(above) > 3:
        print("- and %d more todo" % (len(above) - 3))
    if len(todo) > len(above):
        print("- below the line: %d (they wait for the finish line)" % (len(todo) - len(above)))
    unsure = [i["id"] for i in state["queue"] if i.get("ambiguous") and i["status"] not in lib.CLOSED]
    if unsure:
        print("ambiguous: %s (settle with triage.py --decide)" % ", ".join(unsure))
    if lib.open_questions(state):
        print("open questions: %d (answer them with /relay questions, in another chat)" % lib.open_questions(state))
    for entry in state["decisions"][-3:]:
        print("decision: %s" % entry)
    if state["resume"]:
        print("next step: %s" % state["resume"].get("next_step"))
    for note in state["notes"][-2:]:
        print("note: %s" % note)
    for part, ok, text in lib.backup_report(plan, config):
        if not ok:
            print("BACKUP %s: %s" % (part, text))
    root = lib.project_root(plan)
    head = lib.git(root, "rev-parse", "--short", "HEAD")
    if head:
        # The plan folder and Claude's own folder are not product work.
        dirty = lib.git(root, "status", "--porcelain", "--", *PRODUCT)
        if state["head"] and state["head"] != head and outside_work(root, plan, state["head"]):
            print("STALE: HEAD is %s, state was closed at %s. Work happened outside relay." % (head, state["head"]))
        if dirty:
            print("DIRTY: %d uncommitted paths outside plan/." % len(dirty.splitlines()))
    info = lock_info(plan)
    if info and info[1] < lib.LOCK_TTL:
        print("lock: held by '%s', %d min ago" % (info[0], info[1] / 60))
    baton = lib.baton_line(plan)
    if baton:
        print(baton)
    print(lib.eta_line(state))


def outside_work(root, plan, since):
    """True if the product changed after the commit `since` in a commit that leaves the plan folder alone.
    A slice's own commit saves the code and the plan folder together, and the closing commit saves only the
    plan folder: neither is work done outside relay, even when this chat or a shift that died made it."""
    if lib.git(root, "diff", "--quiet", since, "HEAD", "--", *PRODUCT) is not None:
        return False                                    # only the plan folder changed
    commits = lib.git(root, "rev-list", "%s..HEAD" % since, "--", *PRODUCT)
    if commits is None:
        return True                                     # `since` is unknown here: the history was rewritten
    folder = str(plan.relative_to(root))
    return any(not lib.git(root, "diff-tree", "--no-commit-id", "--name-only", "-r", commit, "--", folder)
               for commit in commits.split())


def title_line():
    """The session title, with the time taken from the clock: a time typed from memory drifts."""
    return "title for this chat: relay %s state" % lib.now().strftime("%m/%d %H:%M")


def cmd_resume(args, plan):
    resume = lib.load(plan)["resume"]
    baton = lib.baton_line(plan)        # said here, because the lock step comes before `state.py status`
    if not resume:
        print("Nothing to resume: start from the queue.")
        print(title_line())
        if baton:
            print(baton)
        return
    age = lib.minutes_since(resume["at"])
    if resume["mode"] == "continue_here" and age * 60 < lib.CACHE_TTL:
        print("Go back to the chat '%s' (closed %d min ago, history still cached)." % (resume["session"], age))
        print("If the user says that chat is gone, continue here from the lock step.")
        raise SystemExit(10)
    print("Resume here. Next step: %s" % resume["next_step"])
    print(title_line())
    if baton:
        print(baton)


def cmd_lock(args, plan):
    if lib.baton_on(plan):
        # Two chats started in the same minute carry the same title, and the lock cannot tell them apart.
        lib.die("The baton is on for this plan: it keeps the session lock, and it tells chats apart by their "
                "session, not by their title.\nIn place of `state.py lock`: `baton.py take --title \"%s\"` when the "
                "chat starts (`baton.py sign` after a TAKE from the watchdog), `baton.py pulse --title \"%s\"` at "
                "every cycle after that. See references/baton.md." % (args.owner, args.owner))
    with lib.state_lock(plan):
        info = lock_info(plan)
        if info and info[1] < lib.LOCK_TTL and not lib.same_session(info[0], args.owner) and not args.force:
            lib.die("Locked by '%s' %d min ago. Another chat may be working on this plan." % (info[0], info[1] / 60))
        lib.write_text(plan / ".active", args.owner + "\n")
    print("locked: %s" % args.owner)


def release(plan, owner, force=False):
    info = lock_info(plan)
    if info is None:
        return True
    if not force and not lib.same_session(info[0], owner) and info[1] < lib.LOCK_TTL:
        return False
    os.remove(str(plan / ".active"))
    return True


def cmd_unlock(args, plan):
    with lib.state_lock(plan):
        if not release(plan, args.owner, args.force):
            lib.die("The lock belongs to another session; left in place.")
    print("unlocked")


def cmd_close(args, plan):
    baton, holder = lib.baton(plan)  # with the baton on, the next shift is always a new chat, started by the watchdog
    mine = lib.holds_baton(holder, args.session)
    if baton and holder and not mine:
        # This chat lost the baton, or never took it: the resume note belongs to the shift that works.
        lib.die('LOST: the baton is with shift %s ("%s"), not with this chat, so nothing is closed here: the resume '
                "note belongs to the shift that works.\nChange nothing in the plan. Add one entry to LOG.md with "
                "`state.py log` (what this chat has in flight), tell the user in one line, and end the chat."
                % (holder.get("shift"), holder.get("title") or "no title yet"))
    with lib.edit(plan) as state:
        limit = state["config"]["context_continue"]
        keep = not baton and not args.usage_limit and args.context is not None and args.context < limit
        mode = "continue_here" if keep else "new_chat"
        state["resume"] = {"mode": mode, "session": args.session, "at": lib.stamp(),
                           "context_tokens": args.context, "next_step": args.next}
        state["head"] = lib.head(plan)
    freed = release(plan, args.session)
    print(lib.eta_line(state))
    if not freed:
        print("The lock stays: it belongs to another chat ('%s')." % lock_info(plan)[0])
    if lib.open_questions(state):
        print("Open questions: %d. Answer them with /relay questions, in another chat." % lib.open_questions(state))
    if baton or mine:
        # A chat that took the baton passes it also after the baton was stopped: left in place, the chat would
        # count as a living shift for a while, and the next /relay would be told BUSY.
        print('The baton is %s: after the commit of the plan folder, run `baton.py pass --reason "<why you close>"`. '
              "Its verdict is your last line." % ("on" if baton else "stopped, and this chat still holds it"))
    else:
        print("Continue in this chat." if keep else "Open a new chat and type /relay.")


def cmd_log(args, plan):
    path = plan / "LOG.md"
    body = path.read_text(encoding="utf-8") if path.exists() else "# Log\n"
    heading = "## %s (logged %s)" % (args.session, lib.now().strftime("%m/%d %H:%M"))
    entry = heading + "\n" + "\n".join("- " + " ".join(row.split()) for row in args.lines) + "\n"
    title, _, rest = body.partition("\n")
    if title.startswith("# "):      # keep the title of the file on top
        body = title + "\n\n" + entry + ("\n" + rest.lstrip("\n") if rest.strip() else "")
    else:
        body = entry + "\n" + body
    lib.write_text(path, body)
    print("logged: %s" % heading)


def cmd_park(args, plan):
    with lib.edit(plan) as state:
        state["parking"].append(args.text)
    print("parked")


def cmd_config(args, plan):
    if args.key not in lib.DEFAULT_CONFIG:
        lib.die("Unknown key. One of: %s" % ", ".join(lib.DEFAULT_CONFIG))
    if args.value is None:
        print("%s = %r" % (args.key, lib.load(plan)["config"][args.key]))
        return
    if args.key in ("check", "check_fast", "env_check", "finish_line", "backup_remote", "mirror_dir", "clones_dir"):
        value = None if args.value in ("", "null", "none") else args.value
    else:
        try:
            value = json.loads(args.value)
        except ValueError:
            value = args.value
    if args.key == "pace" and value not in lib.PACES:
        lib.die("pace is one of: %s" % ", ".join(lib.PACES))
    if args.key == "max_workers" and not (isinstance(value, int) and value >= 1):
        lib.die("max_workers is a number, at least 1")
    if args.key in LISTS and not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
        lib.die("%s is a JSON list of names, for example '[\"Sign up\", \"Checkout\"]'" % args.key)
    if args.key in FLAGS and not isinstance(value, bool):
        lib.die("%s is true or false" % args.key)
    with lib.edit(plan) as state:
        state["config"][args.key] = value
        if args.key == "proof_shots" and value:
            # Only what is delivered from now on is checked for a proof picture.
            state["config"].setdefault("proof_since", lib.stamp())
    print("%s = %r" % (args.key, value))


def env_line(plan, config):
    """What the user actually runs: the commit, plus the first line of the plan's env_check command."""
    head = lib.head(plan) or "no git"
    seen = lib.first_line(config.get("env_check"), lib.project_root(plan))
    return "commit %s%s" % (head, "; " + seen if seen else "")


def cmd_env(args, plan):
    print(env_line(plan, lib.load(plan)["config"]))


def cmd_accept(args, plan):
    root = lib.project_root(plan)
    with lib.edit(plan) as state:
        names = state["config"].get("milestones") or []
        if names and args.milestone not in names:
            lib.die("Not a milestone of this plan: %s. One of: %s" % (args.milestone, "; ".join(names)))
        entry = {"milestone": args.milestone, "at": lib.stamp(), "what": args.what, "head": lib.head(plan),
                 "env": env_line(plan, state["config"])}
        state["acceptances"].append(entry)
        progress = finish_text(state)
        tag = args.tag or state["config"].get("commits")
    print("accepted: %s (%s)" % (args.milestone, entry["env"]))
    if tag:
        # The tag marks "here it worked": a later regression is searched between it and HEAD.
        name = "accepted/%s" % lib.slug(args.milestone)
        if lib.git(root, "rev-parse", "-q", "--verify", "refs/tags/" + name):
            print("tag %s already exists: left where it is" % name)
        elif lib.git(root, "tag", name) is None:
            print("no tag: not a git repository, or nothing committed yet")
        else:
            print("tagged %s (local, not pushed)" % name)
    if progress:
        print("finish line: %s" % progress)


def power():
    """ac, battery or unknown. RELAY_POWER overrides it (for tests, or a machine the probes do not know)."""
    forced = os.environ.get("RELAY_POWER")
    if forced in ("ac", "battery"):
        return forced
    try:
        out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=5).stdout
        if "AC Power" in out:
            return "ac"
        if "Battery Power" in out:
            return "battery"
    except (OSError, subprocess.TimeoutExpired):
        pass
    online = []
    for path in glob.glob("/sys/class/power_supply/*/online"):
        try:
            online.append(Path(path).read_text().strip())
        except OSError:
            pass
    if online:
        return "ac" if "1" in online else "battery"
    return "unknown"


def cmd_power(args, plan):
    source = power()
    hint = {"battery": ": start only preparation (briefs). Code workers, the startup check and the full check "
                       "wait for the charger.", "ac": "", "unknown": ": could not tell; assume mains power"}
    print(source + hint[source])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init")
    init.add_argument("slug")
    init.add_argument("--title")
    init.add_argument("--dir", default=".")
    init.add_argument("--pace", choices=lib.PACES, default="solo")
    init.add_argument("--check")
    init.add_argument("--goal")
    init.add_argument("--finish-line")
    commands = {}
    for name, handler in (("status", cmd_status), ("resume", cmd_resume), ("lock", cmd_lock),
                          ("unlock", cmd_unlock), ("close", cmd_close), ("log", cmd_log), ("park", cmd_park),
                          ("config", cmd_config),
                          ("accept", cmd_accept), ("env", cmd_env), ("power", cmd_power)):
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
    commands["log"].add_argument("--session", required=True)
    commands["log"].add_argument("lines", nargs="+")
    commands["park"].add_argument("text")
    commands["config"].add_argument("key")
    commands["config"].add_argument("value", nargs="?")
    commands["accept"].add_argument("milestone")
    commands["accept"].add_argument("--what")
    commands["accept"].add_argument("--tag", action="store_true")
    args = parser.parse_args()
    if args.command == "init":
        cmd_init(args)
    elif args.command == "power":
        cmd_power(args, None)   # works before any plan exists
    else:
        args.handler(args, lib.find_plan(args.plan))


if __name__ == "__main__":
    main()
