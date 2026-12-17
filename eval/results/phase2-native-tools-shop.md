# Phase 2: path review on native tool calls, shop @ `1aa90f67f455` (17 December 2026)

The first live run of `trace_path.v4` (#65): path review on Claude as one growing conversation of
native tool calls, the latest message the cache point. Claude Sonnet 5.5, effort `high`, the
dataset's pinned OSV snapshot, `develop` at `3588e59`:

```bash
VEXPROOF_MODEL_API=anthropic VEXPROOF_MODEL=claude-sonnet-5-5 VEXPROOF_MODEL_EFFORT=high \
  uv run vexproof bench ../py-reachability-bench --project shop --model --rescan
```

The 52 symbol picks replayed from the Phase 0 recordings (`symbol_pick.v1` is unchanged), so
only path review called the model. Compared with Phase 0's Sonnet 5.5 run on the same scan
(`claude-tiers-shop-1aa90f6.md`, `trace_path.v3`, no caching):

| Path review | Phase 0 (`v3`, JSON actions) | Now (`v4`, tool calls) |
| --- | --- | --- |
| Calls | 100 | 53 |
| Input billed at full rate | 256,775 | 130 |
| Cache writes / cache reads | 0 / 0 | 54,494 / 167,527 |
| Output | 54,366 | 13,969 |
| Cost at list prices | $1.057 | $0.293 |

Cache reads appear in the usage records, as the Phase 2 item asks: after a review's first turn,
everything it has sent before is read from the cache, and almost nothing is billed at the full
input rate. Output fell too: the model no longer restates a JSON object, and it needed about half
as many steps.

The verdicts match. 14 clears, all labelled not-reachable, none contradicted. 17 alerts reachable,
as in Phase 0: 13 by paths of certain hops, 4 accepted after review (GHSA-5hg3-6c2f-f3wr,
GHSA-frmv-pr5f-9mcr, GHSA-qw25-v68c-qjf3 and GHSA-wh4h-v3f2-r2pp, all Django, all labelled
reachable). The `FilteredRelation` path (GHSA-6w2r-r2m5-xq5w, labelled not-reachable) stays open,
as Sonnet left it in Phase 0. No refusals, cut-off replies or model errors.

One scan is one data point. The cost of the other tuning projects, and the other tiers, come with
the benchmark runs later in Phase 2.
