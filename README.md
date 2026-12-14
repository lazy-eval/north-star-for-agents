# North star for agents

A small, working example for the post
[Your strategy is a context file now](https://lazyeval.ai/writing/your-strategy-is-a-context-file-now/).

The idea: if agents write most of the changes, the team's strategy has to live where agents read it,
and review has to check changes against it automatically. Otherwise every change lands in one human
review queue, and that queue becomes the bottleneck.

This repo is a sample dbt-style data warehouse with three pieces:

| File | What it is |
| --- | --- |
| `NORTH_STAR.md` | The goal, non-goals, invariants, review rules and stop rules, in prose for people and agents. |
| `north_star.yaml` | The same rules in a form a machine can check. If the two disagree, the YAML wins. |
| `AGENTS.md` (and `CLAUDE.md`, a link to it) | A short routing table that points agents at the two files above. |
| `review/check.py` | The review check. It reads the rules and the change, and gives one verdict. |

## The three verdicts

- **APPROVE**: every rule passes and the change is small. The check can clear it on its own.
- **HUMAN**: nothing is broken, but a person signs it off: finance models, changes to the north star
  itself, large changes, or a fix that touches more than three models (the stop rule).
- **BLOCK**: an invariant or a non-goal is broken. Personal data outside the `restricted` schema,
  a model with no owner, contract or key tests, an experimental model, or a real-time pipeline.
  Fix the change; don't ask for an exception.

The point of the split is that people spend their review time only on HUMAN changes, and the rules
that decide which changes those are come from the strategy, not from whoever happens to review.

## Try it

```bash
pip install pyyaml pytest
pytest -q                                   # 13 scenarios, one change each
python review/check.py --base origin/main   # review your working tree against main
python review/check.py --files models/experimental/x.sql   # no git needed
```

Exit code is 0 for APPROVE and HUMAN, 2 for BLOCK. In CI, `.github/workflows/north-star-review.yml`
runs the tests and the check on every pull request and writes the verdict to the job summary.

## Make it yours

Start with `north_star.yaml`. Write the goal in one sentence, then turn each thing you would say in a
review comment into a rule. Keep `AGENTS.md` short: it should only say where to look.

The check is about 240 lines of Python with one dependency, so it is easy to read and change.
It is a sample, not a product: it reads `schema.yml` files directly and does not run dbt.
