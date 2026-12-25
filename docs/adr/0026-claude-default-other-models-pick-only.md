# ADR 0026: Claude is the default model; other models pick functions and review nothing

**Status:** accepted (2026-12-25) · **Date:** 2026-12-25 · Amends ADR 0013 (default model) and ADR 0014 (tools
for other vendors) · Extends ADR 0018

## Context

Muse Spark was the default because the hackathon version was built on it. Every measurement since
Phase 0 used Claude.

ADR 0014 gave path review native tools on Claude. For the OpenAI-compatible transport the tools were
written into the system prompt, and the reply had to be a JSON object naming one. That was tested
with a scripted model that always answered in that form, and marked as not checked live.

On 25 December 2026 the injection suite ran on Muse Spark Open through Ollama. All 292 path-review
replies were a sentence of prose. Offered real tools, the same model called them correctly. Told
about tools in text, it appears to call its own, and the server drops the call: the replies used
far more tokens than they showed. So each review spent its 12 turns without a step, and the alert
stayed open. The five investigations of the live test on jazzband/website failed the same way: 96
of 96 replies were prose. Releases `v0.3.0` to `v0.4.1` have the fault. Function picks do not use
tools and are not affected, and no clear could come of it.

## Decision

1. Claude is the default: Haiku 5.5 picks and Sonnet 5.5 reviews, at high effort, the pair the
   benchmark was measured with. A model named in `VEXPROOF_MODEL` also reviews, unless
   `VEXPROOF_TRACE_MODEL` names another.
2. The default alone never spends. A scan uses a model without being told to only if the settings
   choose one. The Anthropic SDK finds credentials by itself, and they may be there for another tool.
   `--model` asks for the default.
3. Only the Claude transport may call tools. With any other, picks work, paths with an uncertain
   step stay open with a note, an investigation is refused with the reason, and the scan says that
   reviews were off. The transport raises an error if it is ever given tools.
4. The layer that wrote tools as text and repaired the replies is removed.

## Alternatives

- **Native tools for the OpenAI-compatible transport.** It would work for Muse Spark today. It also
  means a second tool protocol to test live on each server and model, for models the benchmark does
  not measure. Not now; nothing here prevents it.
- **Remove the OpenAI-compatible transport.** Picks work with it, local models are of use to people
  who cannot send code out, and the `v0.1.0` picks still replay.

## Consequences

- Settings from before that name another model and no `VEXPROOF_MODEL_API` now stop with a message
  that says what to set.
- A scripted model proves that the parts fit, not that a real model uses them. A transport feature
  counts as working only after a live reply was read.
