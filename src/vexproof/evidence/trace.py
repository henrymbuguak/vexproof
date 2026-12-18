"""Find a call path to each verified vulnerable function; the model reviews the uncertain hops.

1. A deterministic search finds the cheapest path from project code to the function (paths
   made only of certain hops first), and the verifier checks it hop by hop (`paths.py`). No
   path: done, no model call.
2. Every hop certain: accepted without a model.
3. Otherwise a model reviews it in a short loop: accept (saying why each uncertain hop is
   plausible), search again around a wrong hop (`avoid`) or along a known route (`through`), or
   look at `callers` and `source`. Whatever path it accepts is verified again; the model can
   steer the search, never invent a hop. It can also propose a typed edge (a signal receiver, a
   registry entry) that the call index cannot see; code checks it (`edges.py`) before the search
   may use it. Each step is a tool call in one conversation that only grows, so earlier turns
   are read from the prompt cache (native on Claude, emulated for other transports).

Requests depend only on the target and the evidence shown, never on the advisory, so findings
that share a vulnerable function share answers, and recordings replay across runs.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from vexproof.evidence.edges import KINDS, EdgeProposal, TypedEdge, check_edge
from vexproof.evidence.paths import (
    SearchResult,
    Step,
    VerifiedPath,
    find_path,
    route_notes,
    verify_path,
)
from vexproof.llm.structured import StructuredCaller
from vexproof.llm.types import BudgetExceededError, Message, ModelError, ToolSpec
from vexproof.prompts import load_prompt
from vexproof.static.codeindex import CodeIndex, Scope

PROMPT_VERSION = "trace_path.v5"  # v4 (ADR 0014) plus typed edges (ADR 0016)
PURPOSE = "trace_path"
MAX_STEPS = 12
MAX_OUTPUT_TOKENS = 16_000
_LIST = 25


class TraceAction(BaseModel):
    """One review step: a tool call's name and input. Strict, with no repair: a transport that
    has no native tools repairs its model's replies before they get here (`emulated_tools`)."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["accept", "search", "callers", "source", "propose_edge", "give_up"]
    avoid: list[str] = Field(default_factory=list)
    through: list[str] = Field(default_factory=list)
    symbol: str = ""
    reason: str = ""
    kind: str = ""
    file: str = ""
    name: str = ""
    target: str = ""


_NAMES = {"type": "array", "items": {"type": "string"}}
_REASON = {"type": "string", "description": "one or two sentences"}


# What models without native tools say instead of the five names, seen with Muse Spark Open and
# close variants; only the emulating transport reads them.
_ALIASES = {
    "search": ["avoid", "search_again", "re_search", "research", "retry", "reroute", "route",
               "alternative", "find_path", "new_path", "reject_hop"],
    "accept": ["approve", "confirm", "plausible", "accept_path", "yes"],
    "give_up": ["reject", "giveup", "stop", "no_path", "none", "unreachable"],
    "callers": ["find_callers", "who_calls", "list_callers", "caller"],
    "source": ["read", "show", "show_source", "view", "inspect", "code"],
    "propose_edge": ["propose", "add_edge", "edge", "typed_edge", "connect"],
}  # fmt: skip


def _tool(tool: str, description: str, **properties: dict[str, Any]) -> ToolSpec:
    schema = {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }
    return ToolSpec(tool, description, schema, frozenset(_ALIASES.get(tool, ())))


