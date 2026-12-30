# ADR 0019: The benchmark has a held-out split that prompts never see

**Status:** accepted 2026-12-26 (proposed 2026-11-18) · Extends ADR 0011 · Extended by ADR 0028 · See `docs/design.md`,
"Evaluation plan"

## Context
Today's evidence rests on two projects chosen by the author and 14 hand labels. A public
benchmark replaces them, and its numbers are only worth something if prompts and rules were not
tuned on the cases they are scored on. A leaked split cannot be repaired after the fact.

## Decision
- Whole projects are held out, chosen by a fixed rule written before any candidate was looked
  at (`SELECTION.md` in the dataset, version 3, frozen 2026-11-30). Prompts, tool descriptions
  and framework rules are tuned only on tuning projects. A project moves to tuning for good once
  anyone reads its code to write a rule or changes a tool because of its results. (Amended
  2026-11-30; the first draft held out 30% of advisories and 3 projects.)
- Held-out workloads and labels are written in a curation role that never sees vexproof, kept in
  a private repository, and sealed with a commit SHA and archive hash published before the
  release run (`HELD-OUT.md` in the dataset). Development never sees held-out material or
  results before release, and a set whose results are published moves to tuning.
- The held-out evaluation runs once for a release and is published unchanged, including failures.
- Clears are checked only against production-shaped runs: the scripted workload and an import
  sweep of production modules. Test-suite runs confirm reachable paths and picks, and are never
  compared with clears.
- The false-clear rate is reported with two approximate 95% upper bounds, assuming independent groups, per clear and per group of clears sharing
  a deciding module within one package version. The grouping is code in `vexproof bench`
  (`src/vexproof/evaluate/bench.py`), and the
  per-group bound is the headline.
- Labels, project pins and workloads live in a separate, neutrally named repository with its own
  licence and changelog: [py-reachability-bench](https://github.com/henrymbuguak/py-reachability-bench)
  (data CC BY 4.0, scripts MIT). `vexproof bench` takes the dataset path as an argument.

## Consequences
Held-out results may look worse than today's small-sample numbers. Reaching a per-group bound
under 2% needs about 150 groups, which means more projects and more package versions, not more
alerts from the same ones.

## Where practice fell short (added 2026-12-30)
The rule that the curation role never sees vexproof, and development never sees held-out material, was not fully
kept for the first held-out set. vexproof's plugin was visible, and never called, while 27 of the 36 projects were
labelled. At least 10 pasted updates passed details of held-out workloads to development, and development advised on
the server settings of one held-out workload. The full account is in
[docs/benchmark.md](../benchmark.md#how-separate-the-two-sides-were).
