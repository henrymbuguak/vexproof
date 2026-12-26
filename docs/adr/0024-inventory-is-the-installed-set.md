# ADR 0024: The inventory is the installed set, resolved without running code

**Status:** accepted (2026-12-16) · **Date:** 2026-12-09 · Extends ADR 0001 and ADR 0008 · Evidence: the
benchmark's labels (py-reachability-bench `v0.1.0`), `eval/results/phase1-baseline-tuning.md`

## Context

vexproof's inventory is what Syft finds in the repository, plus the exact pins of its
requirements files and their `-r` includes (`pipeline.collect_packages`). A requirement given as
a range is logged as unpinned and left out. A package that pip installs only because a pinned
package depends on it is never seen at all. Most requirements files pin only direct dependencies,
so the inventory is usually a fraction of what a deployment installs.

The benchmark's labels measured what that costs. healthchecks' `requirements.txt` pins 9
packages. 40 labelled advisories on healthchecks match no alert, and 9 of them are labelled
reachable: urllib3 (4), certifi (3) and idna (2), all installed through requests. justdjango has
one more (certifi). These vulnerabilities are not cleared, they are never shown, so no
false-clear figure can reveal them. A user reads a short list and takes it as complete. With
labels on all six tuning projects (12 December, `eval/results/phase1-baseline-tuning.md`), 35
advisories labelled reachable are never raised, on healthchecks (9), djangogirls (10) and netbox
(16), all in certifi, idna, urllib3 and requests, which those projects install but do not pin.

The same gap weakens clears. The closure (`static/closure.py`) runs over distributions whose
source vexproof holds. A distribution outside the inventory has no source tree, so its imports
are never followed. If an unseen package imports a module of a seen one (a Django plugin
importing `django.contrib.gis`, say), the closure misses that edge, and a module-level clear
resting on that module could be wrong. No run has shown this yet (0 loaded modules missing from a
closure on the six tuning projects), but the held-out projects pin even less of what they
install.

## Decision

- **Resolve the full installed set.** When a project has no complete lockfile, vexproof resolves
  its requirements (pins and ranges alike) to every package pip would install, transitively.
  Versions are chosen as pip would have chosen them at the end of the pinned commit's day: only
  releases PyPI had published by then count. This is the rule the benchmark's harness installs
  by (its `pypi_asof.py`). Environment markers are evaluated for CPython on Linux at the
  project's Python version: the one it states (runtime.txt, a Dockerfile's base image, package
  metadata, then CI), or, when it states none, each of the last three CPython minor versions
  released by the commit's day, taking the union (decided 16 December 2026). A union can only
  add packages, so a wrong guess costs alerts, never a clear. A version the requirements do not
  resolve on at all is left out, since the project cannot have run there; if none resolves,
  every clear is blocked.
- **Read dependencies as data, never build.** A package's dependencies come from its metadata
  only, in this order:
  1. a wheel's `METADATA` (PyPI's separate metadata file where it exists, so the wheel need not
     be downloaded);
  2. an sdist's `PKG-INFO`, when its `Requires-Dist` is not marked `Dynamic` (core metadata 2.2);
  3. a literal `install_requires` in `setup.py`, or the dependencies in `setup.cfg` or
     `pyproject.toml`, read with `ast` and a TOML parser, never executed.

  Nothing is built and no setup script runs, so ADR 0001 holds unchanged. A resolver run as a
  subprocess (uv with `--exclude-newer` and `--no-build`, for example) is allowed on the same
  terms as Syft: an argument list, a timeout, and no builds. The choice is made when this is
  implemented.
- **An unresolved package is reported, and blocks every clear in the project.** If a package's
  dependencies can't be read by any of the three ways, the package stays in the inventory, but
  its dependencies are unknown. A package vexproof can't see might import any seen module, or
  any seen package, so neither a module-level clear (ADR 0008) nor a package-level one (the
  package is never imported) can rest on the closure. The scan lists the unresolved package as
  the blocker, as it lists a computed import.
- **Complete lockfiles and given SBOMs are read as they are.** A lockfile that lists every
  installed package (`poetry.lock`, `Pipfile.lock`, `uv.lock`, or a requirements file in which
  every resolved package is pinned) is the inventory, with no resolution. A given SBOM stays the
  whole inventory, as it is today. Only lockfiles at the repository's root count, as for
  requirements files. Every locked package counts, whatever its group or markers. A package
  locked from outside an index (Git, a folder) has no PyPI version, so it is noted and skipped.
  A requirement line or deploy-file install naming a package the lock lacks is still resolved,
  since the lock is no record of it (decided 16 December 2026).
- **Deploy files add requirements.** A `pip install` that a deploy file runs (ADR 0023's files:
  a Dockerfile `RUN`, a Procfile release line, a shell script) adds its packages to the
  requirements to resolve. healthchecks installs uWSGI this way.
- **Every package says how it was found:** `pinned`, `locked`, `resolved` or `sbom`, beside the
  existing `direct` flag. A finding on a resolved package says that its version is what pip
  would have installed on the commit's day, not a record of what was deployed.

**Added 26 December 2026**, after scans of 12 projects outside the benchmark
(`eval/results/outside-scans.md`):

- **The project's own metadata is a source.** When no requirements file or lockfile lists the
  packages, the dependencies in the project's `setup.py`, `setup.cfg` or `pyproject.toml` are
  resolved, at the root or one folder down (`ingest/own.py`). Beside a requirements file, only the
  packages that file does not name are added. An extra counts when a deploy or requirements file
  installs the project with it; the others are named in a note.
- **If that metadata cannot be read, every clear is blocked**, when nothing else lists the packages
  or a file installs the project itself. This includes Poetry and Pipenv projects with no lockfile.
- **A yanked release is installed when a requirement names its exact version**, as pip does (PEP 592).
- **A stated Python that the package metadata rules out is passed over.**

## Consequences

- More alerts, and more of them stay open. On healthchecks, the labels predict about 40 more
  alerts in scope.
- The benchmark measures this change directly. On the tuning set, the acceptance test is:
  - `vexproof bench` lists no advisory labelled reachable that no alert raised (35 on the six
    tuning projects as of 12 December; 9 of them on healthchecks);
  - no clear is contradicted by a run or labelled reachable;
  - no loaded module is missing from a closure.
- Newly seen packages can block clears that pass today, as gunicorn's computed imports did under
  ADR 0023. The bench run before and after shows how many, and each is kept, not tuned away.
- A resolved version is a reconstruction: a deployment built later from the same ranges installs
  newer versions. Reports say so, and a user who has the real lockfile or an SBOM of the image
  should pass it.
- The strict rule for unresolved packages may cost every clear on old projects with sdist-only
  dependencies. The benchmark will show how often that happens. A narrower rule needs its own
  ADR and evidence, as ADR 0022 required for assumed clears.
- Resolution reads PyPI metadata over the network. Responses are cached with the other scan
  inputs, so a rescan is repeatable.
