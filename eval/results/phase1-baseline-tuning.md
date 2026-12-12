# Phase 1 baseline: tuning set (1 December 2026, restated 2, 9 and 12 December)

`vexproof bench` on the six tuning projects of
[py-reachability-bench](https://github.com/henrymbuguak/py-reachability-bench), without the
model, against the dataset's observations (an import sweep and a production-shaped workload per
project, each run in Docker with the network off) and the advisories in its pinned OSV snapshot
(`labels/osv-snapshot.yaml`: OSV's PyPI export of 2 December 2026, 27,143 records, checked by
SHA-256). To reproduce, with the dataset checked out next to this repository:

```bash
uv run vexproof bench ../py-reachability-bench --no-model --rescan --markdown bench.md
```

The snapshot zip is downloaded once and checked against the pin. OSV replaces its export daily,
so after 2 December the pinned zip has to come from the pin's `archive` copy.

## How this differs from the 30 groups quoted on 30 November

The hand count of 30 November gave 46 clears in 30 groups (9.5%), and the first run of
`vexproof bench` reproduced it exactly. But one of those clears was wrong:
**GHSA-w3h3-4rj7-4ph4**, gunicorn request smuggling, cleared for babybuddy as never loaded.
babybuddy's Procfile serves the app with gunicorn, so the vulnerable code handles every
request. Neither the scanner nor the oracle could see it: the scanner followed only the
project's imports, and the workloads drove the app through Django's test client.

Both were fixed. The harness now runs each project's documented server and records every
process; with that, the old clear is contradicted (gunicorn.config, gunicorn.http.errors and
gunicorn.http.message loaded). The scanner now reads deploy commands as entry points
(ADR 0023), so the advisory stays open. gunicorn's own computed imports then block babybuddy's
other 8 clears until a gunicorn rule is reviewed, which takes 9 clears and 6 groups away.

So the November figure was not a clean result: it held one wrong clear. The tuning result
below is 37 clears in 24 groups, none contradicted.

The held-out figure quoted beside it (3 groups from fastapi-realworld, 63.2%) is from the
feasibility pass of 21 November: it was never checked against a run, and predates the
deploy-command rule. Held-out projects are not scanned during development (the dataset's
`HELD-OUT.md`), so it stands as quoted until the release evaluation replaces it.

## Restated 2 December: a pinned OSV snapshot