TOOLS = (
    _tool(
        "accept",
        "Every POSSIBLE hop of the latest candidate path is plausible at run time. Ends the "
        "review.",
        reason={"type": "string", "description": "why each POSSIBLE hop holds, hop by hop"},
    ),
    _tool(
        "search",
        "Search again: around a wrong hop (`avoid` the step before it, never the target) and/or "
        "`through` steps on the real path, in order. Avoids accumulate during the review.",
        avoid={**_NAMES, "description": "qualified names the path must not use"},
        through={**_NAMES, "description": "qualified names to pass through, in order"},
        reason=_REASON,
    ),
    _tool(
        "callers",
        "List what mentions a function in the loaded code.",
        symbol={"type": "string", "description": "a qualified name"},
    ),
    _tool(
        "source",
        "Show a function's code.",
        symbol={"type": "string", "description": "a qualified name"},
    ),
    _tool(
        "propose_edge",
        "Propose a call the framework makes by declaration, which the search cannot see. "
        "`signal`: `file` connects the receiver `name` to a signal (@receiver or .connect); the "
        "edge runs from wherever loaded code sends that signal. `registry`: `file` registers "
        "`target` under the key `name` in a dict; the edge runs from wherever loaded code reads "
        "that entry. Code checks the edge; if it holds, the search runs again with it.",
        kind={"type": "string", "enum": list(KINDS)},
        file={"type": "string", "description": "the file that registers it, as shown, or a module"},
        name={"type": "string", "description": "the receiver as written there, or the key"},
        target={"type": "string", "description": "qualified name the edge leads to"},
    ),
    _tool("give_up", "No plausible path exists. Ends the review.", reason=_REASON),
)


def _result(call_id: str, text: str, *, error: bool = False) -> dict[str, Any]:
    block: dict[str, Any] = {"type": "tool_result", "tool_use_id": call_id, "content": text}
    if error:
        block["is_error"] = True
    return block


def _brief(exc: Exception) -> str:
    return str(exc).splitlines()[0][:300]


@dataclass
class _Review:
    current: VerifiedPath | None
    avoided: set[str] = dataclass_field(
        default_factory=set
    )  # accumulates: never repeated by the model


@dataclass(frozen=True)
class TraceOutcome:
    path: VerifiedPath | None
    reviewed: bool  # a model judged the uncertain hops
    note: str
    candidate: VerifiedPath | None = None  # an unreviewed path, when no model was available


