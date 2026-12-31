# v1.0.0-rc.3 on the tuning set, vexproof @ `8ee04fe` (31 December 2026)

The results file for the `v1.0.0-rc.3` release candidate. `8ee04fe` is the release commit of `v0.7.0` and the last commit
before this candidate's, which only bumps the version and updates documents.

The six projects were scanned again twice into empty folders, both for $0: once without a model, and once with recorded
model answers (Haiku 5.5 for picks, Sonnet 5.5 for path review, both at high effort, no investigations).

## Result

| Measure | v0.7.0 | v1.0.0-rc.3 | v1.0.0-rc.3, no model |
| --- | --- | --- | --- |
| Alerts | 776 | 776 | 776 |
| Clears, groups | 34, 22 | 34, 22 (the same ones) | 34, 22 (the same ones) |
| Clears contradicted by a production-shaped run | 0 | 0 | 0 |
| Clears on an advisory labelled reachable | 0 | 0 | 0 |
| Advisories labelled reachable that no alert raised | 0 | 0 | 0 |
| Reported reachable, labelled reachable | 140 | 140 | needs a model |
| False alarms | 47 | 47 | needs a model |
| Open, labelled reachable (with a verified pick) | 100 (26) | 100 (26) | needs a model |
| Approximate 95% upper bound per group | 12.7% | 12.7% | 12.7% |
| Approximate 95% upper bound per clear | 8.4% | 8.4% | 8.4% |
| "Never loaded" claims on open alerts, groups, wrong | 29, 13, 0 (20.6%) | 29, 13, 0 (20.6%) | 29, 13, 0 (20.6%) |

All 776 verdicts and priorities are the same as in `v0.7.0`.

**These are tuning figures:** rules were written against these projects, and they do not predict how vexproof does on
yours. On projects it had never seen, `v1.0.0-rc.1` had 4 of 7 checked clears wrong, and `v1.0.0-rc.2` had 3 of 16
([docs/benchmark.md](../../docs/benchmark.md#held-out-results)). `v1.0.0-rc.3` has not been measured on such projects
yet.

## What this does not show

In the scan with recorded answers, 7 model calls had no recording (6 in babybuddy, 1 in netbox), so those alerts stay
open. A live scan would ask.

## Run it again

Without a model, as [docs/benchmark.md](../../docs/benchmark.md) describes, with the dataset version named there. Use a new
folder for the scans, or add `--rescan`: saved scans are reused.

```bash
uv run vexproof bench ../py-reachability-bench --no-model --scans .vexproof-cache/tuning-1.0.0-rc.3
```
