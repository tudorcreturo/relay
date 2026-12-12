#!/usr/bin/env python3
"""The queue of slices: add, pick what can run now, start, deliver, finish.

  slices.py add "Title" [--kind bug|feature|docs|test|chore|user] [--model M] [--writes src/,css/a.css]
                        [--brief PATH] [--done-when TEXT] [--needs S1,S2]
                        [--name "plain name"] [--description "what the user sees when it is done"]
                        [--from R3.2|F4|questions] [--milestone NAME] [--tags env,flow,loss,repro,later]
                        [--batch THEME] [--before ID] [--top]
  slices.py list [--all]
  slices.py show <id>            one slice in full: "done when", files, brief, decisions, questions
  slices.py next [--below-line]  slices that can start now, without sharing files
  slices.py start <id>
  slices.py deliver <id>         the worker is done, waiting for verification
  slices.py finish <id> --evidence "how it was verified" [--minutes N] [--shot PATH]
  slices.py set <id> todo|blocked|parked|dropped [--reason TEXT]
  slices.py update <id> [--title ... --writes ... --name ... --description ... and the other add flags]
  slices.py ask <id> "question for the user"
  slices.py move <id> --top | --bottom | --before <other>
  slices.py estimate [--model M]
  slices.py eta                  the line every message starts with: the time, and how long is left

A new slice is placed in its band by the rules in triage.py. After that the order belongs to
the user: only `move` rearranges it, and a moved slice is never touched again by the rules.
--before ID is for an order that the work itself needs (split a file before the slices that
write it); --top and `move` are for the user's own wish.
`start` starts the clock, records the commit the slice starts from (its rollback point) and
prints the slice's contract: run it before touching a file. `finish` refuses a slice when
nothing in the project changed since `start`, because then the work was done before it.
--name (at most 60 characters) and --description (at most 400) are written for someone who
does not read code: what they will see in the product when the slice is done.
All commands accept --plan plan/<slug>.
"""
import argparse
import hashlib
import os
import statistics

import relaylib as lib
import triage

PREFIX = {"bug": "B", "feature": "F", "docs": "D", "test": "T", "chore": "C", "user": "U"}
TAGS = ("env", "flow", "loss", "repro", "later")
QUICK = 60      # seconds: outside git, a slice "finished" sooner than this was started after the work
TEXT_FIELDS = ("title", "brief", "done_when", "model", "name", "description", "milestone", "batch", "shot")


def split(text):
    return [part.strip() for part in (text or "").split(",") if part.strip()]


def all_ids(plan, state):
    return {item["id"] for item in state["queue"] + lib.archived(plan)}


def done_ids(plan, state):
    return {item["id"] for item in state["queue"] + lib.archived(plan) if item["status"] == "done"}


def check_fields(state, args):
    """Stop early on a plain name that is too long, an unknown tag or an unknown milestone."""
    if args.name and len(args.name) > lib.NAME_MAX:
        lib.die("--name has %d characters; the limit is %d." % (len(args.name), lib.NAME_MAX))
    if args.description and len(args.description) > lib.DESCRIPTION_MAX:
        lib.die("--description has %d characters; the limit is %d." % (len(args.description), lib.DESCRIPTION_MAX))
    unknown = [tag for tag in split(args.tags) if tag not in TAGS]
    if unknown:
        lib.die("Unknown tag %s. One of: %s" % (", ".join(unknown), ", ".join(TAGS)))
    names = state["config"].get("milestones") or []
    if args.milestone and names and args.milestone not in names:
        lib.die("Not a milestone of this plan: %s. One of: %s" % (args.milestone, "; ".join(names)))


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


def contract(item):
    """What whoever builds the slice must know, so nobody reads state.json by hand."""
    rows = ["done when: %s" % (item.get("done_when") or "MISSING, write one first: slices.py update %s --done-when \"...\""
                               % item["id"])]
    if item.get("writes"):
        rows.append("writes: %s" % ", ".join(item["writes"]))
    if item.get("brief"):
        rows.append("brief: %s" % item["brief"])
    rows += ["decided: %s" % note for note in item.get("notes", [])]
    return rows


