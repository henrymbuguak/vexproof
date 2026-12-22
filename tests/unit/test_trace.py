from __future__ import annotations

from pathlib import Path

import pytest

from tests.codebase import FRAME, build
from tests.llm_fakes import Reply, ScriptedTransport, scripted_stack, tool_reply
from vexproof.evidence.paths import registry_edges
from vexproof.evidence.trace import MAX_STEPS, PROMPT_VERSION, Tracer
from vexproof.llm.recording import Mode
from vexproof.llm.types import BudgetExceededError, ModelError, ModelRequest, ModelResponse
from vexproof.static.codeindex import CodeIndex

# A library edit that removes the registry, so reaching `frame` needs an uncertain hop.
NO_REGISTRY = "PIL/IcoPlugin.py"


_FIELDS = {
    "accept": ("reason",),
    "search": ("avoid", "through", "reason"),
    "callers": ("symbol",),
    "source": ("symbol",),
    "give_up": ("reason",),
}
_DEFAULTS: dict[str, object] = {"avoid": [], "through": [], "symbol": "", "reason": "r"}


def _act(action: str, **fields: object) -> ModelResponse:
    """A reply calling one tool, with every field the tool takes."""
    given = {k: fields.get(k, _DEFAULTS[k]) for k in _FIELDS[action]}
    return tool_reply((action, given))


def _said(request: ModelRequest) -> str:
    """Everything the request shows the model: messages and tool results."""
    parts = []
    for message in request.messages:
        parts.append(message.content)
        parts += [
            str(b.get("content", "")) for b in message.blocks if b.get("type") == "tool_result"
        ]
    return "\n".join(parts)


@pytest.fixture
def index(tmp_path: Path) -> CodeIndex:
    return build(tmp_path)[1]


@pytest.fixture
def loose_index(tmp_path: Path) -> CodeIndex:
    from tests.codebase import LIBRARY

    library = {
        **LIBRARY,
        NO_REGISTRY: LIBRARY[NO_REGISTRY].replace('Image.register_open("ICO", IcoImageFile)\n', ""),
    }
    return build(tmp_path, library=library)[1]


def test_certain_path_needs_no_model(index: CodeIndex, tmp_path: Path) -> None:
    stack, live = scripted_stack([], tmp_path)
    outcome = Tracer(index, registry_edges(index), stack.caller).trace(FRAME)
    assert outcome.path is not None
    assert outcome.path.hops[0].symbol == "shop.views.thumbnail"
    assert not outcome.reviewed
    assert outcome.note == "every hop of the path is certain"
    assert live.requests == []


def test_unloaded_targets_need_no_model(index: CodeIndex, tmp_path: Path) -> None:
    stack, live = scripted_stack([], tmp_path)
    tracer = Tracer(index, registry_edges(index), stack.caller)
    outcome = tracer.trace("PIL.ImageMath.eval")
    assert outcome.path is None
    assert outcome.stop == "not_loaded"
    assert "not found in the loaded code" in outcome.note
    assert live.requests == []
    assert tracer.records == []


def test_without_a_model_no_path_stays_no_path(index: CodeIndex) -> None:
    tracer = Tracer(index, registry_edges(index), None)
    no_route = tracer.trace("PIL.IcoPlugin._save")  # nothing in the project calls Image.save
    assert no_route.path is None
    assert no_route.stop == "no_path"
    assert "no call path from your code" in no_route.note
    assert tracer.records == []


def test_a_target_with_no_path_is_investigated(index: CodeIndex, tmp_path: Path) -> None:
    stack, live = scripted_stack(
        [
            _act("callers", symbol="PIL.IcoPlugin._save"),
            _act("give_up", reason="nothing in the project saves ICO files"),
        ],
        tmp_path,
    )
    tracer = Tracer(index, registry_edges(index), stack.caller)
    outcome = tracer.trace("PIL.IcoPlugin._save")
    assert outcome.path is None
    assert outcome.reviewed
    assert outcome.stop == "give_up"
    assert outcome.note == "model found no plausible path: nothing in the project saves ICO files"
    first = live.requests[0].messages[0].content
    assert first.startswith("Target: PIL.IcoPlugin._save")
    assert "There is no candidate path: searching by name found no route" in first
    [record] = tracer.records
    assert (record.target, record.mode, record.stop, record.turns) == (
        "PIL.IcoPlugin._save", "investigate", "give_up", 2
    )  # fmt: skip
    assert [s.tool for s in record.steps] == ["callers", "give_up"]
    assert record.steps[1].result == "recorded"
    assert record.input_tokens == 200  # each scripted reply counts 100
    assert record.to_json()["steps"][0]["input"] == {"symbol": "PIL.IcoPlugin._save"}


