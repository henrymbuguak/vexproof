# ADR 0029: A program that the project's Python code starts is not cleared

**Status:** accepted · **Date:** 2026-12-30 · Extends ADR 0027 · Evidence: the held-out evaluation of
`v1.0.0-rc.1`, project openapi-python-client

## Context

The held-out evaluation found 4 wrong clears, all of `black`. The project never imports it. It calls
`subprocess.run("black .", shell=True)`, and vexproof read only imports, start commands, Dockerfiles and CI
files.

A command in Python code is harder to read than one in a Dockerfile. Its name can come from a variable, a
setting in another file, or a user.

## Decision

- Production Python files are read for calls that start a program: `subprocess`, `os.system`, `os.popen`,
  `os.exec*`, `os.spawn*`, `os.posix_spawn*`, `pty.spawn` and asyncio's subprocess calls, under any name they
  are imported as (`static/launches.py`). Test files are left out.
- **Once the project starts any program, every string in its production code is read as a possible command**,
  by the rules of ADR 0027. The name often stands far from the call. Docstrings are left out.
- **A program that the code does not show could be any installed tool.** Then no package that installs a
  command is cleared, nor what those packages use. This holds for a name that is worked out while the program
  runs, for a launcher passed on as a value, for a file that is not Python 3, and for the use of a library that
  starts programs (sh, plumbum, invoke, fabric, pexpect, delegator, envoy, sarge).
- Such an alert stays open, with a note that names the file and line. As in ADR 0027 the closure of the app does
  not change, and what a tool only uses keeps a clear that says only tests import it.
- A model has no part in this.

## Consequences

- On the tuning set no verdict changes: 776 alerts, 35 clears in 23 groups, with and without a model.
- Four of the 36 held-out projects had clears, 77 in all. Scanned again with this change, 72 remain. The four
  wrong ones are gone, and so is one of `pylint` on djangoblog that no run had checked. None was added.
- **This is not a new held-out result.** The fix was written after reading that one, so the published figure
  (4 of 7 wrong, an upper bound of 86.5% per group) stays as it is. A better one needs projects that vexproof
  has never seen.
- A sentence in a string that holds a tool's name can cost a clear. It never causes a wrong one.
- Not read: programs that an installed package starts from its own code, and launches through a wrapper library
  that is not in the list above.

## Shell scripts with no `.sh` ending (added 2026-12-30)

Shell scripts were found only by their `.sh` ending. fastapi-realworld runs `black` from `scripts/format`, and
redash starts its server from `bin/docker-entrypoint`. A file with no ending whose first line names a shell
(`#!/bin/sh`, `#!/usr/bin/env bash`) is now read exactly as an `.sh` file is: what it runs joins the closure
(ADR 0023), and in a CI folder it counts as a CI command (ADR 0027).

On the tuning set no verdict changes. The four `black` clears of fastapi-realworld, which no run had checked, are
gone, so 68 of the 77 clears above remain. On redash, both gunicorn alerts now say that production code loads
the package; one of them had wrongly said "never loaded". The published held-out figure still stays as it is.
