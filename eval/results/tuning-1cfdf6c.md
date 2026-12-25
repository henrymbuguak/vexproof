# v0.4.0 on the tuning set, vexproof @ `1cfdf6c` (25 December 2026)

The results file for the `v0.4.0` release. Phase 3 changed how clears are approved and exported and
how vexproof is driven, not how a verdict is reached, so the question here is whether every verdict
stayed the same. It did.

`1cfdf6c` is the last code change before the release commit, which only bumps the version and
updates documents. The live test of the new route is in `phase3-live-jazzband-953067d.md`.

The figures are a replay: all 2,147 model calls were answered from Phase 2's recordings, so it cost
$0. The models, settings, dataset checkout and OSV snapshot are those of `tuning-1f34257.md`.

```bash
git checkout v0.4.0
VEXPROOF_MODEL_API=anthropic VEXPROOF_MODEL=claude-haiku-5-5 VEXPROOF_MODEL_EFFORT=high \
  VEXPROOF_TRACE_MODEL=claude-sonnet-5-5 VEXPROOF_TRACE_EFFORT=high \
  VEXPROOF_MODEL_MODE=replay VEXPROOF_MODEL_MAX_TOKENS=4000000 \
  uv run vexproof bench ../py-reachability-bench --model --scans .vexproof-cache/bench-v0.4.0
```

The recordings are not in the repository, so without them this needs a live run.

## Result

| Measure | v0.3.0 | v0.4.0 |
| --- | --- | --- |
| Alerts | 776 | 776 |
| Clears, groups | 35, 23 | 35, 23 |
| Clears contradicted by a production-shaped run | 0 | 0 |
| Clears on an advisory labelled reachable | 0 | 0 |
| Clears on package versions no run installed, not in the bounds | 11 | 11 |
| Advisories labelled reachable that no alert raised | 0 | 0 |
| Reported reachable, labelled reachable | 138 | 138 |
| False alarms | 47 | 47 |
| Open, labelled reachable (with a verified pick) | 102 (28) | 102 (28) |
| Approximate 95% upper bound per group (headline) | 12.2% | 12.2% |
| Approximate 95% upper bound per clear | 8.2% | 8.2% |

These are tuning figures: rules were written against these projects. The held-out figure comes with
a later release.

## Compared alert by alert

The saved scans of both releases were compared field by field. All 776 verdicts, call paths and
review outcomes are the same. What differs:

- **EPSS scores and percentiles**, which are looked up on the day of the scan.
- **Five notes** on reachable alerts (two on djangogirls, three on healthchecks). Four list the
  same reasons in a different order. The fifth names a different one of several Django views that
  share a handler. Both came from Python sets, whose order changes from run to run, in code that
  `v0.3.0` already had. The hops and the verdicts are the same.

*Corrected on 25 December 2026:* this file first said that the five notes quoted a different
earlier review and that the cause was not traced. The order is fixed after `v0.4.0`.
