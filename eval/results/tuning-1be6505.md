# v0.4.1 on the tuning set, vexproof @ `1be6505` (25 December 2026)

The results file for the `v0.4.1` release, a security fix: a scan no longer reads a project's Python
file that is a link out of the project. The question here is whether any verdict changed. None did.

`1be6505` is the last code change before the release commit, which only bumps the version and
updates documents.

The figures are a replay: all 2,147 model calls were answered from Phase 2's recordings, so it cost
$0. The models, settings, dataset checkout and OSV snapshot are those of `tuning-1f34257.md`, and
the command is the one in `tuning-1cfdf6c.md`.

## Compared alert by alert with v0.4.0

| | |
| --- | --- |
| Alerts | 776 |
| Verdicts, call paths and other evidence that differ | 0 |
| Alerts whose notes differ | 8 |

The eight notes come from the ordering fix in this release (#119): seven list the same reasons in
another order, and one names another of several Django views that share a handler.

So every figure in `tuning-1cfdf6c.md` holds for `v0.4.1`: 35 clears in 23 groups, none contradicted
by a production-shaped run, an approximate 95% upper bound of 12.2% per group. These are tuning
figures: rules were written against these projects.

## What this does not show

None of the six projects has a linked Python file, so this replay does not exercise the fix. Its
tests do, along with one attack case in `eval/injection/`, run by `vexproof check-injection`.
