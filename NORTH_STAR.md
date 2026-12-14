# North star: sample orders warehouse

This file is the strategy, written where agents read it. `north_star.yaml` holds the same rules in a form
`review/check.py` can check. If the two ever disagree, the YAML wins and the prose is a bug.

## Goal

A governed, automated warehouse where review keeps pace with development, people steer the roadmap,
and no human in the loop is the bottleneck.

## What trustworthy means

- Every model names the team that owns it.
- Every model enforces its column contract.
- Every model's key column is tested as unique and not null.

## Non-goals this quarter

- No experimental models. Propose them in the roadmap instead.
- No streaming or real-time pipelines.

## Invariants

- Personal data (columns tagged `pii`) lives only in the `restricted` schema.

## Review rules

- The check may approve a change on its own when it passes every rule above and stays small:
  at most 5 files and 200 changed lines.
- A person signs off changes to finance models, and any change to the north star itself.

## Stop rules

- If a fix needs to touch more than 3 models, stop and ask. That is a redesign, not a fix.

## For agents

Read this file before you plan a change. Run `python review/check.py --base origin/main` before you
open a pull request, and include its output. If it says HUMAN or BLOCK, do not try to work around it:
explain the change and wait.