class Tracer:
    """Traces vulnerable functions; one result per function, shared by every finding."""

    def __init__(
        self,
        index: CodeIndex,
        extra: dict[str, list[tuple[Scope, int, str]]],
        caller: StructuredCaller | None,
    ) -> None:
        self._index = index
        self._extra = extra
        self._caller = caller
        self._done: dict[str, TraceOutcome] = {}
        # uncertain hops (caller, line, callee) the model judged plausible, and why
        self._approved: dict[tuple[str, int, str], str] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def trace(self, qualname: str) -> TraceOutcome:
        with self._guard:
            lock = self._locks.setdefault(qualname, threading.Lock())
        with lock:
            if qualname not in self._done:
                self._done[qualname] = self._trace(qualname)
            return self._done[qualname]

    def _trace(self, qualname: str) -> TraceOutcome:
        target = self._index.scope(qualname)
        if target is None or not self._index.reach.is_reached(target.module):
            return TraceOutcome(None, False, f"{qualname} was not found in the loaded code")
        # a path of certain hops is the best evidence: look for one before allowing others
        first = find_path(target, self._index, self._extra, certain_only=True)
        if first.path is None:
            first = find_path(target, self._index, self._extra, trusted=set(self._approved))
        if first.path is None:
            return TraceOutcome(
                None, False, "no call path from your code was found (searched by name)"
            )
        if first.path.possible_hops == 0:
            routes = route_notes(first.path, self._index)
            note = "every hop of the path is certain" + "".join(f"; {r}" for r in routes)
            return TraceOutcome(first.path, False, note)
        open_hops = _uncertain(first.path) - set(self._approved)
        if not open_hops:
            reasons = dict.fromkeys(self._approved[h] for h in _uncertain(first.path))
            return TraceOutcome(
                first.path,
                True,
                "its uncertain hops were judged plausible in an earlier review: "
                + " | ".join(reasons),
            )
        if self._caller is None:
            return TraceOutcome(
                None,
                False,
                f"a path with {first.path.possible_hops} uncertain hop(s) exists; "
                "a model must review it before it counts",
                candidate=first.path,
            )
        return self._review(target, first)

    # -- the review loop ----------------------------------------------------------------------

    def _review(self, target: Scope, first: SearchResult) -> TraceOutcome:
        assert self._caller is not None  # noqa: S101 - checked by _trace
        review = _Review(first.path)
        try:
            return self._review_with_tools(self._caller, target, review)
        except BudgetExceededError:
            raise
        except ModelError as exc:
            return TraceOutcome(None, False, f"path review failed: {exc}", candidate=review.current)

    def _review_with_tools(
        self, caller: StructuredCaller, target: Scope, review: _Review
    ) -> TraceOutcome:
        """Tool calls in one conversation that only grows, so every turn after the first reads
        the earlier ones from the prompt cache (Claude; other transports emulate the tools)."""
        system = load_prompt(PROMPT_VERSION)
        messages = [Message("user", self._render(target, review.current))]
        for _ in range(MAX_STEPS):
            reply = caller.converse(
                purpose=PURPOSE,
                prompt_version=PROMPT_VERSION,
                system=system,
                messages=messages,
                tools=TOOLS,
                max_output_tokens=MAX_OUTPUT_TOKENS,
            )
            messages.append(Message.reply(reply))
            if not reply.tool_calls:
                messages.append(Message("user", "Call one of the tools to continue."))
                continue
            results: list[dict[str, Any]] = []
            outcome: TraceOutcome | None = None
            for call in reply.tool_calls:
                if outcome is not None:
                    results.append(_result(call.id, "not run: the review has ended"))
                    continue
                try:
                    act = TraceAction.model_validate({**call.input, "action": call.name})
                except ValidationError as exc:
                    results.append(_result(call.id, f"invalid call: {_brief(exc)}", error=True))
                    continue
                step = self._apply(target, review, act)
                if isinstance(step, TraceOutcome):
                    outcome = step
                    results.append(_result(call.id, "recorded"))
                else:
                    results.append(_result(call.id, step))
            if outcome is not None:
                return outcome
            messages.append(Message("user", "", blocks=tuple(results)))
        return TraceOutcome(
            None, True, f"model accepted no path within {MAX_STEPS} steps", review.current
        )

    def _apply(  # noqa: PLR0911 - one return per action
        self, target: Scope, review: _Review, act: TraceAction
    ) -> TraceOutcome | str:
        """Carry out one action: the outcome if it ends the review, else what it found."""
        if act.action == "accept":
            current = review.current
            if current is None:
                return "there is no current path to accept"
            again = verify_path(
                [Step(h.symbol, h.line) for h in current.hops], target.qualname, self._index
            )
            if not isinstance(again, VerifiedPath):
                return "the path no longer verifies"
            for hop in _uncertain(again):
                self._approved.setdefault(hop, act.reason.strip()[:300])
            routes = route_notes(again, self._index)
            return TraceOutcome(again, True, act.reason.strip() + "".join(f"; {r}" for r in routes))
        if act.action == "give_up":
            return TraceOutcome(
                None, True, f"model found no plausible path: {act.reason.strip()}", review.current
            )
        if act.action == "search":
            review.avoided |= _avoid(act.avoid, target, review.current)
            return self._search(target, review, act.through)
        if act.action == "propose_edge":
            proposal = EdgeProposal(act.kind, act.file, act.name, act.target)
            checked = check_edge(proposal, self._index)
            if isinstance(checked, str):
                return f"edge rejected: {checked}"
            self._add_edges(checked)
            notes = "\n".join(f"- {e.note}" for e in checked)
            return f"edge verified:\n{notes}\n" + self._search(target, review, [])
        if act.action == "callers":
            return self._callers(act.symbol)
        source = self._index.source(act.symbol)
        return f"<code>\n{source}\n</code>" if source else "unknown function"

    def _search(self, target: Scope, review: _Review, through: list[str]) -> str:
        result = find_path(
            target,
            self._index,
            self._extra,
            avoid=review.avoided,
            through=[t for t in through if t != target.qualname],
            trusted=set(self._approved),
        )
        review.current = result.path
        if result.path is not None:
            return "new candidate path:\n" + "\n".join(self._path_lines(result.path))
        return "no verified path with those constraints" + (
            f" ({result.rejected[-1]})" if result.rejected else ""
        )

    def _add_edges(self, edges: list[TypedEdge]) -> None:
        """Verified edges join the search for every later target: they are facts about the code."""
        with self._guard:
            for edge in edges:
                key = (edge.caller.qualname, edge.line, edge.callee.qualname)
                if key in self._index.rule_edges:
                    continue
                self._index.rule_edges[key] = (edge.rule, edge.note)
                self._extra.setdefault(edge.callee.qualname, []).append(
                    (edge.caller, edge.line, edge.rule)
                )

    def _callers(self, symbol: str) -> str:
        scope = self._index.scope(symbol)
        if scope is None:
            return "unknown function: use a qualified name shown earlier"
        found = self._index.callers(scope)
        if not found:
            return "no mentions in loaded code"
        project = self._index.reach.project_modules
        found.sort(key=lambda item: (item[2] != "certain", item[0].module not in project))
        lines = [
            f"{how:8} {s.qualname} line {site.line}: {self._index.line(s.module, site.line)[:100]}"
            for s, site, how in found[:_LIST]
        ]
        more = len(found) - _LIST
        return (
            "<code>\n" + "\n".join(lines) + "\n</code>" + (f"\n... {more} more" if more > 0 else "")
        )

    def _render(self, target: Scope, current: VerifiedPath | None) -> str:
        """The review's first message: the target, why it is loaded, and the candidate path."""
        reach = self._index.reach
        parts = [
            f"Target: {target.qualname}",
            f"Its module is loaded because: {reach.why(target.module, limit=3)}",
            "Project modules: " + ", ".join(sorted(reach.project_modules)[:40]),
            "",
        ]
        if current is None:
            parts.append("There is no current candidate path.")
        else:
            parts += ["Current candidate path (verified hop by hop):", *self._path_lines(current)]
        parts += ["", "Call one tool."]
        return "\n".join(parts)

    def _path_lines(self, path: VerifiedPath) -> list[str]:
        lines = ["<code>"]
        for i, hop in enumerate(path.hops):
            mark = "start" if i == 0 else ("certain" if hop.certain else "POSSIBLE")
            if hop.via.endswith("_edge"):
                mark = hop.via.removesuffix("_edge")  # a typed edge the model proposed
            if mark == "POSSIBLE" and (
                (path.hops[i - 1].symbol, path.hops[i - 1].line, hop.symbol) in self._approved
            ):
                mark = "reviewed"
            code = self._index.line(self._index.module_of(hop.symbol) or "", hop.line)
            lines.append(f"{i:>2} {mark:8} {hop.symbol}  [{hop.file}:{hop.line}]  {code[:100]}")
        return [*lines, "</code>"]


def _avoid(names: list[str], target: Scope, current: VerifiedPath | None) -> set[str]:
    """The steps to avoid. Avoiding the target itself means "not this way in": its caller."""
    avoided = set(names) - {target.qualname}
    if target.qualname in names and current is not None and current.hops[:-1]:
        avoided.add(current.hops[-2].symbol)
    return avoided


def _uncertain(path: VerifiedPath) -> set[tuple[str, int, str]]:
    """The path's uncertain hops as (caller, line where it calls, callee)."""
    hops = path.hops
    return {
        (hops[i - 1].symbol, hops[i - 1].line, hops[i].symbol)
        for i in range(1, len(hops))
        if not hops[i].certain
    }
