"""Investigating one alert of a finished scan, through the MCP server, with a scripted model."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from fastmcp.exceptions import ToolError

from tests.codebase import FRAME, LIBRARY, PILLOW, write_project
from tests.integration.test_mcp_server import SCAN_ID, Session, save
from tests.integration.test_prove import _Store
from tests.llm_fakes import Reply, ScriptedTransport, pick, tool_reply
from tests.trees import make_tree
from vexproof import service
from vexproof.config import Settings
from vexproof.domain import Advisory, Candidate, Evidence, Finding, Level
from vexproof.evidence.trace import Learned, TraceRecord
from vexproof.llm.factory import ModelConfig, ModelStack, build_stack
from vexproof.mcp_server.server import create_server
from vexproof.pipeline import Analyzers, ScanResult, prove
from vexproof.static.project import code_digest

UNPACK = "PIL.IcoPlugin.IcoFile.unpack"
SAVE = "PIL.IcoPlugin._save"
# no registry, so `frame` needs an uncertain hop from shop.views.process; `unpack` is beyond it
PLUGIN = (
    LIBRARY["PIL/IcoPlugin.py"]
    .replace('Image.register_open("ICO", IcoImageFile)\n', "")
    .replace(
        "        return idx\n",
        "        return self.unpack(idx)\n\n    def unpack(self, idx):\n        return idx\n",
        1,
    )
)


def _finding(advisory: str, function: str, *, picked: bool) -> Finding:
    candidate = Candidate(
        qualname=function, module="PIL.IcoPlugin", file="PIL/IcoPlugin.py", changed_lines=1
    )
    return Finding(
        id=f"{advisory}:pillow@9.0.0",
        package=PILLOW,
        advisory=Advisory(id=advisory, summary=f"{advisory} summary"),
        evidence=Evidence(
            level=Level.L1_SYMBOL,
            candidates=(candidate,),
            vulnerable_symbols=(function,) if picked else (),
            symbol_model="fake-model / symbol_pick.v1" if picked else None,
        ),
    )


FINDINGS = (
    _finding("GHSA-frame", FRAME, picked=True),
    _finding("GHSA-unpack", UNPACK, picked=False),
    _finding("GHSA-save", SAVE, picked=True),
)
ACCEPT = tool_reply(("accept", {"reason": "process gets IcoFile objects"}))
GIVE_UP = tool_reply(("give_up", {"reason": "nothing saves ICO files"}))


@dataclass
class World:
    settings: Settings
    project: Path
    scan: Callable[[str], str]  # run the scan again in a recording mode; returns its document
    script: list[Reply]  # what the live model answers next
    live: ScriptedTransport


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    settings = Settings.model_validate(
        {
            "VEXPROOF_CACHE_DIR": tmp_path / "cache",
            "VEXPROOF_MODEL_API": "anthropic",
            "VEXPROOF_MODEL": "claude-test",
        }
    )
    project = write_project(tmp_path / "project")
    tree = make_tree(tmp_path / "sources", PILLOW, {**LIBRARY, "PIL/IcoPlugin.py": PLUGIN})
    analyzers = Analyzers(store=_Store({PILLOW: tree}), fetcher=None)  # type: ignore[arg-type]
    script: list[Reply] = [ACCEPT, GIVE_UP]
    live = ScriptedTransport(script, model="claude-test")

    def stack(config: ModelConfig) -> ModelStack:
        return build_stack(config, live=live)

    monkeypatch.setattr(service, "build_stack", stack)
    monkeypatch.setattr(service, "_analyzers", lambda *_: analyzers)

    def scan(mode: str) -> str:
        config = service.model_config(settings)
        traces: list[TraceRecord] = []
        learned: list[Learned] = []
        model = stack(replace(config, mode=mode))  # type: ignore[arg-type]
        found = prove(project, [PILLOW], FINDINGS, analyzers, model, traces=traces, learned=learned)
        result = ScanResult(
            source=str(project),
            commit=None,
            packages=(PILLOW,),
            findings=found,
            traces=tuple(traces),
            learned=learned[0],
            code_digest=code_digest(project),
        )
        document = service.payload(result)
        for record in document["traces"]["records"]:
            record["live_seconds"] = 0.0
        return json.dumps(document)

    save(settings, json.loads(scan("cache")))
    live.requests.clear()
    return World(settings, project, scan, script, live)


def _wait(opened: Session, alert: str, **arguments: Any) -> dict[str, Any]:
    result = opened.call("investigate_alert", scan_id=SCAN_ID, alert_id=alert, **arguments)
    assert result["state"] in {"done", "failed"}  # one call waits for it
    return result


def _files(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def test_it_starts_from_the_scans_hops_and_leaves_the_scan_alone(world: World) -> None:
    cache = world.settings.cache_dir
    record = world.settings.scans_dir / SCAN_ID / "findings.json"
    scanned, recorded = record.read_bytes(), _files(cache / "model")
    replayed = world.scan("replay")
    opened = Session(create_server(world.settings))

    world.script[:] = [pick([UNPACK], "GHSA-unpack summary")]
    found = _wait(opened, "GHSA-unpack")
    assert found["state"] == "done"
    assert found["verdict"] == "affected"
    assert [s["function"] for s in found["call_path"]][-1] == UNPACK
    # the uncertain hop was approved by the scan: only the pick needed the model
    assert [r.purpose for r in world.live.requests] == ["symbol_pick"]
    assert found["traced"] == []
    assert any("judged plausible in an earlier review" in n for n in found["model_notes"])
    assert found["spent"]["tokens"] == 120

    assert record.read_bytes() == scanned
    assert _files(cache / "model") == recorded
    assert world.scan("replay") == replayed
    alert = opened.call("get_alert", scan_id=SCAN_ID, alert_id="GHSA-unpack")
    assert alert["verdict"] == "under_investigation"  # the scan's own verdict
    assert alert["later"].startswith("affected after an investigation")
    # it is kept, for this server and the next, without asking the model again
    assert _wait(Session(create_server(world.settings)), "GHSA-unpack") == found
    assert len(world.live.requests) == 1


def test_a_new_judgement_stays_in_its_investigation(world: World) -> None:
    """A scan with no approved hop: the investigation's own approval is not carried over."""
    record = world.settings.scans_dir / SCAN_ID / "findings.json"
    document = json.loads(record.read_text())
    document["traces"]["approved"] = []
    document["findings"] = [f.model_dump(mode="json") for f in FINDINGS]
    save(world.settings, document)
    opened = Session(create_server(world.settings))
    world.script[:] = [ACCEPT]
    assert _wait(opened, "GHSA-frame")["traced"] == [
        {"function": FRAME, "ended": "accepted", "turns": 1}
    ]
    world.script[:] = [pick([UNPACK], "GHSA-unpack summary"), ACCEPT]
    assert _wait(opened, "GHSA-unpack")["verdict"] == "affected"
    assert world.script == []  # it was judged again
    assert json.loads(record.read_text()) == document


