# v0.7.0 on the tuning set, vexproof @ `9a9cb5d` (31 December 2026)

The results file for the `v0.7.0` release. `9a9cb5d` is the last commit before the release commit, which only bumps the
version and updates documents.

The six projects were scanned again twice, both for $0: once without a model, and once with recorded model answers
(Haiku 5.5 for picks, Sonnet 5.5 for path review, both at high effort, no investigations).

## Result

| Measure | v1.0.0-rc.2 | v0.7.0 | v0.7.0, no model |
| --- | --- | --- | --- |
| Alerts | 776 | 776 | 776 |
| Clears, groups | 35, 23 | 34, 22 | 34, 22 (the same ones) |
| Clears contradicted by a production-shaped run | 0 | 0 | 0 |
| Clears on an advisory labelled reachable | 0 | 0 | 0 |
| Advisories labelled reachable that no alert raised | 0 | 0 | 0 |
| Reported reachable, labelled reachable | 140 | 140 | needs a model |
| False alarms | 47 | 47 | needs a model |
| Open, labelled reachable (with a verified pick) | 100 (26) | 100 (26) | needs a model |
| Approximate 95% upper bound per group | 12.2% | 12.7% | 12.7% |
| Approximate 95% upper bound per clear | 8.2% | 8.4% | 8.4% |
| "Never loaded" claims on open alerts, groups, wrong | 29, 13, 0 (20.6%) | 29, 13, 0 (20.6%) | 29, 13, 0 (20.6%) |

**One verdict changed:** GHSA-jfmj-5v4g-7637 in `zipp` 1.2.0 on djangogirls was cleared and is now open. The clear said that
only test code imports `zipp`, while vexproof's module view says that `importlib_metadata`, which imports it, can load. No run
contradicted the clear; it is given up because vexproof disagreed with itself
([ADR 0032](../../docs/adr/0032-code-that-vexproof-did-not-follow.md)). The other 775 verdicts are the same as in
`v1.0.0-rc.2`.

**These are tuning figures:** rules were written against these projects, and they do not predict how vexproof does on
yours. On projects it had never seen, `v1.0.0-rc.1` had 4 of 7 checked clears wrong, and `v1.0.0-rc.2` had 3 of 16
([docs/benchmark.md](../../docs/benchmark.md#held-out-results)). `v0.7.0` has not been measured on such projects.

## What this does not show

In the scan with recorded answers, 7 model calls had no recording (6 in babybuddy, 1 in netbox), so those alerts stay
open. A live scan would ask.

## Run it again

Without a model, as [docs/benchmark.md](../../docs/benchmark.md) describes, with the dataset version named there. Use a new
folder for the scans, or add `--rescan`: saved scans are reused.

```bash
uv run vexproof bench ../py-reachability-bench --no-model --scans .vexproof-cache/tuning-0.7.0
```
