#!/usr/bin/env python3
"""Keep state.json small: move what is finished to archive.json (zero tokens, locked, atomic).

Moves done and dropped slices (unless they still hold a question), all notes but the last 2,
and all decisions but the last 5. Durations and acceptances stay in state.json, so estimates
and the finish line keep their history.

  archive.py [--dry-run] [--plan plan/<slug>]
"""
import argparse

import relaylib as lib

KEEP = {"notes": 2, "decisions": 5}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--plan")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    plan = lib.find_plan(args.plan)
    moved = {}
    with lib.state_lock(plan):
        state = lib.load(plan)
        archive = lib.read_json(plan / "archive.json", {})
        # A finished slice with an unanswered question stays, otherwise the question is lost.
        done = [i for i in state["queue"] if i["status"] in lib.CLOSED and not i.get("questions")]
        state["queue"] = [i for i in state["queue"] if i not in done]
        archive.setdefault("queue", []).extend(done)
        moved["slices"] = len(done)
        for key, kept in KEEP.items():
            old = state[key][:-kept]
            state[key] = state[key][-kept:]
            archive.setdefault(key, []).extend(old)
            moved[key] = len(old)
        if not args.dry_run:
            # Archive first: if the second write fails, nothing is lost.
            lib.write_json(plan / "archive.json", archive)
            lib.write_json(plan / "state.json", state)
    print(("would move: " if args.dry_run else "moved: ") + ", ".join("%s %d" % kv for kv in moved.items()))


if __name__ == "__main__":
    main()
