#!/usr/bin/env python3
"""The queue of slices: add, pick what can run now, start, deliver, finish.

  slices.py add "Title" [--kind bug|feature|chore] [--model M] [--writes src/,css/a.css]
                        [--brief PATH] [--done-when TEXT] [--needs S1,S2] [--top]
  slices.py list [--all]
  slices.py next                 slices that can start now, without sharing files
  slices.py start <id>
  slices.py deliver <id>         the worker is done, waiting for verification
  slices.py finish <id> --evidence "how it was verified" [--minutes N]
  slices.py set <id> blocked|parked|todo [--reason TEXT]
  slices.py update <id> [--title ... --writes ... --brief ... --done-when ... --model ... --needs ...]
  slices.py ask <id> "question for the user"
  slices.py move <id> --top | --bottom | --before <other>
  slices.py estimate [--model M]

The queue order belongs to the user: scripts add to it, only `move` rearranges it.
All commands accept --plan plan/<slug>.
"""
import argparse
import statistics

import relaylib as lib

PREFIX = {"bug": "B", "feature": "F", "chore": "C"}


def split(text):
    return [part.strip() for part in (text or "").split(",") if part.strip()]


def all_ids(plan, state):
    return {item["id"] for item in state["queue"] + lib.archived(plan)}


def done_ids(plan, state):
    return {item["id"] for item in state["queue"] + lib.archived(plan) if item["status"] == "done"}


def blockers(plan, state, item, picked=()):
    """Why a todo slice cannot start now. An empty list means it can."""
    reasons = []
    holding = [i for i in state["queue"] if i["status"] in lib.HOLDING and i["id"] != item["id"]]
    holding += list(picked)
    workers = sum(i["status"] == "doing" and i["id"] != item["id"] for i in state["queue"]) + len(picked)
    if workers >= state["config"]["max_workers"]:
        reasons.append("no free worker (max %d)" % state["config"]["max_workers"])
    waiting = [n for n in item.get("needs", []) if n not in done_ids(plan, state)]
    if waiting:
        reasons.append("needs %s" % ", ".join(waiting))
    for other in holding:
        if not item.get("writes") or not other.get("writes"):
            reasons.append("files unknown, cannot run next to %s" % other["id"])
        elif lib.overlaps(item["writes"], other["writes"]):
            reasons.append("shares files with %s" % other["id"])
    return reasons


def line(item):
    model = " {%s}" % item["model"] if item.get("model") else ""
    return "%s [%s] %s%s: %s" % (item["id"], item["status"], item["kind"], model, item["title"])


def cmd_add(args, plan):
    with lib.edit(plan) as state:
        used = all_ids(plan, state)
        item_id = args.id
        if not item_id:
            number = 1
            while PREFIX[args.kind] + str(number) in used:
                number += 1
            item_id = PREFIX[args.kind] + str(number)
        if item_id in used:
            lib.die("The id %s is already used." % item_id)
        item = {"id": item_id, "title": args.title, "kind": args.kind, "status": "todo", "model": args.model,
                "writes": split(args.writes), "brief": args.brief, "done_when": args.done_when,
                "needs": split(args.needs), "attempts": 0, "questions": []}
        queue = state["queue"]
        position = len(queue)
        if args.top:
            position = 0
        elif args.kind == "bug":
            # Bugs go ahead of waiting features and chores, behind bugs already waiting.
            position = next((n for n, i in enumerate(queue) if i["status"] == "todo" and i["kind"] != "bug"),
                            len(queue))
        queue.insert(position, item)
    print("added %s" % line(item))


def cmd_list(args, plan):
    shown = [i for i in lib.load(plan)["queue"] if args.all or i["status"] != "done"]
    print("\n".join(line(i) for i in shown) or "the queue is empty")


def cmd_next(args, plan):
    state = lib.load(plan)
    picked, skipped = [], []
    for item in state["queue"]:
        if item["status"] != "todo":
            continue
        reasons = blockers(plan, state, item, picked)
        if not reasons:
            picked.append(item)
        elif not reasons[0].startswith("no free worker"):
            skipped.append("%s waits: %s" % (item["id"], reasons[0]))
    for item in picked:
        missing = "" if item.get("brief") or item.get("done_when") else "  (write a brief or a done-when first)"
        print("start %s%s" % (line(item), missing))
    if not picked:
        print("nothing can start now")
    for text in skipped[:5]:
        print(text)


def cmd_start(args, plan):
    with lib.edit(plan) as state:
        item = lib.find_item(state, args.id)
        if item["status"] in ("doing", "done"):
            lib.die("%s is already %s." % (item["id"], item["status"]))
        reasons = blockers(plan, state, item)
        if reasons and not args.force:
            lib.die("%s cannot start: %s (use --force only if the user says so)" % (item["id"], "; ".join(reasons)))
        item.update(status="doing", started=lib.stamp(), attempts=item.get("attempts", 0) + 1)
        item.pop("reason", None)
        if args.model:
            item["model"] = args.model
    print("started %s (attempt %d)" % (item["id"], item["attempts"]))
    if item["attempts"] > 2:
        print("Third attempt or more: split it, or mark it blocked and say why.")