def fingerprint(plan):
    """A short hash of the project's files as they are now, without the plan and Claude's own folder.
    None outside a git repository."""
    root = lib.project_root(plan)
    head = lib.git(root, "rev-parse", "HEAD")
    if head is None:
        return None
    paths = ("--", ".", ":(exclude)plan", ":(exclude).claude")
    parts = [head, lib.git(root, "diff", "HEAD", *paths) or ""]
    for name in (lib.git(root, "ls-files", "--others", "--exclude-standard", *paths) or "").splitlines():
        try:
            seen = os.stat(os.path.join(str(root), name))
            parts.append("%s %d %d" % (name, seen.st_size, seen.st_mtime_ns))
        except OSError:
            parts.append(name)
    return hashlib.sha1("\n".join(parts).encode("utf-8", "replace")).hexdigest()[:12]


def untouched(plan, item):
    """True if nothing in the project changed since `start`: the work was done before it, or not at all."""
    now = fingerprint(plan)
    if now is None:         # not a git repository: only the clock can tell
        return lib.minutes_since(item["started"]) * 60 < QUICK
    return "tree" in item and item["tree"] == now


def placed(item):
    text = "%s (%s)" % (item.get("band", "?"), item.get("why", "?"))
    if item.get("ambiguous"):
        text += '. AMBIGUOUS: settle it with triage.py --decide %s --band <band> --reason "..."' % item["id"]
    return text


def cmd_add(args, plan):
    with lib.edit(plan) as state:
        check_fields(state, args)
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
                "needs": split(args.needs), "attempts": 0, "questions": [], "created": lib.stamp()}
        # A slice made from a report point or from another slice keeps its plain name and milestone.
        source = next((i for i in state["queue"] + lib.archived(plan) if i["id"] == args.origin), {})
        for key in ("name", "description", "milestone", "batch"):
            value = getattr(args, key) or source.get(key)
            if value:
                item[key] = value
        if args.origin:
            item["origin"] = args.origin
        if args.tags:
            item["tags"] = split(args.tags)
        if args.top:
            item.update(band="now", rank=[0], why="moved by the user", pinned=True)
            state["queue"].insert(0, item)
        elif args.before:
            target = next((i for i in state["queue"] if i["id"] == args.before and i["status"] not in lib.CLOSED),
                          None)
            if target is None:
                lib.die("--before: no open slice %s in the queue." % args.before)
            item.update(band=target.get("band") or "planned", rank=list(target.get("rank") or [1]),
                        why="before %s" % target["id"], before=target["id"])
            state["queue"].insert(state["queue"].index(target), item)
        else:
            triage.place(state, item)
    print("added %s -> %s" % (line(item), placed(item)))


def cmd_list(args, plan):
    shown = [i for i in lib.load(plan)["queue"] if args.all or i["status"] not in lib.CLOSED]
    rows, below = [], False
    for item in shown:
        if item.get("band") == lib.LINE and not below and rows:
            rows.append("---- the line ----")
        below = below or item.get("band") == lib.LINE
        rows.append(line(item))
    print("\n".join(rows) or "the queue is empty")


def cmd_show(args, plan):
    state = lib.load(plan)
    item = next((i for i in state["queue"] + lib.archived(plan) if i["id"] == args.id), None)
    if item is None:
        lib.die("No slice with id %s." % args.id)
    rows = [line(item), "band: %s (%s)" % (item.get("band", "?"), item.get("why", "?"))]
    for label, key in (("name", "name"), ("description", "description"), ("milestone", "milestone")):
        if item.get(key):
            rows.append("%s: %s" % (label, item[key]))
    rows += contract(item)
    if item.get("needs"):
        rows.append("needs: %s" % ", ".join(item["needs"]))
    rows += ["question: %s" % question for question in item.get("questions", [])]
    for label, key in (("evidence", "evidence"), ("reason", "reason"), ("rollback point", "base")):
        if item.get(key):
            rows.append("%s: %s" % (label, item[key]))
    print("\n".join(rows))


