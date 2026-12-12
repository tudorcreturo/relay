# Changelog

## 2026-12-12 (relay 4.2: the page)
Asking a chat "where are we?" costs tokens every time, and the answer is gone with the chat. On the original project a local page of the queue had been in daily use; it is now part of relay, generalized.
- **`page.py`**: the plan as a page on 127.0.0.1:8197, in plain words. The baton and who works now; three counters for the user (questions, provisional decisions, their own steps); the queue in pick order, in bands, with the finish line and why each slice waits; what was done, day by day, with its evidence and proof picture; the questions and provisional decisions waiting for the user; one row per day for two weeks (done, redone, bugs reported and fixed, median hours to done, tokens), coloured per column from the worst day to the best. Zero tokens: it asks `slices.py`, `questions.py`, `flow.py`, `baton.py` and `usage.py` instead of repeating their rules.
- **Reordering with the mouse.** Drag a card or use its arrows. A move takes the plan's lock, is written atomically and is logged in `plan/<slug>/moves.log`; "Undo the last move" puts the slice back with its band and its place. Nothing else is written. The page listens on 127.0.0.1 only and refuses a change whose Origin or Host is not its own.
- **Your own look.** `plan/<slug>/page.css` is loaded after the page's styles: colours are variables in `:root`. Updating relay never touches it.
- "show me the plan" is a new row in the mode table of the skill. `slices.py move` now goes through `slices.move()`, which the page shares.
- In solo pace, a slice that only waits for the chat to be free shows as ready; file clashes are not listed, because one slice runs at a time.
- 96 tests on Python 3.9 and 3.14. The page was broken on purpose in 6 places; 5 were caught at once and the sixth led to one more test. Not yet run by fresh agents in a cold-read trial.
- Upgrade: `git -C ~/.claude/skills/relay pull`. Nothing to run.

## 2026-12-10 (relay 4.1, fixes from the cold-read trial of the baton)
The baton was run by fresh Claude agents that knew nothing about it, on a test project: "keep going without me" in a build chat, the watchdog's chat that waits and the one that becomes a shift, "where is the build chat?", a `/relay` typed while a shift was alive, a shift that had lost the baton, "stop it until Monday", the tokens per day. A reader who does not write code went through the README. The handover itself worked end to end. What the trial found:
- **The text of the scheduled task did not reach the user.** The chat pointed to a file and left two paths to fill in. `baton.py start` now prints the task's four settings and its instructions with the paths filled in, and `baton.py task` prints them again.
- **A chat that turned the baton on had no rule for itself.** If it went on building without taking the baton, the next tick started a second chat on the same plan. `baton.py start` now makes the chat that holds the session lock the first shift.
- **The lock step came before the chat could know the baton was on.** `state.py resume` now says `baton: on`, who holds it and what to run next. `state.py lock` refuses while the baton is on. Two chats started in the same minute carry the same title, which fooled the lock; the baton tells chats apart by their session.
- **A refusal did not stop a chain of commands.** `BUSY`, `LOST` and `NO-SHIFT` now end with exit code 1. `BUSY` and `LOST` name the other shift by the title the app shows, with its link.
- **A chat that lost the baton could still close the plan** and overwrite the resume note of the shift that worked. `state.py close` refuses it. The rule for `LOST` now lists what not to touch. `baton.py pulse` comes first when a timer rings, before anything is restarted, and at every cycle, in front of the commit.
- **A stopped baton.** A chat that took it was told to close as a normal chat, stayed in the record as a living shift, and the next `/relay` was told `BUSY` for up to 25 minutes. It now passes the baton like any shift. The tick no longer says that a `/relay` lifts a stop made by the user. "Stop" has a row in the mode table and a rule: `baton.py stop`, then tell the user what still runs.
- **A false STALE** after a chat's own slice commit, or after a shift that died. Only a commit that leaves the plan folder alone counts as work done outside relay.
- **Heavy commands of another project kept a silent shift alive.** Two projects on one computer run scripts with the same names. Only a command started in the project folder or in a helper clone counts now.
- Smaller things: `baton.py pass` prints the last line of the closing message; `baton.py pulse` keeps the shift's title up to date; `slices.py start` says what the session title ends with (both shifts of the trial kept "... state" to the end); `--plan` goes after the subcommand; a variable that holds an option with its value fails in zsh like one that holds a whole command.
- README: turning the baton on and stopping it as steps with no terminal, what the computer needs (on, awake, plugged in, the app open), what you find when you come back.
- The repaired text was run again by fresh agents: the task reached the user word for word, the `/relay` next to a living shift stopped at `BUSY` without touching the lock, and the scheduled shift put `baton.py pulse` in front of its commit.
- 92 tests on Python 3.9 and 3.14.
- Still open: how a shift in solo pace, with nobody watching, knows that it reached the usage stop.
- Upgrade: nothing to run. A scheduled task created for relay 4 keeps working.

