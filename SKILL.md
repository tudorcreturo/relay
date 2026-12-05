---
name: relay
description: Plan and resume software projects that span many Claude Code sessions (a website, an app) without wasting context or usage limits. Slices run one at a time or with parallel helpers, state lives on disk, small Python scripts keep it and sort the queue. Use when the user types /relay (with or without an idea), /relay questions, /relay report, or asks to "continue the project", "pick up where we left off", "plan this across sessions", "what do you need me to decide", or "close the session".
---

# /relay: multi-session projects in small slices

Goal: every session starts small, delivers verified slices, and closes cleanly. The state lives on disk, inside the project, in `plan/<slug>/`:

| File | Holds | Written by |
|---|---|---|
| `state.json` | settings, the queue of slices in bands, durations, questions, acceptances, resume note | the scripts, never by hand |
| `PLAN.md` | goal, finish line, the user's decisions (dated), standing agreements | you and `questions.py --decide` |
| `STATE.md` | human view in plain words: slices, evidence, milestones, alarms, parking lot | `board.py` (generated) |
| `LOG.md` | one short entry per session, newest first | you |
| `RULES.md` | the rules every helper follows, written once | `state.py init`, then you |
| `FEATURES.md` | the feature map: each visible feature by its name in the interface, where it is, how it is verified | you (helpers only bring the row) |
| `handoffs/<id>/` | brief, handoff, patch and evidence of a slice done by a helper | you and the helpers |
| `archive.json` | finished work, not read at startup | `archive.py` |

## The scripts

`R` below is the base directory of this skill (shown when it loads). Python 3.9+, standard library only, zero tokens: run them instead of reading or editing the files. Each prints its usage with `--help`. With several plans in a project, add `--plan plan/<slug>`. Put several of them in one call, separated by `;`, so bookkeeping never costs a turn of its own.

| Script | Use |
|---|---|
| `python3 R/scripts/state.py` | `init`, `status`, `resume`, `lock`, `unlock`, `close`, `park`, `config`, `accept`, `env`, `power` |
| `python3 R/scripts/slices.py` | `add`, `next`, `start`, `deliver`, `finish`, `set`, `update`, `ask`, `move`, `estimate`, `eta`, `list` |
| `python3 R/scripts/triage.py` | explain the order of the queue, settle ambiguous slices |
| `python3 R/scripts/questions.py` | collect open questions, record answers |
| `python3 R/scripts/board.py` | regenerate `STATE.md`, list alarms and housekeeping |
| `python3 R/scripts/archive.py` | keep `state.json` small |
| `python3 R/scripts/usage.py` | what the helpers consumed, measured from the transcripts |
| `python3 R/scripts/flow.py` | results: time from reported to done, bugs that come back |
| `python3 R/scripts/backup.py` | a second copy: push to a private remote, mirror the plan folder |
| `python3 R/scripts/verify_patch.py` | verify a helper's patch on clean clones |
| `python3 R/scripts/mutate.py` | break the new code on purpose; tests must notice |
| `python3 R/scripts/slot.py -- <cmd>` | at most N heavy builds or test runs at once |

## Pick the mode

| What the user typed | Do |
|---|---|
| `/relay questions` | read `R/references/questions.md` and follow it; no building |
| `/relay report <what they saw>` | read `R/references/report.md` and follow it; no building |
| `/relay <idea>` with no plan for it | A. New idea |
| `/relay`, or "continue the project" | B. Resume |
| "close the session" | C. Close |

Words typed after `/relay` on a resume ("no new helpers", "only the report") take priority over these rules for that session.

**Pace** is a plan setting (`config.pace`):

- `solo` (default, for 5-hour or small usage limits): this chat does the work, one slice at a time, plus at most one cheaper reviewer. Hard stop at `usage_stop` (80%).
- `parallel` (for large limits, only if the user chose it): up to `max_workers` helpers on different files. This chat only picks, verifies and commits. Read `R/references/parallel.md` before starting the first helper.

## Session title

