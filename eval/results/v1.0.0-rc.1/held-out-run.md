# Held-out evaluation of vexproof v1.0.0-rc.1: run record

Run on 2026-12-30 (UTC+3) by the Release evaluation session, under vexproof's
`docs/adr/0028-evaluation-rules.md` and the dataset's `HELD-OUT.md`. The reports beside this file,
`held-out.md` and `held-out.json`, are as `vexproof bench` wrote them.

## Summary

- The run without a model finished on all 36 projects, with exit code 1: some clears were wrong, and
  some modules that loaded were missed.
- **Headline, the 25 projects chosen by rule: the false-clear upper bound per group is 86.5%.** It rests
  on 7 clears in 3 groups, of which 4 clears in 1 group were wrong. With so few clears, the bound says
  little.
- **The run with a model, on 10 projects, was not done, because of cost.** There are no held-out figures
  for reachable verdicts or false alarms made with a model.

## Material

| Repository | Commit |
| --- | --- |
| vexproof, tag `v1.0.0-rc.1` | `4afe4129362b613bc191c7acbf0951fc787dc0b0` |
| py-reachability-bench | `a028309258a1aa0b32275593a7893fde5b8d81c0` |
| py-reachability-bench-sealed | `8f0b7ae39dd3e875093ffd49e9aed0f09d501ec5` |

**Seal check, before the run:** `git archive --format=tar <sealed commit> | shasum -a 256` gave
`38844833add1148d428ccdfd8b1f6f52b9d5658326ba170ee5ed209e9e3c82ae`. This is the value of Seal 1 in
`SEALED.md` on the dataset's main branch.

All 36 projects have observations and labels, including the 11 picked by hand. `--allow-missing` was not
used. `HELD-OUT.md` mentions 13 held-out projects chosen by hand; the pins, Seal 1 and ADR 0028 have 11,
and 11 were scored.

## Computer

macOS 27.3.1 (26C91), Apple silicon. uv 0.12.19, git 2.54.0 (Apple Git-157), syft 1.54.1. vexproof ran on
Python 3.12.14, installed with `uv sync --locked --all-groups`; the system Python was 3.14.7. The three
clones were clean, vexproof had no `.env` file, and no `VEXPROOF_*` variable was set.

## Run without a model: all 36 projects

From the vexproof clone, started under `caffeinate -i` with output sent to a log:

```bash
uv run vexproof bench ../py-reachability-bench --role held-out --release --no-model \
  --observations ../py-reachability-bench-sealed/observations \
  --labels ../py-reachability-bench-sealed/labels \
  --scans .vexproof-cache/held-out --markdown held-out.md --json held-out.json
```

| Pass | Start (UTC) | End (UTC) | Exit code | Scanned | Failed |
| --- | --- | --- | --- | --- | --- |
| 1 | 2026-12-29 23:46:58 | 2026-12-30 00:53:06 | 1 | 36 | 1: readthedocs (hand) |
| 2 | 2026-12-30 00:53:46 | 2026-12-30 01:11:23 | 1 | readthedocs only | 0 |

**The one rerun.** In pass 1, readthedocs failed with `ReadTimeout: The read operation timed out`, a network
error. The same command was run again for that reason. It reused the other 35 saved scans, whose SHA-256
values were the same before and after. The published reports are those of pass 2. No figure for the 25
projects chosen by rule changed. For the 11 picked by hand, "never loaded, left open" went from 1 wrong of
69 checked (upper bound per group 11.1%) to 13 wrong of 94 (26.2%).

Cost of model calls: $0.

### False clears

| | Chosen by rule (headline) | Picked by hand |
| --- | --- | --- |
| Projects scored | 25 | 11 |
| Projects failed | 0 | 0 |
| Alerts | 4,003 | 1,910 |
| Clears checked | 7 | 0 |
| Groups | 3 | 0 |
| Wrong clears | 4, in 1 group | 0 |
| **Upper bound per group** | **86.5%** | 100% (no clears to measure) |

- The 4 wrong clears are package-level clears of `black` 21.4b1 in openapi-python-client. A
  production-shaped run loaded the package. One of the 4 advisories is also labelled reachable.
- 70 more clears are in no bound, because no run installed those package versions: 25 on projects chosen
  by rule (openapi-python-client 24, simple-login-app 1) and 45 on one picked by hand (fastapi-realworld).

### Never loaded, left open

These alerts are ones vexproof calls "never loaded by your code" and does not clear. This is not a
false-clear rate.

| | Chosen by rule | Picked by hand |
| --- | --- | --- |
| Alerts checked | 229 | 94 |
| Groups | 102 | 47 |
| Wrong | 20, in 11 groups | 13, in 7 groups |
| Upper bound per group | 17.2% | 26.2% |

216 more, over all 36 projects, could not be checked, because no run installed their package version.

### Other figures, over all 36 projects

- 805 modules that loaded were missing from a closure.
- 7 advisories labelled reachable raised no alert.
- No alert was reported reachable. 1,539 open alerts are labelled reachable.

`held-out.md` and `held-out.json` also print some figures over all 36 projects together. The headline is
the one for the 25 projects chosen by rule.

## Run with a model: not done

ADR 0028 also sets a run with a model on 10 projects chosen by rule, expected to cost about $10 and capped
at $15. The project's owner decided not to run it, because of cost. The decision was made on 2026-12-30,
after the results above were known and before any run with a model. This departs from ADR 0028.

The sign-in was checked by looking up `claude-haiku-5-5` and `claude-sonnet-5-5` with the SDK's
`models.retrieve`, which is free. No held-out material was sent to a model, and $0 was spent. There is no
`held-out-reviews.md` or `held-out-reviews.json`.
