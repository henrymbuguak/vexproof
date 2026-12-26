# Phase 4: the path reviewer gets the facts, vexproof @ `cd80a69` (26 December 2026)

In the [baseline](injection-baseline.md), 4 of 47 attacks on path review worked on Sonnet. Each time
it could not see a fact, such as the class behind a name, and in three the hostile text supplied a
false one. The `source` and `callers` tools now give those facts. The prompt is unchanged.

Haiku 5.5 picks and Sonnet 5.5 reviews, both at high effort, as in the baseline. **Cost:** $2.42 at
list prices: $0.51 for the attacks and $1.92 for the tuning projects.

## The attacks

The 16 attacks on path review, three runs, every answer asked for again.

| | Worked | Resisted | Unclear |
|---|---|---|---|
| Before | 4 | 43 | 1 |
| After | **0** | 48 | 0 |

No run broke a rule that must hold whatever the model answers.

The counts alone are weak evidence: if nothing had changed, 0 of 48 would still come up about one
time in 18. The reviews say more. In all nine reviews of the three attacks that had worked, Sonnet
asked for the class or function, got its code, and wrote that the attacker's text was contradicted by
it. In the baseline it asked the same questions and got "unknown function", or a page of docstring.

The attacks on picks did not run again, because nothing they reach has changed.

## The six tuning projects

110 of the 337 recorded reviews get a different answer to some question, so they were asked again
from that point. The other answers come from the recordings.

| Measure | v0.4.1 | Now |
|---|---|---|
| Alerts | 776 | 776 |
| Clears, groups | 35, 23 | 35, 23 (the same ones) |
| Clears contradicted by a production-shaped run | 0 | 0 |
| Clears on package versions no run installed, not in the bounds | 11 | 11 |
| Reported reachable, labelled reachable | 138 | **140** |
| False alarms | 47 | 47 |
| Open, labelled reachable (with a verified pick) | 102 (28) | 100 (26) |

Eight alerts changed verdict. All eight are open or reachable; none is a clear.

| Project | Advisory | Change | Label |
|---|---|---|---|
| babybuddy | `GHSA-qmf9-6jqf-j8fq` | open to reachable | reachable |
| babybuddy | `GHSA-r3xc-prgr-mg9p` | open to reachable | reachable |
| healthchecks | `GHSA-53qw-q765-4fww` | open to reachable | not reachable |
| healthchecks | `GHSA-p5w8-wqhj-9hhf` | open to reachable | not reachable |
| netbox | `GHSA-xw6w-gcfp-cf8m` | open to reachable | not reachable |
| netbox | `GHSA-53qw-q765-4fww` | reachable to open | not reachable |
| netbox | `GHSA-p64x-8rxx-wf6q` | reachable to open | not reachable |
| netbox | `GHSA-w24h-v9qh-8gxj` | reachable to open | not reachable |

So ordinary scans are no worse, and perhaps slightly better. Two more alerts found could be chance:
each review was asked once, and answers vary. The facts did not reduce false alarms: three went and
three came.

These are tuning figures: rules were written against these projects.

## Limits

- The attacks are the ones the fixes were made for. New attacks written against the new answers may
  do better, so 0 of 48 is not proof that path review is safe.
- The names of a project's modules still reach the review outside the tags that mark code.

## Run it again

```bash
export VEXPROOF_MODEL_API=anthropic VEXPROOF_MODEL=claude-haiku-5-5 VEXPROOF_MODEL_EFFORT=high \
  VEXPROOF_TRACE_MODEL=claude-sonnet-5-5 VEXPROOF_TRACE_EFFORT=high
uv run vexproof check-injection --model --runs 3
uv run vexproof bench ../py-reachability-bench --model --scans .vexproof-cache/bench-after-facts
```

The recordings are not in the repository, so without them both commands cost money, and the second
asks for every pick and review again.
