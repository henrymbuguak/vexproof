# v1.0.0-rc.1 on the tuning set, vexproof @ `a2779b7` (30 December 2026)

The results file for the `v1.0.0-rc.1` release candidate. `a2779b7` is the last commit before the release
commit, which only bumps the version and updates documents.

The six projects were scanned again twice, both for $0: once without a model, and once with recorded
model answers (Haiku 5.5 for picks, Sonnet 5.5 for path review, both at high effort, no investigations).

## Result

| Measure | v0.5.0 | v1.0.0-rc.1 | v1.0.0-rc.1, no model |
| --- | --- | --- | --- |
| Alerts | 776 | 776 | 776 |
| Clears, groups | 35, 23 | 35, 23 (the same ones) | 35, 23 (the same ones) |
| Clears contradicted by a production-shaped run | 0 | 0 | 0 |
| Clears on an advisory labelled reachable | 0 | 0 | 0 |
| Advisories labelled reachable that no alert raised | 0 | 0 | 0 |
| Reported reachable, labelled reachable | 140 | 140 | needs a model |
| False alarms | 47 | 47 | needs a model |
| Open, labelled reachable (with a verified pick) | 100 (26) | 100 (26) | needs a model |
| Approximate 95% upper bound per group (headline) | 12.2% | 12.2% | 12.2% |
| Approximate 95% upper bound per clear | 8.2% | 8.2% | 8.2% |

All 776 verdicts are the same as in `v0.5.0`.

The second figure, for alerts called "never loaded by your code" and still left open (ADR 0028): 33 alerts
in 15 groups, none wrong, an upper bound of 18.1% per group. Together with the clears it is 7.6%.

These are tuning figures: rules were written against these projects. The held-out figure comes with
`v1.0.0`.

## One project with live answers

The release candidate has a much newer `anthropic` package (2.21.0, from 2.4.0), and recorded answers do not
test it. So shop was also scanned with no recorded answers, with the models and settings of the evaluation:
100 calls, none failed, $0.29. The same 14 clears. One alert, GHSA-4558-3h8r-v8xp in Pillow, went from open to
reachable on a path the model reviewed; its label is "unknown". The table above uses the recorded answers.

## What this does not show

In the scan with recorded answers, 7 model calls had no recording (6 in babybuddy, 1 in netbox), so those
alerts stay open. A live scan would ask.

## Run it again

Without a model, as [docs/benchmark.md](../../docs/benchmark.md) describes:

```bash
uv run vexproof bench ../py-reachability-bench --no-model --scans .vexproof-cache/tuning-rc1
```

With a model this needs a live run, because the recordings are not in the repository. It would cost about $6:

```bash
VEXPROOF_MODEL_API=anthropic VEXPROOF_MODEL=claude-haiku-5-5 VEXPROOF_MODEL_EFFORT=high \
  VEXPROOF_TRACE_MODEL=claude-sonnet-5-5 VEXPROOF_TRACE_EFFORT=high VEXPROOF_MODEL_MODE=cache \
  uv run vexproof bench ../py-reachability-bench --model --no-investigate --max-usd 10 \
  --scans .vexproof-cache/tuning-rc1-model
```
