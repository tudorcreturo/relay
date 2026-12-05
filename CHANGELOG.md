# Changelog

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
