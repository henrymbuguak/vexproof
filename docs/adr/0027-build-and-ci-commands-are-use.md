# ADR 0027: A package that a build or CI command runs is not cleared

**Status:** accepted · **Date:** 2026-12-26 · Extends ADR 0023 · Evidence: the live test on
jazzband/website and the benchmark's babybuddy project

## Context

vexproof clears an alert when the project's code never imports the package. In the Phase 3 live test
all six drafted clears were for `pip`, which that site's Dockerfile runs to build its image. The
drafts were true to the letter and misleading: `pip` runs, and a bug in it can matter there. Only
the person reviewing could catch that. Two readers of the article raised the same gap.

ADR 0023 reads the commands that *start* a project and adds what they run to the import closure. A
build tool is different: it is never loaded into the running app. Adding `pip` to the closure would
bring in its computed imports, which would refuse every other clear in the project for no reason.

## Decision

- Commands are read from Dockerfile `RUN` steps, from the keys of CI files that hold shell text
  (GitHub Actions, GitLab, CircleCI, Travis, Azure, Bitbucket, Drone, AppVeyor, CodeBuild and
  Woodpecker), and from shell scripts in the CI folders (`static/build.py`).
- A package runs there if a command names one of its console scripts, runs it with `python -m`, or
  starts with its name when it has no script metadata. What follows `install` is installed, not run.
- What such a package imports, or declares as a dependency, can run with it. pipenv starts virtualenv
  as a program, and virtualenv uses filelock: no import shows the first step.
- **The named package is never cleared**, by package or by module. What it only uses is not
  cleared either, except where the project's own evidence says more: a package that the project's
  code imports is judged by module as before, and one that only tests import keeps that clear.
- The closure of the app does not change, so no other alert is affected.

## Consequences

- On the tuning set, 11 clears go away, all on babybuddy: 7 for pip, 1 for pipenv and 3 for
  filelock. They were the 11 clears that no benchmark run could check, so the 35 clears and 23
  groups behind the published bound stay the same.
- An alert on a build tool stays open, with a note that names the word and the file. It is not
  reported as reachable: running a tool does not show that the vulnerable function runs.
- A word can match a script by chance (`echo pip`). That costs a clear, and never causes a wrong one.
- Not read: Makefiles, `tox.ini`, Jenkinsfiles, `netlify.toml`, plugins a tool loads from its own
  settings (`mkdocs.yml`), pre-commit hooks, scripts elsewhere that a build
  step calls through another tool, and what a CI action does inside (`uses:`).
- The file is evidence that a command exists, not which version of the tool it runs: a build may
  run the base image's pip and not the pinned one. The alert then stays open for no reason.