`relay MM/DD HH:MM <slice>`, local time, 24-hour clock (`date "+%m/%d %H:%M"`). Example: `relay 11/23 18:51 F3`. Before a slice is chosen: `... state`; while planning: `... plan portfolio`. Set it at the very start (`/rename`, or the app's session-title tool), then replace only the last part; with several slices in parallel, their ids, at most three. Helpers get the same format with their own slice id. Question rounds are titled `questions MM/DD HH:MM`, reports `report MM/DD HH:MM`.

## First answer: the slice and the estimate

The user usually reads the first answer, walks away, and comes back 20-40 minutes later. So it always says:

- **Where we are:** one line from `state.py status`.
- **Working on:** the slice or slices, by id and in plain words.
- **Estimate:** a realistic range in minutes and the finish time, from `slices.py estimate [--model M]`. Count the whole path to a verified, saved slice. If it looks longer than 50 minutes, split it and estimate only the first part. In parallel pace, lean on what was measured: `usage.py --last 3` shows the minutes of helpers on similar slices; add your own verification, and give the time of the first and of the last handoff saved.
- **Model:** the recommended one, if different from the session's.

The estimate appears **once**. Do not repeat or update it.

## Every message carries the time

Start each message to the user with the line from `slices.py eta`: the local time, then how long the work in progress still takes, with the slice ids (`15:02 - ~45 min left: F3 (helper), B2 (check)`, or `15:02 - nothing in progress`). Decisions you take alone (the slice, the model, what you start, what you leave aside) are written with their time.

## A. New idea

1. Ask at most 3 questions, only the ones that change the result. Decide the rest yourself and mark it "provisional" in `PLAN.md`.
2. Read only the files that matter. For large files, search first, then read the relevant range.
3. Size it. Fits in one session (under ~45 minutes, a few files): say so and just do it, no plan files. Otherwise:
   - `state.py init <slug> --title "..." --check "<command that builds and tests>" --finish-line "<what the user must be able to do, in their own setup>"`
   - if the finish line has stages: `state.py config milestones '["...", "..."]'`
   - one `slices.py add` per slice, with `--writes`, `--done-when`, `--model`, `--needs`, `--milestone`, `--name`, `--description`
   - write the goal and agreements in `PLAN.md`
4. A slice has one visible result, a checkable "done when" (a test or something seen in the browser), the files it touches, the model, and 40-50 minutes of work. Deploying or publishing is always its own, final slice.
5. Run `board.py`. If it says "single copy" or "no history", tell the user in one line and offer `backup.py`. They create the private remote; you never push.
6. Show the plan in at most 15 lines and wait for approval. If planning took a lot of context, recommend starting in a new chat.

A plan from relay 2 (no bands): run `triage.py` once. A plan from relay 1 (slice table in `PLAN.md`, hand-written `STATE.md`, no `state.json`): run `state.py init <slug>` (it keeps `PLAN.md` and `LOG.md`), add the open slices, park the ideas with `state.py park`, then `board.py --force`.

## B. Resume

1. `state.py resume`. Exit code 10: tell the user to go back to that chat (its history is still cached) and stop.
2. Set the session title, then `state.py lock --owner "<title>"`. If another session holds the lock, tell the user and stop, unless they say it is safe. Run `lock` again at every cycle, so it does not expire.
3. Read only the output of `state.py status`, the last 2 entries of `LOG.md` and `git log --oneline -5`. Nothing else in full.
4. If status says `STALE` or `DIRTY`, work happened outside relay: say so in one line and fix the state before starting a slice.
5. Startup check: run the check command (or load the site locally). If it fails, fixing it is the first slice.
6. `slices.py next`, then give the first answer. A slice without a brief or a "done when" gets one first (`slices.py update`).
7. Mark a rollback point: a commit or a tag `relay/<id>-start` (only if commits are agreed).
8. `slices.py start <id>`. Work on that slice only. If it turns out bigger, split it and finish the first part. Ideas that surface mid-slice: `state.py park "..."`. Questions that do not block: `slices.py ask <id> "..."`, decide provisionally and keep going.
9. Two failed attempts at the same problem: stop. Split it, or `slices.py set <id> blocked --reason "..."`, and take the next one.

## The queue: bands and the line

- `slices.py add` puts every new slice in one of five bands: `now`, `bugs`, `planned`, `internal`, `later`. `triage.py --explain` shows the order and the reason for each place. Take the queue top down. Do not rearrange it: `slices.py move` belongs to the user, and what they moved stays where they put it.
- The line sits above `later`. Nothing below it starts unless the user asks. The finish line is in `PLAN.md`: every milestone accepted by the user in their own setup, and no open bug above the line.
- Every slice gets a plain `--name` (at most 60 characters) and `--description` (at most 400): what the user will see in the product when it is done, with no ids and no code words. `--from <id>` keeps the link to the report point or slice it came from, and its plain words.
- A slice marked AMBIGUOUS is yours to settle in the same cycle: `triage.py --decide <id> --band <band> --reason "..."`.
- Work that is not code in the repository (moving the user's files, installing, cleaning a disk) does not wait in the queue for a helper: do it in the cycle you see it, with the user's agreement where it touches their things, and note it in `LOG.md`.

## C. The cycle after each slice, and closing

After each slice:

1. Verify it against its "done when". Where tests matter, run `mutate.py` on the new code. A visible change is also checked the way the user runs the product (their installed build, their data, the visible window). When the checks pass and it fails for the user, close the difference in environment first (`state.py env`).
2. Commit locally only if `PLAN.md` holds that agreement or the user gives it now; otherwise list what the commit would contain.
3. `slices.py finish <id> --evidence "what was checked and what was seen" [--shot <picture>]`. If the plan keeps a `FEATURES.md`, add the feature's row in the same commit.
4. What the slice left behind (leftovers, shortcuts) goes into the queue: `slices.py add "..." --kind chore --from <id>`.
5. `archive.py`, then `board.py`. Settle the housekeeping it lists; mention new alarms in one line.
6. Continue with the next slice only if there is room (solo: under `usage_stop` and a small context).

Close when: the queue above the line is empty, the user says so, solo pace reaches `usage_stop`, or the context passes `context_close` (parallel pace). There is no need to run to 100%.

1. Leave unfinished slices as they are (`doing`, or `set <id> todo`), with one line in `LOG.md` about where they stand.
2. Add a 3-5 line entry on top of `LOG.md`: slices, `est` and `real` minutes, usage % at start and end if available, decisions you took alone with their time.
3. `state.py close --session "<title>" --next "<one sentence>" --context <tokens in context> [--usage-limit]`. It writes the resume note, releases the lock and prints how to continue. Take the context from a measurement: `usage.py "<MM/DD HH:MM of your title>"` prints it as "now" in its first line.
4. The last line of your message is exactly that choice ("Continue in this chat" or "Open a new chat and type /relay"), so the user has nothing to decide. If it reports open questions, put that line just before it.

## Rules

- Nothing gets published (deploy, upload, send, push) without the user's explicit request in that round.
- Nothing gets deleted without the user's agreement. What must go is moved aside, where it can be found again.
- "Done" means verified by something that actually sees the result.
- A standing request of the user is written, in the same session, where the one who executes it reads (`PLAN.md`, `RULES.md`), and gets a check that shows when it is missing. A note in memory alone gets lost at the next chat.
- When the user says a milestone works: `state.py accept "<milestone>" --what "<what they did>"`, with `--tag` if local commits are agreed.
- Always set a helper's model explicitly: Opus for new code, algorithms and hard bugs; Sonnet for most work, tests and reviews; Haiku for mechanical reads.
- No `/compact` on a large context; open a new chat instead.
- Anything expensive to redo is saved in the project, never only in a temporary folder.
- Long output goes to files; bring only the tail or a summary into the chat.
- The build chat holds no product discussions: send questions to `/relay questions` and bugs or wishes to `/relay report`, each in another chat.
- Write the user's decisions into `PLAN.md` the moment they are made.