def cmd_deliver(args, plan):
    with lib.edit(plan) as state:
        item = lib.find_item(state, args.id)
        if item["status"] != "doing":
            lib.die("%s is %s, not doing." % (item["id"], item["status"]))
        item["status"] = "review"
    found = lib.handoff_path(plan, args.id)
    print("%s waits for verification. Handoff: %s" % (args.id, found or "none found"))


def cmd_finish(args, plan):
    if not args.evidence.strip():
        lib.die("Done means verified: --evidence says what was checked and what was seen.")
    with lib.edit(plan) as state:
        item = lib.find_item(state, args.id)
        if item["status"] not in lib.HOLDING:
            lib.die("%s is %s: only a started slice can be finished." % (item["id"], item["status"]))
        minutes = args.minutes
        if minutes is None:
            minutes = round(lib.minutes_since(item["started"]))
        item.update(status="done", evidence=args.evidence.strip(), minutes=minutes)
        state["durations"].append({"id": item["id"], "model": item.get("model"), "minutes": minutes})
        state["durations"] = state["durations"][-lib.DURATIONS_KEPT:]
    print("%s done in %d min" % (args.id, minutes))


def cmd_set(args, plan):
    with lib.edit(plan) as state:
        item = lib.find_item(state, args.id)
        if args.status in ("blocked", "parked") and not args.reason:
            lib.die("Say why: --reason")
        item["status"] = args.status
        if args.reason:
            item["reason"] = args.reason
        else:
            item.pop("reason", None)
    print("%s is %s" % (args.id, args.status))


def cmd_update(args, plan):
    with lib.edit(plan) as state:
        item = lib.find_item(state, args.id)
        for key in ("title", "brief", "done_when", "model"):
            if getattr(args, key) is not None:
                item[key] = getattr(args, key)
        for key in ("writes", "needs"):
            if getattr(args, key) is not None:
                item[key] = split(getattr(args, key))
    print("updated %s" % line(item))


def cmd_ask(args, plan):
    with lib.edit(plan) as state:
        lib.find_item(state, args.id).setdefault("questions", []).append(args.question)
    print("question saved on %s" % args.id)


def cmd_move(args, plan):
    if sum(bool(x) for x in (args.top, args.bottom, args.before)) != 1:
        lib.die("Pass exactly one of --top, --bottom, --before <id>.")
    with lib.edit(plan) as state:
        queue = state["queue"]
        item = lib.find_item(state, args.id)
        if args.before == args.id:
            lib.die("A slice cannot move before itself.")
        other = lib.find_item(state, args.before) if args.before else None
        queue.remove(item)
        position = 0 if args.top else len(queue) if args.bottom else queue.index(other)
        queue.insert(position, item)
    print("moved %s" % args.id)


def cmd_estimate(args, plan):
    state = lib.load(plan)
    samples = [d["minutes"] for d in state["durations"] if not args.model or d.get("model") == args.model]
    if len(samples) < 3:
        print("%d similar slices logged: not enough for an estimate; say 40-50 min and mark it as a guess."
              % len(samples))
        return
    ordered = sorted(samples)
    middle = round(statistics.median(ordered))
    high = ordered[min(len(ordered) - 1, int(0.8 * len(ordered)))]
    print("%d-%d min (median and 80th percentile of %d slices)" % (middle, max(middle, high), len(ordered)))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    def command(name, handler, with_id=True):
        child = sub.add_parser(name)
        child.add_argument("--plan")
        if with_id:
            child.add_argument("id")
        child.set_defaults(handler=handler)
        return child

    add = command("add", cmd_add, with_id=False)
    add.add_argument("title")
    add.add_argument("--id")
    add.add_argument("--kind", choices=lib.KINDS, default="feature")
    add.add_argument("--top", action="store_true")
    update = command("update", cmd_update)
    update.add_argument("--title")
    for child in (add, update):
        for flag in ("--model", "--writes", "--brief", "--done-when", "--needs"):
            child.add_argument(flag)
    command("list", cmd_list, with_id=False).add_argument("--all", action="store_true")
    command("next", cmd_next, with_id=False)
    start = command("start", cmd_start)
    start.add_argument("--model")
    start.add_argument("--force", action="store_true")
    command("deliver", cmd_deliver)
    finish = command("finish", cmd_finish)
    finish.add_argument("--evidence", required=True)
    finish.add_argument("--minutes", type=int)
    change = command("set", cmd_set)
    change.add_argument("status", choices=("todo", "blocked", "parked"))
    change.add_argument("--reason")
    command("ask", cmd_ask).add_argument("question")
    move = command("move", cmd_move)
    move.add_argument("--top", action="store_true")
    move.add_argument("--bottom", action="store_true")
    move.add_argument("--before")
    command("estimate", cmd_estimate, with_id=False).add_argument("--model")
    args = parser.parse_args()
    args.handler(args, lib.find_plan(args.plan))


if __name__ == "__main__":
    main()
