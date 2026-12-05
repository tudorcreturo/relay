# Rules for helpers

One file for every helper of this plan. Read it after the project's `CLAUDE.md` and before your brief. Where a brief says something else about these points, this file wins. Only the build chat or the user changes it.

## Start

- Work only in your clone, the folder named in your prompt. It already sits on the commit written in your brief. Do not create another clone and do not commit.
- Read, in this order: the project's `CLAUDE.md`, this file, your brief.
- First step: the quick check from your brief (the rules or lint, and a build without tests).
- The brief was written on one commit and nothing in it was run. Line numbers are approximate: find functions by name.

## Reading code

- Read in groups: several searches and file ranges in one call, in place of one command per turn.
- In a large file, find the lines first (`grep -n`), then read that range. Do not read it whole.

## What you run

- Only what your change touches: the quick check, the build without tests, the test groups named in your brief, and the interface test of your own feature if you changed what the user sees.
- Do not run the full check. It runs once, when the build chat verifies your handoff. In the handoff, write what you ran and which other suites your change may touch indirectly.
- Builds, test runs and mutation runs go through `slot.py`, so helpers do not starve the machine.
- Tests that need the visible screen run one at a time, through a named pool (`slot.py --name screen --slots 1`). Take the build slot first and the named pool second, never the other way round.
- If you wait more than 25 minutes for your turn at a shared resource, hand off and say that the test did not run.
- Long checks run on mains power.

## The handoff threshold

- At 120 turns or 250,000 tokens of context, whichever comes first, stop after the current step and hand off what you have: the patch so far, what is left, the next steps. A fresh helper continues from your handoff. You are not continued.
- The usage command in your brief (`usage.py --slice <id> --short`) tells you where you stand. Put it at the end of a build or test command, after `;`, so it does not cost a turn of its own.

## What you do not do

- No `rm`, not even on your own work files. What you created by mistake stays where it is, or moves to your evidence folder, and you name it in the handoff.
- No command left running in the background, no waiting loops, no questions to the user along the way.
- Do not touch the files of another slice. One overlap is allowed between parallel slices: a single new row in a shared registry (a list of tests, of routes, of commands), in its alphabetical place.
- If a test that belongs to another slice fails, name it in the handoff. Do not fix it.
- Do not write in `FEATURES.md`: you bring the row, the build chat adds it.
- Do not push, publish, deploy or install anything.
- Temporary files stay in your own subfolder.

## Evidence

- For a visible change: a picture taken by the app or by the test itself, saved in your handoff folder and named in the handoff. The build chat makes the proof picture from it. If your test does not capture the moment, add the capture to the test.
- When a bug cannot be reproduced from the code, reproducing it in the running app is the first task, with a table of what you tried. If half of your time passes and the cause is still unknown, hand off the reproduction (the steps, the state, a stack sample if it hangs) and stop. No fixes on guesses.

## Decisions

- Product decisions: take the most sensible option and write it under "Provisional decisions". If the plan names a reference product, the most sensible option is the one closest to it.
- "Questions for the user" holds only what cannot be answered by trying the product.

## The patch and the handoff

Deliver at the latest 15 minutes after the target time in your brief, with the exact state, finished or not.

1. The patch: `git add -A && git diff --cached --binary <base commit> > <handoff folder>/<id>.patch`
2. In the handoff folder write only `<id>.patch`, `<id>-handoff.md` and your evidence (logs of your runs, pictures).
3. `<id>-handoff.md` has these headings. Write "none" under an empty one.
   - `## Done`: what changed, and the verification with numbers and times
   - `## Left to do`
   - `## For the docs`: only if something visible changed. What it is for, where to find it (tab, menu, shortcut), the steps with one example, every option, the visible errors and what they mean, the known limits. Then two ready lines: "What's new", one sentence in the user's words, with no ids, under 160 characters, in each language the product ships in; and "Help text", one or two sentences for a tooltip.
   - `## Map row`: the feature by its name in the interface, where it is found, and the command or test that verifies it
   - `## Shortcuts left`: file, line, and what should have been done. The next helper copies a shortcut as if it were the pattern.
   - `## Provisional decisions`: what you chose on your own
   - `## Questions for the user`
4. End your last message with: "Done. Please archive this chat; the verdict comes from the main relay chat."
