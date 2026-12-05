# relay

A Claude Code skill for building software across many sessions and many days, without burning your usage on lost context.

Each session delivers small, verified slices of the project and passes the baton to the next session through files on disk. Like a relay race: no single runner goes the whole distance, and the baton never drops.

**Keywords:** Claude Code skill, agent skills, multi-session development, context management, usage limits, parallel agents, handoff, backlog triage, mutation testing, long-running projects, SDLC with AI agents.

## Who this is for

- **You have an idea and you do not write code.** You describe what you want in plain words. relay keeps a list of small pieces, builds them one by one, checks each one, and tells you in plain words what is done and what is next.
- **You are a junior developer.** relay is a small, readable software process: a backlog, a definition of ready and of done, reviews, release marks, metrics. Each rule comes with the incident that produced it. See [how relay maps to a classic software process](docs/sdlc.md).
- **You already run long projects with Claude Code**, and your usage disappears into re-reading old conversations.

## Words used on this page

| Word | Meaning |
|---|---|
| session, chat | One conversation with Claude Code. When it ends, Claude remembers nothing from it. Only files stay. |
| context | Everything Claude re-reads before each new answer in a session. The longer the session, the more each answer costs. |
| token | The unit in which text is counted and usage is measured. One token is about three quarters of an English word. |
| usage limit | How much you can use in a time window on your subscription. |
| slice | One small piece of the project, with one visible result. About 40-50 minutes of work. |
| queue | The ordered list of slices that wait to be built. |
| build chat | The session that builds. With helpers, it only picks, checks and saves. |
| helper | Another Claude that builds one slice for the build chat, in its own copy of the project. |
| handoff | The written report a helper leaves on disk: what it did, what is left, what it decided, what it asks. |
| commit | A saved point in the project's history (git). You can always go back to it. |
| patch | A file that holds exactly the changes of one slice. |
| clone | A private copy of the project, where a helper works without disturbing the others. |
| check command | One command that builds the project and runs its tests. |
| milestone | Something you must be able to do with the product. The finish line is made of milestones. |

## Start in five minutes

1. Install the skill, once:

```bash
git clone https://github.com/tudorcreturo/relay.git ~/.claude/skills/relay
```

2. Open Claude Code in your project folder.
3. Type `/relay` and your idea, in everyday words. Example: `/relay Add a portfolio page with projects grouped by category and a full-screen gallery.`
4. Answer at most 3 questions and approve the plan.
5. Next time, open a new chat and type only `/relay`.

Already installed? Update it:

```bash
git -C ~/.claude/skills/relay pull
```

For a single project, copy the whole folder (`SKILL.md`, `scripts/`, `references/`) to `.claude/skills/relay/` inside it.

Requirements: Claude Code, Git, Python 3.9 or newer (standard library only), macOS or Linux (on Windows, use WSL).

## Three commands

| You type | Where | What happens |
|---|---|---|
| `/relay` + an idea | new chat | a new plan: Claude sizes the idea and, if it needs more than one session, splits it into slices |
| `/relay` | new chat | the build chat: resumes where the last session stopped, builds, verifies, closes |
| `/relay questions` | another chat | your decisions: the open questions and provisional choices, numbered, answered in a minute |
| `/relay report` + what you saw | another chat | your bugs and wishes, written down word for word and queued |
| "close the session" | build chat | verify, save, write the resume note, tell you how to continue |

Questions and reports live in their own chats so the build chat stays small.

## The cycle

1. **Cheap resume:** if the last chat closed recently with a small context, go back to it; otherwise start here.
2. **Lock and stale check:** another build chat holds the plan → stop. Git moved since the last close → reconcile first.
3. **Startup check:** your check command, to catch anything left broken.
4. **First answer:** what comes next and a realistic finish time, so you can walk away.
5. **Slices:** one visible result each, a checkable "done when", known files, the right model, 40-50 minutes.
6. **Verify**, record the evidence, queue what was left behind, archive, refresh the board, then commit locally (if you agreed): the code and the plan together.
7. **Close:** log estimated against real minutes. The choice of how to continue is made for you.

Every message from the build chat starts with the time and how long the work in progress still takes, for example `15:02 - ~45 min left: F3 (helper), B2 (check)`. The scripts print that line, so the time is never typed from memory.

