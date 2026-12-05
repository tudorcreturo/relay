#!/usr/bin/env python3
"""Order the queue by itself: every new slice lands in its band, with a reason (zero tokens).

Why: everything used to be added at the end of the queue, and nobody had the time to groom it.
The bands, top down:

  now       in progress; what breaks the user's own path (tag env); what makes helpers lose
            runs (tag flow); what continues a chain in progress; the user's own steps
  bugs      bugs in what the user uses: lost work first (tag loss), then the reported ones
  planned   features on the finish line: they belong to a milestone, or the user decided them
  internal  tests, docs and chores, in batches
  ---- the line ----
  later     what can wait until the finish line is reached (tag later, parked slices)

  triage.py                       place slices that have no band yet (a plan made by relay 2)
  triage.py --explain             the order, with the reason for each position
  triage.py --full [--dry-run]    sort the whole queue again by the rules
  triage.py --decide F7 --band planned --reason "the checkout milestone needs it"

slices.py add already places every new slice, so a normal cycle only needs --explain and --decide.
What is placed stays placed: a slice the user moved (slices.py move) is never touched, not even
by --full. A slice the rules cannot place with confidence is marked AMBIGUOUS: settle it with
--decide. The rules sort; they do not diagnose. A link that only an analysis can find is
expressed by moving the slice.
"""
import argparse
import re

import relaylib as lib

REPORT = re.compile(r"R\d+\.\d+")
BAND_TITLE = {
    "now": "now: in progress, and what blocks the user or the helpers",
    "bugs": "bugs: what is broken in the product the user uses",
    "planned": "planned: features on the finish line",
    "internal": "internal: tests, docs and chores, in batches",
    "later": "later: waits until the finish line is reached",
}
BUG_ORDER = ("bug that loses the user's work", "bug reported by the user", "bug", "bug to reproduce first")


def milestone_rank(state, item):
    names = state["config"].get("milestones") or []
    return names.index(item["milestone"]) if item.get("milestone") in names else len(names)


def batch_rank(state, item):
    """Batches keep the order in which they first appeared in the queue."""
    seen = []
    for other in state["queue"]:
        name = other.get("batch") or other["kind"]
        if other.get("band") == "internal" and other is not item and name not in seen:
            seen.append(name)
    name = item.get("batch") or item["kind"]
    return seen.index(name) if name in seen else len(seen)


def from_report(item):
    return bool(REPORT.match(item["id"]) or REPORT.match(str(item.get("origin") or "")))


def classify(state, item):
    """(band, rank, why, ambiguous) for one slice. The first rule that matches wins."""
    tags = set(item.get("tags") or [])
    status = {i["id"]: i["status"] for i in state["queue"]}
    milestone = milestone_rank(state, item)
    if item["status"] in lib.CLOSED:
        return item.get("band") or "now", (9,), item.get("why") or "finished", False
    if item.get("decided"):
        return item["decided"]["band"], (5,), "decided: %s" % item["decided"]["reason"], False
    if item["status"] in lib.HOLDING:
        return "now", (1,), "in progress", False
    if item["status"] == "parked":
        return "later", (1,), "parked", False
    if item["kind"] == "user":
        return "now", (6,), "a step only the user can take", False
    if "later" in tags:
        return "later", (1,), "can wait until the finish line", False
    if "env" in tags:
        return "now", (2,), "breaks the user's own path", False
    if "flow" in tags:
        return "now", (3,), "helpers lose runs", False
    if any(status.get(need) in lib.HOLDING for need in item.get("needs", [])):
        return "now", (4,), "continues a chain in progress", False
    if item["kind"] == "bug":
        order = 0 if "loss" in tags else 3 if "repro" in tags else 1 if from_report(item) else 2
        return "bugs", (order, milestone), BUG_ORDER[order], False
    if item["kind"] == "feature":
        if item.get("milestone"):
            return "planned", (1, milestone), 'feature for "%s"' % item["milestone"], False
        if item.get("origin") == "questions":
            return "planned", (1, milestone), "decided by the user", False
        if state["config"].get("milestones"):
            return "later", (1,), "feature outside the milestones", True
        return "planned", (1, milestone), "feature", False
    return "internal", (1, batch_rank(state, item)), "internal: %s" % (item.get("batch") or item["kind"]), False


def mark(item, band, rank, why, unsure):
    item.update(band=band, rank=list(rank), why=why)
    if unsure:
        item["ambiguous"] = True
    else:
        item.pop("ambiguous", None)


def open_parent(queue, item):
    """The open slice this one came from (its --from), if it is still in the queue."""
    return next((i for i in queue if i is not item and i["id"] == item.get("origin")
                 and i["status"] not in lib.CLOSED), None)


def lift_needs(state, item):
    """A slice that another one waits for must not sit below it."""
    queue = state["queue"]
    for need in item.get("needs", []):
        other = next((i for i in queue if i["id"] == need), None)
        if (other is None or other["status"] in lib.CLOSED + lib.HOLDING or other.get("pinned")
                or queue.index(other) < queue.index(item)):
            continue
        queue.remove(other)
        other.update(band=item["band"], rank=list(item["rank"]), why="needed by %s" % item["id"])
        queue.insert(queue.index(item), other)


