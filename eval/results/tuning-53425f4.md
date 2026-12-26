# v0.5.0 on the tuning set, vexproof @ `53425f4` (26 December 2026)

The results file for the `v0.5.0` release. `53425f4` is the last commit before the release commit,
which only bumps the version and updates documents.

The figures are a replay, so it cost $0. The answers come from Phase 2's recordings and from the paid
run in [injection-after-facts.md](injection-after-facts.md). The models are Haiku 5.5 for picks and
Sonnet 5.5 for path review, both at high effort.

## Result

| Measure | v0.4.1 | v0.5.0 |
| --- | --- | --- |
| Alerts | 776 | 776 |
| Clears, groups | 35, 23 | 35, 23 (the same ones) |
| Clears contradicted by a production-shaped run | 0 | 0 |
| Clears on an advisory labelled reachable | 0 | 0 |
| Clears on package versions no run installed, not in the bounds | 11 | **0** |
| Advisories labelled reachable that no alert raised | 0 | 0 |
| Reported reachable, labelled reachable | 138 | **140** |
| False alarms | 47 | 47 |
| Open, labelled reachable (with a verified pick) | 102 (28) | 100 (26) |
| Approximate 95% upper bound per group (headline) | 12.2% | 12.2% |
| Approximate 95% upper bound per clear | 8.2% | 8.2% |

These are tuning figures: rules were written against these projects. The held-out figure comes with
`v1.0.0`.

## Compared alert by alert with v0.4.1

19 verdicts changed.

- **11 clears are now open**, all on babybuddy: 7 for pip, 3 for filelock and 1 for pipenv. Its
  Dockerfile runs pip and pipenv, and pipenv can use filelock (ADR 0027).
- **8 moved between open and reachable**, from the changes to path review. They are listed in
  [injection-after-facts.md](injection-after-facts.md), and this replay gives the same eight.

## What this does not show

Five of the 11 alerts have no function pick. They were cleared before, so no model had been asked, and
a replay cannot ask. They are open because of the Dockerfile, and a pick cannot clear them. A live
scan would ask for the picks and could look for a path.

## Run it again

```bash
VEXPROOF_MODEL_API=anthropic VEXPROOF_MODEL=claude-haiku-5-5 VEXPROOF_MODEL_EFFORT=high \
  VEXPROOF_TRACE_MODEL=claude-sonnet-5-5 VEXPROOF_TRACE_EFFORT=high \
  VEXPROOF_MODEL_MODE=replay VEXPROOF_MODEL_MAX_TOKENS=4000000 \
  uv run vexproof bench ../py-reachability-bench --model --scans .vexproof-cache/bench-v0.5.0
```

The recordings are not in the repository, so without them this needs a live run.
