#!/usr/bin/env python3
"""Collect open questions and provisional decisions, then record the user's answers (zero tokens).

Sources:
  - handoff files plan/<slug>/handoffs/**/*-handoff.md, sections whose heading contains
    "Questions for the user" or "Provisional decisions"
  - questions saved in state.json (general, and on slices)

  questions.py                     everything new since the last answered round (first time: 24 hours)
  questions.py --hours 6           the last 6 hours, whatever the marker says
  questions.py --ask "text"        save a question that belongs to no slice
  questions.py --decide "text" [--clear F1 B2] [--clear-general [N ...]] [--note F3]
                                   record an answer in state.json and PLAN.md, drop the answered questions
                                   (--clear-general alone drops every general question, with numbers
                                   only those); the slices named by --clear and --note keep the decision,
                                   and `slices.py start` shows it to whoever builds them
  questions.py --mark              close the round: the next one starts where this collection started
"""
import argparse
import os
import re
import time

import relaylib as lib

HEADING = re.compile(r"^#{1,4}\s+(?:\d+\.\s*)?(.*)$")
EMPTY = re.compile(r"^(?:[-*]\s*)?(?:none|nothing|n/a|-)\W*$", re.I)
WANTED = {"questions": "questions for the user", "decisions": "provisional decisions"}


def sections(path):
    """{"questions": text, "decisions": text} from a handoff; empty sections are left out."""
    result, key, buffer = {}, None, []

    def flush():
        text = "\n".join(buffer).strip()
        if key and text and not EMPTY.match(text):
            result[key] = (result.get(key, "") + "\n" + text).strip()

    for row in path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = HEADING.match(row)
        if match:
            flush()
            title = match.group(1).lower()
            key = next((k for k, wanted in WANTED.items() if wanted in title), None)
            buffer = []
        elif key:
            buffer.append(row)
    flush()
    return result


def plain(text):
    return " ".join(text.strip().lstrip("-*").split()).lower()


def collect(plan, hours):
    started = time.time()
    marker = lib.read_json(plan / "questions-mark.json", {})
    if hours is not None:
        since = started - hours * 3600
    else:
        since = marker.get("since", started - 24 * 3600)
    found = {"questions": [], "decisions": []}
    state = lib.load(plan)
    copied = {i["id"]: {plain(q) for q in i.get("questions", [])} for i in state["queue"]}
    for path in sorted((plan / "handoffs").glob("**/*-handoff.md"), key=os.path.getmtime):
        changed = path.stat().st_mtime
        if changed < since:
            continue
        name = path.name[:-len("-handoff.md")]
        when = time.strftime("%m/%d %H:%M", time.localtime(changed))
        for key, text in sections(path).items():
            if key == "questions":
                # Listed once: a question already saved on the slice is shown under the state.
                text = "\n".join(r for r in text.splitlines() if plain(r) not in copied.get(name, ())).strip()
                if not text:
                    continue
            found[key].append("### %s (%s)\n%s" % (name, when, text))
    saved = ["- (general %d) %s" % (number, q) for number, q in enumerate(state["questions"], 1)]
    saved += ["- %s: %s" % (i["id"], q) for i in state["queue"] for q in i.get("questions", [])]
    # Remember when this collection started: handoffs that arrive while the user is answering
    # must show up in the next round.
    lib.write_json(plan / "questions-mark.json", {**marker, "pending": started})
    print("# Questions and decisions since %s" % time.strftime("%m/%d %H:%M", time.localtime(since)))
    for title, rows in (("Questions from handoffs", found["questions"]), ("Questions saved in the state", saved),
                        ("Provisional decisions", found["decisions"])):
        print("\n## %s: %d" % (title, len(rows)))
        print("\n\n".join(rows) if rows else "nothing")


def decide(plan, text, clear, clear_general, note):
    when = time.strftime("%m/%d %H:%M")
    entry = "%s %s" % (when, " ".join(text.split()))
    with lib.edit(plan) as state:
        for item_id in clear:
            lib.find_item(state, item_id)["questions"] = []
        for item_id in dict.fromkeys(clear + note):
            # The decision travels with the slice: a build chat does not read PLAN.md in full.
            lib.find_item(state, item_id).setdefault("notes", []).append(entry)
        if clear_general is not None:
            wrong = [n for n in clear_general if not 1 <= n <= len(state["questions"])]
            if wrong:
                lib.die("No general question number %s." % ", ".join(map(str, wrong)))
            state["questions"] = [q for number, q in enumerate(state["questions"], 1)
                                  if clear_general and number not in clear_general]
        state["decisions"].append(entry)
        plan_file = plan / "PLAN.md"
        body = plan_file.read_text(encoding="utf-8") if plan_file.exists() else "# Plan\n"
        if re.search(r"^## Decisions[ \t]*$", body, re.M):
            body = re.sub(r"^## Decisions[ \t]*$", lambda m: "## Decisions\n- " + entry, body, count=1, flags=re.M)
        else:
            body = body.rstrip("\n") + "\n\n## Decisions\n- " + entry + "\n"
        lib.write_text(plan_file, body)
    print("recorded: %s" % entry)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--plan")
    parser.add_argument("--hours", type=float)
    parser.add_argument("--ask")
    parser.add_argument("--decide")
    parser.add_argument("--clear", nargs="+", default=[])
    parser.add_argument("--clear-general", nargs="*", type=int, metavar="N")
    parser.add_argument("--note", nargs="+", default=[], metavar="ID")
    parser.add_argument("--mark", action="store_true")
    args = parser.parse_args()
    plan = lib.find_plan(args.plan)
    if args.ask:
        with lib.edit(plan) as state:
            state["questions"].append(args.ask)
        print("question saved")
    elif args.decide:
        decide(plan, args.decide, args.clear, args.clear_general, args.note)
    elif args.mark:
        marker = lib.read_json(plan / "questions-mark.json", {})
        if "pending" not in marker:
            lib.die("Nothing collected since the last mark.")
        lib.write_json(plan / "questions-mark.json", {"since": marker["pending"]})
        print("round closed")
    else:
        collect(plan, args.hours)


if __name__ == "__main__":
    main()