def test_an_alert_that_stays_open_is_not_called_safe(world: World) -> None:
    opened = Session(create_server(world.settings))
    world.script[:] = [GIVE_UP]
    found = _wait(opened, "GHSA-save")
    assert found["verdict"] == "under_investigation"
    assert "do not treat this alert as safe" in found["claim"]
    assert found["traced"][0]["ended"] == "give_up"
    world.script[:] = []
    repeated = _wait(opened, "GHSA-save", again=True)  # recorded, so repeating costs nothing
    assert repeated["spent"]["tokens"] == 0


def test_changed_code_is_refused_before_spending(world: World) -> None:
    opened = Session(create_server(world.settings))
    (world.project / "shop" / "tests.py").write_text("# tests decide nothing\n")
    world.script[:] = [GIVE_UP]
    assert _wait(opened, "GHSA-save")["state"] == "done"
    (world.project / "shop" / "views.py").write_text("\n")
    world.live.requests.clear()
    failed = _wait(opened, "GHSA-unpack")
    assert "code changed since this scan" in failed["error"]
    assert _wait(opened, "GHSA-unpack") == failed  # polling does not start it over
    record = world.settings.scans_dir / SCAN_ID / "findings.json"
    save(world.settings, json.loads(record.read_text()) | {"code": None})
    assert "did not record its code" in _wait(opened, "GHSA-unpack", again=True)["error"]
    assert world.live.requests == []


