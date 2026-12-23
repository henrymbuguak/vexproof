# ADR 0025: The hand-written review loop stays the default; the Claude Agent SDK is not adopted

**Status:** accepted (2026-12-24) · **Date:** 2026-12-23 · Extends ADR 0013 and ADR 0014 · Answers the open
question in `docs/design.md` ("Hand-written loop or Agent SDK as the default, decided at the end
of Phase 2?") · Evidence: `eval/results/phase2-*.md`

## Context

The design's agent loop section says: keep the review loop hand-written on the Messages API so
it stays testable against the scripted transport; evaluate the Claude Agent SDK only after the
benchmark exists, and adopt it only if it removes code without weakening replay. The benchmark
now exists (py-reachability-bench `v0.1.0`), and Phase 2 used it for every change. This records
the evaluation against that test.

**What the loop is.** `Tracer._run` and `Tracer._apply` in `evidence/trace.py`, about 100 lines:
one conversation that only grows (ADR 0014), six tools (`accept`, `search`, `callers`,
`source`, `propose_edge`, `give_up`), a per-target budget of turns, tokens and seconds checked
between turns, and every proposed path or edge re-checked by the verifier before it counts. The
rest of `trace.py` (rendering, the verifier calls, records) and the transports in `llm/` would be
needed with or without the SDK.

**What replay is worth.** `RecordingTransport` keys each request on model, prompt version, system
text, messages and tools (`ModelRequest.key`), so a request the code did not change replays for
free. In Phase 2 every change was first measured by a $0 replay of all six tuning projects,
which showed exactly which requests it changed; only those went live. The last four live runs,
each measuring a batch of changes, cost $0.74, $0.57, $0.60 and $0.29. In the run after #95, 106 of 2,131
model calls went live; the rest replayed. Several changes were reworked before any spend because
the replay exposed a side effect: the decoder step drawing unrelated targets (#93), four certain
PDF false alarms (#94). Other changes were shaped so that the requests they did not concern
stayed byte-identical and kept their recordings (#96's guard lines, #98's framework notes,
#99's `mapped_from`).

**What the Agent SDK is.** Claude Code's harness as a library: its own loop, system prompt,
context management and built-in tools (file, shell, web), with custom tools added through MCP.

## Decision

Keep the hand-written loop as the only loop. Do not adopt the Claude Agent SDK for the review
loop. Close the design's open question with this answer.

## Why, against the design's test

- **It would weaken replay.** The SDK builds the requests: its system prompt, how it manages and
  compacts context, and its tool definitions change with the SDK's version, outside vexproof's
  control. Requests would no longer be byte-stable, so the recording key would miss, and every
  benchmark run would be a full live run instead of a targeted one. Recording at the tool level
  instead would not replay the model's turns, which is what the benchmark needs.
- **It would not remove much code.** The loop is about 100 lines. The SDK would replace those
  and add an MCP server for the six tools, a configuration that turns off its built-in tools, and
  a bridge from its events to `TraceRecord` and the per-target budget.
- **It would weaken the tests.** `tests/llm_fakes.ScriptedTransport` drives the loop offline,
  turn by turn, in the unit tests. The SDK's loop runs its own transport.
- **It is Claude-only.** `MetaTransport` and the emulated tools (ADR 0013) keep the loop
  provider-neutral; the SDK would make that a second code path.
- **Its built-in tools are a risk here.** The review shows untrusted code from the analysed
  project and its dependencies. The loop's only tools read the index and return text; a harness
  whose defaults include a shell and file writes would have to be locked down, and that has to
  be verified on every SDK update.

## Consequences

- Phase 2 closes with one loop, the one the benchmark measured.
- The prompt-cache and budget handling stay in vexproof's code (`llm/claude.py`,
  `llm/budget.py`), and so does their maintenance.
- Revisit if the SDK lets a caller record and replay at the request level with stable requests,
  or if the loop grows well past its current size (for example, a second loop for another
  purpose). The test stays the design's: adopt only if it removes code without weakening replay.
- Claude Code remains a supported client of vexproof through the MCP server; this decision is
  about vexproof's own review loop, not about where vexproof is used.
