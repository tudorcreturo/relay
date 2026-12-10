# How relay maps to a classic software process

For junior developers, and for anyone who wants to know why relay has the rules it has.

relay was built from practice: something went wrong, a rule was added. Later it was compared, phase by phase, with what the software industry calls the SDLC. This page is that comparison. It gives you two things: the industry name for each relay habit, and the gaps the comparison found.

## The short version

- **SDLC** means software development life cycle: the road of a piece of software from idea to retirement. The classic phases are planning, requirements, design, implementation, testing, delivery and maintenance.
- Every phase has a counterpart in relay. relay is strictest on verification.
- In industry words, relay is a plan in stages with exit gates, acceptance scenarios written before the code, a Kanban queue inside, and continuous delivery at the end.
- The gaps were at the edges of the cycle: the process tools had no history and no backup, nothing tied an acceptance to an exact version, there was no way back after an install, and two result metrics were missing. The last section shows what closes each gap.

## The life cycle in one page

1. **The standard.** ISO/IEC/IEEE 12207 describes the processes of a software life cycle in four groups: agreement, organizational, technical management and technical. It does not impose one life cycle model. It keeps two questions apart: verification ("did we build it right?") and validation ("did we build the right thing?").
2. **The models** are ways of walking through the phases:

| Model | The idea | When it fits |
|---|---|---|
| Waterfall | phases in a row, each with its document | stable requirements |
| V | each building phase has its matching test phase | known requirements, strict verification |
| Spiral | each turn starts with a risk analysis | large projects, high risk |
| Iterative, agile | short cycles, working software after each one | requirements that change |
| Kanban | continuous flow, a limit on work in progress | work that arrives irregularly |
| DevOps | building and operating together, continuous delivery | frequent releases |

3. **Measurement.** The DORA research program measures software delivery with five metrics:
   - speed: the time from commit to release, how often you release, how long it takes to recover from a failed release;
   - instability: the share of releases that fail, and the share of releases that are repairs.
   - Its guide names three traps: turning a metric into a target, watching a single metric, comparing different applications.
   - Its 2025 report finds that AI raises delivery speed and still raises instability. AI amplifies what it finds in a team.
4. **Security.** NIST's Secure Software Development Framework (SP 800-218) has four groups of practices: prepare the organization, protect the software, produce well-secured software, respond to vulnerabilities.
5. **The life cycle with agents (2025-2026).**
   - A 2026 Google report, "The new SDLC with vibe coding", says implementation gets compressed, while requirements, architecture and verification stay at human speed. The developer builds the "factory": specifications, agents, gates, feedback loops, guardrails.
   - Anthropic's engineering posts on long-running agents describe state on disk, a feature list, one feature per session, an end-to-end test at startup, and later a separate planner, generator and evaluator with a "done" contract written before the code.
   - Spec-driven development puts the specification in the centre: constitution, specification, clarifications, plan, tasks, implementation.

## Phase by phase

| SDLC phase | What relay has |
|---|---|
| Planning | `PLAN.md` with the goal and the finish line; milestones as exit gates; estimates recalibrated from measured durations; a parking lot for what is out of scope |
| Requirements | `/relay report` keeps the user's words as they said them and turns each point into a slice; `/relay questions` offers options `a` and `b` with a recommendation; a reference product, if there is one, answers questions the user should not have to |
| Design | the brief of each slice ("done when", files it may write); `FEATURES.md` gives every feature one name; the project's own rules and architecture checks |
| Implementation | slices of 40-50 minutes, each with its brief; at most 3 code workers on different files, in separate clones; the model chosen per slice |
| Verification | helpers run the suites they touched; then patch identity, mutations, and the full check once on today's HEAD |
| Validation | the user accepts each milestone in their own setup; `state.py accept` records it with the exact commit |
| Delivery | commits one at a time, by the build chat; a visible feature is installed in the same cycle; a proof picture; a "what's new" line written by the helper while it still has the feature in mind |
| Maintenance | bugs enter the `bugs` band; shortcuts left in the code enter the queue; a mistake that repeats becomes an automatic check; `board.py` watches the health of the queue |
| Configuration | the plan folder in git; `RULES.md` travels with every clone; `backup.py` |
| Measurement | `usage.py` (what helpers cost, tokens per day in millions), `flow.py` (results), `board.py` (what is stuck, what comes in and goes out per day) |
| Operations | the baton (`baton.py`): build chats that hand over by themselves, a watchdog that replaces a chat that died, guards that stop a run that goes wrong, and one command that shows who works now |
| Decisions and knowledge | dated decisions in `PLAN.md`; one entry per session in `LOG.md` |

