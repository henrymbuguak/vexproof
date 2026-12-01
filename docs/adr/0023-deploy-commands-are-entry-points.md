# ADR 0023: Deploy commands are entry points

**Status:** accepted · **Date:** 2026-12-01 · Extends ADR 0008 and ADR 0022 · Evidence: the
benchmark's babybuddy run (py-reachability-bench, `run.server`)

## Context

The closure starts from the project's own code. But a project is also started by a command, and
that command's code runs: `web: gunicorn babybuddy.wsgi:application` in babybuddy's Procfile
loads gunicorn's arbiter, configuration and HTTP parser, which handle every production request.
The project never imports gunicorn, so vexproof cleared GHSA-w3h3-4rj7-4ph4 (gunicorn request
smuggling) as "never loaded by your code". That clear was wrong.

The benchmark's oracle missed it too: workloads drove apps through Django's test client, so
gunicorn never loaded there either. Both were fixed on the same day. The harness now runs each
project's documented server for real requests and records every process, and with that it
reports the clear as contradicted.

## Decision

- Files that say how a project is started are read as entry points: Procfile lines, Dockerfile
  `CMD` and `ENTRYPOINT`, compose `command:` and `entrypoint:`, systemd `ExecStart=`, supervisor
  `command=`, and shell scripts, outside test folders (`static/deploy.py`).
- A word in a command that names a console script of an installed package seeds the module the
  script runs (`gunicorn` seeds `gunicorn.app.wsgiapp`, read from `entry_points.txt` and kept in
  the source tree). `python -m module` seeds that module. A word equal to the name of a package
  with no script metadata (an sdist) seeds the whole package. The package-level closure gets the
  same packages as production roots, so a started package is never cleared as "not imported".
- Seeds only widen the closure, so a word that merely looks like a command can cost a clear, but
  it can never cause a wrong one.
- The server's own computed imports are blockers like any other (ADR 0008). gunicorn loads its
  worker and logger classes and its configuration by name, and no reviewed rule covers that, so a
  project started by gunicorn clears no modules until a rule is reviewed.

## Consequences

- babybuddy's gunicorn advisory stays open, with the chain `gunicorn.config` ← `gunicorn.app.base`
  ← `gunicorn.app.wsgiapp` (started by the Procfile).
- babybuddy also loses its other 8 clears, which were not shown wrong, to gunicorn's computed
  imports. On the tuning set that takes 9 clears and 6 groups away. A gunicorn rule would bring
  them back. It must decide how far to trust where gunicorn takes class names from (the command
  line and a config file in the repository, but also the `GUNICORN_CMD_ARGS` environment
  variable, which is outside it).
- Commands outside the repository (a hosting dashboard, a platform default such as
  PythonAnywhere's uWSGI) stay unseen. Servers that are not Python packages (uWSGI built from
  source in a Dockerfile) have no pinned version to alert on in the first place.
