# The baton: build chats that hand over by themselves

Use it only when the user asks for unattended work ("keep going without me", "hand over by yourselves"). It spends usage while nobody watches. It stays off until they turn it on.

## The idea

- A **shift** is one build chat that holds the baton. It takes the baton, builds, verifies, saves, and passes it on.
- The **watchdog** is a scheduled task in the Claude desktop app. Every 30 minutes it starts a new chat that runs one command, `baton.py tick`. One run of it is a **tick**.
- The tick answers `WAIT` (a shift is alive, the baton is stopped, the queue is empty, the computer runs on battery) or `TAKE` (that new chat becomes the next shift).
- A chat cannot open the next chat from an automated turn. That is why the handover goes through the disk and the watchdog.
- Whether a shift is alive is read from files: when its transcript was last written, when its helpers last wrote, whether heavy commands still run. A shift that is silent for 25 minutes, with no helper writing and no heavy command running, counts as dead. The next tick replaces it.

`R` is the base directory of the skill, as in `SKILL.md`. Every command accepts `--plan plan/<slug>`.

## Turning it on (once, with the user)

1. `python3 R/scripts/baton.py start`. Heavy commands are recognised when they run through `slot.py`, `verify_patch.py` or `mutate.py`. If the project has others, say what they look like in the process list: `baton.py start --processes "xcodebuild|npm test"`.
2. The user creates the scheduled task in the desktop app (Scheduled, New task). Create it for them only if they say so in words.
   - Folder: the project folder.
   - Schedule: every 30 minutes.
   - Permission mode: the one the build chats use.
   - Instructions: the text below, with the two paths filled in.
3. Within half an hour `baton.py status` shows the first tick. Without a tick nothing starts.

```text
You are the watchdog of the relay baton for this project.

At every start, run exactly one command and read its first printed line:

python3 <R>/scripts/baton.py tick --plan <project>/plan/<slug>

- It starts with "WAIT:": answer with that line and stop. Read nothing, start nothing, run no other command.
- It starts with "WAIT-PUSH:": send one push notification with the text after "WAIT-PUSH: " (if you have a tool for that), answer with the same line and stop.
- It starts with "TAKE:": you are the next shift of the build chat. Invoke the skill `relay` with the words "scheduled shift" and follow it: set your title, then run `baton.py sign`, not `baton.py take`.
- Anything else (an error, a missing script): answer with what the command printed and stop.
```

A tick that finds a living shift costs one short chat. Every tick leaves a one-line chat in the app's list of scheduled runs.

## Starting a shift

- **A chat the user started** (`/relay`): set the session title, then `baton.py take --title "<title>"`, in place of `state.py lock`.
  - `TAKE`: the shift is yours.
  - `BUSY`: another shift is alive. Give the user its title and the link from `baton.py status`, and stop. Take it over only if the user's words ask for it (`--force`).
  - `OFF`: this plan has no baton. Work as a normal build chat.
- **A chat the watchdog started** (you were given `TAKE` by `baton.py tick`): set the session title, then `baton.py sign --title "<title>"`.
- The baton keeps the session lock of the plan. Do not run `state.py lock` or `state.py unlock`.
- If the tick said that the shift before died, look first at what it left: hung commands, `git status --short`, slices still `doing`, handoffs newer than the state.

## What changes in every shift

1. **Wait for nothing from the user.** What truly depends on them (a product decision, a delete, a push) becomes a question (`slices.py ask`) or a step for the user (`--kind user`). Block that slice and take the next one.
2. **Short messages stop nothing.** "Done", "ok", "thanks" mean they saw it. Stop only at "stop".
3. **Write rarely.** A full message when a slice is saved, when a check fails, when a patch goes back to its helper, and at closing. At a wake-up with nothing new, end the turn with one line or with no text. Every report grows the context and shortens the shift.
4. **Small obstacles are yours.** A hung command, a stale lock file, a leftover process: solve them and write one line in the log. Ask only for what cannot be undone, and for product decisions.
5. **Verification and building run side by side.** When the full check of one handoff starts, start the next helpers in the same message.

A shift started by the watchdog has nobody in front of it:

- Its first answer is one line: the time, the shift number, what it starts. No estimate.
- The app may refuse to open a session from an automated turn. Start helpers as subagents. Try a session once per shift, for a slice with long waits. After the first refusal, do not try again.

## While work is in flight: one timer

Keep exactly one background timer while anything is in flight (a helper, the full check, any background command): `sleep 2700` run in the background, 45 minutes, under the hour that the cache of a session lived in our measurements. Arm it in the same message that starts the work.

When it rings: look at what runs (the processes, their age against the estimate, their logs), stop and restart what hangs, run `baton.py pulse --title "<your title>"`, and arm another one if work is still in flight. If nothing changed, write no report.

`LOST` from `pulse` or `pass` means the baton is already with another shift: you were silent for too long. Start nothing, commit nothing, install nothing. Write in `LOG.md` what you have in flight (the slice, the clone, the patch) and close without `baton.py pass`.

## Closing a shift

Close as in `SKILL.md` (C. closing, steps 1-4): the log entry, `state.py close`, the commit of the plan folder. `state.py close` picks a new chat every time while the baton is on. Then:

```
python3 R/scripts/baton.py pass --reason "<context threshold, queue empty, or the user asked>"
```

Your last line follows its verdict, so the user has nothing to decide:

| Verdict | Last line | Push notification |
|---|---|---|
| `PASSED` | "The baton is passed: the next shift starts by itself." | none: the user comes once a day |
| `PASSED-NO-WATCHDOG` | "Open a new chat and type /relay." | one, with what was saved and that line |
| `PASSED-STOPPED` | why it stopped, and "Open a new chat and type /relay." | one, with the reason |

If the work itself cannot go on (the check command fails and you cannot repair it): `baton.py pass --reason "..." --stop "<why>"`.

## Seeing the shifts

The user must be able to find the chat that works for them.

- `baton.py status` prints who holds the baton, since when, whether it is alive, and the last shifts. Each one comes with the link that opens it in the Claude desktop app, and with whether it shows on the phone. When the user asks in any chat where the build chat is, run it and give them the link.
- In the desktop app, a shift started by the watchdog is a run of the scheduled task. It is missing from the usual list of sessions. It is on the task's page under Scheduled, listed by its hour among the one-line ticks, and in the sidebar only if the user shows the Scheduled section (Group and sort, Show). Only the user can show it.
- On the phone: the app links to Remote Control the sessions the user starts, and leaves out the runs of a scheduled task. Such a shift shows on the phone after Remote Control is turned on for it. The user does that in the session (Environment, Remote Control), or asks a chat they started to do it. A shift started by the watchdog cannot turn it on for itself.

## The guards

The script stops the baton by itself, and tells the user once (`WAIT-PUSH`):

- two long shifts in a row (30 minutes or more) that finished no slice: stopped;
- three shifts in a row that closed in under 10 minutes: stopped;
- more than 16 shifts in one day: it waits until the next day;
- an empty queue above the line: it waits for new work;
- the computer on battery: it waits, with no message.

A `/relay` typed by the user turns the baton on again after a guard stopped it.

## Stopping and starting

```
python3 R/scripts/baton.py stop --reason "holiday"
python3 R/scripts/baton.py start
```

`stop` lets the shift in progress finish its work; no new shift starts after it. The user can also pause the scheduled task in the app.
