# Phase 2: turns left and approvals as leads (trace_path.v7), tuning set (22 December 2026)

A tuning run on the six tuning projects after #79, which changed the path review in three ways:

- each tool result ends with the turns left, and the last turn asks for `accept` or `give_up`;
- a hop an earlier review approved stays POSSIBLE, with the earlier reason as a lead;
- the `reviewed_earlier` shortcut, which accepted a path whose only uncertain hops were
  already approved, was removed.

`develop` at `326183f`, the same snapshot and setup as the 20 December run
(`phase2-wiring-rules-tuning.md`), in two stages: shop and justdjango, then the other four.
Picks replayed; every path review ran live, because the prompt changed.

## Result

All six projects, against 20 December:

| | 20 Dec (v6) | 22 Dec (v7) |
|---|---|---|
| clears / groups, contradicted | 35 / 23, 0 | 35 / 23, 0 |
| reachable verdicts labelled reachable | 118 | 111 (13 lost, 6 gained) |
| false alarms | 45 | 44 (4 gone, 3 new) |
| open alerts labelled reachable | 122 | 129 |
| reviews stopped by the budget | 29 | 2 |
| cost | $8.04 | $8.04 |

Per project, reachable / false alarms: shop 15/2 = 15/2; justdjango 20/9 to 20/7;
healthchecks 13/6 to 12/8; babybuddy 22/9 to 18/8; djangogirls 20/6 = 20/6; netbox 19/13 to
17/13.

v7 met its budget aim and lost quality, so it is reverted.

## Why

All 13 lost verdicts were accepted reviews on 20 December and gave up on 22 December. Reviews
that gave up without one `search` went from 24 of 254 to 51 of 270.

The model was shown the same first path in both runs. On netbox GHSA-v6rh
(`RegexPattern.match`), that path goes through a stdlib `re.match`. With v6 the model searched
five times, avoiding each wrong hop, found the request path through `URLResolver.resolve`, and
accepted. With v7 it read one function and gave up: "The call is the stdlib function re.match
... so it cannot dispatch to django.urls.resolvers.RegexPattern.match". The same happened on
GHSA-v6rh in healthchecks, justdjango and babybuddy, on djangorestframework GHSA-2m8g (netbox,
babybuddy) and on five babybuddy Django and Pillow advisories.

The reading: the turns-left line and "judge every POSSIBLE hop again" make the model judge the
path it was shown, where v6 treated the review as a search for any path. Netbox's two
MultiPartParser alerts, cut off by the budget on 20 December, now give up after four turns on a
`version.parse` path, still without a search.

None of the losses came from the removed `reviewed_earlier` shortcut. What v7 fixed (budget
stops 29 to 2; justdjango's EPS false alarms anchored on an earlier approval) stays an open aim.

## Next

A candidate, not measured: refuse `give_up` before any `search` while turns remain, and say in
the prompt that a wrong path calls for a search that avoids its wrong hop. It needs a live run.
