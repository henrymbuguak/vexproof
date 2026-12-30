"""The held-out evaluation, step by step: `bench-run`, `bench-list` and `bench-score` (ADR 0030)."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import structlog
from typer.testing import CliRunner, Result

from tests.unit.test_held_out import _scan
from vexproof import cli
from vexproof.evaluate import bench, held_out
from vexproof.service import ScanRequest

SHA = "c" * 64
CLEAN = {"name": "vexproof", "version": "1", "commit": "e" * 40, "changed": False}


@dataclass
class Bench:
    root: Path
    crash: set[str] = field(default_factory=set)
    scanned: list[str] = field(default_factory=list)

    def run(self, command: str, *args: object) -> Result:
        return CliRunner().invoke(cli.app, [command, *(str(a) for a in args)], terminal_width=250)

    def scan(self, *args: object) -> Result:
        return self.run("bench-run", self.root / "ds", "--release", *args)

    def path(self, name: str) -> Path:
        return self.root / name

    def draw(self) -> Result:
        return self.run(
            "bench-list", self.path("out.json"), "--list", self.path("list.csv"),
            "--key", self.path("key.json"),
        )  # fmt: skip

    def score(self, *args: object) -> Result:
        return self.run(
            "bench-score", self.path("out.json"), "--list", self.path("list.csv"),
            "--key", self.path("key.json"), "--observations", self.path("sealed/observations"),
            "--labels", self.path("sealed/labels"), *args,
        )  # fmt: skip

    def seal(self, loaded: tuple[str, ...] = (), reachable: tuple[str, ...] = ()) -> None:
        """Observations for every project, and a label for every alert on the list."""
        (self.path("sealed/labels")).mkdir(parents=True, exist_ok=True)
        rows = list(csv.DictReader(self.path("list.csv").read_text().splitlines()))
        for name in ("one", "two"):
            folder = self.path(f"sealed/observations/{name}")
            folder.mkdir(parents=True, exist_ok=True)
            for kind in bench.RUNS:
                (folder / f"{kind}.json").write_text(
                    json.dumps(
                        {
                            "workload": f"{kind}.py",
                            "python": "3.11",
                            "loaded_modules": list(loaded),
                            "executed_functions": [],
                        }
                    )
                )
            labels = [
                {
                    "advisory": r["advisory"],
                    "package": r["package"],
                    "label": "reachable" if r["advisory"] in reachable else "not-reachable",
                    "second_method": {"method": "second-reader", "result": "agrees"},
                }
                for r in rows
                if r["project"] == name
            ]
            # JSON is YAML
            self.path(f"sealed/labels/{name}.yaml").write_text(json.dumps({"labels": labels}))


@pytest.fixture
def held(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Bench:
    dataset = tmp_path / "ds"
    (dataset / "labels").mkdir(parents=True)
    (dataset / "projects.yaml").write_text(
        "projects:\n"
        + "".join(
            f"  - {{name: {n}, repo: 'https://github.com/o/{n}', commit: {c * 40}, role: {role},"
            f" selection: rule-v4}}\n"
            for n, c, role in (("one", "a", "held-out"), ("two", "b", "held-out"),
                               ("old", "d", "tuning"))
        )
    )  # fmt: skip
    (dataset / "labels" / "osv-snapshot.yaml").write_text(
        f"date: 2026-12-30\nurl: https://osv.example/all.zip\nsha256: {SHA}\nadvisories: 3\n"
    )
    state = Bench(tmp_path)

    def scan(_: object, request: ScanRequest) -> SimpleNamespace:
        name = request.target.rsplit("/", 1)[-1]
        state.scanned.append(name)
        structlog.get_logger("vexproof").info("prove_done", open_probably_not_loaded=1)
        assert request.model is False
        if name in state.crash:
            raise RuntimeError("the clone\ntimed out")
        return SimpleNamespace(result=_scan(name), usage=None)

    monkeypatch.setattr(cli, "run_scan", scan)
    monkeypatch.setattr(cli, "payload", lambda result, _: result)
    monkeypatch.setattr(cli._BenchAdvisories, "snapshot", lambda _: None)
    monkeypatch.setattr(cli, "_tool", lambda: CLEAN)
    return state


def test_the_run_reads_nothing_sealed_and_shows_no_result(
    held: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*_: object) -> None:
        raise AssertionError("the run read what it is checked against")

    for name in ("load_runs", "load_labels", "load_observation"):
        monkeypatch.setattr(bench, name, forbidden)
    result = held.scan("--output", held.path("out.json"))
    assert result.exit_code == 0, result.output
    data = held.path("out.json").read_bytes()
    assert held_out.sha256(data) in result.output
    for word in ("clear", "prove_done", "alert", "never loaded", "GHSA", "one-"):
        assert word not in result.output
    output = json.loads(data)
    assert output["finished"]
    assert output["tool"] == CLEAN
    assert output["osv"] == SHA
    assert [p["name"] for p in output["projects"]] == ["one", "two"]
    for option in ("--observations", "--labels", "--model"):
        assert held.scan("--output", held.path("x.json"), option, "x").exit_code == 2


def test_a_held_out_run_needs_release_a_clean_checkout_and_a_new_file(
    held: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = held.path("out.json")
    plain = held.run("bench-run", held.path("ds"), "--output", out)
    assert plain.exit_code == 2
    assert "pass --release" in " ".join(plain.output.split())
    for tool in ({**CLEAN, "changed": True}, {**CLEAN, "commit": None}):
        monkeypatch.setattr(cli, "_tool", lambda tool=tool: tool)
        assert "without local changes" in " ".join(held.scan("--output", out).output.split())
    monkeypatch.setattr(cli, "_tool", lambda: CLEAN)
    out.write_text("an earlier result")
    refused = held.scan("--output", out)
    assert refused.exit_code == 2
    assert "never overwritten" in " ".join(refused.output.split())
    assert out.read_text() == "an earlier result"
    assert held.scan("--output", held.path("y.json"), "--role", "other").exit_code == 2
    assert held.scanned == []


def test_a_second_attempt_keeps_what_the_first_finished(held: Bench) -> None:
    first, second = held.path("first.json"), held.path("second.json")
    held.crash = {"two"}
    broken = held.scan("--output", first)
    assert broken.exit_code == 2
    assert "failed, and named in the output: two" in broken.output
    held.crash = set()
    held.scanned.clear()

    assert held.scan("--output", second, "--after", first).exit_code == 2  # no reason given
    assert held.scan("--output", second, "--retry", "two").exit_code == 2
    again = ("--output", second, "--after", first, "--reason", "the network was down")
    assert "name a failed project" in " ".join(held.scan(*again).output.split())
    assert "did not fail" in held.scan(*again, "--retry", "one").output
    assert held.scanned == []

    done = held.scan(*again, "--retry", "two")
    assert done.exit_code == 0, done.output
    assert held.scanned == ["two"]
    assert held_out.sha256(first.read_bytes()) in done.output
    assert json.loads(second.read_bytes())["earlier_attempts"] == [
        {
            "sha256": held_out.sha256(first.read_bytes()),
            "reason": "the network was down",
            "retried": ["two"],
        }
    ]


def test_an_interrupted_run_leaves_what_it_had(
    held: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = held.path("first.json"), held.path("second.json")
    scan = vars(cli)["run_scan"]

    def stopped(settings: Any, request: ScanRequest) -> Any:
        if request.target.endswith("two"):
            raise KeyboardInterrupt
        return scan(settings, request)

    monkeypatch.setattr(cli, "run_scan", stopped)
    assert held.scan("--output", first).exit_code != 0
    left = json.loads(first.read_bytes())
    assert not left["finished"]
    assert left["projects"][0]["scan"]
    assert not left["projects"][1]["scan"]
    refused = held.run("bench-list", first, "--list", held.path("l"), "--key", held.path("k"))
    assert "was interrupted" in " ".join(refused.output.split())

    monkeypatch.setattr(cli, "run_scan", scan)
    held.scanned.clear()
    done = held.scan("--output", second, "--after", first, "--reason", "power cut")
    assert done.exit_code == 0, done.output
    assert held.scanned == ["two"]


def test_the_list_says_nothing_about_which_alerts_are_scored(held: Bench) -> None:
    held.scan("--output", held.path("out.json"))
    drawn = held.draw()
    assert drawn.exit_code == 0, drawn.output
    listed, key = held.path("list.csv").read_bytes(), held.path("key.json").read_bytes()
    for data in (held.path("out.json").read_bytes(), listed, key):
        assert held_out.sha256(data) in drawn.output
    lines = listed.decode().splitlines()
    assert lines[0] == "project,package,version,advisory"
    assert len(lines) == 1 + 8  # 2 claims in each of 2 projects, and as many others
    assert all(len(line.split(",")) == 4 for line in lines)
    secret = json.loads(key)
    assert secret["others"] == 4
    assert not secret["fewer_others_than_scored"]
    assert {(s["advisory"], s["claim"]) for s in secret["scored"]} == {
        ("one-clear", "clear"), ("one-claim", "never loaded"),
        ("two-clear", "clear"), ("two-claim", "never loaded"),
    }  # fmt: skip
    assert secret["seed"] not in drawn.output
    again = held.draw()
    assert again.exit_code == 2
    assert "never overwritten" in " ".join(again.output.split())


def test_the_result_is_scored_from_the_three_files(held: Bench) -> None:
    held.scan("--output", held.path("out.json"))
    held.draw()
    held.seal()
    held.scanned.clear()
    report, data = held.path("r.md"), held.path("r.json")
    result = held.score("--markdown", report, "--json", data)
    # nothing is wrong, and one group of claims is far too few for the bound
    assert result.exit_code == 1, result.output
    text = " ".join(result.output.split())
    assert "target of ADR 0030 NOT met: never loaded, left open: 0 of 1 groups wrong" in text
    assert "0 wrong clears in 1 checked groups (thin evidence" in text
    assert "only the 8 alerts on the list have labels" in text
    assert held.scanned == []
    results = json.loads(data.read_text())
    assert results["target"]["met"] is False
    assert results["missed_reachable"] is None
    assert results["labelled_alerts_only"] == 8
    assert "## Target" in report.read_text()
    assert "that no alert raised (" not in report.read_text()
    assert held.score("--json", data).exit_code == 2  # a published result is not overwritten

    held.seal(reachable=("one-clear",))
    assert "1 wrong clears" in " ".join(held.score().output.split())
    held.seal(loaded=("PIL.TarIO",))
    assert "1 of 1 groups wrong" in " ".join(held.score().output.split())


def test_nothing_is_scored_on_missing_or_changed_material(held: Bench) -> None:
    held.scan("--output", held.path("out.json"))
    held.draw()
    held.seal()

    def refused(says: str, *args: object) -> None:
        result = held.score(*args)
        text = " ".join(result.output.split())
        assert result.exit_code == 2, text
        assert says in text, text
        assert "upper bound" not in text

    label = held.path("sealed/labels/one.yaml")
    good = label.read_text()
    rows = json.loads(good)["labels"]
    rows[0]["second_method"] = {}  # a label nobody confirmed is not used
    label.write_text(json.dumps({"labels": rows}))
    refused("1 listed alerts without a confirmed label")
    label.unlink()
    refused(f"{len(rows)} listed alerts without a confirmed label")
    label.write_text(good)

    workload = held.path("sealed/observations/one/workload.json")
    run = workload.read_text()
    workload.unlink()
    refused("one (observations)")
    assert held.score("--allow-missing", "one").exit_code == 1
    workload.write_text(run)

    for name, says in (
        ("list.csv", "not the one that was drawn"),
        ("key.json", "does not belong to this output"),
        ("out.json", "does not belong to this output"),
    ):
        path = held.path(name)
        data = path.read_bytes()
        path.write_bytes(data + b"\n")
        refused(says)
        path.write_bytes(data)
    held.path("key.json").write_text("{}")
    refused("not a key of bench-list")
    held.path("out.json").write_text("{}")
    held.path("key.json").write_text('{"seed": "x"}')
    refused("not an output of bench-run")


def test_the_tool_names_its_own_commit() -> None:
    tool = cli._tool()
    assert tool["commit"] is None or len(str(tool["commit"])) == 40