## The queue sorts itself

New work arrives all the time: your reports, your decisions, what each slice left behind. Nobody has time to sort it by hand. So every new slice is placed in a band, with a reason you can read:

| Band | What goes there | Example |
|---|---|---|
| `now` | in progress; what breaks your own path; what makes helpers lose runs; your own steps | "You: buy the domain" |
| `bugs` | what is broken in the product you use; lost work comes first | "The editor loses text on save" |
| `planned` | features on the finish line: they belong to a milestone, or you decided them | "Pay by card" |
| `internal` | tests, docs and chores, in batches | "Check that every image has alt text" |
| *the line* | | |
| `later` | everything that can wait until the finish line is reached | "Animate the card hover" |

- **The finish line** is written in the plan: every milestone accepted by you, in your own setup, and no open bug above the line. Nothing below the line starts unless you ask.
- **You stay in control.** Move any slice and it stays where you put it, also when the queue is sorted again:

```bash
python3 ~/.claude/skills/relay/scripts/slices.py move F3 --top
```

- **Plain words.** Each slice carries a short name and a description of what you will see in the product when it is done. `STATE.md` shows them, so you can read the plan without reading code.

## What lives on disk

Inside your project, in `plan/<project>/`:

| File | Holds |
|---|---|
| `state.json` | settings, the queue in bands, durations, questions, your acceptances, the resume note |
| `PLAN.md` | goal, finish line, your decisions, standing agreements |
| `STATE.md` | the human view, generated: slices in plain words, evidence, milestones, alarms, parking lot |
| `LOG.md` | one short entry per session, newest first |
| `RULES.md` | the rules every helper follows, written once |
| `FEATURES.md` | optional feature map: each feature by its name in the interface, where it is, how it is verified |
| `handoffs/<id>/` | brief, handoff, patch and evidence of a slice built by a helper |
| `archive.json` | finished work, not read at startup |
| `.active` | session lock, so two build chats never work on the same plan (ignored by git) |

Keep `plan/` in git. Once you agree to local commits, relay commits it together with each slice, so the queue and the handoffs have the same history as the code. See [`examples/portfolio/`](examples/portfolio/) for a filled-in plan.

## The scripts

They do the bookkeeping that would otherwise cost tokens on every session, and they enforce the rules that are easy to forget. All are in `scripts/`, run with `python3`, and print their usage with `--help`.

| Script | What it does | What it protects you from |
|---|---|---|
| `state.py` | creates a plan, prints a compact status, locks the session, writes the log entry and the resume note, picks "same chat" or "new chat"; records that you accepted a milestone, with the exact commit | reading whole files at startup; two chats on one plan; working on a stale state; "it worked last week, but on which version?" |
| `slices.py` | the queue: add, pick what can start now, start, deliver, finish, estimate from past durations | two workers on the same files; "done" with nothing checked; optimistic estimates |
| `triage.py` | places every new slice in its band and explains each position | a queue that only grows; hours of sorting by hand |
| `questions.py` | collects questions and provisional decisions from handoffs, records your answers in `PLAN.md` | questions buried in reports; product talk inflating the build chat |
| `board.py` | regenerates `STATE.md` and lists alarms: redone, stalled, no evidence, a file that many ready slices wait for, no proof picture, no backup | not noticing that something keeps failing |
| `archive.py` | moves finished work out of `state.json` | a state file that grows until startup is expensive |
| `usage.py` | measures, from Claude Code's own transcripts, what each helper consumed: minutes, turns, largest context, cold-cache turns | helpers that quietly pass 250,000 tokens; estimates built on hope |
| `flow.py` | measures results: time from "reported" to "done", and how many bugs come back after each round of deliveries | going faster while the product gets worse |
| `backup.py` | pushes to a private remote (never forced, with a search for secrets first) and mirrors the plan folder without deleting | two weeks of work in a single copy |
| `verify_patch.py` | checks on clean clones that a helper's patch equals its tree, applies on today's HEAD, and passes your check command | forgotten files; patches that break after others landed |
| `mutate.py` | breaks the new code on purpose and expects the tests to fail | green tests that check nothing |
| `slot.py` | lets at most N builds or test runs happen at once on the machine | parallel helpers starving each other |
| `relaylib.py` | shared code: file locks and atomic writes | half-written or overwritten state |

