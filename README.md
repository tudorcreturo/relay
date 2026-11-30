# relay

A Claude Code skill for building software across many sessions and many days, without burning your usage on lost context.

Each session delivers small verified slices of the project and passes the baton to the next session through files on disk. Like a relay race: no single runner goes the whole distance, and the baton never drops.

**Keywords:** Claude Code skill, agent skills, multi-session development, context management, usage limits, parallel agents, handoff, mutation testing, long-running projects.

## Three commands

| You type | Where | What happens |
|---|---|---|
| `/relay` + an idea | new chat | a new plan: Claude sizes the idea and, if it needs more than one session, splits it into slices |
| `/relay` | new chat | the build chat: resumes where the last session stopped, builds, verifies, closes |
| `/relay questions` | another chat | your decisions: the open questions and provisional choices, numbered, answered in a minute |
| `/relay report` + what you saw | another chat | your bugs and wishes, written down word for word and queued |
| "close the session" | build chat | verify, save, write the resume note, tell you how to continue |

Example: `/relay Add a portfolio page with projects grouped by category and a full-screen gallery.`

Questions and reports live in their own chats so the build chat stays small.

## Install

```bash
git clone https://github.com/tudorcreturo/relay.git ~/.claude/skills/relay
```

Already installed:

```bash
git -C ~/.claude/skills/relay pull
```

For a single project, copy the whole folder (`SKILL.md`, `scripts/`, `references/`) to `.claude/skills/relay/` inside it.

Requirements: Claude Code, Git, Python 3.9 or newer (standard library only), macOS or Linux (on Windows, use WSL).

## What lives on disk

Inside your project, in `plan/<project>/`:

| File | Holds |
|---|---|
| `state.json` | settings, the queue of slices, durations, questions, the resume note |
| `PLAN.md` | goal, your decisions, standing agreements |
| `STATE.md` | the human view, generated: slices, evidence, alarms, parking lot |
| `LOG.md` | one short entry per session, newest first |
| `handoffs/<id>/` | brief, handoff and patch of a slice built by a helper |
| `archive.json` | finished work, not read at startup |
| `.active` | session lock, so two build chats never work on the same plan (ignored by git) |

See [`examples/portfolio/`](examples/portfolio/) for a filled-in plan.

## The scripts

They do the bookkeeping that would otherwise cost tokens on every session, and they enforce the rules that are easy to forget. All are in `scripts/`, run with `python3`, and print their usage with `--help`.

| Script | What it does | What it protects you from |
|---|---|---|
| `state.py` | creates a plan, prints a compact status, locks the session, writes the resume note and picks "same chat" or "new chat" | reading whole files at startup; two chats on one plan; working on a stale state |
| `slices.py` | the queue: add, pick what can start now, start, deliver, finish, reorder, estimate from past durations | two workers on the same files; "done" with nothing checked; optimistic estimates |
| `questions.py` | collects questions and provisional decisions from handoffs, records your answers in `PLAN.md` | questions buried in reports; product talk inflating the build chat |
| `board.py` | regenerates `STATE.md` with one row per slice and alarms (redone, no handoff, stalled, no evidence) | not noticing that something keeps failing |
| `archive.py` | moves finished work out of `state.json` | a state file that grows until startup is expensive |
| `verify_patch.py` | checks on clean clones that a helper's patch equals its tree, applies on today's HEAD, and passes your check command | forgotten files; patches that break after others landed |
| `mutate.py` | breaks the new code on purpose and expects the tests to fail | green tests that check nothing |
| `slot.py` | lets at most N builds or test runs happen at once on the machine | parallel helpers starving each other |
| `relaylib.py` | shared code: file locks and atomic writes | half-written or overwritten state |

You can use them by hand too:

```bash
python3 ~/.claude/skills/relay/scripts/slices.py list
```

Reorder the queue whenever you like; the build chat takes it top down:

```bash
python3 ~/.claude/skills/relay/scripts/slices.py move F3 --top
```

## The cycle

1. **Cheap resume:** if the last chat closed recently with a small context, go back to it; otherwise start here.
2. **Lock and stale check:** another build chat holds the plan → stop. Git moved since the last close → reconcile first.
3. **Startup check:** your check command, to catch anything left broken.
4. **First answer:** what comes next and a realistic finish time, so you can walk away.
5. **Slices:** one visible result each, a checkable "done when", known files, the right model, 40-50 minutes.
6. **Verify**, commit locally (if you agreed), record the evidence, archive, refresh the board.
7. **Close:** log estimated against real minutes. The choice of how to continue is made for you.

