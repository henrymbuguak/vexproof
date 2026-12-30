# ADR 0028: The rules of the held-out evaluation, fixed before it runs

**Status:** accepted · **Date:** 2026-12-26 · Extends ADR 0019 and ADR 0020 · Evidence:
`eval/results/outside-scans.md`, `eval/results/tuning-53425f4.md`

## Context

The held-out projects are scored once and the result is published unchanged (ADR 0019). Every choice
that could bend the result has to be made, and published, before anyone sees one. Three facts shaped
these rules:

- **The false-clear rate needs no model.** A model may block a clear and never enable one (ADR 0020).
  On the tuning set, scans with and without a model give the same 35 clears.
- **Path review is 97% of the cost.** The six tuning projects cost $7.67, so
  all 36 held-out projects would cost about $46, or $37 without investigations.
- **There may be few clears.** Of 12 projects outside the benchmark, 11 had none, because code they
  reach loads modules by a computed name. A bound that rests on a handful of clears says little.

## Decision

1. **The false-clear rate is measured on all 36 held-out projects, without a model.** The 25 chosen
   by rule give the headline, per group. The 11 picked by hand are reported beside it, never pooled.
2. **Reachable verdicts and false alarms are measured on 10 projects, with a model:** the 10 chosen by
   rule whose pinned commits have the lowest SHA (`vexproof bench --sample 10`). The pins were
   published before this rule, and a SHA says nothing about the code. Reviews run at the default
   models and effort, without investigations, which changed no verdict on the tuning set
   (`eval/results/phase2-investigation-tuning.md`) and are off by default from `v1.0.0`. Spending
   stops at $15 (`--max-usd 15`).
3. **A second figure checks the analysis where vexproof did not rely on it.** For many open alerts
   the scan says "never loaded by your code" and still does not clear them. The same runs and labels
   check that claim, with the same groups and bounds. It is reported under its own name, never added
   to the false-clear rate, and published whatever it shows. It may be worse than the rate for
   clears, since these are the alerts vexproof was unsure about.
4. **What counts as wrong:** a clear, or a never-loaded claim, is wrong if a production-shaped run
   loaded a module that decides it, or if a label calls the advisory reachable.
5. **A project that fails is reported as failed** and is in no figure. Nothing replaces it, in the
   sample either. It is run again only after a network or API error, and that is stated.
6. **Nothing changes after the freeze.** Code, prompts, settings, models and these rules are those of
   the release candidate's tag. If the evaluation shows a wrong clear, it is published with its cause.
   The fix may go into `v1.0.0`, and the figure stays labelled as measured before it.
7. **The runs belong to a separate session** (the dataset's `HELD-OUT.md`), after the labels are sealed.
   The 25 projects chosen by rule have labels before the seal; which of the other 11 do is stated.

## Commands

These belong to `v1.0.0-rc.1`. The next held-out set is evaluated in three separate steps, with the commands in
[ADR 0030](0030-what-v1-has-to-show.md#commands), and `vexproof bench` now scores tuning projects only.

`DATASET` is the public benchmark at the commit the seal names. `SEALED` is the sealed repository at
the sealed commit: the held-out observations and labels are only there. If a project lacks either
observation, or a project chosen by rule lacks labels, the run stops before any scan. A gap that
Curation has explained is allowed by name (`--allow-missing NAME`), and the published result says so.

The false-clear rate and the second figure, on all 36 projects:

```bash
uv run vexproof bench DATASET --role held-out --release --no-model \
  --observations SEALED/observations --labels SEALED/labels \
  --scans .vexproof-cache/held-out --markdown held-out.md --json held-out.json
```

The reachable verdicts, on 10 projects. The models are named, so that no setting on the computer that
runs it can change them:

```bash
VEXPROOF_MODEL_API=anthropic VEXPROOF_MODEL=claude-haiku-5-5 VEXPROOF_MODEL_EFFORT=high \
  VEXPROOF_TRACE_MODEL=claude-sonnet-5-5 VEXPROOF_TRACE_EFFORT=high VEXPROOF_MODEL_MODE=cache \
  uv run vexproof bench DATASET --role held-out --release --sample 10 \
  --observations SEALED/observations --labels SEALED/labels \
  --model --no-investigate --max-usd 15 \
  --scans .vexproof-cache/held-out --markdown held-out-reviews.md --json held-out-reviews.json
```

## Consequences

- With `--max-usd`, the cap in dollars replaces the token limit of each scan (1,000,000 by default).
  Three of the six tuning projects need more than that for picks and reviews (five with
  investigations), so the default would have cut them short; the published tuning runs raised it by
  hand.
- The evaluation costs about $10 instead of about $46. The reachable figures rest on fewer projects,
  and the report says so.
- On the tuning set the second figure covers 33 alerts in 15 groups, none wrong (18.1% per group), and
  together with the clears 68 in 38 groups (7.6%). 22 more could not be checked, because no run
  installed their package version.
- The cap counts each paid call when its answer arrives. Calls already on their way still finish, so
  the total can pass the cap by the cost of a few calls. The project being scanned then is reported
  as failed, since part of it was never asked.

## What happened (added 2026-12-30)

- The run without a model was done once on `v1.0.0-rc.1`: 4 of 7 checked clears were wrong, in 1 of 3 groups, an
  upper bound of 86.5% per group. The files are in `eval/results/v1.0.0-rc.1/`, and the cause is in
  [docs/benchmark.md](../benchmark.md#held-out-results).
- **Rule 2 was not carried out.** The project's owner decided against the paid run because of its cost, after the
  first result was known. No held-out figure for reachable verdicts or false alarms exists, and none is claimed.
- One project was run a second time after a network timeout, as rule 5 allows.
- The separation between labelling and development, which these rules build on, was not complete
  ([ADR 0019](0019-held-out-benchmark-split.md)).