You can use them by hand too:

```bash
python3 ~/.claude/skills/relay/scripts/triage.py --explain
```

## Two paces

| | `solo` (default) | `parallel` |
|---|---|---|
| For | a 5-hour window or a small weekly limit | a large limit, where speed matters more than tokens per slice |
| Who builds | the chat itself, plus at most one cheaper reviewer | up to 4 helpers (at most 3 writing code, on different files); the chat only picks, verifies, commits |
| Stops | hard stop at 80% of the usage window | when the queue above the line is empty, you say so, or the chat's context passes ~250k tokens |
| Verification | the "done when", plus mutations where tests matter | patch identity, mutations, the full check once on today's HEAD |
| A helper hands off | does not apply | at 120 turns or 250k tokens of context, whichever comes first; a fresh helper continues |

Start a parallel plan with `state.py init <name> --pace parallel`, or ask Claude to switch. The rules for the build chat are in [`references/parallel.md`](references/parallel.md), the rules for helpers in [`references/helper-rules.md`](references/helper-rules.md).

## How relay maps to a classic software process

| Phase | In relay |
|---|---|
| Planning | the plan, the finish line, milestones, estimates learned from measured durations |
| Requirements | `/relay report` (your words, kept as you said them), `/relay questions` (options `a` and `b`, with a recommendation) |
| Design | the brief of each slice, the feature map, the project's own rules |
| Implementation | slices of 40-50 minutes, at most 3 code workers on different files, each in its clone |
| Verification | patch identity, mutations, the full check once per handoff |
| Validation | your acceptance of each milestone, in your own setup, recorded with the exact commit |
| Delivery | commit one at a time, install in the same cycle, a proof picture |
| Maintenance | bugs go to the `bugs` band; a mistake that repeats becomes an automatic check |
| Configuration | the plan in git, a backup remote, a mirror of the handoffs |
| Measurement | `usage.py` (cost), `flow.py` (results), `board.py` (what is stuck) |

The full page, with a dictionary from relay's words to the industry's words, is in [`docs/sdlc.md`](docs/sdlc.md).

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
| Every helper ran the full test chain, twice, about 20 minutes each time, longer than its 5-minute cache | 22 turns that rewrote a whole context, 3.78 million tokens in one day | Helpers run only the suites they touch; the full check runs once per handoff; long waits run as sessions |
| 6 of 16 helpers went past 250,000 tokens of context and nothing showed it | Helpers carried about 91% of that day's usage, unseen | A handoff threshold (120 turns or 250k tokens), measured by `usage.py` |
| The automated checks used fresh sample files; the user's own copies were older | A flow passed 34 of 34 checks and still stopped for the user | Visible work is checked the way the user runs it; every report records the user's environment |
| A standing request was kept only in a memory note | Followed for 15 slices, then dropped for the next 46 | A standing request is written where the executor reads it, and gets a check that shows when it is missing |
| A queue of 165 entries with no finish line; one day 27 entries came in and 12 went out | A queue that could never empty | Bands, a finish line, automatic triage |
| One large file was wanted by 6 ready slices | They could only run one after another | Three or more ready slices on one file: split the file first |
| A decision that was a file move outside the repository, so no helper could take it | It waited 5 days | Work that is not code is done by the build chat, in the cycle it sees it |
| Working on battery | 2 interruptions, 3 partial handoffs, one full check lost | On battery, only preparation starts |
| Code, handoffs and process tools in a single copy, on one laptop | Written down as a risk, then left open for 8 days | `backup.py`, and the alarms "single copy" and "no history" |

Research on software teams (the DORA reports) finds that AI raises delivery speed and instability together. Most rules added since the first version work on stability.

## How usage is actually spent

1. **Every message resends the whole conversation.** In a 600k-token chat, a one-line question costs 600k tokens of reading.
2. **The prompt cache does not live long.** In our measurements a session kept it for about an hour and a subagent for 5 minutes. Come back later and the next message rereads the whole history at full price. `usage.py` shows your own numbers.
3. **`/compact` is not free.** To summarize the conversation, Claude has to read all of it.
4. **Every new session or subagent pays its own startup:** project instructions, memory, tools. Start helpers in the project folder, with the cheapest model that can do the job.

