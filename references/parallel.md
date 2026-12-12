# Parallel pace: one conductor, several helpers

Use it only when the user chose it (large usage limit). This chat is the conductor: it reads, picks, verifies and commits. Helpers write the code. It stays small. The user watches the usage: you do not stop for it, do not check it and do not report it.

Switch an existing plan:

```
state.py config pace parallel
state.py config max_workers 4
state.py config usage_stop null
state.py config context_close 250000
```

## How many

Up to 4 helpers: at most 3 writing code, each on different files, and the 4th place for a cheaper verifier (mutations on a handoff) or for preparation (briefs from the user's reports, no code). Two clean workers beat three that step on each other: never start two on the same file to fill a place. More helpers cost more tokens per delivered slice, because each pays its own startup reading. On the machine this was measured on, five or six helpers building at once made every build four to five times slower.

## No stops

Do not stop to ask the user something. Questions and provisional decisions pile up on disk, and the user takes them with `/relay questions`, in another chat. A product question asked here: answer in two lines and point there. A bug or a wish given here: point to `/relay report`. Stop only when the queue above the line is empty, when the user says so, or when your context passes `context_close`.

## On battery

Run `state.py power` at the start and before each code worker. On battery, start only preparation (briefs, no code): no code worker, no startup check, no full check. Say it in the first answer: "On battery: only preparation starts; code workers start on mains power." The estimate then covers only the preparation.

## The cycle

1. **State.** `state.py status`. From handoffs newer than the state, read only the header and "Left to do". Read a slice's brief only when you start it. `state.py lock` again (with the baton on, `baton.py pulse --title "<title>"` in its place).
2. **Startup check** (mains power only): the check command. If it fails, the repair is the first slice.
3. **Next slices.** `slices.py next` lists what can start without sharing files, top down, and stops at the line.
   - A slice fits in 40-50 minutes, under 250,000 tokens of context and in 120 turns of its helper. If it does not, split it first.
   - A slice handed off partially at the threshold continues before new slices, with a fresh helper started from its handoff. The old helper is not continued.
   - Keep at least 5 slices ready with briefs. Preparing them is the 4th place's job; do not wait for the user.
   - A slice with no `writes` runs alone, so fill it from the brief (`slices.py update <id> --writes ...`).
   - From the `internal` band take one batch per cycle, in the 4th place.
4. **Start.** For each slice: `slices.py start <id> --model <model>` (it prints the base commit and the decisions that concern the slice), write the brief with both to `plan/<slug>/handoffs/<id>/<id>-brief.md`, make a clone (`git clone <project> ../<project>-agents/<id>`), start the helper.
5. **Verify** each handoff, one at a time, in arrival order: `slices.py deliver <id>`, then the section "Verifying a handoff".
6. **State**, in as few calls as possible, joined by `&&`:
   - apply the verified patch: `git apply --index <patch>`;
   - `usage.py --slice <id>`: note what it flags (over the threshold, cold turns) and split the next slice of that kind smaller, or start it as a session;
   - `slices.py finish <id> --evidence "..." --minutes <measured> --shot <picture>`;
   - `slices.py ask <id> "<milestone>: <question>"` for each open question, with the milestone in front ("General:" if none);
   - leftovers and shortcuts from the handoff: `slices.py add "..." --kind chore --from <id>`, each with its plain name and description;
   - the "Map row" from the handoff goes into `FEATURES.md`, and its "What's new" line into the product's own list if it has one;
   - `archive.py`, then `board.py`: settle its housekeeping. If it shows a crowded file, add a slice that splits that file, by moves only, with `--before <the first slice that writes it>`;
   - `backup.py --mirror` if a mirror is set up (if it fails, say so in one line and go on).
7. **Commit and install.** Commit locally (only if `state.py status` says local commits are agreed), one commit per slice: the code and `plan/<slug>/` together. If the user agreed to installs, a visible feature is installed in the same cycle as its commit, never at the end of a batch. After installing, run `state.py env` and tell the user in one line if what they run is behind the last commit. Tell them in one line what finished and which chats they can archive. Then fill the free place, without waiting for the other helpers.

## Session or subagent

A slice that will wait more than 5 minutes on a single command (a long test run, a queue for the screen) starts as a session in its clone. The others start as subagents.

The reason is the cache. In the setup this was measured on, a subagent kept its cache for 5 minutes and a session for 1 hour. A subagent that waits longer than its cache rewrites its whole context on the next turn. `usage.py` shows your own numbers in the `cache` and `cold` columns.

## Starting a helper

- A session: `cwd` = its clone, fresh context, model and effort set explicitly. A subagent: model set explicitly, never inherited; the slice id in its description (that is how `usage.py --slice` finds it); first command `cd` into the clone.
- The prompt is at most 5 lines: the slice id, the path of the brief, "read the project's CLAUDE.md first, then RULES.md of the plan, then the brief", and the first step (the quick check).
- Never start a helper in a large unrelated workspace: it loads those instructions on every turn. `usage.py` shows it in the `extra` column. Correct the start before the next helper.
- The model follows the slice: the strongest model for new code and algorithms; the middle one for tests, mutations, integrations and docs; the smallest for mechanical reads.

## The brief

One file per slice. It does not copy the rules: it points to `RULES.md` of the plan, which every helper reads once.

It holds: the slice id and title; the feature by its name in `FEATURES.md`, so the helper does not work on a neighbour; the base commit; "done when"; the files it may write and the files it must not touch; the quick check and the test groups to run; the usage command with full paths (`python3 R/scripts/usage.py --slice <id> --short`); the target time; the absolute path of its handoff folder.

A brief for a bug the user reported starts from the user's evidence (their steps, the screenshot, the "Environment" line of the report), put next to the current source, before any hypothesis read from the code.

## Verifying a handoff

1. `verify_patch.py --patch <patch> --base <base> --worker <clone>`: the patch equals the helper's tree, applies on today's HEAD, and the full check passes there. The full check runs once, here. Helpers ran only the suites they touched, so a failure can show up only now: then run only the failed group on each patch verified in the same round, find the slice, and send that patch back.
2. `mutate.py --dir <clone> --test "<tests>" --spec <mutations.json>`: pick a few places in the new code; a survivor means no test looks there.
3. Interface tests that need the screen run one at a time (`slot.py --name screen --slots 1`).
4. If the patch no longer applies or the check fails, send it back to the helper that wrote it (`slices.py start <id>` counts the new attempt).
5. The second time you return the same mistake, stop repeating it in briefs: add a slice that turns it into a check in the check command, with a message that says what to fix, and that cleans up the old occurrences.
6. Before an install that changes what the user runs, walk the user's path yourself: the installed build, their data, the visible window.

## Going back

- Every slice has a rollback point: the commit that `slices.py start` recorded.
- When the user accepts a milestone: `state.py accept "<milestone>" --what "..."`. With local commits agreed it tags the commit. The tag marks "here it worked": a later regression is searched between it and HEAD (`git bisect`).
- Before replacing what the user runs, keep the previous build next to it. Two places overwritten in turn are enough, plus one build per accepted milestone. Going back then takes a minute and needs no rebuild.
