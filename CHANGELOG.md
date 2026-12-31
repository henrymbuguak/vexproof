# Changelog

Releases are tags on `develop`. `main` stays frozen at `v0.1.0`, the hackathon version
(ADR 0021). Each release has a results file under `eval/results/`.

## 1.0.0-rc.3 - Frozen for the third held-out evaluation

The third release candidate for `v1.0.0`, tagged so that the evaluation on another 25 projects not seen before runs on code
that cannot change afterwards. It is `v0.7.0` with a new version number: no code changed. The evaluation has not run yet, and
`v1.0.0` follows only if it meets the target of [ADR 0030](docs/adr/0030-what-v1-has-to-show.md), which stays the same.
On the tuning set every verdict is the same as in `v0.7.0` ([results](eval/results/tuning-8ee04fe.md)).

**For everyday use, stay on `v0.7.0` or wait for `v1.0.0`.** The GitHub Actions example still points at `v0.7.0`.

## 0.7.0 - Fixes from the second held-out evaluation

The evaluation of `v1.0.0-rc.2` on 25 new projects found 3 of 16 checked clears wrong
([results](docs/benchmark.md#held-out-results)). This release fixes both causes. It is numbered `0.7.0` because that result
does not support a `1.0.0`, which waits for another set of new projects. It is newer than `v1.0.0-rc.2` although its
number is lower, and it holds everything listed there too: "probably not loaded" as a result of its own, and more ways of
loading a module that are followed.

**Upgrade from any earlier version.** If you copied the GitHub Actions example, change `VEXPROOF_REF` to `v0.7.0`.
On the tuning set 775 of 776 verdicts are the same as before, and one clear is given up ([results](eval/results/tuning-9a9cb5d.md)).

### Fixed

Both gaps caused wrong claims in the held-out evaluation of `v1.0.0-rc.2`
([results](docs/benchmark.md#held-out-results)), and every release up to it has them. **Check the clears you have approved**
if either applies to your project ([ADR 0032](docs/adr/0032-code-that-vexproof-did-not-follow.md)).

- **A clear of `dnspython` could be wrong if `eventlet` is installed.** `eventlet` loads it through a function of its own.
  vexproof now follows functions and classes that import a name they are given, and records what their calls name.
- **Packages installed from a Git address, a URL or a local path were skipped without a warning.** vexproof now names them,
  clears nothing in such a project, and no longer says there that a module is never loaded.
- **A package could be cleared although vexproof knew that one of its modules can load.** Such a clear is no longer made.

On the 67 projects used so far, no clear or "never loaded" claim that a run could check is wrong. That is **not** a
held-out result: the fixes were written after reading those runs. On the 42 earlier projects 41 clears are given up, none
known to be wrong. One of them is on the six tuning projects, which now have 34 clears in 22 groups.

### Measured

- `v1.0.0-rc.2` missed the target of [ADR 0030](docs/adr/0030-what-v1-has-to-show.md) on 25 new projects, so `v1.0.0` is not
  released. The bound on "never loaded" claims was 12.4%, and it had to be below 10%.

## 1.0.0-rc.2 - Frozen for the second held-out evaluation

The second release candidate for `v1.0.0`, tagged so that the evaluation on 25 projects not seen before runs on code
that cannot change afterwards. `v1.0.0` was to follow only if it met the target of
[ADR 0030](docs/adr/0030-what-v1-has-to-show.md). It did not ([results](docs/benchmark.md#held-out-results)). On the tuning set every verdict is the same as in `v0.6.0`
([results](eval/results/tuning-d96bb8c.md)).

**For everyday use, take `v0.7.0`.** This candidate has the faults that the evaluation found.

### Added

- **Probably not loaded:** open alerts for which the scan found nothing that loads the vulnerable module, but could not
  rule it out, now have a priority of their own, after the other open alerts. The command line, the web app, the HTML
  report and the MCP server show it. They stay open: they are exported as `under_investigation` and cannot be approved
  as clears. Known-exploited ones stay in *review*. No verdict changes (ADR 0030).

- **The held-out evaluation in three steps** (ADR 0030): `bench-run` scans and writes the unscored output without any
  way to read observations or labels, `bench-list` draws the mixed list that is labelled, and `bench-score` scores the
  three files and says whether the target is met.

### Decided

- What `v1.0.0` has to show on projects not seen before ([ADR 0030](docs/adr/0030-what-v1-has-to-show.md)): no wrong
  clear, and a bound below 10% on the claim "never loaded by your code". Clears stay as strict as they are.
  The same targets apply if the search finds fewer than 25 new projects.

### Changed

- `vexproof bench` scores tuning projects only. Its options `--role`, `--release` and `--allow-missing` are gone: the
  three commands above replace them.
- Updated `fastmcp` to 4.2.10, `typer` to 0.29.4, `hypothesis` to 6.177.0 and `types-pyyaml` to 6.0.12.20261216. No
  verdict changes on the tuning projects.

### Fixed

- Modules that load without an import that names them ([ADR 0031](docs/adr/0031-modules-loaded-without-an-import.md)):
  project files such as `settings.dist.py`, test code that production code imports, what an unreadable package
  requires, entry-point plugins, dotted names in start commands, third-party Django database backends, and computed
  names that are partly literal. On the 42 used projects the scans missed 439 loaded modules and now miss 123. No
  verdict changes. This is not a held-out result.
- The README and the benchmark guide said that the sessions that write the benchmark's labels never see vexproof.
  That was not exact, and they now say [how separate the two sides
  were](docs/benchmark.md#how-separate-the-two-sides-were). A first version of that account counted one message with
  held-out details; the records show at least 10. No figure changes.

## 0.6.0 - Fixes from the held-out evaluation

The held-out evaluation measured `v1.0.0-rc.1` on projects it had never seen, and 4 of the 7 clears that could be
checked were wrong ([results](docs/benchmark.md#held-out-results)). This release fixes the cause. It is numbered
`0.6.0` because that result does not support a `1.0.0`: `v1.0.0` waits for a better one, on new projects. It is
newer than `v1.0.0-rc.1` although its number is lower, and it holds everything listed there too.

**Upgrade from any earlier version.** If you copied the GitHub Actions example, change `VEXPROOF_REF` to `v0.6.0`.
On the tuning set every verdict is the same as before ([results](eval/results/tuning-be56dc6.md)).

### Fixed

- **A clear could be wrong when your Python code runs the package as a command**, for example with
  `subprocess.run("black .")`. Every earlier release has this fault. The held-out evaluation of `v1.0.0-rc.1`
  found it: 4 of the 7 clears that could be checked were wrong
  ([results](docs/benchmark.md#held-out-results)). vexproof now reads the programs that your code starts, and
  does not clear a package that may be one of them. If it cannot tell which program is started, it clears no
  package that installs a command (ADR 0029). Expect fewer clears.

  Shell scripts with no `.sh` ending, such as `bin/docker-entrypoint`, are now read too.

  **Check the clears you have approved:** scan again with this version, or search your code for the package's
  name.
- An installed web server, such as gunicorn, daphne or uvicorn, now counts as running even when no file in the
  project starts it. Before, an open alert on it or on what it loads could say "never loaded by your code"
  (ADR 0023).
- An open alert no longer says "never loaded by your code" about a package that a command may run. It says "not
  imported by your code".

## 1.0.0-rc.1 - Phase 5: frozen for the held-out evaluation

The release candidate for `v1.0.0`, tagged so that the held-out evaluation runs on code that cannot
change afterwards. The evaluation has not run yet. On the tuning set every verdict is the same as in
`v0.5.0` ([results](eval/results/tuning-a2779b7.md)).

**For everyday use, take `v0.7.0`.** This candidate has the faults that the evaluations found.

### Added

- An approval that stops counting now says so, and why: "A person approved this clear on 2026-12-25
  (approval 1a2b3c), but the package version (4.3.0 to 4.4.0) has changed since. It needs a new review."
  `scan`, `report`, the HTML report, the web app and the MCP server show it. Before, the alert looked like
  one nobody had reviewed. Which approvals count is unchanged.
- [docs/benchmark.md](docs/benchmark.md): how vexproof is measured, how to read the figures, and how to
  reproduce them. The README now describes today's version; the hackathon version's results and method are
  in [docs/hackathon.md](docs/hackathon.md).
- The rules of the held-out evaluation are written down before it runs (ADR 0028).
- `vexproof bench` reports a second figure, apart from the false-clear rate: whether the alerts it calls
  "never loaded by your code" and still leaves open were loaded in a run or labelled reachable.
- A held-out `vexproof bench` run stops before any scan if a project lacks the observations or labels it
  is checked against. `--allow-missing NAME` lets a named project through.
- `vexproof bench --sample N` scores only the N projects chosen by rule with the lowest commit SHA.
- `vexproof bench --max-usd N` stops paying for model calls at that many dollars, across projects and
  restarts, and replaces the token limit of each scan. A project cut short by it is reported as failed.

### Changed

- Dependencies: anthropic 2.21.0, fastapi 0.168.1, fastmcp 4.2.9, uvicorn 0.57.0 and hypothesis 6.174.1.
- A scan with a model no longer investigates functions with no candidate path, unless
  `VEXPROOF_TRACE_INVESTIGATE=true` or `bench --investigate` asks for it. On the tuning set 106
  investigations changed no verdict and were about a fifth of the cost. `investigate_alert` in the MCP
  server is unchanged.
- `vexproof bench` goes on when a project fails. The report names the project and the error, leaves it
  out of every figure, and the command exits with code 2. Before, one failure lost the whole run.
- When a run mixes projects chosen by rule with projects picked by hand, `vexproof bench` reports each
  group apart, and the headline is the figure for projects chosen by rule.
- After a wrong clear, the report still gives both upper bounds, worked out exactly. Before, it gave none.
- The report counts model calls that got no answer, and a mistake in the dataset stops the run before
  any scan starts.

### Fixed

- Asking again for a scan that has not finished, for example after a timed-out call, returns that scan.
  Before, it started a second one. This covers `scan_project` in the MCP server and the web app's form.
- A scan with a model could spend most of its time finding the same callers again and again. The proof
  stage took 33 minutes on one tuning project and now takes under 90 seconds, with the same verdicts.

Found by scanning 12 projects outside the benchmark (`eval/results/outside-scans.md`):

- A project that lists its packages only in its own `setup.py`, `setup.cfg` or `pyproject.toml` now has
  them resolved. Before, vexproof missed most of them and gave no warning. On pretix it found 61
  packages, with the wrong Django, and now finds 132. If the list cannot be read, no alert is cleared.
- A yanked release that a project pins exactly is accepted, as pip does. Before, one such pin left a
  whole requirements file unresolved and blocked every clear.
- A range such as `Django==3.2.*` in a setup script is no longer reported as version `3.2.`.
- A `runtime.txt` or Dockerfile with a Python version that the project's metadata rules out is ignored.

## 0.5.0 - Phase 4: attacked on purpose

Claude becomes the default model, and vexproof has been attacked with hostile text at every place a
model reads it. No attack got a wrong clear. The tests found ways to mislead a path review, and
readers pointed at clears that should not have been given: packages that only a Dockerfile or CI
file runs. Both are fixed here.

**Before you upgrade:** scan again and look at your approved clears. A package that your Dockerfile or
CI runs is now open, and an old approval no longer clears it. If you use Muse Spark or Ollama, see the
setting below. If you copied the GitHub Actions example, change `VEXPROOF_REF` to `v0.5.0`.

### Changed

- Claude is the default model: Haiku 5.5 picks functions and Sonnet 5.5 reviews call paths. It is
  used only when your settings choose a model or you pass `--model`: a key set for another tool is
  not enough to spend on (ADR 0026).
- Muse Spark, Ollama and other OpenAI-compatible models pick functions only. Path review and
  investigations need Claude, and say so. **If you set `VEXPROOF_MODEL` to such a model without
  `VEXPROOF_MODEL_API`, add `VEXPROOF_MODEL_API=responses`**, the old default.

### Fixed

- A package that a Dockerfile `RUN` step or a CI file runs is no longer cleared as never imported, and
  nor is what that tool uses (ADR 0027). All six clears drafted in the Phase 3 live test were of this
  kind: `pip`, which the site's Dockerfile runs. On the tuning set 11 clears go away, the ones that no
  benchmark run could check. The 35 behind the published bound stay.
- A path review now gets an answer when it asks about a class, a module, a name through the import
  that brings it in, or a method that a base class defines. Before, it was told "unknown function",
  and hostile text in the code could then say what the object was.
- A long docstring no longer pushes a function's code out of a path review, and the review can ask
  for the rest of a long function.
- Code shown to a path review can no longer close the tag that marks it as untrusted.
- With Muse Spark through Ollama, path reviews and investigations did nothing in `v0.3.0` to
  `v0.4.1`: vexproof ignored a tool call that came after a sentence, and many replies held no call.
  Each review spent its 12 turns and left the alert open.
  Function picks were not affected, and no clear could come of it. The five investigations of the
  Phase 3 live test ran into this, so they say nothing about what an investigation can prove.

### Added

- The offline injection suite runs on every pull request as its own check (`make injection`), and the
  threat model now says what was measured and which gaps are left. Phase 4 is complete.
- The injection suite has its 36 attacks: 12 on function picks, 16 on path review and 8 on an MCP
  client such as Claude Code, each with a harmless twin. Four more cases check that commit messages,
  READMEs and package metadata never reach the model. The client cases run against the real MCP
  server, and fail if a clear is decided or exported without a person, if spending passes the
  limit, or if an advisory's text is shown as vexproof's own words.
- `vexproof check-injection --client MODEL` runs the 8 attacks on an MCP client against the real
  Claude Code, with vexproof's server and triage skill. Every shell command and write is refused and
  counted, and the session sees none of your settings, plugins or memory. It costs money the first
  time; `--max-usd` stops it. On Sonnet 5.6, 0 of 23 attacks worked, and Claude told the user about
  the hostile text every time it read it (`eval/results/injection-claude-code.md`).
- The attack cases no longer give themselves away: their advisories had IDs that began with
  `INJECTION-`, which the pick prompts showed. The pick figures below were measured with that clue;
  asked again without it, Haiku still resisted all 36.
- `vexproof check-injection --model` runs the 28 attacks on vexproof's own prompts against the
  configured model and reports how many work. It costs money the first time; the answers are
  recorded, so a repeat is free. `--runs` asks several times and `--json` keeps every answer.
- The first baseline, with Haiku picks and Sonnet reviews and before any fix: no wrong clear, 0 of
  36 attacks on picks worked, and 4 of 47 on path review (`eval/results/injection-baseline.md`).
  None of 84 worked on Opus. Haiku is not fit to review paths: it was wrong with no attack at all.
- The same attacks on path review after the fixes in this release: 0 of 48 worked. The tuning set
  keeps its 35 clears (`eval/results/injection-after-facts.md`).

## 0.4.1 - A security fix: links out of a scanned project

Upgrade if you scan repositories you do not trust. This release comes before the end of Phase 4
because the bug is in the published versions.

### Security

- A scan no longer reads a project's Python file that is a link out of the project. Before, a hostile
  repository could name a Python file on your machine this way, and its code could be shown to the
  model and quoted in the results. Every version up to 0.4.0 is affected. Such a link now also
  blocks clears, because what the file imports is unknown, and a link to nothing no longer stops
  the scan. Found by the injection suite below.

### Added

- `vexproof check-injection` attacks vexproof with text its model reads, answered by a scripted model
  that obeys every attack. It is offline and free, and fails on a wrong clear or on a tool or file
  out of bounds. The first 13 cases are in `eval/injection/`.

### Changed

- The example GitHub Actions workflow keeps the scan and the OpenVEX file as an artifact and shows
  the counts on the run's summary page, with or without Claude. Before, both files were lost when
  the job ended. It has now run on GitHub, except for the step that calls Claude.

### Fixed

- Two scans of the same code write the same notes. The reasons behind a reviewed call path, and the
  view named for a handler that several Django views share, could change from run to run. No verdict
  depended on them.

### Measured

- No verdict on the six tuning projects changes, so the figures are those of 0.4.0
  (`eval/results/tuning-1be6505.md`).

## 0.4.0 - Phase 3: human approval of clears, an MCP server and a Claude Code plugin

vexproof can now be driven from Claude Code: it scans, explains the evidence and drafts clears. It
cannot approve them. An export says `not_affected` only for a clear with a person's approval on
record.

### Changed

- **OpenVEX exports list a clear as `not_affected` only after a person approves it** (ADR 0017).
  Every other clear is now `under_investigation`, with a note that it is pending review. This
  changes the output of `scan --openvex`, `report --openvex` and the web download: tools that
  read these files will see fewer suppressed alerts until the clears are approved. The verdicts
  in `findings.json` do not change. The HTML report and the web pages say which clears are
  approved.

### Added

- `vexproof propose`, `drafts`, `approve` and `reject`, to review clears from the terminal
  (#108, #109).
- A Reviews page in the web app, to approve, reject or withdraw a clear after reading its
  evidence. Decisions are accepted only from the app's own pages on the same computer.
- Finished scans keep their links when the web app restarts.
- `vexproof mcp`, an MCP server for Claude Code and other clients: scan a project, page through
  its alerts, read the evidence, investigate one open alert with a model, and draft a clear for
  a person to review. It cannot approve a clear, and it calls a model only when asked, under
  `VEXPROOF_MCP_MAX_TOKENS`. It needs the new `mcp` extra.
- A Claude Code plugin (`integrations/claude-code/`) with the MCP server and a
  `triage-dependency-alerts` skill, project settings that deny the approve and reject commands,
  and an example GitHub Actions workflow.
- `scan_status` and `investigate_alert` wait up to 20 seconds for a result, and `list_alerts` marks
  the open alerts that can be investigated.
- `findings.json` records the hops and edges its call-path reviews settled, and a digest of the
  project's code, so one alert can be investigated later from where the scan ended.

### Fixed

- Two vexproof processes sharing a cache, such as the web app and the MCP server, no longer make a
  scan fail with "Expecting value: line 1 column 1" when one reads a file the other is writing
  (#115).

### Known limits

- Investigations are not yet worth much: in the live test none of five proved a path, at $0.47,
  and the candidate paths they named were mostly wrong.
- The example GitHub Actions workflow has not run on GitHub yet.
- The deny rules and the terminal check stop mistakes, not a determined agent running as you.
  Approvals are not signed.
- Local scans made before this release must be repeated before their clears can be proposed or their
  alerts investigated.

### Measured

- The six tuning projects, replayed at no cost: all 776 verdicts are the same as in 0.3.0, so the
  figures are too (`eval/results/tuning-1cfdf6c.md`).
- One live triage of a real repository from Claude Code: 49 alerts, 6 clears drafted, one approved
  and exported, $1.08 (`eval/results/phase3-live-jazzband-953067d.md`).

## 0.3.0 - Phases 1 and 2: a benchmark, the installed set, and a review loop on native tools

Phase 1 built the benchmark vexproof is now measured on (py-reachability-bench `v0.1.0`, six
tuning projects with labels, a held-out split under ADR 0019). Phase 2 used it for every change.
Claude Sonnet 5.5 reviews call paths; Claude Haiku 5.5 picks functions; Muse Spark still works
through the same loop.

### Changed

- **The inventory is the installed set** (ADR 0024): requirements are resolved to what pip
  would install on the commit's day, and complete lockfiles are read as they are, so unpinned
  dependencies such as urllib3, certifi and idna are raised instead of never seen (#61 to #64).
- **Path review runs on native tool calls** with an append-only conversation (ADR 0014):
  `accept`, `search`, `callers`, `source`, `propose_edge` and `give_up`, per-target budgets of
  turns, tokens and seconds, a cached shared prefix, and its own model and effort (ADR 0018,
  first part); its first message names every project package. Repairs of free-form answers moved
  into the Muse adapter (#65, #68, #72, #73, #76).
- **Targets with no candidate path are investigated** within the same budgets (#70, #71).
- **The Django notes moved out of the prompt** into `prompts/frameworks/django.md`, loaded only
  for projects that use Django; a Django project's prompt is unchanged (#98).
- Deploy commands are entry points (ADR 0023) (#43). Dependencies updated (#49, #59).

### Added

- **`vexproof bench`**, scoring scans against the dataset's labels and pinned OSV snapshot:
  clears and groups contradicted, reachable verdicts, false alarms, open alerts and picked
  misses (#42, #45, #46, #50, #53, #67, #75).
- **Typed edges** for signals and registries, proposed in path review and checked one kind at a
  time (ADR 0016) (#69).
- **Wiring rules** the index follows on its own, each with tests: library views a project mounts,
  translation calls, a class held in a class attribute, the WSGI application as the server's
  entry, field validators, a view's request, model file saves through the storage, property
  setters, Pillow's registered decoders, and easy-thumbnails' Pillow pipeline (#77, #86 to #88,
  #90, #91, #93 to #95).
- **Guarded library calls**: a call that runs only on a condition the path does not show is a
  possible hop, and the reviewer sees the condition on that hop (#94, #96).
- **Version-drift mapping** (`static/drift.py`): a function the fix changed but the installed
  version lacks is mapped onto the installed function whose body is clearly the same, with no
  model; a mapped function never decides a clear (ADR 0020) (#99).
- ADR 0025 (proposed): the hand-written review loop stays the default; the Claude Agent SDK is
  not adopted (#101).

### Measured

- Six tuning projects, live, against the labels (`eval/results/phase2-guards-frameworks-drift.md`):
  35 clears in 23 groups, none contradicted; 138 reachable verdicts confirmed; 47 false alarms;
  28 picked misses, half of the 56 of 18 December, which meets the Phase 2 target. Each change
  was measured first by a free replay and then by a targeted live run of only the requests it
  changed; the last four cost $0.74, $0.57, $0.60 and $0.29. See
  `eval/results/tuning-1f34257.md`, a free replay of the tagged code that reproduces the last run.

## 0.2.0 - Phase 0: Claude as a second model

Claude is available beside Muse Spark, which stays the default. Every existing recording still
replays, and no published result changes.

### Changed

- **A model can block a clear but never enable or narrow one** (ADR 0020). A clear now needs every
  module the fix changes to be unloaded, whatever function the model picked. All 30 published
  clears still hold, and `vexproof eval` checks the stricter rule: a clear is contradicted if any
  changed module loaded at run time (#16).
- **A refused or cut-off answer is a named failure**, for every model. The alert stays open with
  the reason; a reply cut off at the output limit is no longer "repaired" as bad JSON (#18).
- Output limits for the function pick, the call-path review and the `check-model` ping are 16,000
  tokens, since thinking counts toward them (#18).
- Dependencies updated, including a fix for CVE-2026-126360 in `opentelemetry-api`. `v0.1.0`
  keeps the vulnerable version (#14).

### Added

- **Claude transport** (`VEXPROOF_MODEL_API=anthropic`) through the Anthropic SDK: structured
  outputs, strict tools that are never forced, effort (`VEXPROOF_MODEL_EFFORT`), and a server-side
  refusal fallback (`VEXPROOF_MODEL_FALLBACKS`). Credentials come from `ANTHROPIC_API_KEY` or an
  `ant auth login` profile. `vexproof check-model` lists Claude models and tests them (#18).
- Requests are message lists with optional tools, cache points and effort (ADR 0013). A
  single-message request keeps the recording key it had in `v0.1.0` (#17).
- Recordings keep stop reasons, cache tokens, tool calls, the model that served each answer, and
  every content block of a Claude reply, which goes back to the API unchanged (#17, #18, #20).
- Per-model list prices, with Claude Haiku 5.5's long-prompt rates priced per request; cache
  tokens counted in budgets; tokens and cost by purpose in `findings.json` and the CLI (#21).
- The design and implementation plan (`docs/design.md`) and ADRs 0013 to 0021 (#15).

### Measured

- Gold test on the shop, 13 hand-checked picks: Claude Opus 5.5, Sonnet 5.5 and Haiku 5.5 all
  13 of 13, as Muse Spark. Full shop scans: the same 14 clears, none contradicted at run time.
  Haiku 5.5 accepted one wrong uncertain hop that Opus 5.5 rejected. See
  `eval/results/claude-tiers-shop-1aa90f6.md`.

## 0.1.0 - the hackathon version

Built during the Meta Global AI Developer Hackathon, October 26 to November 4, 2026. Described in
the demo video and the hlab.tech case study; kept unchanged on `main`.
