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

1. `python3 R/scripts/baton.py start`. Heavy commands are recognised when they run through `slot.py`, `verify_patch.py` or `mutate.py`, in the project folder or in a helper clone. If the project has others, say what they look like in the process list: `baton.py start --processes "xcodebuild|npm test"`.
2. It prints the scheduled task: four settings (folder, schedule, permission mode, instructions) and the instructions themselves, with the paths of this project filled in. Put all of it in your next message, word for word, before any other work: the user is about to leave. A pointer to this file is not enough: the user should not have to open a file or fill in a path. `baton.py task` prints it again.
3. The user creates the task in the desktop app (Scheduled, New task). Create it for them only if they say so in words, with the same settings and instructions.
4. Tell the user what the watchdog needs: it runs on this computer, so it ticks only while the computer is on, awake and on mains power, with the Claude desktop app open.
5. The chat that builds is the first shift. If this chat holds the session lock, `baton.py start` says so, and the rules below apply to it from now on. If it has no lock yet, go on with B. Resume in `SKILL.md`, where `baton.py take` replaces the lock.
6. Within half an hour `baton.py status` shows the first tick. Without a tick nothing starts. A shift that closes before the first tick gets the verdict `PASSED-NO-WATCHDOG`, and its last line is "Open a new chat and type /relay" (see "Closing a shift").

The instructions of the scheduled task, as `baton.py start` prints them (there with the two paths filled in):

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

`state.py resume` and `state.py status` print `baton: on` and who holds it. While it is on, the baton keeps the session lock of the plan: `state.py lock` refuses and names the command to run in its place. Do not run `state.py unlock`.

- **A chat the user started** (`/relay`): set the session title, then `baton.py take --title "<title>"`, in place of `state.py lock`.
  - `TAKE`: the shift is yours.
  - `BUSY`: another shift is alive. It prints that shift's title and the link that opens it. Give both to the user and stop. Take it over only if the user's words ask for it (`--force`).
  - `OFF`: this plan has no baton. Work as a normal build chat, with `state.py lock`.
- **A chat the watchdog started** (you were given `TAKE` by `baton.py tick`): set the session title, then `baton.py sign --title "<title>"`.
- **At every cycle**, before you start a slice and before you commit: `baton.py pulse --title "<your title>"`, with the title as it is now (its last part changes with the slice; the date and the time name the chat). It takes the place of running `state.py lock` again. It shows the watchdog that the shift is alive, and it tells you if the baton went to another shift (`LOST`, below).
- `BUSY`, `LOST` and `NO-SHIFT` end with exit code 1, so a chain of commands joined by `&&` stops there. Use that: put `baton.py pulse` in front of the commit, in the same chain.
- If the tick said that the shift before died, look first at what it left: hung commands, `git status --short`, slices still `doing`, handoffs newer than the state.

## What changes in every shift

1. **Wait for nothing from the user.** What truly depends on them (a product decision, a delete, a push) becomes a question (`slices.py ask`) or a step for the user (`--kind user`). Block that slice and take the next one.
2. **Short messages stop nothing.** "Done", "ok", "thanks" mean they saw it. Stop only at "stop": run `baton.py stop --reason "the user said stop"`, bring the slice in progress to a saved state or leave it as it is, and close the shift. Its verdict is then `PASSED-STOPPED`, and no shift starts after it.
3. **Write rarely.** A full message when a slice is saved, when a check fails, when a patch goes back to its helper, and at closing. At a wake-up with nothing new, end the turn with one line or with no text. Every report grows the context and shortens the shift.
4. **Small obstacles are yours.** A hung command, a stale lock file, a leftover process: solve them and write one line in the log. Ask only for what cannot be undone, and for product decisions.
5. **In parallel pace, verification and building run side by side.** When the full check of one handoff starts, start the next helpers in the same message.

A shift started by the watchdog has nobody in front of it:

- Its first answer is one line: the time, the shift number, what it starts. No estimate. This takes the place of "First answer" in `SKILL.md`. A shift the user started gives the usual first answer: the user is there to read it.
- In parallel pace: the app may refuse to open a session from an automated turn. Start helpers as subagents. Try a session once per shift, for a slice with long waits. After the first refusal, do not try again.

## While work is in flight: one timer

Keep exactly one background timer while anything is in flight (a helper, the full check, any background command): `sleep 2700` run in the background, 45 minutes, under the hour that the cache of a session lived in our measurements. Arm it in the same message that starts the work. A chat that works alone, with nothing running in the background, needs no timer.

When it rings, run `baton.py pulse --title "<your title>"` first, before you touch anything. Then look at what runs (the processes, their age against the estimate, their logs), stop and restart what hangs, and arm another timer if work is still in flight. If nothing changed, write no report.

The same holds whenever a chat comes back after a silence (a long command that ended, a computer that slept, the user writing in an old chat): `baton.py pulse` first.

`LOST` from `pulse` or `pass` means the baton is with another shift: this chat was silent for too long and was counted as dead. That shift now works in the same plan, and in solo pace in the same folder. Stop there:

- start nothing, finish nothing, commit nothing, install nothing;
- change nothing in the plan: no `slices.py`, no `state.py close`, no `baton.py pass`;
- add one entry to `LOG.md` with `state.py log`: what this chat has in flight (the slice, the files it changed, the clone, the patch);
- tell the user in one line, with the link that `LOST` printed, and end the chat.

The other shift decides what to do with what is left.

## Closing a shift

Close as in `SKILL.md` (C. closing, steps 1-4): the log entry, `state.py close`, the commit of the plan folder. `state.py close` picks a new chat every time while the baton is on. Then, as the last command of the chat, after that commit:

```
python3 R/scripts/baton.py pass --reason "<context threshold, usage stop, queue empty, or the user said stop>"
```

Every chat that took the baton passes it, also when the baton was stopped in the meantime. A chat that closes without passing counts as a living shift for 25 more minutes, and the next `/relay` is told `BUSY`.

Your last line follows its verdict, so the user has nothing to decide:

| Verdict | Last line | Push notification |
|---|---|---|
| `PASSED` | "The baton is passed: the next shift starts by itself." | none: the user comes once a day |
| `PASSED-NO-WATCHDOG` | "Open a new chat and type /relay." | one, with what was saved and that line |
| `PASSED-STOPPED` | why it stopped, and "Open a new chat and type /relay." | one, with the reason |

If the work itself cannot go on (the check command fails and you cannot repair it): `baton.py pass --reason "..." --stop "<why>"`.

## Seeing the shifts

The user must be able to find the chat that works for them.

- `baton.py status` prints who holds the baton, since when, whether it is alive, and the last shifts. Each one comes with the link that opens it in the Claude desktop app, and with whether it shows on the phone. When the user asks in any chat where the build chat is, run it and give them the link of the shift in progress (the first one). The older links are for when they ask what an earlier shift did.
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

The user stops the baton in words, in any chat ("stop the baton", "pause it until Monday", or "stop" in the chat of a shift), or by hand:

```
python3 R/scripts/baton.py stop --reason "holiday"
python3 R/scripts/baton.py start
```

- `stop` lets the shift in progress finish its work; no new shift starts after it. In another chat than that shift's, tell the user so and give them its link from `baton.py status`: to end it sooner, they open it and say "stop" there.
- The scheduled task stays. Its ticks answer `WAIT`, one short chat every half hour. For a long break the user can pause the task in the app.
- A stop made by the user or by a shift is lifted only by `baton.py start`, when the user asks for unattended work again. Until then a `/relay` works as one shift and nothing starts after it. A stop made by a guard is also lifted by a `/relay` typed by the user.
