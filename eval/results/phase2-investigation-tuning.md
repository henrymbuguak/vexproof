# Phase 2: investigating targets with no candidate path, tuning set (18 December 2026)

The first benchmark of the loop on targets with no candidate path (#70), run with and without it
on the six tuning projects. `develop` at `082197a`, the dataset's pinned OSV snapshot
(2026-12-02, sha256 `688ab5ad6f22`), picks on Claude Haiku 5.5 and path review on Claude Sonnet
5.5 (#72), both at effort `high`, with the shared prefix cached (#73):

```bash
export VEXPROOF_MODEL_API=anthropic VEXPROOF_MODEL=claude-haiku-5-5 VEXPROOF_MODEL_EFFORT=high \
  VEXPROOF_TRACE_MODEL=claude-sonnet-5-5 VEXPROOF_TRACE_EFFORT=high VEXPROOF_MODEL_MAX_TOKENS=4000000
uv run vexproof bench ../py-reachability-bench --model --scans .vexproof-cache/bench-p2-haiku
VEXPROOF_MODEL_MODE=replay uv run vexproof bench ../py-reachability-bench --model --no-investigate \
  --scans .vexproof-cache/bench-p2-haiku
```

Haiku 5.5 picks were checked first on recordings alone: on shop they leave every clear unchanged,
and on GHSA-9v9v (Pillow WMF), labelled not-reachable, Haiku's pick leaves the alert open where
Sonnet's gave a path of certain hops. The run without the investigation replayed every request
from the first run and cost nothing.

## Result: the investigation changes no verdict

| | With the investigation | Without |
| --- | --- | --- |
| Verdicts that differ | 0 of 776 alerts | |
| Clears | 35 in 23 groups (+11 unobserved), 0 contradicted, 0 labelled reachable | same |
| Reachable advisories no alert raised | 0 | 0 |
| Path-review loops | 361 (255 reviews, 106 investigations) | 255 |
| Model cost (live) | $7.55 | $0 (replayed) |

Every investigation stopped without a path: 96 gave up and 10 reached their budget. None proposed
a typed edge that verified. They cost about $1.90 of the $7.55 (about $0.018 each; a review about
$0.024).

| Project | Cost | Loops: review accepted / gave up / budget | Investigations: gave up / budget |
| --- | --- | --- | --- |
| shop | $0.04 (picks and loops mostly replayed) | 4 / 9 / 0 | 9 / 0 |
| justdjango | $1.17 (picks replayed) | 20 / 19 / 1 | 17 / 5 |
| healthchecks | $0.98 | 18 / 14 / 0 | 15 / 1 |
| babybuddy | $2.41 | 15 / 48 / 10 | 20 / 1 |
| djangogirls | $1.26 | 7 / 31 / 0 | 21 / 2 |
| netbox | $1.69 | 22 / 36 / 1 | 14 / 1 |

## Picked but no path, read against the labels

282 open alerts have a verified pick and no accepted path. The labels split them:

| Label | Alerts |
| --- | --- |
| not-reachable | 195 |
| reachable | 56 |
| unknown | 19 |
| unlabelled | 12 (babybuddy) |

The acceptance line asks to halve this group. Most of it (195) is labelled not-reachable, where
staying open is the right answer; halving the whole group would take false paths. The 56 labelled
reachable are the misses the loop exists to find: django 28, pillow 17, jinja2 4,
djangorestframework 2, gunicorn 2, requests 2, sqlparse 1. Their loops ended as: review gave up
26, review budget 6, investigation gave up 18, investigation budget 6.

## Reachable verdicts labelled not-reachable

The bench's labels table counts, per project, alerts reported reachable that are labelled
not-reachable, but gave no total (#75 adds one). Of 170 alerts made reachable, 45 are labelled
not-reachable. 31 rest on a review that accepted uncertain hops (sqlparse 13, django 13 of them
spread over several projects), and 14 on paths of certain hops (pillow 10, django 4). A false
alarm is the safe direction for a security tool, but it is not free: it is about a quarter of the
reachable verdicts on the tuning set.

## What follows

- The investigation as built adds cost and no verdict on the tuning set.
- The 56 reachable misses, not the whole picked-but-no-path group, measure what the loop has to
  find; 24 of them stopped in a review rather than an investigation.
- Reachable verdicts labelled not-reachable now have a total in the bench (#75), beside false
  clears. It also shows 130 open alerts labelled reachable, 74 of them with no verified pick.