def test_without_a_model_the_candidate_is_kept_aside(loose_index: CodeIndex) -> None:
    outcome = Tracer(loose_index, registry_edges(loose_index), None).trace(FRAME)
    assert outcome.path is None
    assert outcome.candidate is not None
    assert "1 uncertain hop(s) exists; a model must review it" in outcome.note


def test_model_accepts_after_looking(loose_index: CodeIndex, tmp_path: Path) -> None:
    stack, live = scripted_stack(
        [
            _act("callers", symbol=FRAME),
            _act("source", symbol="shop.views.process"),
            _act("source", symbol="no.such"),
            _act("accept", reason="process receives IcoFile objects"),
        ],
        tmp_path,
    )
    outcome = Tracer(loose_index, registry_edges(loose_index), stack.caller).trace(FRAME)
    assert outcome.path is not None
    assert outcome.reviewed
    assert outcome.note == "process receives IcoFile objects"
    first, last = live.requests[0], live.requests[-1]
    assert (first.purpose, first.prompt_version) == ("trace_path", PROMPT_VERSION)
    assert "POSSIBLE shop.views.process" not in _said(first)  # the start is marked "start"
    assert "POSSIBLE PIL.IcoPlugin.IcoFile.frame" in _said(first)
    assert "certain  PIL.IcoPlugin.IcoFile.getimage line 12" in _said(last)  # callers listing
    assert "def process(obj):" in _said(last)
    assert "unknown function" in _said(last)


def test_model_searches_around_a_wrong_hop(loose_index: CodeIndex, tmp_path: Path) -> None:
    stack, live = scripted_stack(
        [
            _act("search", avoid=["shop.views.process"]),
            _act("give_up", reason="nothing in the project handles ICO files"),
        ],
        tmp_path,
    )
    outcome = Tracer(loose_index, registry_edges(loose_index), stack.caller).trace(FRAME)
    assert outcome.path is None
    assert outcome.reviewed
    assert outcome.note.startswith("model found no plausible path: nothing in the project")
    assert "no verified path with those constraints" in _said(live.requests[1])


def test_review_limits_and_errors(loose_index: CodeIndex, tmp_path: Path) -> None:
    extra = registry_edges(loose_index)
    stuck, live = scripted_stack(lambda _: _act("callers", symbol=FRAME), tmp_path / "a")
    outcome = Tracer(loose_index, extra, stuck.caller).trace(FRAME)
    assert outcome.path is None
    assert outcome.stop == "budget_exhausted"
    assert outcome.note == f"path review stopped at its budget of {MAX_STEPS} turns without a path"
    assert len(live.requests) == MAX_STEPS

    broken, _ = scripted_stack([ModelError("server down")], tmp_path / "b")
    failed = Tracer(loose_index, extra, broken.caller).trace(FRAME)
    assert failed.path is None
    assert failed.note == "path review failed: server down"

    poor, _ = scripted_stack(lambda _: _act("callers", symbol=FRAME), tmp_path / "c", max_tokens=1)
    with pytest.raises(BudgetExceededError):
        Tracer(loose_index, extra, poor.caller).trace(FRAME)


def test_accepting_nothing_is_not_accepting(loose_index: CodeIndex, tmp_path: Path) -> None:
    def script(request: ModelRequest) -> Reply:
        if "no verified path with those constraints" in _said(request):
            return _act("accept")
        return _act("search", avoid=["shop.views.process"])

    stack, live = scripted_stack(script, tmp_path)
    outcome = Tracer(loose_index, registry_edges(loose_index), stack.caller).trace(FRAME)
    assert outcome.path is None
    assert "there is no current path to accept" in _said(live.requests[2])


