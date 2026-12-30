"""The prove stage end to end on the synthetic codebase, and how its results are shown."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from typer.testing import CliRunner

from tests.codebase import FRAME, LIBRARY, PILLOW, write_project
from tests.llm_fakes import scripted_stack, tool_reply
from tests.report_fixtures import UNLOADED
from tests.trees import make_tree
from vexproof import cli
from vexproof.domain import Advisory, Candidate, Evidence, Finding, Level, Package, Verdict
from vexproof.evidence.trace import TraceRecord
from vexproof.pipeline import Analyzers, ScanResult, prove, verdict_counts
from vexproof.service import payload
from vexproof.sources.tree import SourceTree


class _Store:
    def __init__(self, trees: dict[Package, SourceTree]) -> None:
        self._trees = trees

    def get_many(
        self, packages: Sequence[Package], workers: int = 8
    ) -> tuple[dict[Package, SourceTree], dict[Package, str]]:
        return {p: self._trees[p] for p in packages if p in self._trees}, {}


def _finding(advisory: str, *picks: str, none_match: bool = False) -> Finding:
    candidates = tuple(
        Candidate(qualname=q, module=q.rsplit(".", 2)[0] if "Ico" in q else q.rsplit(".", 1)[0],
                  file="f.py", changed_lines=1)
        for q in (picks or ("PIL.ImageColor.getrgb",))
    )  # fmt: skip
    return Finding(
        id=f"pillow@9.0.0:{advisory}",
        package=PILLOW,
        advisory=Advisory(id=advisory, summary=f"{advisory} summary"),
        evidence=Evidence(
            level=Level.L1_SYMBOL,
            candidates=candidates,
            vulnerable_symbols=() if none_match else picks,
            symbol_model="fake-model / symbol_pick.v1",
        ),
    )


def _setup(tmp_path: Path) -> tuple[Path, Analyzers]:
    tree = make_tree(tmp_path / "sources", PILLOW, LIBRARY)
    project = write_project(tmp_path / "project")
    return project, Analyzers(store=_Store({PILLOW: tree}), fetcher=None)  # type: ignore[arg-type]


def _loose(tmp_path: Path) -> Analyzers:
    """The library without the line that makes the path to GHSA-frame certain."""
    library = {**LIBRARY, "PIL/IcoPlugin.py": LIBRARY["PIL/IcoPlugin.py"].replace(
        'Image.register_open("ICO", IcoImageFile)\n', "")}  # fmt: skip
    return Analyzers(
        store=_Store({PILLOW: make_tree(tmp_path / "loose", PILLOW, library)}),  # type: ignore[arg-type]
        fetcher=None,  # type: ignore[arg-type]
    )


# GHSA-save's target has no candidate path, so the model investigates it and gives up
GIVE_UP = [tool_reply(("give_up", {"reason": "nothing in the project saves ICO files"}))]

FINDINGS = [
    _finding("GHSA-math", "PIL.ImageMath.eval"),
    _finding("GHSA-frame", FRAME),
    _finding("GHSA-none", none_match=True),
    _finding("GHSA-save", "PIL.IcoPlugin._save"),
]


def test_prove_clears_traces_and_leaves_open(tmp_path: Path) -> None:
    project, analyzers = _setup(tmp_path)
    stack, live = scripted_stack(list(GIVE_UP), tmp_path / "model")
    traces: list[TraceRecord] = []
    proved = prove(project, [PILLOW], FINDINGS, analyzers, stack, traces=traces)
    result = {f.advisory.id: f for f in proved}
    assert len(live.requests) == 1  # certain paths and module clears need no model
    [record] = traces  # only the target with no candidate path was investigated
    assert (record.target, record.mode, record.stop) == (
        "PIL.IcoPlugin._save", "investigate", "give_up"
    )  # fmt: skip

    assert result["GHSA-math"].verdict is Verdict.NOT_AFFECTED
    frame = result["GHSA-frame"]
    assert frame.verdict is Verdict.AFFECTED
    assert frame.evidence is not None
    assert frame.evidence.call_chain[0].symbol == "shop.views.thumbnail"
    assert frame.evidence.chain_model is None  # nothing needed reviewing
    assert "call_path_verified" in frame.evidence.checks_passed
    assert frame.evidence.notes[-1].endswith("6 hops, all certain")
    assert result["GHSA-none"].verdict is None
    save = result["GHSA-save"]
    assert save.verdict is None
    assert save.evidence is not None
    assert save.evidence.notes[-1] == (
        "PIL.IcoPlugin._save: model found no plausible path: nothing in the project saves ICO files"
    )

    counts = verdict_counts(list(result.values()))
    assert counts == {
        "cleared_package": 0,
        "cleared_module": 1,
        "path_certain": 1,
        "path_reviewed": 0,
        "open": 2,
        "open_probably_not_loaded": 0,
    }
    later = FINDINGS[0].model_copy(
        update={"evidence": Evidence(level=Level.L2_MODULE, notes=(UNLOADED,))}
    )
    counts = verdict_counts([later, FINDINGS[1]])
    assert (counts["open"], counts["open_probably_not_loaded"]) == (2, 1)


def test_prove_without_model_or_tracing(tmp_path: Path) -> None:
    project, analyzers = _setup(tmp_path)
    stack, _ = scripted_stack([], tmp_path / "model")
    for result in (
        prove(project, [PILLOW], FINDINGS, analyzers),
        prove(project, [PILLOW], FINDINGS, analyzers, stack, trace=False),
    ):
        verdicts = {f.advisory.id: f.verdict for f in result}
        assert verdicts["GHSA-math"] is Verdict.NOT_AFFECTED  # module clears need no model
        assert verdicts["GHSA-frame"] is None


def test_budget_exhaustion_stops_tracing(tmp_path: Path) -> None:
    project, _ = _setup(tmp_path)
    analyzers = _loose(tmp_path)
    stack, _ = scripted_stack(
        lambda _: {"action": "callers", "avoid": [], "through": [], "symbol": FRAME, "reason": ""},
        tmp_path / "model",
        max_tokens=1,
    )
    result = prove(project, [PILLOW], FINDINGS, analyzers, stack)
    frame = next(f for f in result if f.advisory.id == "GHSA-frame")
    assert frame.verdict is None
    assert frame.evidence is not None
    assert "call path search skipped: token budget" in frame.evidence.notes[-1]


def test_a_model_that_only_picks_leaves_an_uncertain_path_open(tmp_path: Path) -> None:
    project, analyzers = _setup(tmp_path)
    stack, live = scripted_stack([], tmp_path / "model", api="chat")
    assert verdict_counts(prove(project, [PILLOW], FINDINGS, analyzers, stack))["path_certain"] == 1

    result = prove(project, [PILLOW], FINDINGS, _loose(tmp_path), stack)
    assert live.requests == []  # before ADR 0026 each review spent its 12 turns on nothing
    frame = next(f for f in result if f.advisory.id == "GHSA-frame")
    assert frame.verdict is None
    assert frame.evidence is not None
    assert "a model must review it before it counts" in frame.evidence.notes[-1]


def test_cli_shows_verdicts_and_the_call_path(tmp_path: Path) -> None:
    project, analyzers = _setup(tmp_path)
    stack, _ = scripted_stack(list(GIVE_UP), tmp_path / "model")
    traces: list[TraceRecord] = []
    proved = prove(project, [PILLOW], FINDINGS, analyzers, stack, traces=traces)
    result = ScanResult(
        source="shop", commit=None, packages=(PILLOW,), findings=proved, traces=tuple(traces)
    )
    with cli.console.capture() as captured:
        cli._render(result, None)
    text = " ".join(captured.get().split())
    assert "Where each alert stands" in text
    assert "vulnerable module never loaded by your code │ 1" in text
    assert "Alert noise reduction: 25.0% (1 of 4 cleared with evidence); 1 proven reachable" in text

    out = tmp_path / "findings.json"
    out.write_text(json.dumps(payload(result)))
    written = json.loads(out.read_text())
    assert written["summary"]["verdicts"]["path_certain"] == 1
    assert written["traces"]["stops"] == {"give_up": 1}
    assert written["traces"]["records"][0]["steps"][0]["tool"] == "give_up"
    shown = CliRunner().invoke(cli.app, ["show", str(out), "GHSA-frame"], terminal_width=200)
    assert shown.exit_code == 0, shown.output
    assert "call path from your code (all hops certain)" in shown.output
    assert "shop.views.thumbnail  shop/views.py:11" in shown.output
    assert (
        "PIL.ImageFile.ImageFile.__init__  PIL/ImageFile.py:7 via pillow_open_registry"
        in shown.output
    )
