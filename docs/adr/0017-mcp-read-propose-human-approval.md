# ADR 0017: The MCP surface is read and propose only; approval is human

**Status:** accepted (2026-12-24) · **Date:** 2026-11-18, amended 2026-12-24 (see "Amendments") · See `docs/design.md`, "MCP server, Claude Code and
human approval"

## Context
vexproof becomes usable from Claude Code and other MCP clients. A clear suppresses an alert, so
an agent must not be able to turn its own work into a `not_affected` statement. An agent with a
shell, running as the same user, can do anything that user can, so no local check is a security
boundary.

## Decision
- The MCP server exposes reading and proposing only: scans, alerts, evidence and VEX drafts.
  There is no approve tool.
- Approval happens through `vexproof approve` in an interactive terminal (it refuses without one)
  or through the review UI, whose approve endpoint requires a same-origin fetch header and a
  per-form token.
- An approval records the reviewer, the time and a hash of the facts that decide the clear: the
  package and version, the referenced fix commits, the deciding modules, and the closure's reasons
  and blockers. Free text is not hashed, so a re-run does not void approvals.
- The export writes `not_affected` only for an alert whose approval record matches that hash.
  Every other clear is exported as `under_investigation`, pending review.
- Reachable verdicts need no approval, since a false alarm is the safe direction.

## Amendments (2026-12-24)
Settled when Phase 3 started, before any of it was built:
- **What is hashed** (`approvals/facts.py`): the advisory ID as well, since two advisories can
  share a package, fix and modules. A module clear is hashed on the package and version, the
  referenced fix commits, every module that decides it, and the check it passed. A package clear
  has no deciding modules, so it is hashed on the package and version and its closure checks.
- **Blockers void rather than vary.** No module clear can stand beside a closure blocker or a
  change to compiled code, so a record that shows either has no hash and cannot be approved.
- **An approval carries over to later commits** of the same project while the hash matches. Every
  scan recomputes the clear, so a deciding module that starts loading removes it.
- **A project is its GitHub repository**, whether scanned from the URL or a clone, plus the folder
  inside it when only part is scanned. Any other project is identified by a digest of its folder's
  path, so its approvals do not follow it when the folder moves (`ingest/project.py`).
- **The terminal commands also refuse when `CLAUDECODE` or `CI` is set**, and untrusted text is
  printed without control characters, so an advisory cannot redraw what the reviewer reads.
- **The review UI decides only on the reviewer's own computer.** The approve and reject endpoints
  need a local address in the browser, `Sec-Fetch-Site: same-origin`, and a token signed for that
  draft and that decision, which expires after an hour. The local address also stops a site that
  points its own name at 127.0.0.1, and anyone else on the network when the app listens beyond
  this computer. The demo is read-only (`web/guard.py`, `web/drafts.py`).
- **A rejected clear says so** in exports: `under_investigation`, noting the reviewer's rejection.
- **A rejection is final for its draft**, and withdraws an approval. It is stored with its reason
  on the reviewer's machine and can be exported; it is not written into the benchmark, whose
  labels stay with the people who curate them.
- **MCP scans do not call a model unless asked**, scan by scan and under a spending cap, so an
  agent cannot spend money unprompted. The cap covers all the scans of one server process
  together, because a cap per scan would not limit an agent that keeps asking.
- **`explain_evidence` returns verified evidence only** in `v0.4.0`. Summaries written by a model
  come later, if at all.
- **The install hook is not part of `v0.4.0`.** It is optional, and which repository it belongs in
  is still open.

Added on 2026-12-26:
- **An approval that lapsed says so.** When the facts change, the alert used to look like one nobody had
  reviewed. It now says when it was approved and what has changed (`approvals/lapsed.py`). Earlier
  approvals are found by advisory and package, because an alert's ID holds the package version. This only
  explains: the hash alone decides whether an approval counts.

## Consequences
The guarantee is that every `not_affected` statement vexproof emits traces to an approval record.
A file an agent writes by hand is not vexproof output. Signed approvals with a reviewer key held
outside the agent's environment are future work.
