#!/usr/bin/env python3
"""Mutation check: break the new code on purpose and make sure the tests notice.

A passing test suite only says the tests passed. If it still passes with the code broken,
the tests do not check that place.

  mutate.py --test "npm test" --file src/cart.js --find "total >= 100" --replace "total > 100"
  mutate.py --test "pytest -q" --spec mutations.json

mutations.json: [{"name": "free shipping edge", "file": "src/cart.js", "find": "...", "replace": "..."}]

Each "find" must occur exactly once. Files are restored after every run, also on Ctrl+C.
It changes files while it runs: use a helper's clone, or your own tree while nothing else edits
it. Exit code 0: every mutation was caught.
"""
import argparse
import json
import os
import signal
import subprocess
import sys
from pathlib import Path


def stop(signum, frame):
    raise KeyboardInterrupt


def passes(command, folder, timeout):
    """True or False for the test result, None on timeout. Kills the whole process group."""
    process = subprocess.Popen(command, shell=True, cwd=folder, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, start_new_session=True,
                               env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    try:
        return process.wait(timeout=timeout) == 0
    except subprocess.TimeoutExpired:
        return None
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--test", required=True)
    parser.add_argument("--spec")
    parser.add_argument("--file")
    parser.add_argument("--find")
    parser.add_argument("--replace")
    parser.add_argument("--dir", default=".")
    parser.add_argument("--timeout", type=int, default=600, help="seconds per test run")
    args = parser.parse_args()
    if args.spec:
        mutations = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    elif args.file and args.find is not None and args.replace is not None:
        mutations = [{"file": args.file, "find": args.find, "replace": args.replace}]
    else:
        sys.exit("Pass --spec, or --file with --find and --replace.")
    if not mutations:
        sys.exit("No mutations to run.")
    folder = Path(args.dir).resolve()

    signal.signal(signal.SIGTERM, stop)
    if passes(args.test, folder, args.timeout) is not True:
        sys.exit("The tests fail before any mutation: fix that first.")
    caught = survived = invalid = 0
    for number, mutation in enumerate(mutations, 1):
        name = mutation.get("name") or "%s #%d" % (mutation["file"], number)
        path = folder / mutation["file"]
        original = path.read_bytes() if path.is_file() else None
        find, replace = mutation["find"].encode(), mutation["replace"].encode()
        if original is None or not find or find == replace or original.count(find) != 1:
            print("INVALID  %s: 'find' must occur exactly once and differ from 'replace'" % name)
            invalid += 1
            continue
        try:
            path.write_bytes(original.replace(find, replace))
            result = passes(args.test, folder, args.timeout)
        finally:
            path.write_bytes(original)
        if result is True:
            survived += 1
            print("SURVIVED %s: tests stay green, nothing checks this" % name)
        else:
            caught += 1
            print("caught   %s%s" % (name, " (timeout)" if result is None else ""))
    print("%d caught, %d survived, %d invalid" % (caught, survived, invalid))
    sys.exit(1 if survived or invalid else 0)


if __name__ == "__main__":
    main()
