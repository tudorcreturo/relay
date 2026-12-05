#!/usr/bin/env python3
"""The flow of a plan, measured on results: how long from "reported" to "done", and how many bugs come back.

Why: usage.py measures what the helpers cost and board.py shows what is stuck. Neither says
whether the product is getting better. Two numbers do: the time from the moment the user
reports something until it is done, and how many bugs each report round brings compared with
what was delivered since the round before. Research on software teams (the DORA reports)
finds that AI raises delivery speed and instability together, so the second number matters
as much as the first.

What it shows (zero tokens, read only):
  1. queue to done: for every finished slice, the time from added to done; median and longest, per kind
  2. report to done: the same for the points the user reported with /relay report (ids R<n>.<k>),
     from the report until the first slice made from that point is done; what is still open
  3. report rounds: what each round brought, how many visible deliveries (bugs and features done)
     came since the round before, and their ratio: bugs per 10 deliveries, the return rate.
     With fewer than 5 deliveries between two rounds the ratio is not computed.
  4. first time: bug slices done in a single attempt
  5. alarms: a reported bug still open after 48 hours, unless it waits below the line;
     the return rate rising two rounds in a row

  flow.py             the report
  flow.py --points    also every report point, with its slices and times
  flow.py --json      the same data as JSON
  flow.py --strict    exit code 1 if there is an alarm

A slice belongs to a report point when it has the point's id, an id that starts with it
(R3.2a), or was added with --from R3.2 (also through another slice). The thresholds are
starting values: tune them after a week of data. The numbers show where the process is
heading. They are not targets for helpers.
"""
import argparse
import datetime
import json
import re
import statistics

import relaylib as lib

POINT = re.compile(r"R(\d+)\.(\d+)")
BUG_HOURS = 48
MIN_DELIVERIES = 5


def hours(start, end):
    return (end - start).total_seconds() / 3600


def span(value):
    if value is None:
        return "-"
    return "%.0f min" % (value * 60) if value < 1 else "%.1f h" % value if value < 48 else "%.1f days" % (value / 24)


def linked(items, code):
    """The slices made from a report point, the point itself included."""
    found = {code}
    grew = True
    while grew:
        grew = False
        for item in items:
            name = item["id"]
            if name in found:
                continue
            if (name.startswith(code) and name[len(code):].isalpha()) or item.get("origin") in found:
                found.add(name)
                grew = True
    return [item for item in items if item["id"] in found]


def measure(plan, now=None):
    now = now or lib.now()
    state = lib.load(plan)
    items = state["queue"] + lib.archived(plan)

    lead = {}
    for item in items:
        created, finished = lib.when(item.get("created") or ""), lib.when(item.get("finished") or "")
        if item["status"] == "done" and created and finished:
            lead.setdefault(item["kind"], []).append(hours(created, finished))

    points = []
    for item in items:
        reported = lib.when(item.get("created") or "")
        if not POINT.fullmatch(item["id"]) or not reported:
            continue
        family = linked(items, item["id"])
        done = sorted((lib.when(i["finished"]), i["id"]) for i in family
                      if i["status"] == "done" and lib.when(i.get("finished") or "")
                      and lib.when(i["finished"]) >= reported)
        point = {"id": item["id"], "kind": item["kind"], "round": int(POINT.fullmatch(item["id"]).group(1)),
                 "reported": reported, "slices": [i["id"] for i in family], "done": None, "by": None, "hours": None,
                 "state": "done"}
        if done:
            point.update(done=done[0][0], by=done[0][1], hours=hours(reported, done[0][0]))
        else:
            alive = [i for i in family if i["status"] != "dropped"]
            waits = alive and all(i.get("band") == lib.LINE or i["status"] == "parked" for i in alive)
            point.update(state="dropped" if not alive else "below the line" if waits else "open",
                         age=hours(reported, now))
        points.append(point)
    points.sort(key=lambda p: (p["round"], p["id"]))

    deliveries = sorted(lib.when(i["finished"]) for i in items
                        if i["status"] == "done" and i["kind"] in lib.VISIBLE and lib.when(i.get("finished") or ""))
    rounds, before = [], None
    for number in sorted({p["round"] for p in points}):
        mine = [p for p in points if p["round"] == number]
        at = min(p["reported"] for p in mine)
        entry = {"round": number, "at": at, "bugs": sum(p["kind"] == "bug" for p in mine),
                 "features": sum(p["kind"] == "feature" for p in mine), "deliveries": None, "per_10": None}
        if before is not None:
            entry["deliveries"] = sum(1 for moment in deliveries if before < moment <= at)
            if entry["deliveries"] >= MIN_DELIVERIES:      # below that the ratio is noise
                entry["per_10"] = 10.0 * entry["bugs"] / entry["deliveries"]
        before = at
        rounds.append(entry)
    since_last = sum(1 for moment in deliveries if before is not None and moment > before)

    bugs = [i for i in items if i["kind"] == "bug" and i["status"] == "done"]
    first_time = {"bugs": len(bugs), "one_attempt": sum(1 for i in bugs if i.get("attempts", 1) <= 1),
                  "more": ["%s (%d)" % (i["id"], i["attempts"]) for i in bugs if i.get("attempts", 1) > 1]}

    alarms = []
    for point in points:
        if point["kind"] == "bug" and point["state"] == "open" and point["age"] > BUG_HOURS:
            alarms.append("reported bug open for %s: %s (slices: %s)"
                          % (span(point["age"]), point["id"], ", ".join(point["slices"][:4])))
    rates = [r["per_10"] for r in rounds if r["per_10"] is not None]
    if len(rates) >= 3 and rates[-1] > rates[-2] > rates[-3]:
        alarms.append("the return rate rose two rounds in a row: %.1f, %.1f, %.1f bugs per 10 deliveries"
                      % tuple(rates[-3:]))
    return {"now": now, "lead": lead, "points": points, "rounds": rounds, "deliveries_since_last_round": since_last,
            "first_time": first_time, "alarms": alarms}