The 1 December run (`develop` at `862120d`, dataset at `5b892c1`) read advisories from the live
OSV API, which changes daily, so it could not be rerun to the same alerts. `vexproof bench` now
reads the snapshot the dataset pins, the same one its labels use. The clears, groups and bounds
are unchanged. One alert fewer: the live API matches PYSEC-2024-230 (certifi) to justdjango's
certifi 2019.3.9 through the record's git range, while the record's own PyPI range, and the
GitHub advisory it aliases, start at 2021.5.30. The snapshot follows the PyPI range. That alert
was open, so no clear depends on it. babybuddy's workload lines are from the dataset's fixed
clock (its #12). The pin is the dataset's #13.

## Restated 9 December: new workloads, and the labels

Rerun from `develop` with this change, against the dataset at `3ab724f`. Three things changed in
the dataset since 2 December:

- **Workloads.** justdjango's now pays through Stripe (requests and urllib3, failing at connect
  with the network off), opens the debug toolbar's SQL view, submits an e-mail address with an IP
  literal and fetches an uploaded file (dataset #39). healthchecks' runs its real uWSGI server, as
  its Dockerfile does, on PostgreSQL (#40, #41). Every workload now records the app's start-up
  apart from its test data (#35).
- **Labels.** shop, justdjango and healthchecks have advisory labels: 357 in all, 297 of them
  reachable or not-reachable (dataset #38, #39, #42). They were written by Curation, which never
  sees vexproof, and each is confirmed by a second reader that was not shown the first label.
  Second methods that run something (a request, or the fix's own test) are planned for every
  reachable and native-code label before the release.
- **`vexproof bench` reads them.** A clear on an advisory labelled reachable fails the run, as a
  contradicted one does, and advisories labelled reachable that no alert raised are listed.

The clears, groups and bounds are unchanged: 37 clears in 24 groups, none contradicted, 11.7%.
Workload coverage rose for justdjango (312 to 343 lines) and healthchecks (3,139 to 3,217).

What the labels add:

- **All 35 clears on the three labelled projects are on advisories labelled not-reachable.** None
  is on one labelled reachable. This is a second check, by a different method than the runs.
- **156 open alerts are labelled not-reachable** (63 on shop, 77 on justdjango, 16 on
  healthchecks): the clears a better pipeline could still make, now measurable.
- **9 reachable advisories were never raised.** On healthchecks, vexproof reads only the 9
  packages its `requirements.txt` pins, not the packages installed beside them, so it raises no
  alert for certifi (3 advisories), idna (2) or urllib3 (4), all labelled reachable. In all, 40
  labelled advisories on healthchecks and 1 on justdjango (certifi) have no alert. This is not a
  false clear, since nothing was cleared, but those vulnerabilities go unseen, and no false-clear
  figure can show it.

## Restated 12 December: labels on all six projects

Rerun from `develop` at `16abf62` against the dataset at `56ccd9e`. Two things changed in the
dataset since 9 December:

- **Labels on all six projects.** babybuddy (140), netbox (154) and djangogirls (161) are labelled
  too (dataset #46, #48, #49), so 812 labels in all: 242 reachable, 447 not-reachable, 123
  unknown. As before, Curation wrote them without seeing vexproof, and a second reader who was not
  shown the first label confirmed each one.
- **Run checks.** Every reachable and native-code label, and a seeded random sample of at least
  10% of the rest, was also confirmed by running something: 421 run checks on the six projects
  (dataset #45 added probes; #50 to #54 and #56 ran them). Two labels on djangogirls became
  unknown because the run disagreed. djangogirls' workload now also uploads coach and sponsor
  pictures in every image format (#47), so its workload lines rose from 1,036 to 1,087.

The clears, groups and bounds are unchanged: 37 clears in 24 groups, none contradicted, 11.7%.

What the six projects' labels add:

- **All 37 clears are on advisories labelled not-reachable.** The two djangogirls clears
  (package-level, pytest and vcrpy) are now checked too. None is on an advisory labelled
  reachable.
- **351 open alerts are labelled not-reachable**, up from 156: 75 on babybuddy, 51 on djangogirls
  and 69 on netbox join the three earlier projects.
- **35 reachable advisories were never raised**, up from 9: 9 on healthchecks, 10 on djangogirls
  and 16 on netbox. All are in packages the projects install but do not pin: certifi, idna and
  urllib3 on all three, and requests on netbox. In all, 103 labelled advisories have no alert.
  This is the gap ADR 0024 (the inventory is the installed set) closes. It isn't a false clear,
  because nothing was cleared, but those vulnerabilities go unseen, and no false-clear figure can
  show it.

## Results

All figures are for **tuning** projects (rules were written against them). Bounds are approximate 95% upper bounds on the false-clear rate, assuming independent units; the per-group bound is the headline (ADR 0019).

| Measure | Result |
| --- | --- |
| Projects | 6 |
| Advisories | OSV PyPI snapshot 2026-12-02 (sha256 688ab5ad6f22) |
| Alerts | 625 |
| Clears | 37 (35 module-level, 2 package-level) |
| Independent groups | 24 |
| Clears contradicted by a production-shaped run | 0 (in 0 group(s)) |
| Clears with no run-time check (not in the bounds) | 0 |
| Loaded modules missing from a closure | 0 |
| Clears on an advisory labelled reachable (shop, justdjango, healthchecks, babybuddy, djangogirls, netbox) | 0 |
| Advisories labelled reachable that no alert raised (shop, justdjango, healthchecks, babybuddy, djangogirls, netbox) | 35 |
| Upper bound per group (headline) | 11.7% |
| Upper bound per clear | 7.8% |

A clear counts as not contradicted, not as proven: code no run exercised goes unseen, so read the bounds with the coverage figures below.

| Project | Selection | Alerts | Open | Clears | Groups touched | Contradicted | Missing from closure | Reachable, function ran | Sweep modules | Workload modules | Workload lines |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| shop | hand | 96 | 82 | 14 | 9 | 0 | 0 | 0/0 | 27/27 | 25/27 | 152/317 |
| justdjango | hand | 139 | 122 | 17 | 11 | 0 | 0 | 0/0 | 22/22 | 17/22 | 343/919 |
| healthchecks | hand | 40 | 36 | 4 | 2 | 0 | 0 | 0/0 | 193/193 | 185/193 | 3217/7710 |
| babybuddy | hand | 126 | 126 | 0 | 0 | 0 | 0 | 0/0 | 98/99 | 90/99 | 2219/3892 |
| djangogirls | hand | 114 | 112 | 2 | 2 | 0 | 0 | 0/0 | 133/133 | 107/133 | 1087/4374 |
| netbox | hand | 110 | 110 | 0 | 0 | 0 | 0 | 0/0 | 589/589 | 576/589 | 11975/37728 |

## Labels

The dataset's advisory labels, each confirmed by a second method, read against the scan. A clear on an advisory labelled reachable is a wrong clear. An advisory labelled reachable that no alert raised was never seen, so no false-clear figure shows it.

| Project | Labels | Clears, labelled not-reachable | Clears, labelled reachable | Clears, unknown or unlabelled | Open, labelled not-reachable | Reported reachable, labelled not-reachable | Labelled, never raised | Labelled reachable, never raised |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| shop | 110 | 14 | 0 | 0 | 63 | 0 | 0 | 0 |
| justdjango | 154 | 17 | 0 | 0 | 77 | 0 | 1 | 0 |
| healthchecks | 93 | 4 | 0 | 0 | 16 | 0 | 40 | 9 |
| babybuddy | 140 | 0 | 0 | 0 | 75 | 0 | 0 | 0 |
| djangogirls | 161 | 2 | 0 | 0 | 51 | 0 | 32 | 10 |
| netbox | 154 | 0 | 0 | 0 | 69 | 0 | 30 | 16 |

Advisories labelled reachable that no alert raised:

- djangogirls: certifi (GHSA-43fp-rhv2-5gv8, GHSA-6q48-6c7w-9gw2, GHSA-xqr8-7jwr-rhp7)
- djangogirls: urllib3 (GHSA-2xpw-w6gg-jr37, GHSA-g4mx-q9vg-27p4, GHSA-gm62-xv2j-4w53, GHSA-pq67-6m6q-mj2v, GHSA-q2q7-5pp4-w6pg, GHSA-qccp-gfcp-xxvc, GHSA-vxq7-64xx-v4gw)
- healthchecks: certifi (GHSA-43fp-rhv2-5gv8, GHSA-6q48-6c7w-9gw2, GHSA-xqr8-7jwr-rhp7)
- healthchecks: idna (GHSA-65pc-fj4g-8rjx, GHSA-jjg7-2v4v-x38h)
- healthchecks: urllib3 (GHSA-2xpw-w6gg-jr37, GHSA-g4mx-q9vg-27p4, GHSA-pq67-6m6q-mj2v, GHSA-qccp-gfcp-xxvc)
- netbox: certifi (GHSA-248v-346w-9cwc, GHSA-43fp-rhv2-5gv8, GHSA-6q48-6c7w-9gw2, GHSA-xqr8-7jwr-rhp7)
- netbox: idna (GHSA-65pc-fj4g-8rjx, GHSA-jjg7-2v4v-x38h)
- netbox: requests (GHSA-9hjg-9r4m-mvj7, GHSA-9wx4-h78v-vm56, GHSA-gc5v-m9x4-r6x2, GHSA-j8r2-6x86-q33q)
- netbox: urllib3 (GHSA-2xpw-w6gg-jr37, GHSA-g4mx-q9vg-27p4, GHSA-gm62-xv2j-4w53, GHSA-pq67-6m6q-mj2v, GHSA-qccp-gfcp-xxvc, GHSA-vxq7-64xx-v4gw)

## Groups

| Package | Version | Clears | Projects | Deciding modules |
| --- | --- | --- | --- | --- |
| pillow | 4.3.0 | 3 | shop | PIL.BdfFontFile, PIL.FontFile, PIL.PcfFontFile |
| pillow | 6.2.2 | 3 | justdjango | PIL.BdfFontFile, PIL.FontFile, PIL.PcfFontFile |
| django | 2.0 | 3 | shop | django.contrib.gis.db.backends.mysql.features, django.contrib.gis.db.backends.mysql.operations, django.contrib.gis.db.backends.oracle.features, django.contrib.gis.db.backends.oracle.operations and 9 more |
| django | 2.2.14 | 3 | justdjango | django.contrib.gis.db.backends.mysql.features, django.contrib.gis.db.backends.mysql.operations, django.contrib.gis.db.backends.oracle.features, django.contrib.gis.db.backends.oracle.operations and 9 more |
| django | 3.2.2 | 3 | healthchecks | django.contrib.gis.db.backends.mysql.features, django.contrib.gis.db.backends.mysql.operations, django.contrib.gis.db.backends.oracle.features, django.contrib.gis.db.backends.oracle.operations and 9 more |
| pillow | 4.3.0 | 2 | shop | PIL.ImageMath |
| pillow | 6.2.2 | 2 | justdjango | PIL.ImageMath |
| oauthlib | 3.0.1 | 2 | justdjango | oauthlib.oauth2.rfc6749.grant_types.authorization_code, oauthlib.oauth2.rfc6749.grant_types.base, oauthlib.oauth2.rfc6749.grant_types.client_credentials, oauthlib.oauth2.rfc6749.grant_types.refresh_token and 2 more |
| pillow | 4.3.0 | 1 | shop | PIL.TarIO |
| pillow | 6.2.2 | 1 | justdjango | PIL.TarIO |
| django | 2.0 | 1 | shop | django.contrib.admindocs.views |
| django | 2.2.14 | 1 | justdjango | django.contrib.admindocs.views |
| django | 3.2.2 | 1 | healthchecks | django.contrib.admindocs.views |
| pytest | 3.9.1 | 1 | djangogirls | the whole package |
| pillow | 4.3.0 | 1 | shop | PIL.ImageFont |
| pillow | 6.2.2 | 1 | justdjango | PIL.ImageFont |
| pillow | 4.3.0 | 1 | shop | PIL.ImageCms |
| pillow | 6.2.2 | 1 | justdjango | PIL.ImageCms |
| django | 2.2.14 | 1 | justdjango | django.core.cache.backends.filebased |
| oauthlib | 3.0.1 | 1 | justdjango | oauthlib.oauth2.rfc6749.clients.base, oauthlib.oauth2.rfc6749.endpoints.revocation, oauthlib.oauth2.rfc6749.parameters |
| django | 2.0 | 1 | shop | django.contrib.postgres.aggregates.general |
| pillow | 4.3.0 | 1 | shop | PIL.GdImageFile |
| pillow | 6.2.2 | 1 | justdjango | PIL.GdImageFile |
| vcrpy | 2.0.1 | 1 | djangogirls | the whole package |
