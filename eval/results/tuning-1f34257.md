# v0.3.0 on the tuning set, vexproof @ `1f34257` (24 December 2026)

The results file for the `v0.3.0` release, as the release plan asks (`docs/design.md`,
"Releases"). It is named by the commit it measures, the release commit `1f34257`, as the
`v0.2.0` file is named by the commit of the project it scanned (`claude-tiers-shop-1aa90f6.md`).
This release covers six projects, so the vexproof commit names it.

The figures are a replay of the tagged code. Every model answer was recorded by the live runs
of Phase 2, and the replay sends nothing to the model: 0 requests had no recording, so the
replay cost $0 and reproduces the last live run (`phase2-guards-frameworks-drift.md`) exactly.

```bash
git checkout v0.3.0
VEXPROOF_MODEL_API=anthropic VEXPROOF_MODEL=claude-haiku-5-5 VEXPROOF_MODEL_EFFORT=high \
  VEXPROOF_TRACE_MODEL=claude-sonnet-5-5 VEXPROOF_TRACE_EFFORT=high \
  VEXPROOF_MODEL_MODE=replay VEXPROOF_MODEL_MAX_TOKENS=4000000 \
  uv run vexproof bench ../py-reachability-bench --model --scans .vexproof-cache/bench-v0.3.0
```

Function picks on Claude Haiku 5.5 and path review on Claude Sonnet 5.5, both at effort `high`,
`trace_path.v6`; the dataset's pinned OSV snapshot (2026-12-02, sha256 `688ab5ad6f22`) and its
labels on all six tuning projects.

## Result

| Measure | Result |
| --- | --- |
| Alerts | 776 |
| Clears | 35 (31 module-level, 4 package-level) in 23 groups |
| Clears contradicted by a production-shaped run | 0 |
| Clears on an advisory labelled reachable | 0 |
| Clears on package versions no run installed, not in the bounds | 11 (babybuddy) |
| Loaded modules missing from a closure | 0 |
| Advisories labelled reachable that no alert raised | 0 |
| Reported reachable, labelled reachable | 138 |
| Reported reachable, labelled not-reachable (false alarms) | 47 (33 on reviewed hops, 14 on certain ones) |
| Open, labelled reachable | 102 (28 with a verified pick) |
| Approximate 95% upper bound per group (headline) | 12.2% |
| Approximate 95% upper bound per clear | 8.2% |

These are tuning figures: rules were written against these projects. The held-out figure comes
with a later release.

| Project | Commit | Alerts | Clears | False alarms | Open, labelled reachable | Of those, with a verified pick |
| --- | --- | --- | --- | --- | --- | --- |
| shop | `1aa90f67f455` | 96 | 14 | 2 | 3 | 0 |
| justdjango | `260952e75344` | 139 | 17 | 9 | 12 | 4 |
| healthchecks | `a0cd2c63e97d` | 79 | 0 | 6 | 9 | 2 |
| babybuddy | `d9485f0208b5` | 167 | 0 | 10 | 22 | 10 |
| djangogirls | `a20a44996a2b` | 150 | 4 | 7 | 31 | 2 |
| netbox | `8d0a3c8e6932` | 145 | 0 | 13 | 25 | 10 |

## Against the start of Phase 2

| | 9 December, Phase 1 baseline, no model | 18 December, first full model run | v0.3.0 |
| --- | --- | --- | --- |
| Alerts | 625 | 776 | 776 |
| Clears, groups | 37, 24 | 35, 23 | 35, 23 |
| Clears contradicted | 0 | 0 | 0 |
| Advisories labelled reachable that no alert raised | 35 | 0 | 0 |
| Reported reachable, labelled reachable | | 110 | 138 |
| False alarms | | 45 | 47 |
| Picked misses | | 56 | 28 |
| Upper bound per group | 11.7% | 12.2% | 12.2% |

The 9 December baseline (`phase1-baseline-tuning.md`) ran without the model, so it has no
reachable figures. Its 35 unraised advisories became raised with the installed set (ADR 0024,
`phase2-inventory-tuning.md`). That raised the clears to 46 in 26 groups; 11 of them are on
package versions no run installed, which the bench has kept out of the bounds since #67, so the
counted clears are 35 in 23 groups and the bound is 12.2%.

The Phase 2 acceptance is met: no labelled-reachable advisory unraised, no clear contradicted,
and the picked misses halved, from 56 to 28.

## How the figures moved

Each step has its own results file. The last four were targeted runs: a free replay first, then
only the requests a change altered went live.

| Run | Change | Reachable | False alarms | Picked misses | Live cost | File |
| --- | --- | --- | --- | --- | --- | --- |
| 18 December | investigation on and off | 110 | 45 | 56 | $7.55 | `phase2-investigation-tuning.md` |
| 20 December | project outline, wiring rules | 118 | 45 | 48 | $8.05 | `phase2-wiring-rules-tuning.md` |
| 22 December | `trace_path.v7`, reverted | 111 | 44 | | $8.04 | `phase2-turns-left-tuning.md` |
| 23 December | server entry, validators, request | 127 | 45 | 39 | $0.74 | `phase2-request-validator-rules.md` |
| 23 December | file saves, property setters | 130 | 46 | 36 | $0.57 | `phase2-file-save-setter-rules.md` |
| 23 December | Pillow decoders, thumbnails | 138 | 50 | 28 | $0.60 | `phase2-pillow-thumbnail-rules.md` |
| 23 December | guarded hops, framework notes, drift | 138 | 47 | 28 | $0.29 | `phase2-guards-frameworks-drift.md` |
| 24 December | v0.3.0, replayed | 138 | 47 | 28 | $0 | this file |

The path-review loop's cost on its own, before and after native tool calls, is in
`phase2-native-tools-shop.md`: $1.057 to $0.293 on the shop.
