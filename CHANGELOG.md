# Changelog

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
