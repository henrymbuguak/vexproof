# Phase 2: the inventory is the installed set, tuning set (16 December 2026)

`vexproof bench` on the six tuning projects, without the model, against the dataset at
`546f581` and its pinned OSV snapshot, before and after ADR 0024's resolver is wired into scans.
"Before" is this branch with `VEXPROOF_RESOLVE=false`, which reproduces the Phase 1 baseline
(`phase1-baseline-tuning.md`) exactly.

```bash
uv run vexproof bench ../py-reachability-bench --no-model --rescan --markdown bench.md
VEXPROOF_RESOLVE=false uv run vexproof bench ../py-reachability-bench --no-model --rescan \
    --scans before --markdown before.md
```

## Result

| | Before | After |
|---|---|---|
| Alerts | 625 | 776 |
| Clears | 37 | 46 |
| Independent groups | 24 | 26 |
| 95% upper bound per group | 11.7% | 10.9% |
| Clears labelled reachable (contradicted) | 0 | 0 |
| Labelled-reachable advisories with no alert | **35** | **0** |
| Module missing from a closure | 0 | 0 |

ADR 0024's acceptance holds: every labelled-reachable advisory is now raised (healthchecks 9,
djangogirls 10, netbox 16 had been missed because the packages were not in the inventory), no
clear is contradicted, and no loaded module is missing from a closure.

## The inventory per project

| Project | Python (where stated) | Cutoff | Pinned | Resolved | Syft only | Unresolved |
|---|---|---|---|---|---|---|
| shop | 3.6 (commit date) | 2017-12-30 | 5 | 0 | 0 | 0 |
| justdjango | 3.9 (commit date) | 2020-12-03 | 22 | 0 | 0 | 0 |
| healthchecks | 3.9 (docker/Dockerfile) | 2021-05-26 | 9 | 17 | 0 | 0 |
| babybuddy | 3.8 (runtime.txt) | 2021-05-31 | 38 | 9 | 1 | 0 |
| djangogirls | 3.5 (.travis.yml) | 2021-05-10 | 39 | 41 | 0 | 0 |
| netbox | 3.6 (.github/workflows/ci.yml) | 2021-06-01 | 24 | 34 | 0 | 0 |

The resolved sets match the harness's installed packages on all six projects, apart from
packages the base image provides (setuptools, pip) and djangogirls' google-auth-httplib2, where
the image's pip 20.2.3 legacy resolver installed a conflicting set (0.1.0) and the resolver
picks the consistent 0.0.4. Deploy files add uWSGI (healthchecks) and pipenv and gunicorn
(babybuddy).

## Clears that changed

- **healthchecks, 4 to 0.** django-appconf, which django-compressor installs, is now in the
  closure, and `appconf.utils` imports by computed name with no framework rule covering it, so
  every module clear is blocked. A reviewed appconf rule would bring them back.
- **djangogirls, 2 to 4.** pytest 3.9.1 is no longer cleared: its resolved dependencies put
  `_pytest`'s computed imports in reach. Added: starkbank-ecdsa (2) and zipp, both resolved
  dependencies outside the closure, labelled not-reachable.
- **babybuddy, 0 to 11.** All on packages the Dockerfile's `pip install pipenv` brings in and
  nothing imports at run time: pip 21.1.2 (7), filelock 3.0.12 (3) and pipenv (1). The pip
  clears are labelled unknown (the image's pip comes from the base image, at another version);
  filelock and pipenv are unlabelled, as the dataset did not know they were installed. None is
  contradicted, but 11 clears no label confirms; worth labelling at the next curation pass.

Of the 46 clears, 35 are labelled not-reachable, 7 unknown and 4 unlabelled.

## Restated 16 December: a union over Pythons when none is stated

Rerun against the dataset at `8fe9212` (the observation rerun and its header fix, #71 and #72).
shop and justdjango state no Python, so each is now resolved for the last three CPython versions
released by its commit's day, and the inventory is the union: 3.5 and 3.6 for shop (3.4 predates
what the resolver supports), 3.7, 3.8 and 3.9 for justdjango. Both resolve on every version,
with no version left out, and to the same packages as before, since all their requirements are
exact pins. The result is unchanged: 46 clears in 26 groups (10.9%), none contradicted, every
labelled-reachable advisory raised.

## Restated 17 December: clears on packages no run installed

babybuddy's 11 clears (pip 21.1.2, filelock 3.0.12, pipenv 2021.5.29) are on packages that only
its Dockerfile's `pip install --upgrade pipenv gunicorn` installs. The benchmark's harness runs
babybuddy as `requirements.txt` plus the Procfile's gunicorn, another documented deployment, so
none of these versions was installed in any observed run: filelock and pipenv not at all, pip at
23.0.1 from the base image. No run can contradict such a clear, and the dataset cannot label it
(its label targets are the observed packages).

The scanner is right to count them: it cannot know which documented deployment a user runs, and
it must never read the observations. The benchmark now reports a clear on a package version no
run installed as unobserved, outside the bounds, as it already did for projects with no runs.

| | Before this restatement | Now |
|---|---|---|
| Clears in the bounds | 46 | 35 |
| Independent groups | 26 | 23 |
| 95% upper bound per group | 10.9% | 12.2% |
| Clears on package versions no run installed | (counted) | 11, all babybuddy |
| Contradicted, or labelled reachable | 0 | 0 |

All 35 clears in the bounds are labelled not-reachable. Against the Phase 1 baseline
(37 clears, 24 groups, 11.7%), the inventory cost healthchecks' 4 clears (django-appconf's
computed imports) and djangogirls' pytest clear, and added djangogirls' starkbank-ecdsa (2) and
zipp, while every labelled-reachable advisory is now raised.
