# Phase 2: project outline and wiring rules, tuning set (20 December 2026)

A tuning run on the six tuning projects after two fixes from the analysis of the reachable
misses (`phase2-investigation-tuning.md`):

- #76: the loop's first message names every project package (`project_outline`), not the first
  40 modules in sorted order, which hid babybuddy's `core`;
- #77: two deterministic rules. `django_url_route` routes library class-based views a project
  mounts with `as_view()` or through `include("pkg.urls")` to their handlers, and later `self.`
  hops resolve on the routed view classes only. `django_trans_delegation` takes
  `_trans.<name>()` in `django.utils.translation` to `trans_real.<name>` unless the project sets
  `USE_I18N = False`.

`develop` at `cfe3917`, the dataset's pinned OSV snapshot (2026-12-02, sha256 `688ab5ad6f22`),
and the same setup as the 18 December run: picks on Claude Haiku 5.5, path review on Claude
Sonnet 5.5, both at effort `high`, the investigation on, the shared prefix cached.

```bash
export VEXPROOF_MODEL_API=anthropic VEXPROOF_MODEL=claude-haiku-5-5 VEXPROOF_MODEL_EFFORT=high \
  VEXPROOF_TRACE_MODEL=claude-sonnet-5-5 VEXPROOF_TRACE_EFFORT=high VEXPROOF_MODEL_MAX_TOKENS=4000000
uv run vexproof bench ../py-reachability-bench --model --scans .vexproof-cache/bench-p2-rules
```

Picks replayed from the 18 December recordings. #76 changes every loop's first message, so
every path review ran live.

Before the live run, a replay of all six projects on the recordings checked the rules for new
paths of certain hops. The first version of the route gave one: on djangogirls, GHSA-68w8
(labelled not-reachable) went `TemplateView.get`, routed for `PasswordResetCompleteView`, on to
admindocs' `TemplateDetailView.get_context_data` through `self`. With routes carrying their view
classes, the replay showed no new or lost certain paths, and that version merged.

## Result: eight more reachable verdicts, the same false alarms

| | 18 December | 20 December |
| --- | --- | --- |
| Clears | 35 in 23 groups (+11 unobserved), 0 contradicted, 0 labelled reachable | same |
| Reachable advisories no alert raised | 0 | 0 |
| Reachable verdicts labelled reachable | 110 | **118** |
| Reachable verdicts labelled not-reachable | 45 (31 on reviewed hops) | 45 (31 on reviewed hops) |
| Open alerts labelled reachable | 130 (56 with a verified pick) | **122** (48) |
| Loops | 361: 86 accepted, 253 given up, 22 at budget | 358: 90 accepted, 239 given up, 29 at budget |
| Model cost (live) | $7.55 | $8.05 |

Cost by project: shop $0.41, justdjango $1.11, healthchecks $0.91, babybuddy $2.67, djangogirls
$1.26, netbox $1.68.

## The 32 verdicts that changed

19 alerts gained a reachable verdict, 13 of them labelled reachable:

| Source | Alerts | Labels |
| --- | --- | --- |
| `django_url_route` | djangogirls GHSA-rrqc, GHSA-vfq6 (password reset) | reachable |
| `django_trans_delegation` | GHSA-q2jf on babybuddy and healthchecks | reachable |
| babybuddy reviews after the outline named `core` | 8 (Pillow decode chain, `attr` hops) | reachable |
| Reviews that went the other way | justdjango GHSA-vx6w, GHSA-w889 (Pillow EPS), GHSA-4558; babybuddy GHSA-2m57; netbox GHSA-53qw, GHSA-p64x; djangogirls GHSA-9hjg | 1 reachable, 5 not-reachable, 1 unknown |

13 alerts lost one: 5 labelled reachable, 5 not-reachable, 3 unknown. None of the 32 changes
is a path of certain hops: every one turned on a model review, accepted one day and not the
other. No path through a new rule edge reached an alert labelled not-reachable.

The babybuddy row is attributed to the outline because those reviews now see `core`; a run
with only #77 would be needed to prove it, and is not worth its cost.

## The ten changed verdicts that cost quality

These are the 5 reachable verdicts lost and the 5 new ones labelled not-reachable. Their traces
fall into three groups.

**1. The review ran out of turns (2 alerts).** Netbox GHSA-2hrw and GHSA-6cw3, both
`MultiPartParser.parse` through DRF's `Request.data`. On 18 December the model searched for 11
turns and accepted on its 12th, the last. This time it took one more search and the budget
stopped it with the same candidate path in hand. The model is not told how many turns it has
left, so the outcome turns on one search.

**2. One accepted hop carried into later reviews (3 alerts).** The loop tells the model which
uncertain hops earlier reviews in the scan accepted (`trace_path.v6`, "already judged
plausible"). justdjango GHSA-vx6w and GHSA-w889 (Pillow EPS) and babybuddy GHSA-2m57 (sqlparse)
were each accepted in two turns, `search` then `accept`, citing such a hop. On 18 December the
same targets were given up, in five turns and one turn. Which reviews run first, and what they
accept, now decides these.

**3. The model judged the same hop the other way (5 alerts).** Netbox
`Truncator._truncate_html` (the model now finds only the `*_html` filters pass `html=True`),
`FileInput.value_from_datadict` (it now reads the widget as a select widget), justdjango
`FileSystemStorage._save` (it now finds no file field on the saved model); and netbox GHSA-53qw
and GHSA-p64x the other way, accepted after being given up. These are run-to-run differences in
judgment on the same kind of hop, with no change in the code they read.

## What follows

- Group 1 has a fix that costs nothing in quality: tell the model the turns left, and on its last
  turn ask for `accept` or `give_up` instead of stopping it. The decision stays the model's, on
  the evidence it has gathered. A `budget_exhausted` stop leaves the alert open, so the change
  cannot add a clear.
- Group 2 makes a verdict depend on review order. Showing earlier judgments as context, with a
  reminder that a hop is judged for this path's objects, would keep the cache benefit without
  anchoring. That needs a measured run.
- Group 3 is the variance a single review has. Two independent reviews per path that must agree
  would reduce it, at about twice the review cost. Not proposed until groups 1 and 2 are
  measured.
- Phase 2's acceptance asks that the picked-but-no-path group be halved. The 48 reachable misses
  with a verified pick are the part of it the loop can still close.
