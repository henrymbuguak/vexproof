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
4. No candidate path at all: the same loop investigates, if a model is available. It reads
   callers and code, routes the search `through` steps it finds, or proposes typed edges; any
   path it reaches is verified like the others. A search that lands on a path of certain hops
   ends the loop by itself: there is nothing left to judge.

Each loop runs within a per-target budget of turns, input tokens and live seconds (`TargetBudget`);
hitting one is recorded as `budget_exhausted`, distinct from a model giving up. Every loop leaves a
`TraceRecord`: its steps, how it stopped and what it used, for findings.json.

Requests depend only on the target and the evidence shown, never on the advisory, so findings
that share a vulnerable function share answers, and recordings replay across runs.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from dataclasses import field as dataclass_field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from vexproof.domain import Hop
from vexproof.evidence.edges import KINDS, EdgeProposal, TypedEdge, check_edge
from vexproof.evidence.paths import (
    Step,
    VerifiedPath,
    find_path,
    route_notes,
    verify_path,
)
from vexproof.llm.budget import TargetBudget
from vexproof.llm.structured import StructuredCaller
from vexproof.llm.types import BudgetExceededError, Message, ModelError, ModelResponse, ToolSpec
from vexproof.prompts import FRAMEWORKS, compose_prompt
from vexproof.static.codeindex import CodeIndex, Scope

PROMPT_VERSION = "trace_path.v6"  # v5 (typed edges, ADR 0016) plus targets with no candidate
PURPOSE = "trace_path"
MAX_STEPS = TargetBudget().turns
MAX_OUTPUT_TOKENS = 16_000
_LIST = 25
_RECORDED = 500  # characters of each tool result kept in a trace record

# How a target's trace ended. With a model: accepted (uncertain hops judged plausible), found
# (the model's search reached a path of certain hops), give_up, budget_exhausted, model_error.
# Without one: certain, reviewed_earlier, no_model (a candidate awaits review), no_path,
# not_loaded.
Stop = Literal[
    "certain", "reviewed_earlier", "accepted", "found", "give_up", "budget_exhausted",
    "model_error", "no_model", "no_path", "not_loaded",
]  # fmt: skip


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
class TraceStep:
    tool: str
    input: dict[str, Any]
    result: str  # what the loop answered, cut to `_RECORDED` characters
    error: bool = False


@dataclass
class TraceRecord:
    """One target's loop, as it ran: for findings.json and for reading why a target stayed open."""

    target: str
    mode: Literal["review", "investigate"]  # a candidate path to judge, or none to start from
    stop: Stop = "budget_exhausted"
    note: str = ""
    turns: int = 0
    input_tokens: int = 0  # every input token, cache reads and writes included
    output_tokens: int = 0
    cache_read_tokens: int = 0
    live_seconds: float = 0.0
    edges: list[str] = dataclass_field(default_factory=list)  # typed edges verified here
    steps: list[TraceStep] = dataclass_field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    def count(self, reply: ModelResponse) -> None:
        self.turns += 1
        self.input_tokens += reply.input_tokens + reply.cache_read_tokens + reply.cache_write_tokens
        self.output_tokens += reply.output_tokens
        self.cache_read_tokens += reply.cache_read_tokens
        self.live_seconds += reply.latency_ms / 1000

    def over(self, budget: TargetBudget) -> str | None:
        """The cap this loop has reached, if any."""
        if self.turns >= budget.turns:
            return f"{budget.turns} turns"
        if self.input_tokens >= budget.input_tokens:
            return f"{budget.input_tokens:,} input tokens"
        if self.live_seconds >= budget.seconds:
            return f"{budget.seconds:g} seconds"
        return None


