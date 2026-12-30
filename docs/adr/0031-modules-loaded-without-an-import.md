# ADR 0031: Modules that load without an import statement that names them

**Status:** accepted · **Date:** 2026-12-30 · Extends ADRs 0022, 0023 and 0024 · Evidence: the scan of all 42
used projects ([results](../../eval/results/used-projects-2baebbf.md))

## Context

ADR 0030 makes "never loaded by your code" the claim that `v1.0.0` rests on. Runs of the 42 used projects loaded
439 modules that the scans had missed. Two "never loaded" claims were wrong because of such a gap. A missed
module is harmless until an advisory names it, so each one is a possible wrong claim on a new project.

Most had one of a few causes, and none was special to its project.

## Decision

Each rule below only adds modules to what the project loads.

- **Every project file is read.** `settings.dist.py` and `settings.py` were both taken for the module `settings`,
  and one hid the other; `run-worker.py` was skipped. A file that no import can name now has a name of its own.
  A file such as `configuration.example.py` or `local_settings.py.example` stands in for the module that a deploy
  copies it to, if the repository does not have that module. Templates are not read.
- **Test code counts where production code imports it.** Other test code still does not.
- **A package that cannot be read loads all that it requires.** TensorFlow is too large to download. PyPI says
  what it needs, and nothing shows which parts of that it uses.
- **Plugins load once the code names their entry-point group.** Celery finds its `django-db` backend this way.
  Plugins of pytest, flake8 and package builds are left out, as test code is: they load when those tools run.
- **A dotted name in a start command is followed** if an installed package has it, as in
  `celery beat -S redbeat.RedBeatScheduler`. File names such as `coverage.xml` are not.
- **A package with a `DatabaseWrapper` in its `base` module is a Django database backend**, and loads whole.
- **A computed name that starts with a literal package loads every module of its library that fits it.**
  Libraries whose computed imports were reviewed (Django, Pillow and the modules in `frameworks.py`) keep their
  exact rules.

A model has no part in this.

## Consequences

Scans of the 42 used projects, without a model:

| | Before | After |
|---|---:|---:|
| Loaded modules that the scans missed | 439 | 123 |
| "Never loaded" claims left open | 341 | 328 |
| of these, checked by a run | 263 in 94 groups | 250 in 88 groups |
| of these, wrong | 2 | 0 |
| Clears | 103 | 103 |

- No verdict changes. On the tuning set all 776 findings are the same in every field, with and without recorded model
  answers. Of the 13 claims that are gone, 2 were wrong. Twelve were on photonix, where TensorFlow
  cannot be read.
- **This is not a held-out result.** The rules were written after reading these very runs, so 0 wrong is what they
  were built to give. Only projects that vexproof has never seen can test them (ADR 0030).
- Still missed: 71 modules of the tools that openapi-python-client starts (no claim rests on them, ADR 0029); 18
  of `django.contrib.gis` on djangoproject.com, cause unknown; 4 of `pysassc`, which its Makefile runs (Makefiles are
  not read); and 30 others, among them modules that compiled code imports.