## 2026-12-10 (relay 4: the baton)
On the original project, one day had 9 hours out of 24 with nothing running: every build chat ended with "open a new chat and type /relay" and waited for the user. One chat died in silence and nobody noticed for 3 hours and 26 minutes.
- **The baton.** `baton.py`: build chats (shifts) hand over to each other through a file, and a scheduled task (the watchdog, every 30 minutes) starts the next one. A shift's life is read from its transcript, its helpers' transcripts and the heavy commands still running. A shift that is silent for 25 minutes is replaced. Off until the user asks for it (`baton.py start`). Rules and the text of the scheduled task: `references/baton.md`.
- **Guards.** The baton stops by itself, and tells the user once: two long shifts in a row that finished no slice, three in a row that died at startup, more than 16 shifts in a day, an empty queue above the line. On battery it waits.
- **Seeing the shifts.** A shift started by the scheduled task is missing from the app's usual list of sessions and from the phone. `baton.py status` shows who holds the baton and the last shifts, each with the link that opens it in the Claude desktop app and with whether it shows on the phone.
- **Tokens per day.** `usage.py --days N`: millions of tokens per day, counted from the transcripts: all tokens, tokens weighted by API price ratios, and the project's part. Finished days are kept in `plan/<slug>/usage-days.json`, because transcripts get deleted.
- With the baton on, `state.py close` always picks a new chat and leaves the last line to `baton.py pass`; `state.py status` shows `baton: on`; the baton keeps the session lock.
- A page in Romanian for people who do not write code: `docs/pe-scurt.md`.
- 80 tests on Python 3.9 and 3.14. The new code was broken on purpose in 39 places and every break was caught. Not yet run by fresh agents in a cold-read trial.
- Upgrade: nothing to run.

## 2026-12-05 (relay 3.1, fixes from the first cold-read trial)
The skill was run end to end by fresh Claude agents on a test project: a new idea, a plan, slices built in several chats, a report round and a question round. What that trial found:
- **The session lock was never released** when the title of the chat had changed, and the skill itself tells the chat to change the last part of its title. The next build chat was locked out for up to two hours. Chats are now compared by their date and time. (Present since relay 2.)
- **Two false alarms:** DIRTY for a skill installed in the project (`.claude/`), and STALE after a commit that only saved the plan folder.
- **Times typed from memory.** `state.py status`, `board.py` and `state.py close` now print the time line, and `state.py resume` prints the session title, both from the clock.
- `slices.py start` records the commit the slice starts from (the rollback point, skipped by every test agent when it was a manual step) and shows the decisions that concern the slice. `slices.py finish` refuses a slice started less than a minute ago unless `--minutes` is given: one agent had run `start` after the work.
- **Decisions reach the builder.** `questions.py --decide ... --note <id>` attaches a decision to a slice; `state.py status` shows the last decisions and the milestone names; general questions are numbered.
- **Commits.** A `commits` setting, shown in the status. A slice's commit includes `plan/<slug>/`, and the cycle is now state first, commit second. `state.py accept` tags the commit when local commits are agreed.
- `slices.py add --before <id>` for an order the work itself needs. The crowded-file alarm is raised only when there are several workers.
- `state.py config <key>` prints a value; `state.py init --goal`; the reports folder exists from the start.
- Text: the path without a plan, which questions are worth asking, what to do when the user wants the new chat anyway, AMBIGUOUS slices in a report chat, `question` as a report type, `&&` between chained calls.

## 2026-12-05 (relay 3)
- **The queue sorts itself.** Every new slice lands in a band (`now`, `bugs`, `planned`, `internal`, `later`) with a reason; `triage.py` explains the order and settles ambiguous slices. A slice the user moved is never touched again.
- **A finish line.** `--finish-line` and `milestones` in the plan, `state.py accept` to record that the user accepted a milestone (with the exact commit, the user's environment and an optional tag). Nothing below the line starts unless the user asks.
- **Plain words.** Every slice has a `--name` and a `--description` for someone who does not read code; `STATE.md` shows them.
- **Measured usage.** `usage.py` reads Claude Code's transcripts: minutes, turns, largest context, cold-cache turns per helper. Helpers hand off at 120 turns or 250,000 tokens of context. `slices.py eta` gives the line every message starts with.
- **Results.** `flow.py`: time from reported to done, bugs that come back per round of deliveries, two alarms.
- **A second copy.** `backup.py`: push to a private remote (never forced, with a search for secrets), a mirror of the plan folder that never deletes. `board.py` raises "single copy" and "no history".
- **Queue health in `board.py`:** a file that 3 or more ready slices wait for, visible changes without a proof picture, duplicates, slices without a plain description.
- **Parallel pace:** the conductor closes at ~250k tokens of context (was 400k); helpers run only the suites they touch and the full check runs once per handoff; session or subagent chosen by how long a command waits; only preparation starts on battery (`state.py power`); `slot.py --name` for a second pool.
- **One rules file for helpers:** `plan/<slug>/RULES.md`, created from `references/helper-rules.md`. Briefs point to it and no longer copy it. Handoffs gain "Map row" for an optional `FEATURES.md`.
- **Reports** record the user's environment (`state.py env`); bug briefs start from the user's evidence.
- New statuses and kinds: `dropped`; `docs`, `test`, `user`.
- `docs/sdlc.md`: how relay maps to a classic software process, with a dictionary of terms.
- Upgrade: run `triage.py` once in each plan. An old `state.json` is read as it is.

## 2026-11-30 (relay 2)
- Python scripts in `scripts/` keep the state, with tests in `tests/`: `state.py`, `slices.py`, `questions.py`, `board.py`, `archive.py`, `verify_patch.py`, `mutate.py`, `slot.py`.
- **Breaking:** the queue lives in `state.json`; `STATE.md` is generated from it. Migration steps are in `SKILL.md`.
- `parallel` pace for large usage limits: up to 4 helpers, clones, handoffs, verification. `solo` stays the default.
- `/relay questions` and `/relay report`: decisions and bug reports in their own chats.
- Session lock with an owner, stale-state check, estimates from logged durations, a rollback point per slice, a two-failed-attempts rule, a parking lot.
- Details moved to `references/`, loaded only when needed.
- Filled-in example in `examples/portfolio/`.

## 2026-11-23
- First answer states the slice and a realistic estimate, once.
- Session titles: `relay MM/DD HH:MM <slice>`.
- Initial release.
