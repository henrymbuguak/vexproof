# Held-out evaluation of vexproof v1.0.0-rc.2: run record

Run and scored on 2026-12-31 by the Release evaluation session, under vexproof's
`docs/adr/0030-what-v1-has-to-show.md` and the dataset's `HELD-OUT.md`. `held-out.md` and `held-out.json`
are as `vexproof bench-score` wrote them.

## Target

Point 4 of ADR 0030, word for word:

> 4. **`v1.0.0` is released only if both hold** on those projects, for a frozen release candidate:
> - **"Never loaded" claims, left open:** the approximate 95% upper bound per group is below 10%.
> - **Clears:** none is wrong. If fewer than 14 groups could be checked, the release says plainly that the evidence for
>   clears is thin.
>
> | Wrong groups | Groups needed for a bound below 10% |
> | --- | --- |
> | 0 | 29 |
> | 1 | 46 |
> | 2 | 61 |
> | 3 | 76 |
> | 4 | 89 |

What `bench-score` printed, word for word:

> target of ADR 0030 NOT met: never loaded, left open: 3 of 60 groups wrong, upper bound 12.4% (has to be below 10%); 3 wrong clears in 3 checked groups (thin evidence: fewer than 14)

## Material

| Material | Commit |
| --- | --- |
| vexproof, tag `v1.0.0-rc.2` | `28058d41b2bd3b73db82dcdd726f034c494780b7` |
| py-reachability-bench | `714a575b160f83c6be8c89609543b4ab5c2295f9` |
| Seal 2 (workloads and observations), py-reachability-bench-sealed | `7514dc47e41083d17c2db8d3ce89382cc87a5712` |
| Seal 3 (labels), py-reachability-bench-sealed | `009eb24ac3d8e2158afa2445f9a7a1fd5849bab2` |

The OSV snapshot is `labels/osv-snapshot-2026-12-30.yaml` in the dataset, dated 2026-12-30.

## Hashes

| What | SHA-256 |
| --- | --- |
| Archive of Seal 2 (`git archive --format=tar <commit>`) | `84241282d391a69f5c28dd35c0b144955bac12329ab9a56c8a2437cb106be1d4` |
| Archive of Seal 3 (`git archive --format=tar <commit>`) | `cc6557b125ae31f8b30b3414c72975f4ca564ac128cc90c1ef3fe764cd503961` |
| OSV snapshot (zip) | `2210721ec864cd35cc003c09b4ed6a7d6bb268140ecd948e3961bf84c84ab796` |
| Complete output, `out.json` | `7161186938f62759a80f49705089e601a5af93743c4e33bfb92a94a70c2d9c45` |
| List, `list.csv` | `9cdabd39979bf73960fcdd5ce69a3132cab2d83d2ec4af2a301359298e4defc5` |
| Key, `key.json` | `56e5be580c8c93b98910686ab95589c71af067da353800d139d131097566eb50` |
| `held-out.md` | `579e37629ef21aa5264d59f8d52e8b2a30809fbec74993e1ec0069c16657fc92` |
| `held-out.json` | `3458845c5dcbb5f6dc29d93f206d5447e1793841b0180d5ade06a7e5f28812a3` |

The hashes of the seals, the snapshot, the output, the list and the key match the entries in the dataset's
`SEALED.md`. The list in the sealed commit of Seal 3 is identical to `list.csv`.

`out.json` (68,519,993 bytes) and `held-out.json` (773,689 bytes) are too large to commit here. They are
published, byte for byte, as files of the release
[`v1.0.0-rc.2`](https://github.com/henrymbuguak/vexproof/releases/tag/v1.0.0-rc.2). The other files are
beside this one.

Before publishing, the files were scanned with gitleaks. It flagged 37 places in `out.json`, 6 distinct
strings, and nothing in the other files. All 6 are in the public advisory texts of the OSV snapshot.

## Commands

All were run from the vexproof checkout, which was clean, with no `.env` file and no `VEXPROOF_*` variable.

| Step | Start (UTC) | End (UTC) | Exit code |
| --- | --- | --- | --- |
| Run | 2026-12-31 08:07:39 | 2026-12-31 09:42:00 | 0 |
| List | 2026-12-31 09:45 | 2026-12-31 09:45 | 0 |
| Score | 2026-12-31 11:07:59 | 2026-12-31 11:08:16 | 1 |

```bash
uv sync --frozen

caffeinate -i uv run --frozen vexproof bench-run ../py-reachability-bench --release --osv-snapshot ../py-reachability-bench/labels/osv-snapshot-2026-12-30.yaml --output ../out.json

uv run --frozen vexproof bench-list ../out.json --list ../list.csv --key ../key.json

uv run --frozen vexproof bench-score ../out.json --list ../list.csv --key ../key.json --observations ../sealed-3/observations --labels ../sealed-3/labels --markdown ../held-out.md --json ../held-out.json
```

`../sealed-3` is the sealed repository at the commit of Seal 3. Exit code 1 from `bench-score` means that
the target is not met.

Computer: macOS 27.3.1 (26C91), Apple silicon, uv 0.12.19, git 2.54.0 (Apple Git-157), syft 1.54.1,
Python 3.12.14.

## What happened

- **Attempts:** the run, the list and the score were each done once. There was no second attempt.
- **Projects that failed:** none of the 25.
- **Model calls:** none.
- **Missing observations:** none; `--allow-missing` was not used.
- **Projects with no alert on the list:** 2, filecodebox and tinypilot.
- **The list:** 422 alerts, 211 scored and 211 others. There were not fewer other alerts than scored ones.
- **Known gap, as Seal 3 names it:** "one workload of seal 2 left part of its application unexercised. It
  stays as sealed, and the commit records it."
