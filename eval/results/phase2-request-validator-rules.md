# Phase 2: three wiring rules from the picked misses, tuning set (23 December 2026)

A tuning run on the six tuning projects after three rules, each aimed at a group of the 48
picked misses left by the 20 December run (`phase2-wiring-rules-tuning.md`):

- #86, `django_server_entry`, plus classes held in class attributes: a project module that calls
  `get_wsgi_application()` hands the server `WSGIHandler`, whose `__call__` builds the request
  through `self.request_class(...)` (`request_class = WSGIRequest`). Aimed at `uri_to_iri` (3).
- #87, `django_field_validators`: `Field.run_validators` calls each `default_validators` entry as
  `v(value)`, for the field classes the project builds. The edge holds only when `self` there is
  that field. Aimed at the validator misses (5).
- #88, `django_request`, plus property getters: a project served by that handler passes each
  view it defines a `WSGIRequest`, so `request.POST` runs `WSGIRequest._get_post`
  (`POST = property(_get_post, _set_post)`). Aimed at netbox's MultiPartParser misses (2).

`develop` at `8470ccd`, trace_path.v6, the same snapshot, models and setup as 20 December.
The run was in `cache` mode: every answer already recorded was replayed. A $0 replay first
found 42 path reviews whose request the rules had changed. Only those went live.

## Result

All six projects, against 20 December:

| | 20 Dec | 23 Dec |
|---|---|---|
| clears / groups, contradicted | 35 / 23, 0 | 35 / 23, 0 |
| reachable verdicts labelled reachable | 118 | 127 (10 findings gained, 0 lost) |
| false alarms | 45 | 45 (the same list) |
| open alerts labelled reachable | 122 | 113 |
| picked misses | 48 | 39 |
| live model calls | every path review | 125 path-review turns |
| cost | $8.05 | $0.74 |

Per project, confirmed reachable / false alarms: shop 15/2 = 15/2; justdjango 20/9 = 20/9;
healthchecks 13/6 to 15/6; babybuddy 22/9 to 24/9; djangogirls 20/6 = 20/6; netbox 19/13 to
22/13.

## What each rule gained

| rule | findings | how |
|---|---|---|
| #86 server entry | GHSA-7h4p (`repercent_broken_unicode`) on babybuddy, healthchecks, netbox | all hops certain |
| #88 request | GHSA-2hrw, GHSA-6cw3 (`MultiPartParser.parse`) on netbox | all hops certain |
| #87 validators | GHSA-jh3w (`EmailValidator`) on babybuddy, healthchecks, netbox; GHSA-p99v (`validate_ipv4_address`) on babybuddy, healthchecks | model-reviewed hops |

The five certain gains need no model; the $0 replays before each PR already showed them. The
validator gains needed the live reviews. On healthchecks the reviewer accepted
`LowercaseEmailField` (a subclass of `forms.EmailField`) → `Field.clean` → `run_validators` →
`EmailValidator.__call__`. On netbox the first path went through `DynamicModelChoiceField`. The
reviewer rejected it, because that field has no `EmailValidator`, and found another one. The
index's shortest path does not apply the rule's `self` check, so a wrong first candidate like
this can occur. Here it cost turns, not a verdict.

On babybuddy and healthchecks the MultiPartParser findings were already reachable. Their paths
now have every hop certain, where before they had hops the model reviewed.

## Acceptance

The picked misses fell from 48 to 39. The acceptance target, half of the 56 picked misses of 18 December (28 or fewer), is not met.
What remains among the 39, from the analysis of the 48:

- Pillow plugins: 13;
- template filters: 11. Several can't be fixed: `dictsort` and `truncate_html` are used in no
  project template, and library templates are not in the source trees;
- file storage: 6;
- gunicorn entry: 2;
- budget stops and judgment calls: the rest.

## Cost

Taken from the usage block of each scan, which counts prompt-cache tokens; the recordings
themselves do not, and alone would have said $0.32.

| project | live calls | cost |
|---|---|---|
| babybuddy | 80 | $0.449 |
| djangogirls | 11 | $0.106 |
| justdjango | 16 | $0.087 |
| netbox | 10 | $0.060 |
| healthchecks | 7 | $0.022 |
| shop | 1 | $0.012 |
| total | 125 | $0.74 |

Measuring a batch of rules with a $0 replay, then a `cache`-mode run of only the changed
reviews, cost a tenth of a full live run.
