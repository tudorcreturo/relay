# /relay questions: the user's decisions, in a separate chat

Everything that needs the user's opinion piles up on disk while the build chat works. This chat goes through it quickly and writes the answers where the helpers read them. No helpers, no code changes, and leave the session lock alone: it belongs to the build chat.

## Start

1. Title: `questions MM/DD HH:MM`.
2. One command collects everything since the last round (first time: 24 hours): `python3 R/scripts/questions.py`. If the user gave a number (`/relay questions 6`), add `--hours 6`.
3. Do not read state files or whole handoffs. Open one only if a question makes no sense on its own, and then only that section.

## The round

The user decides in seconds, so each point fits in one glance:

1. **Questions first**, numbered: the slice id, the question in plain words, options `a` / `b`, your recommendation first with half a line of why. At most 8 per round.
2. **Then the provisional decisions**, one line each, continuing the numbering. The user confirms them in bulk ("rest ok") or names what changes.
3. The user answers briefly ("1a 2b 4 no, rest ok"). If one answer is unclear, ask once, only about that point.
4. What cannot be decided without trying the product stays open, with the test steps in one line (what to open, what to do, what you should see).
5. Product questions the user brings (an idea, another product, a new direction) are discussed here and recorded the same way.

## Writing the answers, in the same turn

1. For each decision: `python3 R/scripts/questions.py --decide "<decision>" --clear <ids>` (`--clear-general` for questions that belonged to no slice, once they are all answered). It writes `PLAN.md` and `state.json`.
2. Anything that needs new code or reverses a provisional decision becomes a slice: `python3 R/scripts/slices.py add "..." --kind chore`.
3. `python3 R/scripts/questions.py --mark`, so the next round starts where this one collected.

## Close

Say how many points were decided, how many stayed open and why, then: "You can archive this chat."
