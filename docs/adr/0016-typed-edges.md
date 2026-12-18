# ADR 0016: Typed edges: one check per edge kind, added as code

**Status:** accepted (2026-12-18) · **Date:** 2026-11-18, implemented 2026-12-18 (signals and registries, `evidence/edges.py`) · See `docs/design.md`, "Typed edges (use 3)"

## Context
Frameworks connect code by declaration rather than by call: signal receivers, plugin registries,
URL routes, settings, template filters. The call index cannot see these, so targets reached only
this way have no candidate path and get no model call today.

## Decision
- The trace loop can propose a typed edge: a kind, a file, a name and a target. The model
  supplies names and patterns; the verifier parses the file and finds the node and its line.
- Each kind has its own check, written as code with tests, never added by prompt. A kind without
  a check is not accepted.
- Every edge is anchored in reached code. Its "from" side must be reached, and for signals and
  registries the module holding the registration must also be loaded. An edge whose anchor is not
  reached is rejected, never treated as a new entry point.
- Signals and registries are built first. Template filters wait for a Django template parser.

## Consequences
Evidence records and the VEX export carry the edge kind. New frameworks need new checks before
the model can use their edges.

## Implementation (2026-12-18)
- `evidence/edges.py` holds one check per kind, `signal` and `registry`. Path review offers a
  `propose_edge` tool (`trace_path.v5`) that takes a kind, a file, a name and a target.
- **signal**: the file must connect the receiver, with `@receiver(signal)` or
  `signal.connect(receiver)`. The connection must be at the file's top level or in an
  `AppConfig.ready`; a connection under a condition there is accepted, and its note says so. The
  edge runs from each `signal.send(...)` or `send_robust(...)` in reached code.
- **registry**: the file must register the target under a literal key, by one of:
  - `REGISTRY["key"] = target`;
  - a dict literal;
  - a call such as `register_decoder("key", target)`, whose function stores its first two
    arguments in a module-level dict.

  The edge runs from each read of that dict in reached code (a subscript or `.get`), using the
  same literal key or a computed one. A class target leads to the `__init__` it runs.
- A verified edge is a certain hop, like the existing dispatch rules. It joins the search for
  every later target, and its note goes into the evidence. A hop's `via` names the edge kind
  (`signal_edge`, `registry_edge`).
- An edge can only add a path, so it can make an alert reachable but never clear one (ADR 0020).
- Checked against the shop's installed code, without a model:
  - registry: Pillow 4.3 `register_decoder('MSP', MspDecoder)`, read by `Image._getdecoder`;
  - signal: Django 2.0 `update_last_login`, connected in `AuthConfig.ready` and sent by
    `django.contrib.auth.login`.

  Every project function already starts a path, so signal edges add paths only through
  receivers inside libraries.