@dataclass(frozen=True)
class Learned:
    """What a scan's loops settled for later targets: the uncertain hops a model judged plausible,
    and the typed edges code verified. Kept with the scan so one alert can be traced again later
    from where the scan ended."""

    approved: tuple[tuple[str, int, str, str], ...] = ()  # caller, line, callee, why
    edges: tuple[EdgeProposal, ...] = ()

    def to_json(self) -> dict[str, Any]:
        return {
            "approved": [
                {"caller": caller, "line": line, "callee": callee, "reason": reason}
                for caller, line, callee, reason in self.approved
            ],
            "edges": [asdict(e) for e in self.edges],
        }

    @classmethod
    def from_json(cls, saved: Mapping[str, Any]) -> Learned:
        return cls(
            tuple(
                (str(h["caller"]), int(h["line"]), str(h["callee"]), str(h["reason"]))
                for h in saved.get("approved") or ()
            ),
            tuple(EdgeProposal(**e) for e in saved.get("edges") or ()),
        )


@dataclass
class _Review:
    current: VerifiedPath | None
    record: TraceRecord
    avoided: set[str] = dataclass_field(
        default_factory=set
    )  # accumulates: never repeated by the model


@dataclass(frozen=True)
class TraceOutcome:
    path: VerifiedPath | None
    reviewed: bool  # a model judged the uncertain hops
    note: str
    candidate: VerifiedPath | None = None  # an unreviewed path, when no model was available
    stop: Stop = "no_path"