So: small context is cheap, large context is expensive on every single message.

## Choosing the model

| Model | For |
|---|---|
| Opus | new code, algorithms, complex interactions, hard bugs, the initial plan of a large project |
| Sonnet | most of the work: features with a clear spec, tests, reviews, integrations, docs |
| Haiku | mechanical work: checking links, renaming, scanning for missing items |

## Maturity

What has been used, and for how long:

- The `solo` pace is the original skill (November 2026).
- The `parallel` pace has been in daily use on one project since late November 2026.
- Bands, automatic triage, measured usage, proof pictures and the environment check have been in daily use on that project since early December 2026.
- Flow metrics and the backup have been in use there since 5 December 2026.
- Tags at acceptance and "keep the previous build" are decided there and not yet proven in use.

The scripts in this repository are a generalized rewrite of the ones used on that project. They are covered by 66 tests, run on Python 3.9 and 3.14. The tests were checked with `mutate.py`: the code was broken on purpose in 89 places, and every break was caught. `usage.py` was compared with the original on 46 real helpers and gave the same numbers.

The skill was then run end to end by fresh Claude agents (Sonnet) that knew nothing about it, on a small test project: a new idea, a plan, slices built across several chats, a report round and a question round. That trial found a session lock that was never released, two false alarms and a number of unclear sentences. They are fixed in relay 3.1 (see the [changelog](CHANGELOG.md)). The skill has not yet been used on a real project by someone other than its author. Issues are welcome.

```bash
python3 -m unittest discover -s tests
```

`usage.py` reads Claude Code's local transcript files. Their format is not a public interface and can change.

Left out on purpose, because it depends too much on one setup: a web page for reordering the queue. A scheduled dispatcher that started work unattended was tried on the original project and retired after two failed slices in a row.

## Upgrading

- **From relay 2:** update the skill, then run `triage.py` once in each plan. It gives every slice its band. If you had already agreed to local commits, also run `state.py config commits true`. Nothing else changes: an old `state.json` is read as it is.
- **From relay 1:** the slice table moved from `PLAN.md` to `state.json`, and `STATE.md` is generated. Ask Claude to migrate the plan: it runs `state.py init <project>` (which keeps `PLAN.md` and `LOG.md`), adds the open slices, then regenerates `STATE.md` with `board.py --force`.

## relay and Anthropic's long-running harness

relay builds on the pattern in [Effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents): a progress file, one feature per session, a startup check. From [Harness design for long-running apps](https://www.anthropic.com/engineering/harness-design-long-running-apps) it shares the split between planning, building and evaluating, and the "done when" written before the code. It adds the usage limit as a design constraint, estimates learned from past durations, a resume choice made from context size and cache age, a session lock, a stale-state check, patch verification, mutation checks, a self-sorting queue with a finish line, and measurements of cost and of results.

## Tips that are easy to miss

- Keep `CLAUDE.md` short (under ~200 lines); it is loaded on every turn of every session.
- `/usage` shows where your tokens go; `/context` shows what fills the current context.
- Two failed corrections in a row → new chat with a better prompt that includes what you learned.
- `/rewind` (or Esc twice) rolls back conversation and files, so trying the bold option first is cheap.
- For small product details, let Claude decide provisionally and validate by testing, instead of answering a long questionnaire up front.
- Write standing agreements (like "local commits are fine") into `PLAN.md`, so you are not asked every session.
- Say when a milestone works for you. That sentence is recorded with the exact version, and it is what the finish line is measured on.

## Background reading

- Anthropic, [Effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents) and [Harness design for long-running apps](https://www.anthropic.com/engineering/harness-design-long-running-apps)
- Claude Code docs, [Best practices](https://code.claude.com/docs/en/best-practices) and [Manage costs effectively](https://code.claude.com/docs/en/costs)
- DORA, [the software delivery metrics](https://dora.dev/guides/dora-metrics/)

## License

MIT. Made by Tudor Crețu, with Claude Code. Issues and improvements are welcome.