Seen from above, relay combines four classic models:

- **Stages with gates.** A milestone is passed only when the user can do the thing, start to finish, in their own setup.
- **The right arm of the V, written early.** The acceptance scenarios exist before the code that must pass them.
- **Kanban inside.** A queue taken top down, bands, at most 4 helpers, no sprints.
- **Continuous delivery at the end.** A visible feature is installed in the same cycle as its commit.

## relay and the life cycle with agents

### The factory model

| Component | In relay |
|---|---|
| Specifications and context | milestones with acceptance scenarios, one brief per slice, `RULES.md`, `FEATURES.md` |
| Agents | code workers in clones, a cheaper verifier, a place for preparation |
| Tests and gates | the check command, mutations, patch verification, the user's acceptance |
| Feedback loops | a failed patch goes back to the helper that wrote it; a repeated mistake becomes a check; `/relay report` |
| Guardrails | helpers never delete, never push, leave nothing running, never touch another slice's files |
| Routing by model | the strongest model for new code, the middle one for tests and integrations, the smallest for mechanical reads |
| The last 20% | each slice leaves one to three leftovers; they enter the queue with a link to the slice they came from |

### Anthropic's harness practices

| Practice | In relay |
|---|---|
| A feature list on disk | the queue in `state.json`, `FEATURES.md` |
| A progress file and a fixed startup routine | `state.json`; `state.py status`, then the startup check |
| One feature per session | one slice per helper |
| An end-to-end test, done like a person | visible work is checked the way the user runs the product |
| Planner, generator, evaluator | preparation, code workers, the verifier and the build chat |
| A "done" contract before the code | "done when" in the brief |
| Reset in place of compaction | a new chat in place of `/compact`; a fresh helper started from a handoff |
| The harness gets thinner as models improve | review the rules every month and drop what the model no longer needs |

### Spec-driven development

| Step | In relay |
|---|---|
| Constitution | the project's `CLAUDE.md`, `RULES.md` |
| Specification | the milestones, the report files |
| Clarifications | `/relay questions` |
| Plan | `PLAN.md`, the bands |
| Tasks | the briefs, one per slice |
| Implementation | the code workers |
| Check against the specification | verification of the handoff, acceptance of the milestone |

## Dictionary: relay's words and the industry's words

If you come from a team that uses Scrum, Kanban or DevOps, you already know most of relay under other names.

| In relay | In the industry |
|---|---|
| The finish line | exit criteria, definition of done for the product |
| The cycle after each slice | definition of done for a work item |
| At least 5 slices ready, with `writes`, a "done when" and 40-50 minutes | definition of ready |
| The bands | classes of service (Kanban) |
| At most 4 helpers | work-in-progress (WIP) limit |
| `triage.py` | automatic backlog triage and refinement |
| `/relay report` | intake of defects and requests |
| `/relay questions`, the decisions in `PLAN.md` | decision log, change control |
| The handoff, with its fixed headings | a work product with a checklist |
| "Shortcuts left" | technical debt register |
| `mutate.py` | mutation testing: testing the tests |
| "The patch equals the helper's tree" | build integrity check |
| Checking the way the user runs it | acceptance in an environment identical to the user's (environment parity) |
| `state.py env`, the plan's `env_check` | detection of drift between environments |
| "A repeated mistake becomes a check" | shift left, policy as code |
| Provisional decisions | deferring a decision to the last responsible moment |
| Probes against a reference | test oracle, reference implementation |
| The "why" next to each rule | decision records for the process |
| `usage.py`, `flow.py` | process telemetry, delivery metrics |
| A shift, passing the baton | shift handover, as in operations teams |
| The watchdog, the pulse | watchdog timer, heartbeat, health check |
| The guards of the baton | circuit breaker: stop automatically when something keeps failing |
| `baton.py status`, the link to each shift | observability: you can see what runs without asking |
| `state.py accept --tag` | release tagging, the baseline for a regression search |

