# vexproof

**Find out which dependency vulnerabilities your Python code can actually reach, and get the proof.**
*The AI proposes. The verifier proves.*

[![ci](https://github.com/henrymbuguak/vexproof/actions/workflows/ci.yml/badge.svg?branch=develop)](https://github.com/henrymbuguak/vexproof/actions/workflows/ci.yml?query=branch%3Adevelop)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

vexproof reads a Python project and its dependency alerts, and sorts the alerts into three groups:

- **Reachable:** here is the call path from your code to the vulnerable function, file by file and
  line by line.
- **Not affected:** vexproof found that your code never loads the vulnerable module. **It can be wrong**,
  so a person approves each of these before it is exported.
- **Open:** vexproof could not decide, and says why.

It never runs the project's code. A model is optional, and no clear ever depends on one.

> [!WARNING]
> **On projects it had never seen, some of vexproof's clears were wrong, twice** ([the results](#how-well-it-works)). In the
> second evaluation (31 December 2026), 3 of 16 checked clears were wrong, and it missed the target set for
> `v1.0.0`. `v0.7.0` fixes both causes ([ADR 0032](docs/adr/0032-code-that-vexproof-did-not-follow.md)),
> and no unseen project has tested the fixes yet. **Upgrade if you use an earlier version.** Before you approve a
> clear, search your code and your requirements for the package's name, and check what else could load it.

![The web app showing a verified call path from the shop's admin code to Pillow's vulnerable IcoFile.frame](docs/images/call-path.png)

*A real result: seven steps, each checked at the file and line shown, from a shop's admin upload form
to the function with the bug. Every step is certain, so no model judgment was needed for this path.*

**See it in a minute, with no API key and no model:**

```bash
git clone https://github.com/henrymbuguak/vexproof.git && cd vexproof
uv sync --locked --all-groups
uv run vexproof serve      # open http://127.0.0.1:8000 and choose Demo result
```

| Read | For |
| --- | --- |
| [Getting started](#getting-started) | Scanning your own project, on the command line, in the web app or from Claude Code |
| [How well it works](#how-well-it-works) and [Limitations](#limitations) | What to expect before you rely on it |
| [docs/benchmark.md](docs/benchmark.md) | How it is measured, and how to reproduce the figures |
| [docs/hackathon.md](docs/hackathon.md) | The version in the [demo video](https://www.youtube.com/watch?v=degGH4wwkEk) and the first [case study](https://hlab.tech/posts/how-i-built-vexproof-python-vulnerability-reachability/), built for a hackathon |

> [!NOTE]
> You are on `develop`, where releases are tagged. The [`main` branch](https://github.com/henrymbuguak/vexproof/tree/main)
> stays at `v0.1.0`, the hackathon version.

## The problem

Dependency scanners check **versions**, not **code**.

A security advisory says, in effect: *"Pillow versions before 8.1.2 have a bug in the function
that reads ICO images."* A scanner checks only the first half of that sentence. If your project
installs Pillow 4.3.0, it raises an alert. It never checks the second half: **does your code
ever call the function that has the bug,** directly or through the libraries it uses? If it
does not, nobody can trigger the bug through your application, and the alert is noise.

Scanners cannot tell those two cases apart, so teams get long lists of alerts and no way to
know which ones matter. vexproof answers the second half of the question, and shows its
evidence.

For example, the scan behind the demo, of a small Django shop, produces **94 alerts**. vexproof
settles 28 of them:

- **14 are reachable.** For each one, vexproof shows the **call path**: the chain of function
  calls, file by file and line by line, that leads from the shop's own code to the function
  with the bug. The ICO bug above is one of them: the shop's admin page accepts product image
  uploads, and Pillow reads each upload with whichever decoder matches the file, ICO included.
- **14 are cleared.** vexproof found that the shop never loads the part of the package that contains
  the bug, and a run of the shop agreed.
- **66 stay open for review,** each with the reason vexproof could not decide.

### Why it matters

- **Real risks hide in the noise.** When every alert looks urgent, teams fix in arbitrary order
  or stop reading. The 14 reachable alerts deserve attention first.
- **Triage costs engineering time.** Deciding by hand whether a vulnerable function is reachable
  means reading the advisory, finding the fix commit, and tracing calls through the framework.
  That can take an expert hours for a single alert.
- **"Not affected" needs evidence.** [OpenVEX](https://github.com/openvex/spec) lets a project
  state which alerts do not apply to it, so that its users and their scanners can skip them.
  Such a statement is only worth something when others can check the reasoning behind it.

### Why it is hard

1. **Advisories use prose.** They describe the bug in words and rarely name the
   function at fault.
2. **Fix commits are broad.** One commit often changes several functions and sometimes fixes
   several advisories at once. Pillow's commit `756fff33` fixes ICO, ICNS and BLP bugs together.
3. **Python is dynamic.** Frameworks load code by name (`INSTALLED_APPS`, Pillow's format
   plugins), and method calls resolve at run time, so plain static analysis either misses paths
   or invents them.

## How well it works

vexproof is measured on projects that really run. A public benchmark,
[py-reachability-bench](https://github.com/henrymbuguak/py-reachability-bench), starts each project in
Docker and records which modules load and which functions execute. Each advisory is also labelled
reachable, not reachable or unknown. The labels are written by AI sessions kept apart from
vexproof's development, and each one is confirmed by a second method. The same person maintains both projects,
and the separation [was not complete](docs/benchmark.md#how-separate-the-two-sides-were).

### On projects it had never seen

These are the figures that matter most. Twice, 25 projects were chosen by a fixed rule and vexproof was scored on them
once, by rules published in advance ([first](docs/adr/0028-evaluation-rules.md),
[second](docs/adr/0030-what-v1-has-to-show.md)). The second time used 25 other projects:

| | `v1.0.0-rc.1`, 30 December | `v1.0.0-rc.2`, 31 December |
| --- | --- | --- |
| Alerts | 4,003 | 4,219 |
| Cleared, and checked by a run | 7, in 3 independent groups | 16, in 3 independent groups |
| **Clears found wrong** | **4**, all of `black` in one project | **3**, all of `dnspython` in one project |
| **Approximate 95% upper bound on the rate, per group** | **86.5%** | **86.5%** |
| Cleared, but not checked: no run installed that package version | 25 | 0 |
| "Never loaded" claims on open alerts, found wrong | 20 of 229 | 4 of 118 |
| Upper bound on those claims, per group | 17.2% | **12.4%** (the target was below 10%) |

- **`v1.0.0` is not released.** It needed no wrong clear and a bound below 10%, and missed both.
- **vexproof clears very little on unseen code, and some of it was wrong.** With only 3 groups the bound
  says little beyond that.
- **The causes are known.** `v0.6.0` fixed the first one: a project that runs `black` as a command from its own Python
  code. `v0.7.0` fixed the two behind the second result ([ADR 0032](docs/adr/0032-code-that-vexproof-did-not-follow.md)). A fix never changes these figures,
  because it says nothing about the next unseen project.
- **Reachable verdicts were not measured here.** That needs a paid model run.

The full records are in [eval/results/v1.0.0-rc.1](eval/results/v1.0.0-rc.1/held-out-run.md) and
[eval/results/v1.0.0-rc.2](eval/results/v1.0.0-rc.2/held-out-run.md).

### On the projects it was built with

These are the figures for **six Django projects that vexproof's rules were written against**. They show that
nothing is broken there. They do not predict how it does on your project:

| On 776 alerts, 6 projects | Result |
| --- | --- |
| Cleared | 34, in 22 independent groups |
| Clears found wrong, by a run or by a label | 0. The approximate 95% upper bound on the rate is 12.7% |
| Reported reachable, and labelled reachable | 140 |
| Reported reachable, but labelled not reachable (false alarms) | 47 |
| Left open, though labelled reachable | 100 |

- **About one reachable verdict in four is a false alarm.** The call path exists in the code, but the
  label says the application does not run that function in production.
- **An open alert is not a safe one.** 100 of the 240 alerts labelled reachable are still open.

Details, history and how to reproduce this: [docs/benchmark.md](docs/benchmark.md).

## The approach

vexproof gives each job to whichever part does it best. **Deterministic analysis** handles
everything the code can prove. **A model** handles what needs reading and judgment.
**A verifier** checks every model answer against the code before vexproof uses it.

```mermaid
flowchart TB
    subgraph collect ["1. Collect"]
        direction LR
        A[Repository at a commit] --> B[Dependencies<br/>Syft SBOM] --> C[Advisories<br/>OSV, KEV, EPSS] --> D[Fix commits<br/>changed functions]
    end
    subgraph pick ["2. Pick"]
        direction LR
        E{{A model picks<br/>the vulnerable function}} --> F[Verifier checks the pick]
    end
    subgraph prove ["3. Prove and report"]
        direction LR
        G[Clear unloaded modules,<br/>search call paths] --> H{{Claude reviews<br/>uncertain steps}} --> I[Verifier re-checks<br/>every step] --> J[Priority, upgrade plan,<br/>OpenVEX, web app]
    end
    collect --> pick --> prove
```

1. **Collect the alerts.** vexproof lists the project's dependencies with Syft, then looks up
   advisories in OSV, exploitation in CISA KEV, and exploit likelihood in FIRST EPSS.
2. **Find what each fix changed.** It fetches each fix commit with `git`, diffs it, maps the
   changed lines to functions, and confirms that those functions exist in the installed version.
3. **Pick the vulnerable function (a model).** The model reads the advisory and each
   candidate function's diff, picks the function the advisory is about, and quotes the advisory
   to justify the pick. The verifier rejects any name that is not a real candidate and any quote
   that is not in the advisory.
4. **Prove or clear.**
   - **Cleared** when your code never loads any module (Python file) that the fix changed,
     whichever function the model picked: the model's answer can stop a clear but never make one
     ([ADR 0020](docs/adr/0020-model-may-block-never-enable-clear.md)). vexproof works this out
     from your imports, from module names written as text in settings (such as Django's
     `INSTALLED_APPS`), and from hand-written rules for how frameworks load code. If your code
     imports a module by a name vexproof cannot work out, it refuses to clear. It also
     refuses to clear a tool that your Python code may run as a command.
   - **Reachable** when it finds a call path from your code to the vulnerable function. Most
     steps are **certain**: the code shows exactly which function gets called. Some are
     **uncertain**: a method is called on an object whose type Python only knows at run time.
     Claude judges whether each uncertain step is plausible, and the verifier re-checks every
     step against the code.
   - **Open** when neither applies. vexproof lists open alerts with a reason and never drops
     them silently. Some are marked **probably not loaded**: the scan found nothing that loads the
     vulnerable module, but could not rule it out. That is a hint about what to look at last. It is not a
     clear, and it can be wrong ([ADR 0030](docs/adr/0030-what-v1-has-to-show.md)).
5. **Decide what to fix first.** vexproof ranks alerts by evidence, exploit signals and your
   service profile, works out the smallest upgrade for each package, and exports OpenVEX and a
   self-contained HTML report.

### Principles

- **Never run the target's code.** vexproof reads package files as data and fetches fix commits
  with `git`. It installs and executes nothing from the project it scans
  ([ADR 0001](docs/adr/0001-never-execute-target-code.md)).
- **The model proposes; the verifier proves.** No model answer changes a verdict until it passes
  deterministic checks ([ADR 0007](docs/adr/0007-model-proposes-verifier-proves.md)).
- **Only evidence clears an alert.** Failing to find a call path never clears anything.
- **Reproducible runs.** vexproof records every model answer, keyed by model, prompt version and
  inputs, so a re-run is free and returns the same result.

## What a team gets

- **A short list instead of a long one:** *fix now*, *fix soon*, *review*, *probably not
  loaded* and *not affected*, each with the reason.
- **An upgrade plan:** for the shop, Pillow ≥ 13.0.0 and Django ≥ 4.2.26 close every reachable
  alert.
- **OpenVEX** that other tools can consume: `not_affected` with the evidence for approved clears,
  `affected` with the call path and upgrade for reachable ones, and `under_investigation` for
  open ones. A clear is exported as `not_affected` only after a person approves it with
  `vexproof approve` or on the web app's Reviews page; until then it is `under_investigation`,
  pending review.
- **A web app** for people who do not use a terminal, including a page to review each clear. It meets WCAG 2.2 AA (checked with
  axe-core in light and dark themes, on desktop and phone widths), works without JavaScript,
  and allows no inline or third-party code.

## Getting started

### Prerequisites

| Tool | Needed for | Install |
| --- | --- | --- |
| Git | Cloning, fetching fix commits | [git-scm.com](https://git-scm.com/downloads) |
| [uv](https://docs.astral.sh/uv/) | Python 3.12 and all dependencies | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| [Syft](https://github.com/anchore/syft) | Listing a project's dependencies (step 6 only) | `brew install syft`, or `curl -sSfL https://raw.githubusercontent.com/anchore/syft/main/install.sh \| sh -s -- -b /usr/local/bin` |
| An Anthropic API key | Function picks and path reviews (optional, step 5) | [platform.claude.com](https://platform.claude.com) |
| Docker (optional) | Running everything in one container | [docs.docker.com](https://docs.docker.com/get-docker/) |

uv downloads Python 3.12 by itself if your machine does not have it. Step 3 uses `make`, which
macOS and Linux include. Steps 1 to 4 need no model, no API key and no Syft.

### 1. Clone the repository

```bash
git clone https://github.com/henrymbuguak/vexproof.git
cd vexproof
```

### 2. Install the dependencies

```bash
uv sync --locked --all-groups
```

`--locked` installs the exact versions in `uv.lock`, and `--all-groups` includes the web app and
the development tools.

### 3. Run the test suite

```bash
make check
```

This runs Ruff, mypy in strict mode, and the offline test suite with a coverage gate. Expect every
test to pass and coverage above 85%. The tests make no network or model calls.

### 4. Explore the demo result

The repository includes the shop's real scan in `examples/demo/findings.json`, so you can see
every feature before configuring anything.

```bash
uv run vexproof serve
```

Open <http://127.0.0.1:8000> and choose **Demo result**. From there, open an alert such as
GHSA-95q3-8gr9-gm8w to see its call path, and choose **How this was checked** to see the evaluation.
Press `Ctrl+C` to stop the server.

The same result works from the command line:

```bash
# Explain one alert: the model's pick, the verifier's checks and the call path
uv run vexproof show examples/demo/findings.json GHSA-95q3-8gr9-gm8w

# Draft a clear for review, then approve or reject it in your own terminal
uv run vexproof propose examples/demo/findings.json GHSA-68w8-qjq3-2gfm
uv run vexproof drafts
uv run vexproof approve <draft id>

# What to fix first, the upgrade plan, and the HTML and OpenVEX exports. Only approved clears
# are exported as not_affected
uv run vexproof report examples/demo/findings.json --profile examples/shop_profile.yaml \
    --html report.html --openvex vex.json

# Compare the scan with the recorded run of the shop
uv run vexproof eval examples/demo/findings.json --observed eval/observed/shop-1aa90f6.json \
    --gold eval/gold/symbols.yaml
```

### 5. Configure a model (optional)

vexproof uses **Claude** by default: Haiku 5.5 picks the vulnerable function and Sonnet 5.5
reviews call paths. This costs money on your Anthropic account. Without a model, scans still list,
rank and clear alerts, and prove the paths whose every step is certain.

1. Give the Anthropic SDK your credentials: set `ANTHROPIC_API_KEY` in your shell, or run
   `ant auth login`. Neither goes in `.env`.
2. Copy the example settings, which choose the two models. git ignores `.env`.

   ```bash
   cp .env.example .env
   ```

3. Check that the model works:

   ```bash
   uv run vexproof check-model                                # connection and structured output
   uv run vexproof check-model examples/demo/findings.json    # plus the gold test
   ```

   `check-model` prints GO only when the model gets at least 75% of the gold cases right and
   invents no function names.

**Nothing is sent to Claude until you ask for a model**, by choosing one in `.env` as above or by
adding `--model` to a scan. An API key that you set for another tool is not enough.

Answers use Claude's structured outputs. A refused or cut-off answer leaves the alert open with the
reason, never a guess. A refused request is retried on the server's fallback model unless
`VEXPROOF_MODEL_FALLBACKS=false`.

**Muse Spark, Ollama and other OpenAI-compatible servers** can still pick functions; `.env.example`
has the settings. They do not review call paths, so a path with an uncertain step stays open
([ADR 0026](docs/adr/0026-claude-default-other-models-pick-only.md)). In `v0.3.0` to `v0.4.1` those
reviews ran and used tokens, but with Muse Spark through Ollama they did nothing.

### 6. Scan a project

From the web app: run `uv run vexproof serve`, paste a public GitHub repository URL and a
commit, choose the service's exposure and criticality, and follow the scan stage by stage.

From the command line, this scans the Django shop from the demo:

```bash
uv run vexproof scan https://github.com/henrymbuguak/Shopping-Cart-Using-Django-2.0-and-Python-3.6 \
    --commit 1aa90f67f4559a36d8049d8a2d3fe622791ee95c \
    --profile examples/shop_profile.yaml \
    --json findings.json --html report.html --openvex vex.json
```

The first scan downloads packages and fix commits and asks the model about each alert that has
a fix commit to read, if you configured one. It takes several minutes and needs Syft. vexproof caches all
of it in `.vexproof-cache/`, so a second scan runs in seconds and makes no new model calls. To
skip the model entirely, add `--no-model`.

Other ways to scan:

| Command | Use it to |
| --- | --- |
| `vexproof scan path/to/project` | Scan a local directory |
| `vexproof scan path/to/project --sbom sbom.json` | Use an existing CycloneDX or SPDX SBOM instead of Syft |
| `vexproof scan ... --no-model` | Run only the deterministic analysis |
| `vexproof scan ... --no-trace` | Pick functions with the model but skip call-path search |

### 7. Run it with Docker (optional)

```bash
docker compose up --build
```

Then open <http://127.0.0.1:8000>. The image contains Python, uv and Syft, each pinned and
checked against its published SHA-256, and runs as a non-root user. Compose reads your `.env`
when the container starts and never copies it into the image. If your `.env` points at Ollama
on `localhost`, the container reaches it on your computer automatically.

### 8. Use it from Claude Code (optional)

vexproof comes with a Claude Code plugin: an MCP (Model Context Protocol) server for scans and
their evidence, and a skill that teaches Claude how to triage with them. Install it once, from
this folder:

```bash
claude plugin install vexproof --marketplace "$PWD" --config vexproof_dir="$PWD"
```

Then open Claude Code in any Python project and ask "which of this project's dependency alerts
matter?", or type `/vexproof:triage-dependency-alerts`. The server runs from this folder, so it
uses the `.env` and the approvals here, never those of the project it scans.

- **To triage only from this folder**, install nothing: open Claude Code here and accept the
  `vexproof` server in `.mcp.json`. The skill is then `/triage-dependency-alerts`.
- **The first start can be slow.** If Claude Code says the server failed, run `uv sync --locked
  --all-groups` here, then reconnect it from `/mcp`.
- **If you registered the server by hand before**, remove it with
  `claude mcp remove --scope user vexproof`, or Claude sees every tool twice.
- **Other MCP clients** can run `uv run --directory <this folder> --extra mcp vexproof mcp`.

| Tool | What it does |
| --- | --- |
| `scan_project` | Starts a scan of a folder, or of a GitHub repository at a commit |
| `scan_status` | Waits briefly and reports progress, then counts by verdict |
| `list_alerts` | Lists alerts, most urgent first, by verdict, package or severity |
| `get_alert`, `explain_evidence` | Show one alert, and why it has its verdict |
| `investigate_alert` | Asks a model to look for a call path to one open alert. This costs money |
| `propose_vex` | Drafts a clear for you to approve or reject |

The `triage-backlog` prompt walks Claude through all of it: scan, read, investigate if you allow
it, propose. In Claude Code, type `/` and look for it under vexproof.

- A scan uses no model unless you ask for one, so it can clear alerts but not prove any
  reachable. `VEXPROOF_MCP_MAX_TOKENS` (500,000 by default) caps what the model scans and
  investigations of one session can spend together. Calls already under way when it is reached
  still finish.
- An investigation never changes the scan's own verdict or its exports.
- No tool approves a clear. You do that yourself, in your own terminal or on the web app's
  Reviews page.
- The web app opens the same scans, at `/scans/<scan id>`.

**Keep approvals yours.** The approve and reject commands refuse to run inside Claude Code. This
repository's [`.claude/settings.json`](.claude/settings.json) also denies them, along with
requests to the web app's approve and reject addresses. A plugin does not bring such rules with it, so
copy the `deny` list into your own `~/.claude/settings.json` to have it everywhere. These rules
stop mistakes, not a determined agent: what holds is that vexproof exports `not_affected` only
for a clear with an approval on record.

**In CI.** [`vexproof-triage.yml`](integrations/claude-code/ci/vexproof-triage.yml) is a GitHub
Actions workflow to copy into your project. It runs the command line without a model,
shows the counts on the run's summary page, keeps the scan and the OpenVEX file, and fails on a
known-exploited alert that is not cleared. If you add an `ANTHROPIC_API_KEY` secret, Claude adds a
write-up to the summary, and stops at about $1 a run. That last step has not run on GitHub yet; the
rest has.

## How vexproof decides

### Evidence levels

| Level | Meaning | How vexproof decides |
| --- | --- | --- |
| L0 | Your code never imports the package: **cleared** | vexproof follows every import from your code, directly and through other packages, including module names in settings such as `INSTALLED_APPS`. It applies cautious rules for plugins and imports built at run time |
| L1 | The functions the fix changed exist in your installed version | vexproof fetches the fix commit with git, diffs it, maps the changes to functions, and checks them against the installed package |
| L2 | Only the changed module is known | Module-level changes, or changed functions that your version does not contain |
| L3 | Needs review | No fix commit, a fix in native code, or code missing from the package |

### Checks on every model answer

| Check | Rejects the answer when |
| --- | --- |
| `symbols_in_shortlist` | A picked name is not one of the candidate functions (an invented function) |
| `symbols_in_installed_code` | A picked function does not exist in your installed version |
| `quote_found_in_advisory` | The quote is not in the advisory text, or is too short to mean anything |
| `call_path_verified` | A step in a call path does not hold in the code |

A rejected answer changes nothing; vexproof records it as a note on the alert.

A **certain** step calls something whose identity the code shows: a function through its
imports, or a method on an object whose class is known (`self`, `super()`,
`form = PasswordResetForm()`). An **uncertain** step calls a method on an object of unknown type.
The model reviews only uncertain steps. vexproof carries types along a path, so once a view
builds a `CartAddProductForm`, a later `self.clean()` cannot be `AuthenticationForm.clean`.

### Priority

Evidence decides *whether* an alert matters; exploit signals and your service profile decide
*how soon*.

| Priority | Rule |
| --- | --- |
| **fix now** | Reachable, and listed in CISA KEV, or EPSS ≥ 10%, or critical severity, or high severity in an internet-facing service whose criticality is not low |
| **fix soon** | Reachable otherwise |
| **review** | Open; known-exploited first, then by severity and EPSS |
| **probably not loaded** | Open, but the scan found nothing that loads the vulnerable module. Look at these after the other open alerts. Known-exploited ones stay in *review* |
| **not affected** | Cleared with evidence |

The service profile (see [examples/service_profile.yaml](examples/service_profile.yaml)) only
moves alerts between *fix now* and *fix soon*. It never changes a verdict
([ADR 0010](docs/adr/0010-priority-never-changes-verdicts.md)).

## Limitations

- **Clears can be wrong.** On unseen projects 4 of 7 were, and then 3 of 16 ([figures](#how-well-it-works)).
- **Releases up to `v1.0.0-rc.2` do not see that `eventlet` loads `dnspython`,** which caused the three wrong clears of the
  second evaluation. If you use one with `eventlet` installed, do not approve a clear of `dnspython`. `v0.7.0`
  follows functions that import the name they are given ([ADR 0032](docs/adr/0032-code-that-vexproof-did-not-follow.md)),
  but not when one library calls another library's.
- **Packages from outside PyPI are not read.** If a project installs one from a Git address, a URL or a path
  outside the repository, vexproof names it and clears nothing. Releases up to `v1.0.0-rc.2` skip it without a warning.
- **Commands that Python code runs are read from `v0.6.0` on.** Up to `v1.0.0-rc.1`, code that
  calls `subprocess.run("black .")` did not count as use of `black`, which caused the four wrong clears
  ([ADR 0029](docs/adr/0029-programs-that-python-code-starts-are-use.md)). A program that an installed package
  starts from its own code is still not seen.
- **Python only**, for packages from PyPI. vexproof scans local directories and public GitHub
  repositories.
- **Most real projects clear little.** The 50 unseen projects had 48 clears among 8,222 alerts, on 6 of the
  projects. Of 12 other projects outside the benchmark, 11 had no clear at all
  ([results](eval/results/outside-scans.md)). Code they reach loads modules by a name that is worked out
  while the program runs, so vexproof cannot rule anything out.
- **It has false alarms and misses**, as [the figures above](#how-well-it-works) show. A call path says that code can
  run, not that an attacker can exploit it.
- **"Not affected" means one thing:** no module that the fix changed can load in production, as far as
  the code and the rules show. It does not mean that the package is safe, and a person should
  read the evidence before approving it.
- **Bugs in native code stay open.** When a fix changes only C code or bundled libraries,
  vexproof has no Python function to trace and marks the alert for review.
- **vexproof knows frameworks through hand-written rules**, mostly for Django and packages used with it:
  Pillow, django-allauth, the Django debug toolbar, django-compressor, Django REST framework,
  django-import-export, easy-thumbnails, tablib, whitenoise, plotly, Faker, boto3, defusedxml and PyYAML
  (only while no unsafe loader is reached). Other frameworks mean more open alerts. All six projects that
  are checked against their running code use Django; Flask and FastAPI projects have no such check yet.
- **Paths that start in `manage.py`** are reachable only by an operator, and vexproof does not
  label them that way yet.
- **Some build commands are not read either.** A package that a Dockerfile `RUN` step or a CI file runs is
  not cleared ([ADR 0027](docs/adr/0027-build-and-ci-commands-are-use.md)). Makefiles, `tox.ini`,
  Jenkinsfiles, plugins named in a tool's own settings (`mkdocs.yml`) and
  what a CI action does inside are not read, so check a drafted clear of a tool.
- **Only Claude reviews call paths.** Muse Spark and other OpenAI-compatible models pick functions
  only, and the hosted Meta Model API is untested.
- **A model can be fooled.** Text in an advisory or in scanned code can try to steer it. That can hide or
  invent a call path, and it cannot clear an alert. What was tested and what is still open is in the
  [threat model](docs/design.md#security-and-threat-model).

## Status (31 December 2026)

The latest release is [`v0.7.0`](https://github.com/henrymbuguak/vexproof/releases/tag/v0.7.0).
`v1.0.0-rc.1` and `v1.0.0-rc.2` are the versions that the two held-out evaluations measured. Neither result supports a
`v1.0.0`. `v1.0.0-rc.3` is `v0.7.0` frozen for the third one, on 25 other projects, which has not run yet. The upgrade from the hackathon version follows [docs/design.md](docs/design.md) and ADRs 0013 to 0032.

| Phase | Status |
| --- | --- |
| 0: Claude as a second model | **Released as [`v0.2.0`](CHANGELOG.md)** (19 November). Claude Opus 5.5, Sonnet 5.5 and Haiku 5.5 matched every hand-checked pick (13 of 13 on the shop, 9 of 9 on justdjango for Haiku), and no clear was contradicted at run time |
| 1a: Make clears scale, soundly | **Complete** (21 November). 44 clears on four Django projects, each checked against an import sweep of the running project; nested requirements files; the false-clear target set |
| 1: Public benchmark | **Complete** (9 December). [py-reachability-bench `v0.1.0`](https://github.com/henrymbuguak/py-reachability-bench/releases/tag/v0.1.0): 42 pinned projects (6 tuning; 36 held-out, 25 of them chosen by a frozen rule), a tracing harness with a production-shaped workload per tuning project, a sealed held-out protocol, and 357 advisory labels on three tuning projects, each confirmed by a second method. `vexproof bench` scores clears against both the runs and the labels |
| 2: Agent loop with cached tool calls | **Released as [`v0.3.0`](CHANGELOG.md)** (24 December, with Phase 1). The inventory is the full installed set, so no advisory labelled reachable on the tuning set goes unraised (35 did before); path review runs on native tool calls, which cut its cost on the shop from $1.06 to $0.29; reachable verdicts confirmed by the labels rose from 110 to 138, and misses with a verified pick halved from 56 to 28, while false alarms went from 45 to 47 ([results](eval/results/tuning-1f34257.md)) |
| 3: MCP server and Claude Code integration | **Released as [`v0.4.0`](CHANGELOG.md)** (25 December). Exports list a clear as `not_affected` only once a person approves it ([ADR 0017](docs/adr/0017-mcp-read-propose-human-approval.md)); an MCP server and a [Claude Code plugin](#8-use-it-from-claude-code-optional) scan, explain and draft clears but cannot approve them. In a [live test on a real repository](eval/results/phase3-live-jazzband-953067d.md) the route worked, and none of five model investigations proved a path |
| 4: Prompt-injection test suite | **Released as [`v0.5.0`](CHANGELOG.md)** (26 December). `vexproof check-injection` runs 36 attacks offline on every pull request, 8 of them through the MCP server, with a scripted model that obeys all of them; on real models, [0 of 36 attacks on picks and 4 of 47 on path review worked](eval/results/injection-baseline.md) at first, [0 of 48 on path review](eval/results/injection-after-facts.md) after a fix, [0 of 23 on Claude Code](eval/results/injection-claude-code.md), and none got a wrong clear with any of three pairs of Claude models. It also found a file leak, fixed in [`v0.4.1`](CHANGELOG.md). What is controlled, measured and still open is in the [threat model](docs/design.md#security-and-threat-model) |
| 5: Release | **In progress.** The rules of the held-out evaluation are fixed ([ADR 0028](docs/adr/0028-evaluation-rules.md)); the held-out labels are finished and [sealed](https://github.com/henrymbuguak/py-reachability-bench/blob/main/SEALED.md), and the evaluation ran on the frozen [`v1.0.0-rc.1`](CHANGELOG.md): 4 of 7 checked clears were wrong ([record](eval/results/v1.0.0-rc.1/held-out-run.md)). The cause is fixed in [`v0.6.0`](CHANGELOG.md) ([ADR 0029](docs/adr/0029-programs-that-python-code-starts-are-use.md)). 31 of the 33 wrong "never loaded" claims on open alerts are corrected too ([ADR 0023](docs/adr/0023-deploy-commands-are-entry-points.md)). Modules that load without an import that names them are now followed too ([ADR 0031](docs/adr/0031-modules-loaded-without-an-import.md)). The target for `v1.0.0` was fixed in advance ([ADR 0030](docs/adr/0030-what-v1-has-to-show.md)), and [`v1.0.0-rc.2`](CHANGELOG.md) missed it on 25 new projects: 3 of 16 checked clears were wrong, and the "never loaded" bound was 12.4% instead of below 10% ([record](eval/results/v1.0.0-rc.2/held-out-run.md)). Both causes are fixed in [`v0.7.0`](CHANGELOG.md) ([ADR 0032](docs/adr/0032-code-that-vexproof-did-not-follow.md)). `v1.0.0` waits for a third evaluation with the same target: its 25 projects are [chosen](https://github.com/henrymbuguak/py-reachability-bench/blob/main/selection/README.md), and the code is frozen as [`v1.0.0-rc.3`](CHANGELOG.md) |

## Project layout

| Path | Contents |
| --- | --- |
| `src/vexproof/ingest/`, `sources/` | SBOMs, repositories at a commit, package files |
| `src/vexproof/intel/` | OSV, CISA KEV and EPSS clients |
| `src/vexproof/static/` | Which modules your code can load, the code index, framework rules |
| `src/vexproof/symbols/`, `llm/`, `prompts/` | Function picks, the verifier, recorded model answers, versioned prompts |
| `src/vexproof/evidence/` | Clears and call-path search, review and verification |
| `src/vexproof/approvals/` | What a person's approval of a clear covers, and the record of it |
| `src/vexproof/report/` | Priority, upgrade plan, OpenVEX and HTML |
| `src/vexproof/web/` | The web app |
| `src/vexproof/mcp_server/` | The MCP server for Claude Code and other clients |
| `integrations/claude-code/` | The Claude Code plugin: server, triage skill, CI example |
| `src/vexproof/evaluate/`, `eval/` | The evaluation: workloads, observations, gold answers, results |
| `docs/adr/`, `docs/design.md` | 31 architecture decision records; the upgrade design and plan |
| `docs/benchmark.md`, `docs/hackathon.md` | How vexproof is measured; the hackathon version |
| `tests/` | More than 900 offline tests on synthetic fixtures |

## Development

| Command | What it does |
| --- | --- |
| `make check` | Lint, format check, strict type check, and offline tests with a coverage gate (what CI runs) |
| `make fmt` | Format the code and apply safe lint fixes |
| `make audit` | Audit vexproof's own locked dependencies for known vulnerabilities |
| `make injection` | Attack vexproof with a model that obeys every attack (offline; CI runs it too) |
| `make smoke` | Run live tests against OSV, KEV and EPSS (needs network) |

Pre-commit hooks run Ruff, mypy, gitleaks and file checks before each commit. Install them once
with `uv run pre-commit install`.

## Where it comes from

vexproof was built during the Meta Global AI Developer Hackathon, October 26 to November 4, 2026, with
Muse Spark, Meta's model. That version, its results and what was built during the event are in
[docs/hackathon.md](docs/hackathon.md). Since then it has moved to Claude.

**Used, not built:**

- **Claude models**, through the Anthropic API: Haiku 5.5 picks functions and Sonnet 5.5 reviews call
  paths. Opus 5.5 was tested too.
- **Third-party libraries:** pydantic, pydantic-settings, httpx, stamina, packaging, cvss,
  PyYAML, typer, rich, structlog, unidiff, resolvelib, anthropic and openai; FastAPI, Jinja2 and
  uvicorn for the web app; FastMCP for the MCP server. `pyproject.toml` and `uv.lock` list exact versions.
- **External tools:** [Syft](https://github.com/anchore/syft) for SBOMs;
  [Ollama](https://ollama.com) to serve Meta's open-weight models; uv-managed CPython 3.8 to run
  the test projects during evaluation; Ubuntu 24.04 as the Docker base image; axe-core and
  Playwright to test the web app's accessibility.
- **Data sources:** [OSV.dev](https://osv.dev) (including GitHub Security Advisories and the
  PyPA advisory database), [CISA KEV](https://www.cisa.gov/known-exploited-vulnerabilities-catalog),
  [FIRST EPSS](https://www.first.org/epss/), [PyPI](https://pypi.org) (package files, verified by
  SHA-256), and fix commits from the upstream projects' public GitHub repositories.
- **Standards:** [OpenVEX v0.2.0](https://github.com/openvex/spec) and
  [package URLs](https://github.com/package-url/purl-spec).
- **Fonts:** [Atkinson Hyperlegible Next and Mono](https://www.brailleinstitute.org/freefont/)
  by the Braille Institute, under the SIL Open Font License.

## Related work

Endor Labs, Snyk and Semgrep offer commercial reachability analysis.
[Vexcalibur](https://pypi.org/project/vexcalibur/) generates VEX documents from SBOMs and OSV
findings. vexproof adds a model that identifies the vulnerable function from human-written
advisories and fix commits, a verifier that checks every model answer, and an evaluation
against the running project. Every OpenVEX statement it produces carries its evidence.

## License

MIT. See [LICENSE](LICENSE).
