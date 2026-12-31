# ADR 0030: What `v1.0.0` has to show on projects not seen before

**Status:** accepted · **Date:** 2026-12-30 · Extends ADR 0019 and ADR 0028 · Evidence:
[`eval/results/used-projects-2baebbf.md`](../../eval/results/used-projects-2baebbf.md)

## Context

The held-out evaluation of `v1.0.0-rc.1` found 4 wrong clears among the 7 that could be checked. `v1.0.0` waits for a
better result on new projects, but nobody had said what counts as better. That has to be fixed before anyone sees
the result.

A new run alone would prove little, because vexproof clears so little. The 25 projects chosen by rule gave 3 groups
of clears that could be checked, and `v0.6.0` leaves 1. Without a single wrong clear, 3 groups support a bound of only
63%. A 19% bound takes 14 groups, or about 115 projects at that rate.

The scan of all 42 used projects shows why. One import by a computed name in code that is reached blocks every
module-level clear in a project (ADR 0008), and 40 of the 42 projects have one. They come from 181 libraries, so
rules written library by library would not change this much.

The same scan makes a second statement far more often. For 341 alerts it says "never loaded by your code" and leaves
them open. Runs could check 263 of these, in 94 groups. ADR 0028 already measures it, under its own name.

## Decision

1. **Clears stay as strict as they are.** An import by a computed name still blocks them. Assumed clears stay
   rejected (ADR 0022): `v1.0.0-rc.1` had 33 of 323 "never loaded" claims wrong on the held-out projects.
2. **The "never loaded" claim becomes a result of its own, and the main one that `v1.0.0` is judged by.** vexproof
   shows these alerts as "probably not loaded" and keeps them open. They are never exported as `not_affected`,
   cannot be proposed or approved as clears, and are not described as safe.
3. **The next held-out set has 25 new projects,** chosen by a new version of the selection rule that is frozen before
   its search runs. The number is fixed: none is added or replaced after a result is known.
   If the search finds fewer than 25, the set is the projects it found, and point 4 applies to them unchanged. The
   number found is published before any workload is written. *(Added on 2026-12-30, before the search ran.)*
4. **`v1.0.0` is released only if both hold** on those projects, for a frozen release candidate:
   - **"Never loaded" claims, left open:** the approximate 95% upper bound per group is below 10%.
   - **Clears:** none is wrong. If fewer than 14 groups could be checked, the release says plainly that the evidence for
     clears is thin.

   | Wrong groups | Groups needed for a bound below 10% |
   | --- | --- |
   | 0 | 29 |
   | 1 | 46 |
   | 2 | 61 |
   | 3 | 76 |
   | 4 | 89 |

5. **What counts as wrong does not change** (ADR 0028, rule 4): a production-shaped run loaded a module that decides the
   claim, or a label calls the advisory reachable. Groups and bounds are computed as before.
6. **Runs are sealed before the evaluation, and labels are written blind after it.** Labelling every advisory took 5,474
   labels for the first set, and most of them decided nothing here. Instead:
   - The workloads and observations are sealed first, as before.
   - The evaluation runs once. The hash of its unscored output is published before any labelling.
   - The evaluation session lists every claim and clear, mixed in random order with as many other alerts from the same
     projects. The list does not say which is which, and Curation labels all of it without being told.
   - Only then is the result scored, and published unchanged.
7. **Reachable verdicts are not part of the target.** They need a paid run, which would be a decision of its own.
8. **Everything else in ADR 0028 stays,** and so do the dataset's rules for keeping the two sides apart
   (`HELD-OUT.md`).

## Outcome

*(Added on 2026-12-31, after the evaluation.)* `v1.0.0-rc.2` missed both parts of the target. Of the "never loaded"
claims, 4 of 118 were wrong, in 3 of 60 groups: a bound of 12.4%. Of the clears, 3 of 16 were wrong, in 1 of 3 groups. The
result is published unchanged in [`eval/results/v1.0.0-rc.2/`](../../eval/results/v1.0.0-rc.2/held-out-run.md), with the causes in
[docs/benchmark.md](../benchmark.md#held-out-results). `v1.0.0` waits, and the 25 projects are tuning projects now.

## The next set

*(Added on 2026-12-31, after that set was chosen and before any workload for it was sealed.)* The third held-out set is the 25
projects that version 5 of the selection rule chose. Points 4 to 8 apply to it unchanged, for `v1.0.0-rc.3`: the same target, one run,
and a result that is published whatever it says. The published result will say that it is the second attempt at this
target, because trying again gives luck another chance.

## Commands

*(Added on 2026-12-30, before the search for new projects ran.)* Three commands carry out point 6. The release
evaluation session runs them from a clean checkout of the release candidate's tag. `DATASET` is the public benchmark at
the commit that the first seal names, `PIN` is the file there that pins the OSV snapshot, and `SEALED` is the sealed
repository at the commit of the second seal.

**1. Run,** after the workloads and observations are sealed. The command has no option for observations or labels, and
shows no result. It prints the output's SHA-256, which is published:

```bash
uv run vexproof bench-run DATASET --release --osv-snapshot PIN --output out.json
```

If the machine or the network fails, `--after out.json --reason "..." --output out-2.json` keeps the projects that
finished, and scans the rest. A project that failed is scanned again only if `--retry NAME` says so. The first
attempt's hash and the reason stay in the output.

**2. List.** This draws the list that Curation labels, and prints the hashes of the list and of the key, which are
published. Curation never gets the key or the output:

```bash
uv run vexproof bench-list out.json --list list.csv --key key.json
```

**3. Score,** after the labels are sealed. This refuses files that do not belong together, a project without
observations, and a listed alert without a confirmed label:

```bash
uv run vexproof bench-score out.json --list list.csv --key key.json \
  --observations SEALED/observations --labels SEALED/labels --markdown held-out.md --json held-out.json
```

- **What is on the list:** every clear, every "never loaded" claim, and as many other alerts from the projects that have
  one of those. Clears and claims that no run can check are listed too.
- **How it is drawn:** by the SHA-256 of a random seed and each alert. The seed is in the key, so anyone can draw the
  same list again once the key is published.

## Consequences

- `v1.0.0` promises less than was planned: an order in which to look at alerts, and a few strict clears. It does not
  promise to clear most alerts.
- **The target can be missed.** With about 70 groups at most 2 may be wrong. If the true rate is 2%, that happens about
  83% of the time; at 5%, about 31%. `v1.0.0-rc.1` had 11 wrong groups in 102 on the projects chosen by rule.
- A missed target is published like any other result. Those projects then become tuning projects, and `v1.0.0` waits.
- Labels written after the run cost less, but they no longer show reachable advisories that no alert raised. No figure
  for those will exist on the new set.
- Labels written after the run rest on Curation not knowing which alerts are claims. The mixed list protects that only
  in part, since a labeller may guess.
- Still to do before a release candidate is frozen: show the new result in the command line, web app, MCP server and
  reports, and look into the modules that runs loaded and the scan missed.