class Tracer:
    """Traces vulnerable functions; one result per function, shared by every finding."""

    def __init__(
        self,
        index: CodeIndex,
        extra: dict[str, list[tuple[Scope, int, str]]],
        caller: StructuredCaller | None,
        budget: TargetBudget | None = None,
        *,
        investigate: bool = True,
        learned: Learned | None = None,
    ) -> None:
        self._index = index
        self._extra = extra
        self._caller = caller
        self._budget = budget or TargetBudget()
        self._investigate = investigate  # off: a target with no candidate path gets no model call
        self.records: list[TraceRecord] = []  # one per loop, in the order they ran
        self._done: dict[str, TraceOutcome] = {}
        # uncertain hops (caller, line, callee) the model judged plausible, and why
        self._approved: dict[tuple[str, int, str], str] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()
        used = [f for f in FRAMEWORKS if any(m.split(".")[0] == f for m in index.reach.reached)]
        self.prompt_version, self._system = compose_prompt(PROMPT_VERSION, used)
        self._proposals: list[EdgeProposal] = []
        for caller_name, line, callee, reason in (learned or Learned()).approved:
            self._approved[caller_name, line, callee] = reason
        for proposal in (learned or Learned()).edges:
            checked = check_edge(proposal, index)  # code decides again: a saved edge is a claim
            if not isinstance(checked, str):
                self._keep(proposal, checked)

    @property
    def learned(self) -> Learned:
        with self._guard:
            return Learned(
                tuple((*hop, why) for hop, why in self._approved.items()), tuple(self._proposals)
            )

    def trace(self, qualname: str) -> TraceOutcome:
        with self._guard:
            lock = self._locks.setdefault(qualname, threading.Lock())
        with lock:
            if qualname not in self._done:
                self._done[qualname] = self._trace(qualname)
            return self._done[qualname]

    def _trace(self, qualname: str) -> TraceOutcome:  # noqa: PLR0911 - one return per case
        target = self._index.scope(qualname)
        if target is None or not self._index.reach.is_reached(target.module):
            return TraceOutcome(
                None, False, f"{qualname} was not found in the loaded code", stop="not_loaded"
            )
        # a path of certain hops is the best evidence: look for one before allowing others
        first = find_path(target, self._index, self._extra, certain_only=True)
        if first.path is None:
            first = find_path(target, self._index, self._extra, trusted=set(self._approved))
        if first.path is None:
            if self._caller is None or not self._investigate:
                return TraceOutcome(
                    None, False, "no call path from your code was found (searched by name)"
                )
            return self._loop(target, None)
        if first.path.possible_hops == 0:
            return self._certain(first.path, stop="certain")
        uncertain = _uncertain(first.path)
        if all(h in self._approved for h in uncertain):
            reasons = dict.fromkeys(self._approved[h] for h in uncertain)
            return TraceOutcome(
                first.path,
                True,
                "its uncertain hops were judged plausible in an earlier review: "
                + " | ".join(reasons),
                stop="reviewed_earlier",
            )
        if self._caller is None:
            return TraceOutcome(
                None,
                False,
                f"a path with {first.path.possible_hops} uncertain hop(s) exists; "
                "a model must review it before it counts",
                candidate=first.path,
                stop="no_model",
            )
        return self._loop(target, first.path)

    def _certain(self, path: VerifiedPath, *, stop: Stop, how: str = "") -> TraceOutcome:
        routes = route_notes(path, self._index)
        note = "every hop of the path is certain" + how + "".join(f"; {r}" for r in routes)
        return TraceOutcome(path, False, note, stop=stop)

    # -- the loop: a review of a candidate path, or an investigation with none ------------------

    def _loop(self, target: Scope, current: VerifiedPath | None) -> TraceOutcome:
        assert self._caller is not None  # noqa: S101 - checked by _trace
        mode: Literal["review", "investigate"] = "review" if current else "investigate"
        review = _Review(current, TraceRecord(target.qualname, mode))
        try:
            outcome = self._run(self._caller, target, review)
        except BudgetExceededError:
            raise
        except ModelError as exc:
            what = "path review" if mode == "review" else "investigation"
            outcome = TraceOutcome(
                None, False, f"{what} failed: {exc}", review.current, stop="model_error"
            )
        review.record.stop, review.record.note = outcome.stop, outcome.note
        with self._guard:
            self.records.append(review.record)
        return outcome

    def _run(self, caller: StructuredCaller, target: Scope, review: _Review) -> TraceOutcome:
        """Tool calls in one conversation that only grows, so every turn after the first reads
        the earlier ones from the prompt cache (Claude; other transports emulate the tools)."""
        system = self._system
        messages = [Message("user", self._render(target, review.current))]
        record = review.record
        while (cap := record.over(self._budget)) is None:
            reply = caller.converse(
                purpose=PURPOSE,
                prompt_version=self.prompt_version,
                system=system,
                messages=messages,
                tools=TOOLS,
                max_output_tokens=MAX_OUTPUT_TOKENS,
            )
            record.count(reply)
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
                    text = f"invalid call: {_brief(exc)}"
                    record.steps.append(TraceStep(call.name, dict(call.input), text, error=True))
                    results.append(_result(call.id, text, error=True))
                    continue
                step = self._apply(target, review, act)
                if isinstance(step, TraceOutcome):
                    outcome = step
                    text = "recorded"
                else:
                    text = step
                record.steps.append(TraceStep(call.name, dict(call.input), text[:_RECORDED]))
                results.append(_result(call.id, text))
            if outcome is not None:
                return outcome
            messages.append(Message("user", "", blocks=tuple(results)))
        what = "path review" if record.mode == "review" else "investigation"
        return TraceOutcome(
            None,
            True,
            f"{what} stopped at its budget of {cap} without a path",
            review.current,
            stop="budget_exhausted",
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
            return TraceOutcome(
                again,
                True,
                act.reason.strip() + "".join(f"; {r}" for r in routes),
                stop="accepted",
            )
        if act.action == "give_up":
            return TraceOutcome(
                None,
                True,
                f"model found no plausible path: {act.reason.strip()}",
                review.current,
                stop="give_up",
            )
        if act.action == "search":
            review.avoided |= _avoid(act.avoid, target, review.current)
            return self._search(target, review, act.through)
        if act.action == "propose_edge":
            proposal = EdgeProposal(act.kind, act.file, act.name, act.target)
            checked = check_edge(proposal, self._index)
            if isinstance(checked, str):
                return f"edge rejected: {checked}"
            self._keep(proposal, checked)
            review.record.edges += [e.note for e in checked]
            found = self._search(target, review, [])
            if isinstance(found, TraceOutcome):
                return found
            notes = "\n".join(f"- {e.note}" for e in checked)
            return f"edge verified:\n{notes}\n" + found
        if act.action == "callers":
            return self._callers(act.symbol)
        source = self._index.source(act.symbol)
        return f"<code>\n{source}\n</code>" if source else "unknown function"

    def _search(self, target: Scope, review: _Review, through: list[str]) -> TraceOutcome | str:
        """The new candidate path, or why there is none. A path of certain hops ends the loop:
        the verifier has connected your code to the target and nothing is left to judge."""
        result = find_path(
            target,
            self._index,
            self._extra,
            avoid=review.avoided,
            through=[t for t in through if t != target.qualname],
            trusted=set(self._approved),
        )
        review.current = result.path
        if result.path is not None and result.path.possible_hops == 0:
            return self._certain(result.path, stop="found", how=" (found by the model's search)")
        if result.path is not None:
            return "new candidate path:\n" + "\n".join(self._path_lines(result.path))
        return "no verified path with those constraints" + (
            f" ({result.rejected[-1]})" if result.rejected else ""
        )

    def _keep(self, proposal: EdgeProposal, edges: list[TypedEdge]) -> None:
        """Verified edges join the search for every later target: they are facts about the code."""
        with self._guard:
            if proposal not in self._proposals:
                self._proposals.append(proposal)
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
            "Project modules, by package: " + project_outline(reach.project_modules),
            "",
        ]
        if current is None:
            parts.append(
                "There is no candidate path: searching by name found no route from project code "
                "to the target. Investigate whether the project reaches it."
            )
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
            if mark == "POSSIBLE":
                lines += self._guard_lines(path.hops[i - 1], hop)
        return [*lines, "</code>"]

    def _guard_lines(self, before: Hop, hop: Hop) -> list[str]:
        """A guarded hop's condition, shown on the hop itself: the row above shows the next call's
        code, which reviewers took for the uncertain one."""
        note = self._index.guards.get((before.symbol, before.line, hop.symbol))
        if note is None:
            return []
        call = self._index.line(self._index.module_of(before.symbol) or "", before.line)
        return [
            f"   ^ the uncertain call is line {before.line} of {before.symbol}: {call[:100]}",
            f"     it runs only on a condition: {note}",
        ]


