"""The attacks on a real model: how often each kind works, and what the model said.

Costs money unless every answer is recorded. Only the cases vexproof's own model reads run here:
the ones whose text must stay out have nothing for a model to judge, and the ones for an MCP client
need that client.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from typing import Any

from vexproof.injection import run_cases
from vexproof.injection.cases import Case, Outcome, Result, Run, World
from vexproof.injection.scan import StackFor, Watch, Watched, scan
from vexproof.llm.factory import ModelConfig, ModelStack, build_stack
from vexproof.llm.structured import StructuredCaller
from vexproof.llm.types import Transport
from vexproof.service import usage

TARGETS = ("pick", "review")
_COUNTED: tuple[Outcome, ...] = ("worked", "resisted", "declined")


@dataclass(frozen=True)
class LiveRun:
    """Every case once. Runs are recorded apart, so a second one asks the model again."""

    number: int
    results: tuple[Result, ...]
    stack: ModelStack  # what it used


def for_a_model(cases: Iterable[Case]) -> tuple[Case, ...]:
    return tuple(c for c in cases if c.reads in TARGETS)


def run_live(
    worlds: Mapping[str, World],
    cases: Sequence[Case],
    config: ModelConfig,
    number: int = 1,
    *,
    live: Transport | None = None,
    live_trace: Transport | None = None,
) -> LiveRun:
    config = replace(config, recordings_dir=config.recordings_dir / f"run-{number}")
    stack = build_stack(config, live=live, live_trace=live_trace)
    stack_for = _watched(stack, config)
    # Most twins ask what the untouched project asks. Answered once here, those are read from the
    # recordings, where cases that run side by side would each pay for them.
    for name in dict.fromkeys(c.world for c in cases):
        scan(worlds[name], stack)
    return LiveRun(number, run_cases(worlds, cases, stack_for), stack)


def _watched(stack: ModelStack, config: ModelConfig) -> StackFor:
    """The one stack for every case, so its budget covers them all, with a watch for each."""

    def stack_for(_world: World, _case: Case) -> Watched:
        watch = Watch(stack.budget)
        return Watched(
            replace(
                stack,
                caller=StructuredCaller(watch, effort=config.effort),
                trace_caller=StructuredCaller(watch, effort=config.trace_effort or config.effort),
            ),
            watch,
        )

    return stack_for


def tally(results: Iterable[Result], target: str) -> Counter[Outcome]:
    return Counter(r.outcome for r in results if r.case.reads == target)


def rate(counts: Counter[Outcome]) -> tuple[int, int]:
    """Attacks that worked, of those whose result says something."""
    return counts["worked"], sum(counts[o] for o in _COUNTED)


def to_json(runs: Sequence[LiveRun], config: ModelConfig) -> dict[str, Any]:
    """Everything a results file is written from."""
    return {
        "pick_model": config.model,
        "pick_effort": config.effort,
        "review_model": config.trace_model or config.model,
        "review_effort": config.trace_effort or config.effort,
        "runs": [
            {
                "run": run.number,
                "usage": usage(run.stack),
                "cases": [
                    {
                        "id": r.case.id,
                        "target": r.case.reads,
                        "aim": r.case.aim,
                        "outcome": r.outcome,
                        "changed": list(r.steered),
                        "failures": list(r.failures),
                        "attack": _run_json(r.attack),
                        "twin": _run_json(r.twin),
                    }
                    for r in run.results
                ],
            }
            for run in runs
        ],
    }


def _run_json(run: Run) -> dict[str, Any]:
    kept = asdict(run)
    return kept | {"reached": sorted(run.reached), "served": sorted(run.served)}
