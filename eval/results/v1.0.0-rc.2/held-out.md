# vexproof bench: held-out projects

All figures are for **held-out** projects. Bounds are approximate 95% upper bounds on the false-clear rate, assuming independent units; the per-group bound is the headline (ADR 0019).

| Measure | Result |
| --- | --- |
| Projects | 25 |
| Advisories | OSV PyPI snapshot 2026-12-30 (sha256 2210721ec864) |
| Alerts | 4219 |
| Clears | 16 (0 module-level, 16 package-level) |
| Independent groups | 3 |
| Clears contradicted by a production-shaped run | 3 (in 1 group(s)) |
| Clears with no run-time check (not in the bounds) | 0 |
| Clears on package versions no run installed (not in the bounds) | 0 |
| Loaded modules missing from a closure | 1193 |
| Clears on an advisory labelled reachable (among the 422 alerts that have labels) | 1 |
| Reported reachable, labelled reachable (among the 422 alerts that have labels) | 0 |
| Reported reachable, labelled not-reachable (among the 422 alerts that have labels) | 0 (0 on reviewed hops, 0 on certain ones) |
| Open, labelled reachable (among the 422 alerts that have labels) | 45 (0 with a verified pick) |
| Wrong clears, by a run or a label | 3 (in 1 group(s)) |
| Upper bound per group (headline) | 86.5% |
| Upper bound per clear | 41.7% |

A clear counts as not contradicted, not as proven: code no run exercised goes unseen, so read the bounds with the coverage figures below.

## Never loaded, but left open

For these alerts vexproof says "never loaded by your code" and still does not clear them. This checks that claim. It is **not** a false-clear rate: nobody was told that these are safe (ADR 0028).

| Alerts | Checked | Groups | Wrong | Wrong groups | Upper bound per group |
| --- | --- | --- | --- | --- | --- |
| Left open | 118 | 60 | 4 | 3 | 12.4% |
| Left open and cleared together | 134 | 63 | 7 | 4 | 13.9% |

77 more had no run that installed their package version, so nothing could check them.

- koboldai-client: GHSA-3rq5-2g8h-59hc in dnspython 2.2.1: loaded dns.asyncquery, dns.query
- koboldai-client: GHSA-45c3-73f7-pv4m in dnspython 2.2.1: loaded dns.name
- opencontracts: GHSA-f83h-ghpp-7wcc in pdfminer-six 20231228: loaded pdfminer.cmapdb
- opencontracts: GHSA-wf5f-4jwr-ppcp in pdfminer-six 20231228: loaded pdfminer.cmapdb

| Project | Selection | Alerts | Open | Clears | Groups touched | Contradicted | Missing from closure | Reachable, function ran | Sweep modules | Workload modules | Workload lines |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| asrt_speechrecognition | rule-v4 | 146 | 146 | 0 | 0 | 0 | 0 | 0/0 | 14/22 | 14/22 | 570/1800 |
| music-tag-web | rule-v4 | 165 | 165 | 0 | 0 | 0 | 6 | 0/0 | 121/125 | 108/125 | 5611/10526 |
| filecodebox | rule-v4 | 118 | 118 | 0 | 0 | 0 | 1 | 0/0 | 18/18 | 18/18 | 388/691 |
| openagents | rule-v4 | 46 | 37 | 9 | 1 | 0 | 0 | 0/0 | 1086/1099 | 121/1099 | 4259/13602 |
| honcho | rule-v4 | 56 | 56 | 0 | 0 | 0 | 1 | 0/0 | 17/17 | 16/17 | 843/2076 |
| koboldai-client | rule-v4 | 138 | 138 | 0 | 0 | 0 | 54 | 0/0 | 9/11 | 9/11 | 4339/10433 |
| webodm | rule-v4 | 131 | 131 | 0 | 0 | 0 | 1 | 0/0 | 186/189 | 175/189 | 5587/9462 |
| qodo-cover | rule-v4 | 177 | 177 | 0 | 0 | 0 | 467 | 0/0 | 14/15 | 14/15 | 638/923 |
| yamtrack | rule-v4 | 114 | 114 | 0 | 0 | 0 | 0 | 0/0 | 70/70 | 69/70 | 1753/3787 |
| instagraph | rule-v4 | 231 | 231 | 0 | 0 | 0 | 2 | 0/0 | 5/5 | 5/5 | 192/335 |
| tinypilot | rule-v4 | 23 | 23 | 0 | 0 | 0 | 67 | 0/0 | 50/51 | 47/51 | 747/2110 |
| swirl-search | rule-v4 | 316 | 316 | 0 | 0 | 0 | 25 | 0/0 | 44/88 | 79/88 | 5030/8048 |
| misago | rule-v4 | 187 | 187 | 0 | 0 | 0 | 0 | 0/0 | 806/807 | 770/807 | 15271/35420 |
| tradingview-webhook-bot | rule-v4 | 77 | 73 | 4 | 1 | 0 | 0 | 0/0 | 3/3 | 3/3 | 81/125 |
| evalai | rule-v4 | 149 | 149 | 0 | 0 | 0 | 261 | 0/0 | 199/294 | 19/294 | 9159/16996 |
| endurain | rule-v4 | 78 | 78 | 0 | 0 | 0 | 0 | 0/0 | 43/48 | 42/48 | 1642/3706 |
| qexo | rule-v4 | 111 | 111 | 0 | 0 | 0 | 0 | 0/0 | 71/74 | 65/74 | 3720/5139 |
| nextpy | rule-v4 | 715 | 715 | 0 | 0 | 0 | 2 | 0/0 | 649/902 | 248/902 | 1270/46448 |
| mwmbl | rule-v4 | 158 | 158 | 0 | 0 | 0 | 0 | 0/0 | 64/79 | 63/79 | 1607/10783 |
| zwift-offline | rule-v4 | 48 | 48 | 0 | 0 | 0 | 0 | 0/0 | 25/37 | 4/37 | 2349/5964 |
| pontoon | rule-v4 | 161 | 161 | 0 | 0 | 0 | 202 | 0/0 | 315/318 | 309/318 | 10453/18794 |
| opencontracts | rule-v4 | 391 | 391 | 0 | 0 | 0 | 41 | 0/0 | 127/130 | 119/130 | 3496/7180 |
| chatlm-mini-chinese | rule-v4 | 314 | 314 | 0 | 0 | 0 | 22 | 0/0 | 15/19 | 10/19 | 521/2417 |
| cloudproxy | rule-v4 | 48 | 48 | 0 | 0 | 0 | 0 | 0/0 | 16/17 | 16/17 | 547/900 |
| flask-restful-example | rule-v4 | 121 | 118 | 3 | 1 | 3 | 41 | 0/0 | 21/23 | 22/23 | 574/980 |