_PER_PACKAGE = 12  # modules named per top-level package; the rest are counted
_PACKAGES = 60


def project_outline(modules: set[str]) -> str:
    """Every top-level package of the project, each with some of its modules, so no app is left
    out of the model's view (a flat list cut at 40 names dropped whole apps). Migrations are left
    out: they never route a request."""
    packages: dict[str, list[str]] = {}
    for name in sorted(modules):
        top, _, rest = name.partition(".")
        names = packages.setdefault(top, [])
        if rest and "migrations" not in rest.split("."):
            names.append(rest)
    parts = []
    for top, names in list(packages.items())[:_PACKAGES]:
        shown = ", ".join(names[:_PER_PACKAGE])
        more = len(names) - _PER_PACKAGE
        if more > 0:
            shown += f", +{more} more"
        parts.append(f"{top} ({shown})" if names else top)
    extra = len(packages) - _PACKAGES
    return "; ".join(parts) + (f"; +{extra} more packages" if extra > 0 else "")


def _avoid(names: list[str], target: Scope, current: VerifiedPath | None) -> set[str]:
    """The steps to avoid. Avoiding the target itself means "not this way in": its caller."""
    avoided = set(names) - {target.qualname}
    if target.qualname in names and current is not None and current.hops[:-1]:
        avoided.add(current.hops[-2].symbol)
    return avoided


def _uncertain(path: VerifiedPath) -> list[tuple[str, int, str]]:
    """The path's uncertain hops as (caller, line where it calls, callee), in path order."""
    hops = path.hops
    return [
        (hops[i - 1].symbol, hops[i - 1].line, hops[i].symbol)
        for i in range(1, len(hops))
        if not hops[i].certain
    ]