## Roles

| Role in a classic team | In relay |
|---|---|
| Product owner, acceptance tester | the user |
| Integrator, release manager | the build chat |
| Developers | the code workers (at most 3) |
| QA | the verifier, the mutations, the full check |
| Analyst | the preparation place (briefs made from reports) |
| Service desk | `/relay report` |
| Keeper of decisions | `/relay questions` |
| Domain expert | the reference product, if the project has one |

## What relay has that the classic process does not cover

- **Context as a project resource.** A handoff threshold of 120 turns or 250,000 tokens, a fresh helper started from a handoff, a session or a subagent chosen by how long the cache lives, `usage.py` to measure all of it.
- **The model chosen per slice.**
- **Verifying the verification.** A helper's green tests are not enough on their own: on the original project a suite passed 602 of 602 with mutated code still alive. Hence the mutations and the patch identity check.
- **Three chats for three concerns** (building, deciding, reporting), so the context of each stays small.
- **Work that continues with nobody there.** A build chat ends when its context is full, and the next one starts by itself. The user's part shrinks to one visit a day: decisions and acceptance.
- **The declared shortcut.** A shortcut left in the code is written in the handoff, because the next helper copies whatever it finds.

## The gaps the comparison found, and what closes them

| Gap | What was missing | What closes it | State |
|---|---|---|---|
| Configuration | The process tools, the queue and the helpers' handoffs had no history and no backup. Everything existed in one copy. | Keep `plan/` in git. `RULES.md` lives in the plan, so it travels with every clone at the right version. `backup.py` pushes to a private remote and mirrors the plan folder. `board.py` raises "no history" and "single copy". | in use |
| Versions | Nothing tied "the user accepted this" to an exact commit. The version shown to the user never changed. | `state.py accept` stores the commit and the user's environment. `--tag` marks it in git. Let your build show its commit, so `env_check` can read it. | acceptance records in use; tags decided |
| The way back | An install replaced the previous build. All protection was before the install. | A rollback point per slice. Keep the previous build next to the new one. | decided, not yet proven |
| Result metrics | Cost and retries were measured. Results were not: how long from report to fix, and how many bugs come back. | `flow.py`, with two alarms: a reported bug open for more than 48 hours, a return rate that rises two rounds in a row. | in use |
| Small things | A risk list written at the start and never revisited. Retired tools still named in the instructions. | Review the rules and the risks every month. | scheduled |

Left out on purpose: security practices, until the product is distributed to others; and code review by reading diffs, because relay chose checks over prose.

The trap named by DORA applies to `flow.py` too: its numbers show where the process is heading. They are not targets for helpers.

## Limits of this page

- ISO/IEC/IEEE 12207 was read from public summaries; the standard itself is paid.
- The DORA figures come from the public guide and the 2025 report.
- The dictionary uses general Scrum, Kanban and DevOps vocabulary, with no single source.
- The states in the last table describe one project in early December 2026.

## Sources

- [ISO/IEC 12207, Wikipedia](https://en.wikipedia.org/wiki/ISO/IEC_12207)
- DORA: [the metrics guide](https://dora.dev/guides/dora-metrics/), [the history of the metrics](https://dora.dev/insights/dora-metrics-history), [the 2025 report announcement](https://cloud.google.com/blog/products/ai-machine-learning/announcing-the-2025-dora-report)
- [NIST Secure Software Development Framework](https://csrc.nist.gov/projects/ssdf)
- Anthropic: [Effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents), [Harness design for long-running apps](https://www.anthropic.com/engineering/harness-design-long-running-apps)
- Spec-driven development: [Martin Fowler's site](https://www.martinfowler.com/articles/exploring-gen-ai/sdd-3-tools.html), [GitHub's Spec Kit](https://github.blog/ai-and-ml/github-copilot/spec-driven-development-with-ai-get-started-with-a-new-open-source-toolkit/)
- Google, "The new SDLC with vibe coding: from ad-hoc prompting to agentic engineering" (2026)
