# Parallel pace: one conductor, several helpers

Use it only when the user chose it (large usage limit). This chat is the conductor: it reads, picks, verifies and commits. Helpers write the code. It stays small.

Switch an existing plan:

```
state.py config pace parallel
state.py config max_workers 4
state.py config usage_stop null
state.py config context_close 400000
```

## How many

Up to 4 helpers: at most 3 writing code, each on different files, and the 4th place for a cheaper verifier or for preparing briefs. Two clean workers beat three that step on each other: never start two on the same file to fill a place. More helpers cost more tokens per delivered slice, because each pays its own startup reading.

## The cycle

1. `state.py status`; from handoffs newer than the state, read only the header and "Left to do". `state.py lock` again.
2. Run the check command. If it fails, the repair is the first slice.
3. `slices.py next` lists what can start without sharing files. Keep at least 5 slices ready with briefs; preparing them is a helper's job. A slice with no `writes` runs alone, so fill it from the brief (`slices.py update <id> --writes ...`).
4. For each slice: write the brief to `plan/<slug>/handoffs/<id>/<id>-brief.md`, make a clone (`git clone <project> ../<project>-agents/<id>`), note its base commit in the brief, `slices.py start <id> --model <model>`, start the helper.
5. When a handoff arrives: `slices.py deliver <id>`, then verify, one at a time, in arrival order.
6. Apply the verified patch (`git apply --index <patch>`), commit locally (only with the user's agreement), `slices.py finish <id> --evidence "..."`, `slices.py ask <id> "..."` for each open question, `archive.py`, `board.py`. Tell the user in one line what finished and what chats they can archive.
7. Fill the free place, without waiting for the other helpers.

## Starting a helper

- A session: `cwd` = its clone, fresh context, model and effort set explicitly. A subagent: model set explicitly, first command `cd` into the clone.
- The prompt is at most 5 lines: the slice id, the path of the brief, "read the project's CLAUDE.md first, then the brief", and the first step (the check command).
- Never start a helper in a large unrelated workspace: it loads those instructions on every turn.
- The first helper of a project runs `/context` and reports what it loaded at startup. An unrelated instruction file there means the start was wrong.
- Wrap builds and mutation runs in `slot.py`, so helpers do not starve the machine.

## The brief

Slice id and title; the base commit; "done when"; files it may write and files it must not touch; the check command; the absolute path of its handoff folder; then, copied as is, the "Handoff" section below.

## Handoff (goes into every brief)

Work only in your clone. Do not ask the user anything: decide on the most sensible option and write it down. Leave no background commands running. When done:

1. `git add -A && git diff --cached --binary <base> > <handoff folder>/<id>.patch`
2. Write `<handoff folder>/<id>-handoff.md` with these headings (write "none" under an empty one):
   - `## Done`: what changed and how you checked it
   - `## Left to do`
   - `## Provisional decisions`: what you chose on your own
   - `## Questions for the user`: only what testing cannot answer
   - `## Shortcuts left`: file, line, what should have been done (the next helper copies shortcuts as if they were the pattern)
   - `## For the docs`: if something visible changed: what it is for, where it is, the steps, known limits
3. End with: "Done. Please archive this chat; the verdict comes from the main relay chat."

## Verifying a handoff

1. `verify_patch.py --patch <patch> --base <base> --worker <clone>`: the patch equals the helper's tree, applies on today's HEAD, and the check passes there.
2. `mutate.py --dir <clone> --test "<tests>" --spec <mutations.json>`: pick a few places in the new code; a survivor means no test looks there.
3. Interface tests that need the screen run one at a time.
4. If the patch no longer applies or the check fails, send it back to the helper that wrote it (`slices.py start <id>` counts the new attempt).
5. The second time you return the same mistake, stop repeating it in briefs: add a slice that turns it into a check in the check command, with a message that says what to fix, and cleans up the old occurrences.
