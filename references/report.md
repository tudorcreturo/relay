# /relay report: bugs and wishes, in a separate chat

The user says what they saw, once, in their own words. This chat writes it down and queues it; the build chat builds it. Do not look for the cause, do not read code, do not start helpers, and leave the session lock alone: a report chat stays short and cheap.

(The name is `report` because `/feedback` is a built-in command that sends text to Anthropic.)

## Start

1. Title: `report MM/DD HH:MM`.
2. If the user typed nothing after `report`, ask one thing: "Tell me what you saw."
3. Note what they tested, in one line: `python3 R/scripts/state.py env`. It prints the last commit and, if the plan has an `env_check`, what the user actually runs (the installed build, their data). The product the user tested can be older than the last commit, and a bug can come from their own files, which the code does not show.

## The round

A new file, `plan/<slug>/handoffs/reports/R<n>.md` (`<n>` = highest existing plus 1), titled `# R<n>: report MM/DD HH:MM`:

1. **"What the user said"**, word for word, with their numbering. No summarizing, no polishing.
2. **"Environment"**: the line from step 3 above, as it is.
3. Screenshots copied next to it as `R<n>-<k>.png` and linked.
4. The points, one per line, id `R<n>.<k>`, typed:
   - `bug`: something that worked or should work. Steps, what they saw, what they expected, as far as their words show it.
   - `feature`: something to add or change.
   - `idea`: worth remembering, no work now.
   - `question`: it needs the user's decision before any work. It stays out of the queue (step 6).
5. If a bug misses its steps, ask once, all gaps in one numbered message. If the user does not know, write "unspecified"; the helper will reproduce it.
6. Do not decide how to solve it. If a point needs a product choice, save it: `python3 R/scripts/questions.py --ask "R<n>.<k>: ..."`. If the user asks what you think, say that `/relay questions` brings the point back with a recommendation.

## Queue

For each `bug` and `feature` (ideas and questions stay in the file):

```
python3 R/scripts/slices.py add "<plain title>" --id R<n>.<k> --kind bug|feature --brief <path of R<n>.md> \
    --name "<at most 60 characters>" --description "<at most 400 characters>" [--milestone "<milestone>"]
```

- The name and the description are for someone who does not read code: what they will see in the product when it is done, in everyday words. Write them from what the user said, without reading code.
- For a bug where the user lost work, add `--tags loss`. For a bug that must be reproduced before anything else, `--tags repro`.
- Give `--milestone` when the point clearly belongs to one. `python3 R/scripts/state.py status` lists their names.
- The script puts each point in its band and answers where. Tell the user, one line per point. Do not move anything yourself: the order is the script's and the user's.
- If the script answers AMBIGUOUS, settle it now: `python3 R/scripts/triage.py --decide <id> --band <band> --reason "..."`. That is a placement with a written reason, and the user can still move the slice.
- Do not set `--writes`: the build chat fills it when it prepares the slice.

## Close

List the points with id, type and band, one line each, then: "They are queued; the next /relay cycle picks them up. You can archive this chat." Every message carries the local time (`date "+%H:%M"`).
