# Agent instructions

This file is a routing table, not a knowledge base.

| Read | When |
|---|---|
| `NORTH_STAR.md` | Before planning any change. It says what we are building, what we are not, and when to stop. |
| `north_star.yaml` | When you need the exact rule the review check applies. |
| `models/*/schema.yml` | Before changing a model: owner, contract, tests and PII tags live here. |

Before opening a pull request, run `python review/check.py --base origin/main` and paste the result.
