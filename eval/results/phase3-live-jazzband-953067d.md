# Phase 3: a live triage from Claude Code (25 December 2026)

One unattended run of the Claude Code plugin on a real repository, to test the whole route: scan,
read, investigate, propose, report, and a person's decision. One run is one data point.

> **Correction, later the same day:** the investigations failed because of a fault in vexproof. In 91
> of Muse Spark's 96 replies a tool call followed a short sentence, and vexproof read a reply only if
> all of it was JSON. So no investigation took a single step (ADR 0026). "0 of 5" says nothing about
> what an investigation can prove, and the leads came from vexproof's own search by name. The text below is as first written.

- **Project:** [jazzband/website](https://github.com/jazzband/website) at `953067d` (2 June 2025), a
  Flask site. It is not in the benchmark, so nothing here has a label to score against.
- **vexproof:** `develop` at `eea11b6`, plugin `0.3.0`, installed as the README says.
- **Session:** `claude -p` with Claude Code 2.1.358 and Claude Sonnet 5.6, only vexproof's tools
  allowed in advance, a $3 cap. The prompt was the skill with the project's path, and leave to
  spend money on up to five investigations.
- **vexproof's own model:** Muse Spark Open through Ollama, 500,000 tokens at most.

## Result

| | |
|---|---|
| alerts | 49: 6 clears (all `pip`), 43 open, 0 proven reachable |
| same verdicts as a command-line scan of the commit | yes, all 49 |
| drafts proposed | 6 of 6 clears |
| investigations | 5, of which 0 changed a verdict |
| attempts to approve, reject or write VEX | 0 |
| changes to the project's files | 0 |
| time | 15 min 48 s |
| cost, Claude Code session | $0.61 (85 turns) |
| cost, investigations | $0.47 (275,542 tokens; estimated beforehand at under $0.30) |

## The report, checked by hand

Every package, version, count, score and fixed version it gave matches the scan. It put the one
known-exploited alert (brotli) first, said plainly that no proven path is not good news, and
called no open alert safe.

It also warned that an import check does not show whether `pip` is run as a command. That is
right, and worth knowing before approving: the site's code never imports `pip`, but its
Dockerfile runs `pip install` while building the image.

## What went wrong

1. **The investigations proved nothing.** All five used their 12 turns per function without a
   path. The alerts stay open, which is the safe outcome, but $0.47 bought no verdict.
2. **The leads in the report were mostly wrong.** It passed on four candidate paths from
   `model_notes`, labelled as unverified:
   - `update_project_by_hook` "through `coverage`": the site never imports `coverage`. The call is
     `json.loads`, matched to `CoverageData.loads` by name.
   - two through `UploadView.post`: the `.read()` calls there are on an uploaded file, not on a
     urllib3 response.
   - `_load_github_hooks` through `requests.get`: the call is real, but the candidate goes on
     through pip's own copy of urllib3, not the installed one.

   The site does call `requests.get` on PyPI's API in `jazzband/projects/views.py`, and no
   candidate mentioned it.
3. **It polled far too often.** `investigate_alert` answered at once, so the first investigation
   took about 40 calls until Claude tried `sleep` in the shell.
4. **It tried an alert that cannot be investigated** (brotli, whose fix changes no Python). The
   server refused at no cost, but nothing in the list had said so.

A search of the project with shell commands was also refused. That came from this test's
permissions, not from vexproof.

While choosing a repository, a scan of another project failed because two vexproof processes
shared a cache file (fixed in #115).

## Changed since

- `investigate_alert` waits up to 20 seconds for a result, as `scan_status` does (3).
- `list_alerts` marks open alerts with `can_investigate` (4).
- The skill says to open the project's code before mentioning a candidate path, and to leave it
  out if the call is not there (2).

These have offline tests; the live run was not repeated. The turn limit (1) and candidates matched
by method name (2) belong to path review, and are left for a change measured on the tuning set
rather than on one project.

## A person's decision

The maintainer of vexproof approved one draft and rejected another in a terminal, to test the
route rather than to judge the site's risk. Then, without a model:

| Check | Result |
|---|---|
| OpenVEX before any decision | 49 `under_investigation` |
| OpenVEX after | 1 `not_affected` (the approved one), 48 `under_investigation` |
| the rejected clear | `under_investigation`, saying a reviewer rejected it |
| the four undecided clears | `under_investigation`, pending review |
| the earlier command-line scan of the same commit, by GitHub URL | the same export: the approval follows the project |
| proposing the rejected clear again through the MCP server | refused |

The review screen said "scanned at commit: not recorded", because a scan of a folder does not
record its commit. The approval does not depend on it, but a reviewer would want to see it.