## Two paces

| | `solo` (default) | `parallel` |
|---|---|---|
| For | a 5-hour window or a small weekly limit | a large limit, where speed matters more than tokens per slice |
| Who builds | the chat itself, plus at most one cheaper reviewer | up to 4 helpers (at most 3 writing code, on different files); the chat only picks, verifies, commits |
| Stops | hard stop at 80% of the usage window | when the queue is empty, you say so, or the chat's context passes ~400k tokens |
| Verification | the "done when", plus mutations where tests matter | patch identity, mutations, check on today's HEAD |

Start a parallel plan with `state.py init <name> --pace parallel`, or ask Claude to switch. The rules for helpers are in [`references/parallel.md`](references/parallel.md).

## Why it exists

This came out of building a native macOS CAD app with Claude Code (Swift, Metal, OpenCASCADE, thousands of automated tests), first on a subscription with a 5-hour usage window, later on a larger plan with only a weekly limit. The costly lessons:

| What happened | What it cost | The rule that came out of it |
|---|---|---|
| Sessions left unfinished when the limit hit, resumed after the reset with 600-800k tokens of history | 20-30% of the 5-hour window just to reload context | Hard stop at 80% with a resume note; come back in a new chat |
| `/compact` on a large context | ~12% of the window | Open a new chat instead |
| 7 agents started at once on a small plan | ~45% of the window in 10 minutes, mostly startup reading | One worker on small limits; at most 4 on large ones |
| Tests passing on wrong geometry | A redone slice | "Done" means verified by something that sees the result; mutate the code |
| Product questions answered in the build chat | A context that filled up with discussion | Questions and reports go to their own chats |
| A state file with the whole history | Expensive startup in every session | Archive what is finished |
| Intermediate results only in a temp folder | Lost on reboot | Anything expensive to redo is saved in the project |

## How usage is actually spent

1. **Every message resends the whole conversation.** In a 600k-token chat, a one-line question costs 600k tokens of reading.
2. **The prompt cache lasts about an hour on a subscription.** Come back later and the first message rereads the whole history at full price.
3. **`/compact` is not free.** To summarize the conversation, Claude has to read all of it.
4. **Every new session or subagent pays its own startup:** project instructions, memory, tools. Start helpers in the project folder, with the cheapest model that can do the job.

So: small context is cheap, large context is expensive on every single message.

## Choosing the model

| Model | For |
|---|---|
| Opus | new code, algorithms, complex interactions, hard bugs, the initial plan of a large project |
| Sonnet | most of the work: features with a clear spec, tests, reviews, integrations |
| Haiku | mechanical work: checking links, renaming, scanning for missing items |

## Maturity

- The `solo` pace is the original skill (November 2026).
- The `parallel` pace has been in daily use on one project since late November 2026.
- The scripts are a generalized rewrite of the ones used on that project. They are covered by the tests in `tests/`, and have had less real-world use than the originals. Issues are welcome.

```bash
python3 -m unittest discover -s tests
```

Left out on purpose, because they depend too much on one setup: a web page for reordering the queue, and a scheduled dispatcher that starts work unattended.

## Upgrading from relay 1

The slice table moved from `PLAN.md` to `state.json`, and `STATE.md` is now generated. In an old plan, ask Claude to migrate it: it runs `state.py init <project>` (which keeps `PLAN.md` and `LOG.md`), adds the open slices, then regenerates `STATE.md` with `board.py --force`.

## relay and Anthropic's long-running harness

relay builds on the pattern in [Effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents): a progress file, one feature per session, a startup check. It adds the usage limit as a design constraint, estimates learned from past durations, a resume choice made from context size and cache age, a session lock, a stale-state check, patch verification and mutation checks.

## Tips that are easy to miss

- Keep `CLAUDE.md` short (under ~200 lines); it is loaded on every turn of every session.
- `/usage` shows where your tokens go; `/context` shows what fills the current context.
- Two failed corrections in a row → new chat with a better prompt that includes what you learned.
- `/rewind` (or Esc twice) rolls back conversation and files, so trying the bold option first is cheap.
- For small product details, let Claude decide provisionally and validate by testing, instead of answering a long questionnaire up front.
- Write standing agreements (like "local commits are fine") into `PLAN.md`, so you are not asked every session.

## Background reading

- Anthropic, [Effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents)
- Claude Code docs, [Best practices](https://code.claude.com/docs/en/best-practices) and [Manage costs effectively](https://code.claude.com/docs/en/costs)

## License

MIT. Made by Tudor Crețu, with Claude Code. Issues and improvements are welcome.
