# v0.6.0 on the tuning set, vexproof @ `be56dc6` (30 December 2026)

The results file for the `v0.6.0` release. `be56dc6` is the last commit before the release commit, which only bumps
the version and updates documents.

The six projects were scanned again twice, both for $0: once without a model, and once with recorded model answers
(Haiku 5.5 for picks, Sonnet 5.5 for path review, both at high effort, no investigations).

## Result

| Measure | v1.0.0-rc.1 | v0.6.0 | v0.6.0, no model |
| --- | --- | --- | --- |
| Alerts | 776 | 776 | 776 |
| Clears, groups | 35, 23 | 35, 23 (the same ones) | 35, 23 (the same ones) |
| Clears contradicted by a production-shaped run | 0 | 0 | 0 |
| Clears on an advisory labelled reachable | 0 | 0 | 0 |
| Advisories labelled reachable that no alert raised | 0 | 0 | 0 |
| Reported reachable, labelled reachable | 140 | 140 | needs a model |
| False alarms | 47 | 47 | needs a model |
| Open, labelled reachable (with a verified pick) | 100 (26) | 100 (26) | needs a model |
| Approximate 95% upper bound per group | 12.2% | 12.2% | 12.2% |
| Approximate 95% upper bound per clear | 8.2% | 8.2% | 8.2% |
| "Never loaded" claims on open alerts, groups, wrong | 33, 15, 0 (18.1%) | 29, 13, 0 (20.6%) | 29, 13, 0 (20.6%) |

All 776 verdicts are the same as in `v1.0.0-rc.1`. There are fewer "never loaded" claims because vexproof no longer
makes one about a package that a command may run.

**These are tuning figures:** rules were written against these projects, and they do not predict how vexproof does on
yours. On projects it had never seen, `v1.0.0-rc.1` had 4 of 7 checked clears wrong
([docs/benchmark.md](../../docs/benchmark.md#held-out-results)).

## The held-out projects, scanned again

This is not a held-out result, because the fixes were written after reading the first one. It shows only that the
known causes are gone:

| | v1.0.0-rc.1 | v0.6.0 |
| --- | --- | --- |
| Clears on the four projects that had any | 77 | 68, none of them new |
| Of those, the clears found wrong | 4 | 0 |
| Wrong "never loaded" claims on open alerts, six projects | 33 | 2 |

The other 26 of the 36 projects were not scanned again.

## What this does not show

In the scan with recorded answers, 7 model calls had no recording (6 in babybuddy, 1 in netbox), so those alerts stay
open. A live scan would ask.

## Run it again

Without a model, as [docs/benchmark.md](../../docs/benchmark.md) describes, with the dataset version named there:

```bash
uv run vexproof bench ../py-reachability-bench --no-model --scans .vexproof-cache/tuning-0.6.0
```