def cmd_next(args, plan):
    state = lib.load(plan)
    picked, skipped, for_user, below = [], [], [], 0
    for item in state["queue"]:
        if item["status"] != "todo":
            continue
        if item.get("band") == lib.LINE and not args.below_line:
            below += 1
            continue
        if item["kind"] == "user":
            for_user.append(item["id"])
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
    if for_user:
        print("steps for the user: %s" % ", ".join(for_user))
    if below:
        print("below the line: %d (they start only when the user asks)" % below)


def cmd_start(args, plan):
    with lib.edit(plan) as state:
        item = lib.find_item(state, args.id)
        if item["status"] in ("doing", "done", "dropped"):
            lib.die("%s is already %s." % (item["id"], item["status"]))
        reasons = blockers(plan, state, item)
        if item.get("band") == lib.LINE:
            reasons.append("it is below the line")
        if item["kind"] == "user":
            reasons.append("it is a step for the user")
        if reasons and not args.force:
            lib.die("%s cannot start: %s (use --force only if the user says so)" % (item["id"], "; ".join(reasons)))
        item.update(status="doing", started=lib.stamp(), attempts=item.get("attempts", 0) + 1,
                    base=lib.head(plan), tree=fingerprint(plan))
        item.pop("reason", None)
        item.pop("delivered", None)
        if args.model:
            item["model"] = args.model
    print("started %s (attempt %d)" % (item["id"], item["attempts"]))
    if item["base"]:
        print("rollback point: commit %s" % item["base"])
    print("\n".join(contract(item)))
    # Both chats of the second cold-read trial kept the title "... state" to the end: the title is how the
    # user finds the chat that works.
    doing = [row["id"] for row in state["queue"] if row["status"] == "doing"][:3]
    print('session title: its last part is now "%s" (the date and the time stay)' % " ".join(doing))
    if item["attempts"] > 2:
        print("Third attempt or more: split it, or mark it blocked and say why.")


def cmd_deliver(args, plan):
    with lib.edit(plan) as state:
        item = lib.find_item(state, args.id)
        if item["status"] != "doing":
            lib.die("%s is %s, not doing." % (item["id"], item["status"]))
        item.update(status="review", delivered=lib.stamp())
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
            if untouched(plan, item):
                lib.die("NOT FINISHED: nothing in the project changed since `slices.py start %s`. If the work "
                        "was done before `start`, pass the real time with --minutes N: estimates are built "
                        "from these numbers." % item["id"])
            minutes = max(1, round(lib.minutes_since(item["started"])))
        check = round(lib.minutes_since(item["delivered"])) if item.get("delivered") else None
        item.update(status="done", evidence=args.evidence.strip(), minutes=minutes, finished=lib.stamp())
        if args.shot:
            item["shot"] = args.shot
        state["durations"].append({"id": item["id"], "model": item.get("model"), "minutes": minutes, "check": check})
        state["durations"] = state["durations"][-lib.DURATIONS_KEPT:]
        wants_shot = state["config"].get("proof_shots") and item["kind"] in lib.VISIBLE and not item.get("shot")
    print("%s done in %d min" % (args.id, minutes))
    if wants_shot:
        print("No proof picture: this plan asks for one on every visible change (slices.py update %s --shot PATH)."
              % args.id)


def cmd_set(args, plan):
    with lib.edit(plan) as state:
        item = lib.find_item(state, args.id)
        if args.status != "todo" and not args.reason:
            lib.die("Say why: --reason")
        was = item["status"]
        item["status"] = args.status
        if args.reason:
            item["reason"] = args.reason
        else:
            item.pop("reason", None)
        if args.status == "dropped":
            item["finished"] = lib.stamp()
        if args.status == "parked" or (args.status == "todo" and was == "parked"):
            # Parking sends a slice below the line; taking it back places it by the rules again.
            item.pop("pinned", None)
            state["queue"].remove(item)
            triage.place(state, item)
    print("%s is %s (%s)" % (args.id, args.status, item.get("band", "?")))


