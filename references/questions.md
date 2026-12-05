# /relay questions: the user's decisions, in a separate chat

Everything that needs the user's opinion piles up on disk while the build chat works. This chat goes through it quickly and writes the answers where the helpers read them. No helpers, no code changes, and leave the session lock alone: it belongs to the build chat.

## Start

1. Title: `questions MM/DD HH:MM`.
2. One command collects everything since the last round (first time: 24 hours): `python3 R/scripts/questions.py`. If the user gave a number (`/relay questions 6`), add `--hours 6`.
3. Do not read state files or whole handoffs. Open one only if a question makes no sense on its own, and then only that section.

## The round

The user decides in seconds, so each point fits in one glance:

1. **Questions first**, numbered: the slice id, the question in plain words, options `a` / `b`, your recommendation first with half a line of why. At most 8 per round. Questions that carry a milestone in front ("Checkout: ...") are grouped by milestone, so the user takes them in one pass through the product; the general ones come last.
2. **Then the provisional decisions**, one line each, continuing the numbering. The user confirms them in bulk ("rest ok") or names what changes.
3. The user answers briefly ("1a 2b 4 no, rest ok"). If one answer is unclear, ask once, only about that point.
4. What cannot be decided without trying the product stays open, with the test steps in one line (what to open, what to do, what you should see).
5. Product questions the user brings (an idea, another product, a new direction) are discussed here and recorded the same way.

## Acceptance

When the user says a milestone works ("checkout works on my phone"), record it at once:

`python3 R/scripts/state.py accept "<milestone>" --what "<what they did>"`

The milestone names are in `python3 R/scripts/state.py status`. The script stores the exact commit and the user's environment, and tags the commit when local commits are agreed. The finish line is measured on these records. Say back which milestone you recorded.

## Probes against a reference (only if the product has one)

Some products copy the behaviour of a reference: an older version, a product the user named, a specification that can be run. Then:

1. Questions the reference can answer are not put to the user. Keep them as lines in `plan/<slug>/PROBES.md` (what to measure, state, result).
2. Announce them in the first message, before the questions: "N probes, about M minutes. Open the reference while you answer and say go." With no probes waiting, say nothing.
3. Agreement is per round. Without it, run nothing in the reference.
4. Touch only what the probe created and close it at the end. Change no settings there. Copy no files or images out of the reference into the product.
5. Write each result next to the product's own behaviour, with the difference. Every deviation is a numbered point for the user; after their decision it enters the queue.

The build chat and the helpers never run the reference: what only the reference can tell goes under "Questions for the user".

## Writing the answers, in the same turn

1. For each decision: `python3 R/scripts/questions.py --decide "<decision>" --clear <ids>`. For questions that belonged to no slice: `--clear-general <their numbers>`, or `--clear-general` alone once all are answered. It writes `PLAN.md` and `state.json`.
2. A decision that changes a slice already in the queue: add `--note <id>` to the same command. The slice keeps the decision, and `slices.py start` shows it to whoever builds it. A build chat does not read `PLAN.md` in full.
3. Anything else that needs new code or reverses a provisional decision becomes a slice: `python3 R/scripts/slices.py add "..." --from questions --name "..." --description "..."`. The script places it in its band; tell the user where it landed. If it answers AMBIGUOUS, settle it: `python3 R/scripts/triage.py --decide <id> --band <band> --reason "..."`.
4. `python3 R/scripts/questions.py --mark`, so the next round starts where this one collected.

## Close

Say how many points were decided, how many stayed open and why, then: "You can archive this chat." Every message carries the local time (`date "+%H:%M"`).
