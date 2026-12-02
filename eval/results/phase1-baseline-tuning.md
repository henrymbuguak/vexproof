# Phase 1 baseline: tuning set (1 December 2026)

`vexproof bench` on the six tuning projects of
[py-reachability-bench](https://github.com/henrymbuguak/py-reachability-bench), without the
model, from `develop` at `862120d`, against the dataset's observations at `5b892c1` (an import
sweep and a production-shaped workload per project, each run in Docker with the network off).
To reproduce, with the dataset checked out next to this repository:

```bash
uv run vexproof bench ../py-reachability-bench --no-model --rescan --markdown bench.md
```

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

## Results

All figures are for **tuning** projects (rules were written against them). Bounds are approximate 95% upper bounds on the false-clear rate, assuming independent units; the per-group bound is the headline (ADR 0019).

| Measure | Result |
| --- | --- |
| Projects | 6 |
| Alerts | 626 |
| Clears | 37 (35 module-level, 2 package-level) |
| Independent groups | 24 |
| Clears contradicted by a production-shaped run | 0 (in 0 group(s)) |
| Loaded modules missing from a closure | 0 |
| Upper bound per group (headline) | 11.7% |
| Upper bound per clear | 7.8% |

A clear counts as not contradicted, not as proven: code no run exercised goes unseen, so read the bounds with the coverage figures below.

| Project | Selection | Alerts | Open | Clears | Groups touched | Contradicted | Missing from closure | Reachable, function ran | Sweep modules | Workload modules | Workload lines |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| shop | hand | 96 | 82 | 14 | 9 | 0 | 0 | 0/0 | 27/27 | 25/27 | 152/317 |
| justdjango | hand | 140 | 123 | 17 | 11 | 0 | 0 | 0/0 | 22/22 | 17/22 | 312/919 |
| healthchecks | hand | 40 | 36 | 4 | 2 | 0 | 0 | 0/0 | 193/193 | 185/193 | 3139/7710 |
| babybuddy | hand | 126 | 126 | 0 | 0 | 0 | 0 | 0/0 | 98/99 | 90/99 | 2238/3892 |
| djangogirls | hand | 114 | 112 | 2 | 2 | 0 | 0 | 0/0 | 133/133 | 107/133 | 1036/4374 |
| netbox | hand | 110 | 110 | 0 | 0 | 0 | 0 | 0/0 | 589/589 | 576/589 | 11975/37728 |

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
