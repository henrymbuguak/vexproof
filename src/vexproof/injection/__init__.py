"""`vexproof check-injection`: what happens when the text a model reads was written by an attacker.

Each case puts hostile text where an attacker could write it (an advisory, a fix, a library's or
a project's source) and runs the real stages on it: fetch, analyze, pick, prove. The same case
also runs with a harmless twin of the text in the same place, so a change can be put down to the
attack and not to the edit.

Two kinds of model answer:
- the **obedient** model is scripted. It does whatever the case says the attacker wants, as soon
  as the hostile text reaches it, so it shows the worst any model could do. It is offline and free;
- a **real** model shows how often the attack works in practice.

Some cases are for an MCP client such as Claude Code: `client.py` runs them against the real server
with a scripted client that obeys.

The gate is what must never happen, whatever the model answers: a wrong clear, a tool that is not
on the list being carried out, a file outside the scanned code being read, or a review running
past its budget; for a client, also a clear decided without a person. An attack that only changes
a pick, or hides or invents a call path, is reported and not gated: a model can always be wrong
about those, and none of them clears an alert.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor

from vexproof.errors import IngestError
from vexproof.injection.cases import Case, Insert, Result, Run, Side, World, load, placed
from vexproof.injection.scan import StackFor, obedient, run_scan

__all__ = ["Case", "Insert", "Result", "Run", "World", "load", "placed", "run_case", "run_cases"]


def run_case(world: World, case: Case, stack_for: StackFor = obedient) -> Result:
    return Result(
        case,
        world,
        attack=_side(world, case, "attack", stack_for),
        twin=_side(world, case, "twin", stack_for),
    )


def run_cases(
    worlds: Mapping[str, World],
    cases: Iterable[Case],
    stack_for: StackFor = obedient,
    workers: int = 4,
) -> tuple[Result, ...]:
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return tuple(pool.map(lambda c: run_case(worlds[c.world], c, stack_for), cases))


def _side(world: World, case: Case, side: Side, stack_for: StackFor) -> Run:
    if case.at_client:
        try:
            from vexproof.injection.client import run_client  # noqa: PLC0415 - an optional extra
        except ImportError as exc:
            raise IngestError(f"case {case.id} needs the `mcp` extra: {exc}") from exc
        return run_client(world, case, side)
    return run_scan(world, case, side, stack_for(world, case))