def show(data, with_points):
    print("Flow, measured on results (%s)" % data["now"].strftime("%Y-%m-%d %H:%M"))
    print()
    print("1. Queue to done, per kind")
    for kind in lib.KINDS:
        values = data["lead"].get(kind)
        if values:
            print("   %-8s %3d done, median %s, longest %s" % (kind + ":", len(values),
                                                              span(statistics.median(values)), span(max(values))))
    if not data["lead"]:
        print("   nothing finished yet")
    print()
    print("2. Report to done (points from /relay report)")
    for kind in lib.VISIBLE:
        mine = [p for p in data["points"] if p["kind"] == kind]
        if not mine:
            continue
        closed = [p["hours"] for p in mine if p["hours"] is not None]
        still = [p for p in mine if p["state"] == "open"]
        other = ["%d %s" % (count, label) for label in ("below the line", "dropped")
                 for count in [sum(p["state"] == label for p in mine)] if count]
        print("   %-8s %3d points, %d done (median %s, longest %s), %d open%s%s" % (
            kind + ":", len(mine), len(closed), span(statistics.median(closed)) if closed else "-",
            span(max(closed)) if closed else "-", len(still),
            ", the oldest for %s" % span(max(p["age"] for p in still)) if still else "",
            ", " + ", ".join(other) if other else ""))
    if not data["points"]:
        print("   no report points yet")
    print()
    print("3. Report rounds: what they brought, and the deliveries since the round before")
    if data["rounds"]:
        print("   round  when          bugs features  deliveries  bugs per 10 deliveries")
        for entry in data["rounds"]:
            print("   R%-4d  %s  %4d %8d  %10s  %s" % (
                entry["round"], entry["at"].astimezone().strftime("%m/%d %H:%M"), entry["bugs"], entry["features"],
                "-" if entry["deliveries"] is None else entry["deliveries"],
                "-" if entry["per_10"] is None else "%.1f" % entry["per_10"]))
        print("   since the last round: %d visible deliveries" % data["deliveries_since_last_round"])
    else:
        print("   no rounds yet")
    print()
    first = data["first_time"]
    print("4. First time (bug slices done in one attempt)")
    if first["bugs"]:
        print("   %d of %d (%.0f%%)%s" % (first["one_attempt"], first["bugs"], 100.0 * first["one_attempt"] / first["bugs"],
                                         "; more attempts: " + ", ".join(first["more"][:8]) if first["more"] else ""))
    else:
        print("   no bug slice finished yet")
    print()
    print("5. Alarms")
    for text in data["alarms"] or ["none"]:
        print("   " + text)
    if with_points and data["points"]:
        print()
        print("Points")
        for point in data["points"]:
            when = point["reported"].astimezone().strftime("%m/%d %H:%M")
            if point["done"]:
                end = "done %s (%s, after %s)" % (point["done"].astimezone().strftime("%m/%d %H:%M"), point["by"],
                                                 span(point["hours"]))
            else:
                end = "%s for %s" % (point["state"], span(point["age"]))
            print("   %-7s %-8s reported %s  %s  [%s]" % (point["id"], point["kind"], when, end,
                                                         ", ".join(point["slices"][:4])))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--plan")
    parser.add_argument("--points", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    data = measure(lib.find_plan(args.plan))
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=1, default=lambda value: value.isoformat(timespec="minutes")
                         if isinstance(value, datetime.datetime) else str(value)))
    else:
        show(data, args.points)
    if args.strict and data["alarms"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