def test_one_answer_per_function(loose_index: CodeIndex, tmp_path: Path) -> None:
    stack, live = scripted_stack(lambda _: _act("accept"), tmp_path)
    tracer = Tracer(loose_index, registry_edges(loose_index), stack.caller)
    assert tracer.trace(FRAME) is tracer.trace(FRAME)
    assert len(live.requests) == 1


def test_applying_reviewed_and_missing_paths(loose_index: CodeIndex, tmp_path: Path) -> None:
    from vexproof.domain import Advisory, Evidence, Finding, Level, Package, Verdict
    from vexproof.evidence.apply import PATH_REVIEWED, apply_trace

    finding = Finding(
        id="x",
        package=Package(name="pillow", version="9.0.0"),
        advisory=Advisory(id="GHSA-x"),
        evidence=Evidence(level=Level.L1_SYMBOL, vulnerable_symbols=(FRAME,)),
    )
    stack, _ = scripted_stack([_act("accept", reason="it holds")], tmp_path)
    reviewed = Tracer(loose_index, registry_edges(loose_index), stack.caller).trace(FRAME)
    applied = apply_trace(finding, FRAME, reviewed, "fake-model / trace_path.v1")
    assert applied.verdict is Verdict.AFFECTED
    assert applied.evidence is not None
    assert applied.evidence.chain_model == "fake-model / trace_path.v1"
    assert PATH_REVIEWED in applied.evidence.checks_passed
    assert (
        "1 uncertain hop(s) judged plausible by the model: it holds" in applied.evidence.notes[-1]
    )

    unreviewed = Tracer(loose_index, registry_edges(loose_index), None).trace(FRAME)
    kept = apply_trace(finding, FRAME, unreviewed, None)
    assert kept.verdict is None
    assert kept.evidence is not None
    assert (
        "(candidate: shop.views.process -> PIL.IcoPlugin.IcoFile.frame)" in kept.evidence.notes[-1]
    )
    bare = finding.model_copy(update={"evidence": None})
    assert apply_trace(bare, FRAME, unreviewed, None) is bare


def test_avoiding_the_target_means_avoiding_its_caller(
    loose_index: CodeIndex, tmp_path: Path
) -> None:
    stack, live = scripted_stack(
        [_act("search", avoid=[FRAME], through=[FRAME]), _act("give_up")], tmp_path
    )
    Tracer(loose_index, registry_edges(loose_index), stack.caller).trace(FRAME)
    # the only route went through shop.views.process, now avoided: no path is left
    assert "no verified path with those constraints" in _said(live.requests[1])


def test_an_approved_hop_is_a_lead_for_later_reviews_not_a_verdict(tmp_path: Path) -> None:
    from tests.codebase import LIBRARY

    plugin = (
        LIBRARY[NO_REGISTRY]
        .replace('Image.register_open("ICO", IcoImageFile)\n', "")
        .replace(
            "        return idx\n",
            "        return self.unpack(idx)\n\n    def unpack(self, idx):\n        return idx\n",
            1,
        )
    )
    _, index, _ = build(tmp_path / "code", library={**LIBRARY, NO_REGISTRY: plugin})
    stack, live = scripted_stack(
        [_act("accept", reason="process gets IcoFile objects"), _act("give_up")], tmp_path
    )
    tracer = Tracer(index, registry_edges(index), stack.caller)
    first = tracer.trace(FRAME)
    assert first.path is not None
    second = tracer.trace("PIL.IcoPlugin.IcoFile.unpack")  # same uncertain hop, then certain
    assert second.path is None  # the second review judged the hop for its own path
    assert len(live.requests) == 2
    shown = _said(live.requests[1])
    assert " POSSIBLE " in shown
    assert (
        "an earlier review of another path judged this hop plausible: process gets IcoFile" in shown
    )


def test_the_model_sees_its_turns_left_and_is_asked_to_decide_on_the_last(
    loose_index: CodeIndex, tmp_path: Path
) -> None:
    from vexproof.llm.budget import TargetBudget

    stack, live = scripted_stack([_act("source", name=FRAME)] * 3, tmp_path)
    budget = TargetBudget(turns=3)
    outcome = Tracer(loose_index, registry_edges(loose_index), stack.caller, budget).trace(FRAME)
    assert outcome.stop == "budget_exhausted"
    assert "You have 3 turns." in _said(live.requests[0])
    assert "[2 turns left]" in _said(live.requests[1])
    assert "[1 turn left: call accept or give_up now]" in _said(live.requests[2])