def cmd_update(args, plan):
    with lib.edit(plan) as state:
        check_fields(state, args)
        item = lib.find_item(state, args.id)
        for key in TEXT_FIELDS:
            if getattr(args, key) is not None:
                item[key] = getattr(args, key)
        for key in ("writes", "needs", "tags"):
            if getattr(args, key) is not None:
                item[key] = split(getattr(args, key))
        if args.kind:
            item["kind"] = args.kind
        if args.origin:
            item["origin"] = args.origin
    print("updated %s" % line(item))


def cmd_ask(args, plan):
    with lib.edit(plan) as state:
        lib.find_item(state, args.id).setdefault("questions", []).append(args.question)
    print("question saved on %s" % args.id)


def move(state, item_id, top=False, bottom=False, before=None):
    """Move a slice to the top, to the bottom or before another one, and return its new band.
    The order belongs to the user from then on. Raises ValueError and changes nothing on a bad request."""
    if sum(bool(x) for x in (top, bottom, before)) != 1:
        raise ValueError("Pass exactly one of --top, --bottom, --before <id>.")
    queue = state["queue"]
    item = next((i for i in queue if i["id"] == item_id), None)
    if item is None:
        raise ValueError("No slice with id %s in the queue." % item_id)
    if before == item_id:
        raise ValueError("A slice cannot move before itself.")
    other = next((i for i in queue if i["id"] == before), None) if before else None
    if before and other is None:
        raise ValueError("No slice with id %s in the queue." % before)
    queue.remove(item)
    position = 0 if top else len(queue) if bottom else queue.index(other)
    queue.insert(position, item)
    # A moved slice takes the band of its new neighbour and is never touched by triage again.
    neighbour = queue[position + 1] if position + 1 < len(queue) else queue[position - 1] if position else {}
    band = "now" if top else neighbour.get("band") or item.get("band") or "planned"
    item.update(pinned=True, band=band, rank=[0], why="moved by the user")
    item.pop("ambiguous", None)
    return band


def cmd_move(args, plan):
    with lib.edit(plan) as state:
        try:
            band = move(state, args.id, args.top, args.bottom, args.before)
        except ValueError as error:
            lib.die(str(error))
    print("moved %s (%s)" % (args.id, band))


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


def cmd_eta(args, plan):
    print(lib.eta_line(lib.load(plan)))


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
    add.add_argument("--before", metavar="ID")
    update = command("update", cmd_update)
    update.add_argument("--title")
    update.add_argument("--kind", choices=lib.KINDS)
    update.add_argument("--shot")
    for child in (add, update):
        for flag in ("--model", "--writes", "--brief", "--done-when", "--needs", "--name", "--description",
                     "--milestone", "--tags", "--batch"):
            child.add_argument(flag)
        child.add_argument("--from", dest="origin")
    command("list", cmd_list, with_id=False).add_argument("--all", action="store_true")
    command("show", cmd_show)
    command("next", cmd_next, with_id=False).add_argument("--below-line", action="store_true")
    start = command("start", cmd_start)
    start.add_argument("--model")
    start.add_argument("--force", action="store_true")
    command("deliver", cmd_deliver)
    finish = command("finish", cmd_finish)
    finish.add_argument("--evidence", required=True)
    finish.add_argument("--minutes", type=int)
    finish.add_argument("--shot")
    change = command("set", cmd_set)
    change.add_argument("status", choices=("todo", "blocked", "parked", "dropped"))
    change.add_argument("--reason")
    command("ask", cmd_ask).add_argument("question")
    move = command("move", cmd_move)
    move.add_argument("--top", action="store_true")
    move.add_argument("--bottom", action="store_true")
    move.add_argument("--before")
    command("estimate", cmd_estimate, with_id=False).add_argument("--model")
    command("eta", cmd_eta, with_id=False)
    args = parser.parse_args()
    args.handler(args, lib.find_plan(args.plan))


if __name__ == "__main__":
    main()
