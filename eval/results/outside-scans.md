# Scans of 12 projects outside the benchmark

26 December 2026, on `develop` after #132, without a model, so it cost $0. The aim was to find crashes and wrong
inventories before the held-out evaluation, which runs once. None of these projects is in
py-reachability-bench. They have no labels and no runs to check against, so this says nothing about
the false-clear rate.

No scan crashed. Each took 45 to 205 seconds the first time, on one machine with four scans at once,
and used at most 310 MB of memory. Reading the results by hand still found four faults, all in the
list of installed packages.

| Fault | Seen on | Effect | Now |
| --- | --- | --- | --- |
| The project's own `setup.py` was not resolved | pretix | 61 packages, Django 4.0.4 where the project asks for 3.2, and no warning | 132 packages, Django 3.2.13 |
| A yanked release was refused even when pinned exactly | bedrock, warehouse, quay | The requirements file did not resolve, so every clear was blocked | Accepted, as pip does |
| `==3.2.*` was taken as version `3.2.` | pretix | 31 packages with versions that do not exist | Dropped, with a note |
| `runtime.txt` was believed over the project's metadata | mealie | Python 3.8 for a project that needs 3.10 | 3.10 |

The first could have led to a wrong clear: a package that is missing from the inventory can import
anything, and nothing said it was missing. No clear in these scans, or on the tuning set, was wrong
because of it.

## Before and after

| Project | Commit | Packages | Alerts | Clears | Seconds, first scan |
| --- | --- | --- | --- | --- | --- |
| gothinkster/flask-realworld-example-app | `4b95fb2227df` | 47 | 65 | 0 | 71 |
| simonw/datasette | `2e9751672d4f` | 32 → 33 | 29 | 0 | 45 |
| searxng/searxng | `1a8ff10e300f` | 124 | 125 | 0 | 114 |
| dpgaspar/Flask-AppBuilder | `357c8100e960` | 103 | 261 | 0 | 120 |
| mealie-recipes/mealie | `674774d073ff` | 123 | 209 | 5 | 74 |
| TandoorRecipes/recipes | `ded092ed2390` | 103 | 204 | 0 | 81 |
| ArchiveBox/ArchiveBox | `347b8d977de2` | 45 | 73 | 0 | 117 |
| quay/quay | `16d9a2ce41f2` | 180 | 198 | 0 | 96 |
| pypi/warehouse | `4e236adb5211` | 237 | 158 | 0 | 140 |
| mozilla/bedrock | `163ad9af0c7d` | 188 → 190 | 235 | 0 | 133 |
| pretix/pretix | `e20c2c56f04c` | 61 → 132 | 233 → 210 | 0 | 79 |
| apache/superset | `9432c62ec168` | 222 → 223 | 321 | 0 | 205 |

On the six tuning projects the packages, alerts and clears are the same before and after (35 clears in 23 groups).

## What still blocks or limits these scans

- **warehouse** pins a `pycurl` that its pinned `kombu[sqs]` does not allow, so its requirements do
  not resolve as pip would resolve them.
- **quay** pins Cython 3.0a9, which is no longer on PyPI.
- **bedrock and superset** install packages whose setup scripts cannot be read as data (meinheld,
  translate-toolkit, thrift, pure-sasl).
- **mealie's** four clears on `pymdown-extensions` are right about the app: it never imports the
  package. Its documentation build does use it, through `mkdocs.yml` and `netlify.toml`, which
  vexproof does not read (ADR 0027).
- **Eleven of the 12 projects have no clear at all.** In all 12, code that the project reaches loads
  modules by a computed name, which blocks every module-level clear. Each
  project reaches between 5 and 37 libraries that do it, setuptools, PyYAML and Jinja2 most often; in
  nine, the project's own code does it too. A rule for names with a fixed start, such as
  `"plugins." + name`, would be safe, but it covers about 10% of these imports and unblocks no project
  by itself, so none was added. If
  the held-out projects are alike, their bound will rest on few clears, so the evaluation also checks
  the alerts called never loaded but left open: 96 here, in 66 groups (ADR 0028).