def test_what_cannot_be_investigated(world: World) -> None:
    opened = Session(create_server(world.settings))
    with pytest.raises(ToolError, match="already decided"):
        opened.call("investigate_alert", scan_id=SCAN_ID, alert_id="GHSA-frame")
    document = json.loads(world.scan("replay"))
    document["findings"][2]["evidence"] = {"level": "L3"}
    save(world.settings, document)
    with pytest.raises(ToolError, match="no changed Python function"):
        opened.call("investigate_alert", scan_id=SCAN_ID, alert_id="GHSA-save")
    listed = opened.call("list_alerts", scan_id=SCAN_ID)["alerts"]
    marks = {a["alert_id"].split(":")[0]: a.get("can_investigate") for a in listed}
    assert marks["GHSA-frame"] is None  # decided
    assert (marks["GHSA-save"], marks["GHSA-unpack"]) == (False, True)
    unset = Settings.model_validate(
        {"VEXPROOF_CACHE_DIR": world.settings.cache_dir, "MODEL_API_KEY": ""}
    )
    with pytest.raises(ToolError, match="no model is configured"):
        Session(create_server(unset)).call(
            "investigate_alert", scan_id=SCAN_ID, alert_id="GHSA-unpack"
        )


def test_the_spending_limit_covers_investigations(world: World) -> None:
    small = world.settings.model_copy(update={"mcp_max_tokens": 100})
    opened = Session(create_server(small))
    world.script[:] = [GIVE_UP]
    assert _wait(opened, "GHSA-save")["state"] == "done"
    with pytest.raises(ToolError, match="used up"):
        opened.call("investigate_alert", scan_id=SCAN_ID, alert_id="GHSA-unpack")


def test_one_run_per_alert_and_three_waiting(world: World) -> None:
    release, started = threading.Event(), []
    document = json.loads(world.scan("replay"))
    document["findings"] = [
        _finding(f"GHSA-{i}", SAVE, picked=True).model_dump(mode="json") for i in range(4)
    ]
    save(world.settings, document)

    def work(_: Any, finding: Finding) -> service.Investigation:
        started.append(finding.id)
        release.wait(10)
        return service.Investigation(finding, (), None)

    opened = Session(create_server(world.settings, work=work))
    for alert in ("GHSA-0", "GHSA-0", "GHSA-1", "GHSA-2"):
        shown = opened.call(
            "investigate_alert", scan_id=SCAN_ID, alert_id=alert, again=True, wait=0
        )
        assert shown["state"] in {"queued", "running"}
        assert "call again" in shown["next"]
    with pytest.raises(ToolError, match="three investigations are already waiting"):
        opened.call("investigate_alert", scan_id=SCAN_ID, alert_id="GHSA-3")
    release.set()
    assert _wait(opened, "GHSA-2")["state"] == "done"
    assert started == [f"GHSA-{i}:pillow@9.0.0" for i in range(3)]


def test_a_model_that_only_picks_cannot_investigate(world: World) -> None:
    env = {
        "VEXPROOF_CACHE_DIR": world.settings.cache_dir,
        "MODEL_API_KEY": "k",
        "VEXPROOF_MODEL": "muse-spark-1.1",
        "VEXPROOF_MODEL_API": "chat",
    }
    unavailable = service.investigation_unavailable(Settings.model_validate(env))
    assert unavailable == "an investigation needs Claude; muse-spark-1.1 can only pick functions"
