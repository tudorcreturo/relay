#!/usr/bin/env python3
"""Machine-wide semaphore: at most N heavy commands (builds, test runs) at the same time.

  slot.py -- npm run build
  slot.py --slots 2 -- make test
  slot.py --name screen --slots 1 -- npm run test:ui     a second, separate pool

Waits for a free slot, runs the command, frees the slot when it exits (also if it crashes:
the lock dies with the process). Default 4 slots, or RELAY_SLOTS. Exit code: the command's.

A named pool is for something only one helper can use at a time, like tests that need the
visible screen. Take the build slot first and the named one second, never the other way
round: two helpers that take them in opposite order wait for each other forever.
"""
import argparse
import fcntl
import os
import subprocess
import sys
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--slots", type=int, default=int(os.environ.get("RELAY_SLOTS", "4")))
    parser.add_argument("--dir", default=os.environ.get("RELAY_SLOT_DIR", "~/.relay/slots"))
    parser.add_argument("--name", default="", help="a separate pool, for example 'screen'")
    parser.add_argument("--poll", type=float, default=15.0, help="seconds between attempts")
    parser.add_argument("cmd", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.cmd[1:] if args.cmd[:1] == ["--"] else args.cmd
    if not command or args.slots < 1 or not all(c.isalnum() or c in "-_" for c in args.name):
        parser.error("usage: slot.py [--slots N] [--name pool] -- command [arguments]")
    folder = Path(args.dir).expanduser() / args.name
    folder.mkdir(parents=True, exist_ok=True)
    announced = False
    while True:
        for number in range(1, args.slots + 1):
            with open(folder / ("slot-%d.lock" % number), "a") as handle:
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                try:
                    code = subprocess.call(command)
                except FileNotFoundError:
                    sys.exit("slot.py: command not found: %s" % command[0])
                sys.exit(128 - code if code < 0 else code)
        if not announced:
            print("slot.py: all %d slots are busy, waiting" % args.slots, file=sys.stderr)
            announced = True
        time.sleep(args.poll)


if __name__ == "__main__":
    main()
