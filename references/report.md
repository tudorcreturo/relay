# /relay report: bugs and wishes, in a separate chat

The user says what they saw, once, in their own words. This chat writes it down and queues it; the build chat builds it. Do not look for the cause, do not read code, do not start helpers, and leave the session lock alone: a report chat stays short and cheap.

(The name is `report` because `/feedback` is a built-in command that sends text to Anthropic.)

## Start

1. Title: `report MM/DD HH:MM`.
2. If the user typed nothing after `report`, ask one thing: "Tell me what you saw."
3. Note the version they tested: `git rev-parse --short HEAD`.

## The round

A new file, `plan/<slug>/handoffs/reports/R<n>.md` (`<n>` = highest existing plus 1):

1. **"What the user said"**, word for word, with their numbering. No summarizing, no polishing.
2. Screenshots copied next to it as `R<n>-<k>.png` and linked.
3. The points, one per line, id `R<n>.<k>`, typed:
   - `bug`: something that worked or should work. Steps, what they saw, what they expected, as far as their words show it.
   - `feature`: something to add or change.
   - `idea`: worth remembering, no work now.
4. If a bug misses its steps, ask once, all gaps in one numbered message. If the user does not know, write "unspecified"; the helper will reproduce it.
5. Do not decide how to solve it. If a point needs a product choice, save it: `python3 R/scripts/questions.py --ask "R<n>.<k>: ..."`.

## Queue

For each `bug` and `feature` (ideas stay in the file):

```
python3 R/scripts/slices.py add "<plain title>" --id R<n>.<k> --kind bug|feature --brief <path of R<n>.md>
```

Bugs go ahead of waiting features on their own. Do not set `--writes`: the build chat fills it when it prepares the slice.

## Close

List the points with id and type, one line each, then: "They are queued; the next /relay cycle picks them up. You can archive this chat."