def place(state, item):
    """Put a slice that is not in the queue at its place. Slices already placed do not move."""
    queue = state["queue"]
    band, rank, why, unsure = classify(state, item)
    parent = open_parent(queue, item)
    if parent and parent.get("band") and not item.get("decided"):
        # What is left of an open slice follows it.
        band, rank, why, unsure = parent["band"], tuple(parent.get("rank", rank)), "follows %s" % parent["id"], False
        index = queue.index(parent) + 1
    else:
        same = [n for n, i in enumerate(queue) if i.get("band") == band]
        index = next((n for n in same if tuple(queue[n].get("rank", (9,))) > rank), None)
        if index is None and same:
            index = same[-1] + 1
        if index is None:
            order = lib.BANDS.index(band)
            index = next((n for n, i in enumerate(queue) if lib.BANDS.index(i.get("band", band)) > order),
                         len(queue))
    mark(item, band, rank, why, unsure)
    queue.insert(index, item)
    lift_needs(state, item)
    return item


def place_new(state):
    """Place the slices that have no band yet, in their arrival order. Returns them."""
    new = [i for i in state["queue"] if not i.get("band")]
    state["queue"] = [i for i in state["queue"] if i.get("band")]
    for item in new:
        place(state, item)
    return new


def full(state):
    """Sort everything by the rules, except the slices the user moved."""
    queue = state["queue"]
    fixed = [(n, i) for n, i in enumerate(queue) if i.get("pinned")]
    loose = [i for i in queue if not i.get("pinned")]
    for item in loose:
        mark(item, *classify(state, item))
    loose.sort(key=lambda i: (lib.BANDS.index(i["band"]), tuple(i["rank"])))
    state["queue"] = loose
    for item in list(loose):
        parent = open_parent(loose, item)
        if parent and not item.get("decided") and item["status"] not in lib.CLOSED:
            loose.remove(item)
            item.update(band=parent["band"], rank=list(parent["rank"]), why="follows %s" % parent["id"])
            item.pop("ambiguous", None)
            loose.insert(loose.index(parent) + 1, item)
    for item in list(loose):
        target = next((i for i in loose if i is not item and i["id"] == item.get("before")
                       and i["status"] not in lib.CLOSED), None)
        if target and item["status"] not in lib.CLOSED:
            # A slice added with --before keeps its place in front of that slice.
            loose.remove(item)
            item.update(band=target["band"], rank=list(target["rank"]), why="before %s" % target["id"])
            item.pop("ambiguous", None)
            loose.insert(loose.index(target), item)
    for item in list(loose):
        lift_needs(state, item)
    for position, item in fixed:
        loose.insert(min(position, len(loose)), item)


def explain(state):
    rows, band = [], None
    for number, item in enumerate(state["queue"], 1):
        if item.get("band") != band:
            band = item.get("band")
            if band == lib.LINE:
                rows.append("---- the line: what is below waits for the finish line ----")
            rows.append(BAND_TITLE.get(band, "not placed yet (run triage.py)"))
        moved = item.get("pinned") and item.get("why") != "moved by the user"
        flags = (" (moved by the user)" if moved else "") + (" AMBIGUOUS" if item.get("ambiguous") else "")
        rows.append("  %2d. %s [%s] %s · %s%s" % (number, item["id"], item["status"],
                                                 item.get("name") or item["title"], item.get("why", "?"), flags))
    return rows or ["the queue is empty"]


def ambiguous(state):
    return [i["id"] for i in state["queue"] if i.get("ambiguous") and i["status"] not in lib.CLOSED]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--plan")
    parser.add_argument("--explain", action="store_true")
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--decide", metavar="ID")
    parser.add_argument("--band", choices=lib.BANDS)
    parser.add_argument("--reason")
    args = parser.parse_args()
    plan = lib.find_plan(args.plan)

    if args.explain:
        print("\n".join(explain(lib.load(plan))))
        return
    if args.decide:
        if not args.band or not (args.reason or "").strip():
            lib.die("--decide needs --band and --reason: the reason is what the user reads later.")
        with lib.edit(plan) as state:
            item = lib.find_item(state, args.decide)
            if item.get("pinned"):
                lib.die("%s was moved by the user: it stays where they put it." % item["id"])
            item["decided"] = {"band": args.band, "reason": " ".join(args.reason.split()), "at": lib.stamp()}
            state["queue"].remove(item)
            place(state, item)
        print("%s -> %s (%s)" % (item["id"], item["band"], item["why"]))
        return

    with lib.state_lock(plan):
        state = lib.load(plan)
        before = [i["id"] for i in state["queue"]]
        if args.full:
            full(state)
        else:
            new = place_new(state)
        after = [i["id"] for i in state["queue"]]
        if not args.dry_run:
            lib.write_json(plan / "state.json", state)
    prefix = "would " if args.dry_run else ""
    if args.full:
        moved = sum(1 for a, b in zip(before, after) if a != b)
        print("%ssort the whole queue: %d of %d positions change" % (prefix, moved, len(after)))
        print("\n".join(explain(state)))
    else:
        print("%splace %d new slices%s" % (prefix, len(new), ":" if new else ""))
        for item in new:
            print("  %s -> %s (%s)" % (item["id"], item["band"], item["why"]))
    unsure = ambiguous(state)
    if unsure:
        print("AMBIGUOUS: %s. Settle each with: triage.py --decide <id> --band <band> --reason \"...\""
              % ", ".join(unsure))


if __name__ == "__main__":
    main()
