# How vexproof is measured

vexproof says two things that can be wrong: "this alert cannot affect you" and "your code reaches this
bug". This page explains how both are checked, what the figures are today, and how to get the same
figures yourself.

## The short version

- The projects under test **really run**, in Docker, and a record is kept of what they load and execute.
- Each advisory also has a **label**: reachable, not reachable or unknown, with evidence.
- `vexproof bench` compares vexproof's answers with both. It is one command, and the main figure needs
  no model and costs nothing.
- Rules are written against six **tuning** projects. The headline comes from **held-out** projects, which vexproof is
  scored on once. That was done twice, on different projects. **4 of 7 checked clears were wrong on 30 December 2026,
  and 3 of 16 on 31 December.** The second result missed the target for `v1.0.0`.

## What the figures are checked against

Everything vexproof is checked against lives in a separate repository,
[py-reachability-bench](https://github.com/henrymbuguak/py-reachability-bench), which contains nothing of
vexproof's.

| Material | What it is |
| --- | --- |
| Pinned projects | 67 open-source projects, nearly all web applications, each at one commit |
| Import sweep | The project starts, then every production module is imported. It shows which modules can load |
| Workload | A script does what users and admins do: sign in, browse, upload, check out. It shows which functions run |
| Labels | For each advisory and installed package: `reachable`, `not-reachable` or `unknown`, with evidence and a second method that confirms it |
| Advisory snapshot | One dated copy of the OSV database, checked by SHA-256, so a later run sees the same alerts |

**Who writes the labels.** AI agent sessions kept apart from vexproof's development, and never working from its
output ([HELD-OUT.md](https://github.com/henrymbuguak/py-reachability-bench/blob/main/HELD-OUT.md)). The
separation [was not complete](#how-separate-the-two-sides-were). When
two methods disagree, the label is `unknown`. Every reachable label, every label about native code, and at
least one in ten of the others is also checked by a run of its own.

**What a label does not say.** `reachable` means that the vulnerable function runs in production. It does not
mean that an attacker can exploit it.

### How separate the two sides were

One person maintains both vexproof and the dataset, and AI agent sessions did the work on each side. Until 30
December this page said that the labelling sessions never see vexproof. That was not exact:

- **vexproof's plugin was switched on while most held-out labels were written.** From 26 to 30 December 2026, when 27
  of the 36 held-out projects got their labels, the labelling session and its second readers could see the names
  of vexproof's tools and their short instructions. The sessions' records show no call to any of them.
- **vexproof's development session wrote part of the harness** that records the runs, and the first workloads for shop
  and justdjango came from this repository.
- **Details of held-out workloads reached the development sessions.** Between 3 and 12 December the maintainer pasted at
  least 10 progress updates from the labelling side that held such details, four of them on 12 December. One, on 8
  December, also said how a held-out project's packaging advisories had been labelled.
- **vexproof's development session influenced one held-out workload.** On 16 and 17 December the two sides messaged each
  other directly about requests that stalled. The final server settings of that workload follow the development
  session's advice. The labelling side reports that the recorded functions and modules did not change.

What this touches: the four wrong clears in the held-out result were found by runs, which recorded that the
modules loaded, and not by labels. Of the 33 wrong "never loaded" claims, 22 were found by runs and 11 by labels.
The figures are published as measured.

**The second held-out set, 31 December.** The labelling side recorded that no vexproof plugin, skill or MCP server was
available to it or to its second readers. No detail of a held-out workload or label reached vexproof's development session
before the results were public. Two limits remain:

- The rule was that the two sides talk only in public issues and pull requests. The maintainer also carried short
  messages between the sessions: status, hashes and links.
- vexproof's development session wrote the instructions for the evaluation session and part of those for the
  labelling session, and checked the public seal entries. It looked at commit details and file hashes in the sealed
  repository, and not at any file.

## The two groups of projects

| | Tuning | Held-out, first set | Held-out, second set |
| --- | --- | --- | --- |
| Projects | 6 | 36: 25 chosen by a fixed rule, 11 picked by hand | 25 others, chosen by a fixed rule |
| Used to write vexproof's rules and prompts | Yes | Not before it was scored | Not before it was scored |
| Runs | Public | Sealed before the evaluation, [public since](https://github.com/henrymbuguak/py-reachability-bench/releases/tag/seal-1) | Sealed before the evaluation, [public since](https://github.com/henrymbuguak/py-reachability-bench/releases/tag/seal-2) |
| Labels | Public | Sealed with the runs | Written blind after the evaluation ran, sealed before scoring, [public since](https://github.com/henrymbuguak/py-reachability-bench/releases/tag/seal-3) |
| Scored | On any day, by anyone | Once, `v1.0.0-rc.1` | Once, `v1.0.0-rc.2` |

Good results on tuning projects are expected, since the rules were written against them. They show that
nothing is broken. Only held-out projects say how vexproof does on code it was not built for, and only those
chosen by rule give the headline. The 11 picked by hand were scanned early on, to see whether the
benchmark was feasible, so they are reported apart.

## Results today

The held-out results come [further down](#held-out-results), and they are much worse. First, `v0.7.0` on the six tuning projects, 776 alerts:

| Measure | Result |
| --- | --- |
| Clears | 34, in 22 groups |
| Clears contradicted by a run, or on an advisory labelled reachable | **0** |
| **Upper bound on the false-clear rate, per group (the headline measure)** | **12.7%** |
| Upper bound per clear | 8.4% |
| Reported reachable, labelled reachable | 140 |
| Reported reachable, labelled not reachable (false alarms) | 47 |
| Left open, labelled reachable | 100 |
| Advisories labelled reachable that raised no alert | 0 |
| "Never loaded" claims on open alerts | 29 checked, in 13 groups, 0 wrong (bound 20.6%) |

The full record is in [tuning-9a9cb5d.md](../eval/results/tuning-9a9cb5d.md).

### Held-out results

A third set of 25 projects is chosen. `v1.0.0-rc.3` will run on it once, with the same target
([ADR 0030](adr/0030-what-v1-has-to-show.md)). It has not run yet.

#### Second set: `v1.0.0-rc.2`, 31 December 2026

Run once, without a model, on 25 projects chosen by rule. No project failed.

| Measure | Result | Target ([ADR 0030](adr/0030-what-v1-has-to-show.md)) |
| --- | --- | --- |
| Alerts | 4,219 | |
| Clears, all checked by a run | 16, in 3 groups | |
| **Wrong clears** | **3, in 1 group** | None: **missed** |
| Upper bound on the false-clear rate, per group | 86.5% | |
| "Never loaded" claims on open alerts, wrong | 4 of 118, in 3 of 60 groups | |
| **Upper bound on those claims, per group** | **12.4%** | Below 10%: **missed** |
| "Never loaded" claims not checked: no run installed the package version | 77 | |

So `v1.0.0` is not released. 1,193 modules that loaded were missing from what vexproof thought could load.

**Why the three clears were wrong.** All are for `dnspython` 1.16.0 in flask-restful-example, which installs
`eventlet`. `eventlet` loads `dnspython` with a helper of its own, `import_patched("dns")`. vexproof follows imports and
calls of Python's own import functions, and not a library's wrapper around them. A run recorded that `dnspython` loaded. One of the three
advisories is also labelled reachable.

**Why the four "never loaded" claims were wrong.** Two are the same `eventlet` gap, in koboldai-client. The other two are for
`pdfminer.six` in OpenContracts. The project installs a package from a Git address, and its code imports that package, which loads
`pdfminer.six`. vexproof skips requirements that are Git addresses, URLs or local paths, and did not say so.
**That gap could also cause a wrong clear.**

Neither gap was listed in the documentation, and every release up to `v1.0.0-rc.2` has both. Both are
fixed in `v0.7.0` ([ADR 0032](adr/0032-code-that-vexproof-did-not-follow.md)). The figures above stay as published: only another set of
new projects can test the fixes.

**What to keep in mind.** One sealed workload left part of its application unexercised, so the claims on that project were
tested less. Only 422 alerts have labels: every clear and every "never loaded" claim, mixed with as many others. So
nothing here says how many reachable advisories vexproof missed. Scoring the run again from the published files gives
the same reports, byte for byte.

The files: the [run record](../eval/results/v1.0.0-rc.2/held-out-run.md), the
[report](../eval/results/v1.0.0-rc.2/held-out.md), the [list](../eval/results/v1.0.0-rc.2/list.csv) and its
[key](../eval/results/v1.0.0-rc.2/key.json), and the
[complete output and data](https://github.com/henrymbuguak/vexproof/releases/tag/v1.0.0-rc.2).

#### First set: `v1.0.0-rc.1`, 30 December 2026

Run once, without a model. The 25 projects chosen by rule are the headline.

| Measure | Chosen by rule, 25 | Picked by hand, 11 |
| --- | --- | --- |
| Alerts | 4,003 | 1,910 |
| Clears that a run could check | 7, in 3 groups | 0 |
| **Wrong clears** | **4, in 1 group** | 0 |
| **Upper bound on the false-clear rate, per group** | **86.5%** | nothing to measure |
| Clears not checked: no run installed the package version | 25 | 45 |
| "Never loaded" claims on open alerts, wrong | 20 of 229 (bound 17.2% per group) | 13 of 94 (26.2%) |

Over all 36 projects, 805 modules that loaded were missing from what vexproof thought could load, and 7
advisories labelled reachable raised no alert.

**Why the four clears were wrong.** All are for `black` 21.4b1 in openapi-python-client. The project runs it from
its own code, with `subprocess.run("black .", shell=True)`
([source](https://github.com/openapi-generators/openapi-python-client/blob/47a0e93bdb23985cedf069e0ba0d4900240aa4ca/openapi_python_client/__init__.py#L131)).
vexproof read the imports, start commands, Dockerfiles and CI files, and none of them name `black`. It did not
read commands that Python code runs. This gap was noticed before the freeze, on 25 December, and was not
listed in the documentation.

**Fixed since, and the figure above stays as it is.** vexproof now reads those commands
([ADR 0029](adr/0029-programs-that-python-code-starts-are-use.md)). The four projects that had clears were
scanned again: 72 of 77 clears remain, the four wrong ones are gone, and none was added. That shows the cause is
fixed. It is not a new held-out result, because the fix was written after seeing the old one. Reading shell
scripts that have no `.sh` ending then removed four more clears, which no run had checked, and left 68.

**The wrong "never loaded" claims.** 33 of 323 were wrong, all on alerts that stayed open. 31 are corrected since:
18 came from an installed web server that no file starts, 11 from a note that said "never loaded" about a package
that a command may run, and 2 from start scripts with no `.sh` ending
([ADR 0023](adr/0023-deploy-commands-are-entry-points.md)). Two remain. The table above stays as measured.

**What was not measured.** The rules also set a run with a model on 10 projects, for reachable verdicts and
false alarms. The project's owner decided not to run it because of its cost, after the result above was
known. That departs from the rules, so there is no held-out figure for reachable verdicts.

The files are as the evaluation session wrote them: the [run record](../eval/results/v1.0.0-rc.1/held-out-run.md), the
[report](../eval/results/v1.0.0-rc.1/held-out.md) and the
[data](../eval/results/v1.0.0-rc.1/held-out.json).

## How to read them

**Why an upper bound, and not "0% wrong".** Finding no mistake in 22 tries does not mean that there are
none. The bound answers a different question: how high could the real rate be and still give a
result this good at least one time in twenty? With 22 groups and none wrong, that is 12.7%.

**Why groups.** Ten alerts in the same Pillow module are cleared for one reason, so they are right or wrong
together. Counting them as ten successes would flatter the result. Clears that share a deciding module
in the same package version count as one group. The groups are treated as independent, which is not quite
true, so the bound is approximate and probably a little optimistic.

**More groups give a lower bound.** With none wrong: 5 groups give 45.1%, 10 give 25.9%, 22 give 12.7%, and
about 150 are needed for 2%.

**"Not contradicted" is not "proven".** A module that only loads in a situation no run covered goes unseen.
The report gives each run's coverage beside the figures for this reason.

**The second figure is not a false-clear rate.** For many open alerts vexproof says "never loaded by your
code" but does not clear them, because something could load a module it cannot see. The same runs check that claim. It
measures the analysis, not advice that anyone was given.

## Get the same figures

You need Git, [uv](https://docs.astral.sh/uv/) and [Syft](https://github.com/anchore/syft). You do not need
Docker, a model or an API key, because the records of the runs are in the dataset.

```bash
git clone https://github.com/henrymbuguak/vexproof.git
git clone https://github.com/henrymbuguak/py-reachability-bench.git
git -C py-reachability-bench checkout 98d691fc3c8bc2bbec007f931e30c1f51b47c0fe
cd vexproof
uv sync --locked --all-groups
uv run vexproof bench ../py-reachability-bench --no-model --markdown bench.md
```

The `checkout` line picks the dataset version these figures come from. In later versions, from
[`v0.2.0`](https://github.com/henrymbuguak/py-reachability-bench/releases/tag/v0.2.0) on, projects that were held out
and have been scored are tuning projects too, and `vexproof bench` would scan all of them.

The first run downloads packages, fix commits and the advisory snapshot. On 26 December 2026 it took 20
minutes on a Mac laptop and used about 530 MB in `.vexproof-cache/`. Later runs reuse the saved scans and
take seconds.

The last lines should say:

```text
34 clears in 22 independent groups; approximate 95% upper bound per group 12.7%,
per clear 8.4% (tuning projects)
never loaded but left open, not part of the rate above: 29 alerts in 13 groups,
0 wrong; upper bound per group 20.6%, with the clears 8.2%
verdict: sound
```

`bench.md` has the full report. The command exits with 0 when no clear was wrong and every project was
scored, 1 when a clear was wrong or a module that loaded was missed, and 2 when a project failed.

### The reachable verdicts

These need Claude, so they cost money on your Anthropic account: about $6 for all six projects.
`--max-usd` stops the spending at the amount you give.

```bash
VEXPROOF_MODEL_API=anthropic VEXPROOF_MODEL=claude-haiku-5-5 VEXPROOF_MODEL_EFFORT=high \
  VEXPROOF_TRACE_MODEL=claude-sonnet-5-5 VEXPROOF_TRACE_EFFORT=high \
  uv run vexproof bench ../py-reachability-bench --model --max-usd 10 --markdown bench-model.md
```

Expect figures close to the ones above, not the same ones: a model can answer differently on another day. The
clears must be the same, because no clear depends on a model. Calls already under way when the cap is
reached still finish, so the total can go slightly over it.

### The records of the runs

To check the records too, run the projects yourself. This needs Docker. In the dataset's folder:

```bash
uv run harness/trace.py all shop
```

It replaces `observations/shop/`, so `git diff` shows what changed. The
[harness guide](https://github.com/henrymbuguak/py-reachability-bench/blob/main/harness/README.md) explains
how each project is installed as it was on the day of its commit.

### Another tool, or another project

Nothing in the dataset is specific to vexproof. To score another tool, compare the modules it calls unused with
`loaded_modules` in `observations/<project>/`, and its verdicts with `labels/<project>.yaml`.

## How the held-out evaluations ran

**The second one** followed [ADR 0030](adr/0030-what-v1-has-to-show.md). Every step's hash is in the dataset's
[SEALED.md](https://github.com/henrymbuguak/py-reachability-bench/blob/main/SEALED.md):

1. The runs of the 25 projects were recorded and sealed.
2. vexproof ran once, and the hash of its unscored output was published.
3. Every clear and "never loaded" claim was mixed with as many other alerts, in random order. The labelling side got
   that list without being told which alerts count, labelled all of it and sealed the labels.
4. Only then was the output scored, and published unchanged.

**The first one** ran in another order: the labels were written and sealed before vexproof ran. The rules are in [ADR 0028](adr/0028-evaluation-rules.md), published before the run. Rule 2 was not carried out:

1. The false-clear rate is measured on all 36 projects, without a model.
2. Reachable verdicts and false alarms are measured on 10 of the 25 projects chosen by rule: those whose
   commits have the lowest SHA. Spending stops at $15.
3. The workloads and labels are sealed first: a commit and a hash are published, so nobody can change them
   after seeing a result.
4. Nothing in vexproof changes after the freeze.
5. A project that fails is reported as failed. Nothing replaces it.
6. The result is published unchanged. If a clear turns out wrong, its cause is published with it.

The sealed workloads, observations and labels are public since 30 December 2026, as the release
[seal-1](https://github.com/henrymbuguak/py-reachability-bench/releases/tag/seal-1).
The archive's SHA-256 is the one published before the run, `38844833add1148d428ccdfd8b1f6f52b9d5658326ba170ee5ed209e9e3c82ae`,
so anyone can check that no label changed after the result was known. These projects have now been seen, so they
are tuning projects now, and a later held-out figure needs new ones.

## How the tuning figure changed

| Date (2026) | Clears, groups | Bound | Why it changed |
| --- | --- | --- | --- |
| 30 November | 46, 30 | 9.5% | One clear was wrong: gunicorn, on a project that gunicorn serves. The benchmark found it once it ran each project's real server |
| 1 December | 37, 24 | 11.7% | Fixed: what a start command runs now counts as loaded ([ADR 0023](adr/0023-deploy-commands-are-entry-points.md)) |
| 17 December | 35, 23 | 12.2% | vexproof lists every installed package, not only the pinned ones ([ADR 0024](adr/0024-inventory-is-the-installed-set.md)). Clears on package versions that no run installed left the figure |
| 26 December | 35, 23 | 12.2% | Unchanged in `v0.5.0`. Eleven clears of build tools, which were not in the figure, are gone ([ADR 0027](adr/0027-build-and-ci-commands-are-use.md)) |
| 30 December | 35, 23 | 12.2% | Unchanged in `v1.0.0-rc.1`, the version frozen for the held-out evaluation ([results](../eval/results/tuning-a2779b7.md)) |
| 30 December | 35, 23 | 12.2% | Unchanged in `v0.6.0`, where commands that Python code runs count as use ([ADR 0029](adr/0029-programs-that-python-code-starts-are-use.md)) and an installed web server counts as running ([results](../eval/results/tuning-be56dc6.md)) |
| 30 December | 35, 23 | 12.2% | Unchanged in `v1.0.0-rc.2`, the version frozen for the evaluation on 25 new projects ([results](../eval/results/tuning-d96bb8c.md)) |
| 31 December | 34, 22 | 12.7% | `v0.7.0` follows functions that import a name, clears nothing beside code from outside PyPI, and gives up a clear of `zipp` whose module it knows can load ([ADR 0032](adr/0032-code-that-vexproof-did-not-follow.md), [results](../eval/results/tuning-9a9cb5d.md)) |
| 31 December | 34, 22 | 12.7% | Unchanged in `v1.0.0-rc.3`, the version frozen for the third evaluation ([results](../eval/results/tuning-8ee04fe.md)) |

The labels also showed a gap: 35 reachable advisories in packages installed beside the pinned requirements
(certifi, idna, urllib3 and requests) had raised no alert. Since the change of 17 December, none is missed.

## What this does not measure

- **Flask and FastAPI.** All six tuning projects use Django.
- **Whether a bug can be exploited.** Neither a call path nor a label says so.
- **Alerts labelled `unknown`.** They count neither for nor against.
- **How often projects have clears at all.** Of 12 projects outside the benchmark, 11 had none
  ([outside-scans.md](../eval/results/outside-scans.md)).
- **How well a model resists attack.** That is measured apart, by `vexproof check-injection`. See the
  [threat model](design.md#security-and-threat-model).