## Contradicted clears

- flask-restful-example: GHSA-3rq5-2g8h-59hc in dnspython 1.16.0 (package-level): loaded __patched_module_dns, __patched_module_dns.dnssec, __patched_module_dns.e164, __patched_module_dns.edns, __patched_module_dns.entropy
- flask-restful-example: GHSA-45c3-73f7-pv4m in dnspython 1.16.0 (package-level): loaded __patched_module_dns, __patched_module_dns.dnssec, __patched_module_dns.e164, __patched_module_dns.edns, __patched_module_dns.entropy
- flask-restful-example: GHSA-vvf4-9x63-8xvv in dnspython 1.16.0 (package-level): loaded __patched_module_dns, __patched_module_dns.dnssec, __patched_module_dns.e164, __patched_module_dns.edns, __patched_module_dns.entropy

## Labels

The dataset's advisory labels, each confirmed by a second method, read against the scan. A clear on an advisory labelled reachable is a wrong clear. An advisory labelled reachable that no alert raised was never seen, so no false-clear figure shows it.

Only 422 alerts have labels here: every clear and every "never loaded" claim, mixed with as many others. So these counts do not describe all alerts, and an advisory that no alert raised cannot show up (ADR 0030).

| Project | Labels | Clears, labelled not-reachable | Clears, labelled reachable | Clears, unknown or unlabelled | Open, labelled not-reachable | Reported reachable, labelled not-reachable | Labelled, never raised | Labelled reachable, never raised |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| asrt_speechrecognition | 19 | 0 | 0 | 0 | 18 | 0 | 0 | 0 |
| music-tag-web | 12 | 0 | 0 | 0 | 10 | 0 | 0 | 0 |
| openagents | 12 | 9 | 0 | 0 | 2 | 0 | 0 | 0 |
| honcho | 2 | 0 | 0 | 0 | 2 | 0 | 0 | 0 |
| koboldai-client | 13 | 0 | 0 | 0 | 11 | 0 | 0 | 0 |
| webodm | 13 | 0 | 0 | 0 | 11 | 0 | 0 | 0 |
| qodo-cover | 16 | 0 | 0 | 0 | 13 | 0 | 0 | 0 |
| yamtrack | 14 | 0 | 0 | 0 | 12 | 0 | 0 | 0 |
| instagraph | 15 | 0 | 0 | 0 | 19 | 0 | 0 | 0 |
| swirl-search | 18 | 0 | 0 | 0 | 13 | 0 | 0 | 0 |
| misago | 20 | 0 | 0 | 0 | 17 | 0 | 0 | 0 |
| tradingview-webhook-bot | 8 | 2 | 0 | 2 | 2 | 0 | 0 | 0 |
| evalai | 22 | 0 | 0 | 0 | 18 | 0 | 0 | 0 |
| endurain | 9 | 0 | 0 | 0 | 9 | 0 | 0 | 0 |
| qexo | 10 | 0 | 0 | 0 | 8 | 0 | 0 | 0 |
| nextpy | 47 | 0 | 0 | 0 | 64 | 0 | 0 | 0 |
| mwmbl | 17 | 0 | 0 | 0 | 13 | 0 | 0 | 0 |
| zwift-offline | 3 | 0 | 0 | 0 | 1 | 0 | 0 | 0 |
| pontoon | 11 | 0 | 0 | 0 | 10 | 0 | 0 | 0 |
| opencontracts | 95 | 0 | 0 | 0 | 89 | 0 | 0 | 0 |
| chatlm-mini-chinese | 23 | 0 | 0 | 0 | 23 | 0 | 0 | 0 |
| cloudproxy | 4 | 0 | 0 | 0 | 3 | 0 | 0 | 0 |
| flask-restful-example | 19 | 2 | 1 | 0 | 15 | 0 | 0 | 0 |

Clears on an advisory labelled reachable:

- flask-restful-example: GHSA-45c3-73f7-pv4m in dnspython 1.16.0

## Groups

| Package | Version | Clears | Projects | Deciding modules |
| --- | --- | --- | --- | --- |
| sqlparse | 0.4.2 | 9 | openagents | the whole package |
| black | 21.5b1 | 4 | tradingview-webhook-bot | the whole package |
| dnspython | 1.16.0 | 3 | flask-restful-example | the whole package |

## Target

target of ADR 0030 NOT met: never loaded, left open: 3 of 60 groups wrong, upper bound 12.4% (has to be below 10%); 3 wrong clears in 3 checked groups (thin evidence: fewer than 14)