def test_avoids_accumulate_during_a_review(loose_index: CodeIndex, tmp_path: Path) -> None:
    stack, live = scripted_stack(
        [
            _act("search", avoid=["shop.views.process"]),
            _act("search", through=[FRAME]),  # does not repeat the avoid
            _act("give_up"),
        ],
        tmp_path,
    )
    Tracer(loose_index, registry_edges(loose_index), stack.caller).trace(FRAME)
    # the second search keeps the first one's avoid, so it finds no path either
    assert _said(live.requests[2]).count("no verified path with those constraints") == 2


# --- the conversation ----------------------------------------------------------------


def _tools(
    index: CodeIndex, script: list[Reply], tmp: Path, mode: Mode = "live"
) -> tuple[Tracer, ScriptedTransport]:
    stack, live = scripted_stack(script, tmp, api="anthropic", mode=mode)
    return Tracer(index, registry_edges(index), stack.caller), live


def _results(request: ModelRequest) -> list[dict[str, object]]:
    return [b for b in request.messages[-1].blocks if b.get("type") == "tool_result"]


def test_tool_review_is_one_growing_conversation(loose_index: CodeIndex, tmp_path: Path) -> None:
    tracer, live = _tools(
        loose_index,
        [
            tool_reply(("callers", {"symbol": FRAME})),
            tool_reply(("source", {"symbol": "shop.views.process"})),
            tool_reply(("accept", {"reason": "process receives IcoFile objects"})),
        ],
        tmp_path,
    )
    outcome = tracer.trace(FRAME)
    assert outcome.path is not None
    assert outcome.reviewed
    assert outcome.note == "process receives IcoFile objects"
    assert len(live.requests) == 3
    first = live.requests[0]
    assert first.prompt_version == PROMPT_VERSION
    assert [t.name for t in first.tools] == [
        "accept", "search", "callers", "source", "propose_edge", "give_up"
    ]  # fmt: skip
    assert "POSSIBLE PIL.IcoPlugin.IcoFile.frame" in first.messages[0].content
    assert first.messages[0].content.endswith("Call one tool.")
    for before, after in zip(live.requests, live.requests[1:], strict=False):
        # append-only: each request repeats the last one's messages unchanged, then adds two
        assert after.messages[: len(before.messages)] == before.messages
        assert len(after.messages) == len(before.messages) + 2
        assert after.cache_points == (len(after.messages) - 1,)
    callers, source = _results(live.requests[1]), _results(live.requests[2])
    assert callers[0]["tool_use_id"] == "call-1"
    assert "PIL.IcoPlugin.IcoFile.getimage line 12" in str(callers[0]["content"])
    assert "def process(obj):" in str(source[0]["content"])


def test_tool_search_shows_the_new_path_or_why_none(loose_index: CodeIndex, tmp_path: Path) -> None:
    tracer, live = _tools(
        loose_index,
        [
            tool_reply(("search", {"avoid": ["shop.views.process"], "through": [], "reason": "r"})),
            tool_reply(("give_up", {"reason": "nothing handles ICO files"})),
        ],
        tmp_path,
    )
    outcome = tracer.trace(FRAME)
    assert outcome.path is None
    assert outcome.reviewed
    assert outcome.note == "model found no plausible path: nothing handles ICO files"
    assert str(_results(live.requests[1])[0]["content"]).startswith(
        "no verified path with those constraints"
    )


def test_tool_review_nudges_a_reply_without_a_call(loose_index: CodeIndex, tmp_path: Path) -> None:
    tracer, live = _tools(
        loose_index,
        [tool_reply(text="Let me think."), tool_reply(("accept", {"reason": "fine"}))],
        tmp_path,
    )
    assert tracer.trace(FRAME).path is not None
    assert (
        live.requests[1].messages[-1].content
        == "Call one of the tools to continue.\n\n[11 turns left]"
    )


