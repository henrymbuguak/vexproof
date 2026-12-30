# All 42 projects of the benchmark, scanned again (30 December 2026)

**Not a held-out result.** Every one of these projects had been seen: 6 were used to write vexproof's rules, and the
other 36 were published with the evaluation of `v1.0.0-rc.1`, whose findings were then used to fix it. The scan shows
what stops vexproof from clearing alerts, as evidence for [ADR 0030](../../docs/adr/0030-what-v1-has-to-show.md).

vexproof at 2baebbf (the code of `v0.6.0` with later dependency updates), without a model. Dataset at
`dad87a5`, with the observations and labels of its release `seal-1`. OSV snapshot of 2 December 2026.

| | Alerts | Checked by a run | Groups | Wrong | Bound per group |
| --- | --- | --- | --- | --- | --- |
| Cleared | 103, on 6 projects | 37 | 24 | 0 | 11.7% |
| Never loaded, left open | 341 | 263 | 94 | 2, in 2 groups | 6.5% |
| Never loaded, left open, on the 25 projects chosen by rule | | 170 | 72 | 2, in 2 groups | 8.5% |

- Of 6,689 alerts, 103 are cleared. The 66 clears that no run checked are for packages the runs did not install.
- On the 25 projects chosen by rule, 2 clears in 1 group could be checked.
- The two wrong claims are django-celery-results on defectdojo and protobuf on photonix.
- The runs loaded 439 modules that the scans had not counted as loaded.

## What blocks a clear

40 of the 42 projects reach an import by a computed name. The other two, shop and justdjango, have no blocker at all.

| | |
| --- | --- |
| Libraries with such an import, over all projects | 181 |
| Median per project | 14 |
| Projects that would open up if every library were covered by a rule | 8, with 61 of the 341 alerts |
| Libraries to review for those 8 | 80 |

The other projects also have such imports in their own code, or an inventory that could not be completed.