def test_tool_review_reports_bad_calls_and_skips_calls_after_the_end(
    loose_index: CodeIndex, tmp_path: Path
) -> None:
    tracer, live = _tools(
        loose_index,
        [
            tool_reply(("explode", {})),
            tool_reply(("accept", {"reason": "ok"}), ("source", {"symbol": FRAME})),
        ],
        tmp_path,
    )
    outcome = tracer.trace(FRAME)
    assert outcome.path is not None
    bad = _results(live.requests[1])[0]
    assert bad["is_error"] is True
    assert str(bad["content"]).startswith("invalid call:")
    assert len(live.requests) == 2  # the accept ended it; the source call was never run


def test_tool_review_failures_keep_the_candidate(loose_index: CodeIndex, tmp_path: Path) -> None:
    tracer, _ = _tools(loose_index, [ModelError("boom")], tmp_path)
    outcome = tracer.trace(FRAME)
    assert outcome.path is None
    assert outcome.candidate is not None
    assert outcome.note == "path review failed: boom"
    stuck, live = _tools(
        loose_index, [tool_reply(("callers", {"symbol": FRAME}))] * MAX_STEPS, tmp_path / "b"
    )
    assert stuck.trace(FRAME).stop == "budget_exhausted"
    assert len(live.requests) == MAX_STEPS


def test_tool_reviews_replay_from_recordings(loose_index: CodeIndex, tmp_path: Path) -> None:
    script = [
        tool_reply(("source", {"symbol": "shop.views.process"})),
        tool_reply(("accept", {"reason": "process receives IcoFile objects"})),
    ]
    recorded, _ = _tools(loose_index, list(script), tmp_path, mode="cache")
    assert recorded.trace(FRAME).path is not None
    replayed, live = _tools(loose_index, [], tmp_path, mode="replay")
    again = replayed.trace(FRAME)
    assert again.path is not None
    assert again.note == "process receives IcoFile objects"
    assert live.requests == []


def test_each_target_has_its_own_budget(loose_index: CodeIndex, tmp_path: Path) -> None:
    """Turns, input tokens (cache reads included) and live seconds each stop a loop; the next
    target starts with a fresh budget."""
    from dataclasses import replace

    from vexproof.llm.budget import TargetBudget

    looking = _act("callers", symbol=FRAME)
    slow = replace(looking, latency_ms=4000, cache_read_tokens=50)
    cases = [
        (TargetBudget(turns=3), looking, "3 turns", 3),
        (TargetBudget(input_tokens=250), looking, "250 input tokens", 3),  # 100 a turn
        (TargetBudget(input_tokens=250), slow, "250 input tokens", 2),  # 150 a turn
        (TargetBudget(seconds=10), slow, "10 seconds", 3),
    ]
    for i, (budget, reply, cap, turns) in enumerate(cases):
        stack, live = scripted_stack([reply] * turns, tmp_path / str(i))
        tracer = Tracer(loose_index, registry_edges(loose_index), stack.caller, budget)
        outcome = tracer.trace(FRAME)
        assert outcome.stop == "budget_exhausted"
        assert outcome.note == f"path review stopped at its budget of {cap} without a path"
        assert outcome.candidate is not None
        assert len(live.requests) == turns
        assert tracer.records[0].turns == turns


def test_the_investigation_can_be_turned_off(index: CodeIndex, tmp_path: Path) -> None:
    stack, live = scripted_stack([], tmp_path)
    tracer = Tracer(index, registry_edges(index), stack.caller, investigate=False)
    outcome = tracer.trace("PIL.IcoPlugin._save")
    assert outcome.stop == "no_path"
    assert "no call path from your code" in outcome.note
    assert live.requests == []
    assert tracer.records == []


def test_the_first_message_names_every_project_package() -> None:
    """A flat list cut at 40 names dropped whole apps (babybuddy's core and dashboard)."""
    from vexproof.evidence.trace import project_outline

    modules = {f"api.m{i:02}" for i in range(30)} | {f"babybuddy.m{i:02}" for i in range(20)}
    modules |= {"api", "core", "core.models", "core.migrations.0001_initial", "dashboard", "manage"}
    outline = project_outline(modules)
    assert outline.startswith("api (m00, m01,")
    assert "+18 more" in outline  # 30 api modules, 12 named
    assert "core (models)" in outline  # migrations left out
    assert "; dashboard; manage" in outline
