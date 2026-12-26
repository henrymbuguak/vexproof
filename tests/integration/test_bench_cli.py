"""`vexproof bench`: saved scans scored against a dataset's observations, and its guards."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tests.unit.test_evaluate import _findings
from vexproof import cli
from vexproof.config import Settings
from vexproof.llm.types import BudgetExceededError
from vexproof.service import ScanRequest

COMMIT = "a" * 40
SHA = "c" * 64


def _dataset(tmp_path: Path, loaded: list[str]) -> tuple[Path, Path]:
    dataset = tmp_path / "bench"
    (dataset / "observations" / "shop").mkdir(parents=True)
    (dataset / "projects.yaml").write_text(
        "schema: 1\nprojects:\n"
        f"  - {{name: shop, repo: 'https://github.com/o/shop', commit: {COMMIT}, role: tuning,"
        " selection: hand}\n"
        f"  - {{name: sealed, repo: 'https://github.com/o/s', commit: {'b' * 40}, role: held-out,"
        " selection: rule-v3}\n"
    )
    (dataset / "observations" / "shop" / "sweep.json").write_text(
        json.dumps(
            {
                "workload": "import_sweep.py",
                "python": "3.8.17",
                "loaded_modules": loaded,
                "executed_functions": [],
                "module_distributions": {"pillow": loaded},
            }
        )
    )
    (dataset / "labels").mkdir()
    (dataset / "labels" / "osv-snapshot.yaml").write_text(
        f"date: 2026-12-02\nurl: https://osv.example/all.zip\nsha256: {SHA}\nadvisories: 3\n"
    )
    scans = tmp_path / "scans"
    scans.mkdir()
    (scans / f"shop-{COMMIT[:12]}-no-model-osv-{SHA[:12]}.json").write_text(
        json.dumps(
            {
                "source": "https://github.com/o/shop",
                "commit": COMMIT,
                "findings": [f.model_dump(mode="json") for f in _findings()[:3]],
                "closure": {"reached": ["PIL"], "unreached": ["PIL.ImageMath"]},
            }
        )
    )
    return dataset, scans


def test_bench_from_saved_scans(tmp_path: Path) -> None:
    dataset, scans = _dataset(tmp_path, ["PIL"])
    out, data = tmp_path / "bench.md", tmp_path / "bench.json"
    result = CliRunner().invoke(
        cli.app,
        ["bench", str(dataset), "--scans", str(scans), "--markdown", str(out), "--json", str(data)],
        terminal_width=200,
    )
    # GHSA-l0 is package-level and Pillow loaded: the harness shows the package was imported
    assert result.exit_code == 1, result.output
    text = " ".join(result.output.split())
    assert "contradicted shop GHSA-l0 (package-level): PIL" in text
    assert "verdict: UNSOUND" in text
    assert out.read_text().startswith("# vexproof bench: tuning projects")
    assert f"| Advisories | OSV PyPI snapshot 2026-12-02 (sha256 {SHA[:12]}) |" in out.read_text()
    assert json.loads(data.read_text())["advisories"].startswith("OSV PyPI snapshot 2026-12-02")
    assert json.loads(data.read_text())["contradicted_clears"] == 1


def test_bench_sound_run(tmp_path: Path) -> None:
    dataset, scans = _dataset(tmp_path, [])
    result = CliRunner().invoke(
        cli.app,
        ["bench", str(dataset), "--scans", str(scans), "--project", "shop"],
        terminal_width=200,
    )
    assert result.exit_code == 0, result.output
    text = " ".join(result.output.split())
    # all three are Pillow 4.3.0 and one is package-level, so they are one group
    assert "3 clears in 1 independent groups" in text
    assert "verdict: sound" in text


def test_held_out_needs_release(tmp_path: Path) -> None:
    dataset, _ = _dataset(tmp_path, [])
    result = CliRunner().invoke(
        cli.app, ["bench", str(dataset), "--role", "held-out"], terminal_width=200
    )
    assert result.exit_code == 2
    assert "pass --release" in " ".join(result.output.split())
    bad = CliRunner().invoke(cli.app, ["bench", str(dataset), "--role", "other"])
    assert bad.exit_code == 2


def test_bench_missing_observations(tmp_path: Path) -> None:
    dataset, scans = _dataset(tmp_path, [])
    result = CliRunner().invoke(
        cli.app,
        ["bench", str(dataset), "--scans", str(scans), "--observations", str(tmp_path / "none")],
        terminal_width=200,
    )
    assert result.exit_code == 2
    assert "no observation" in result.output


def test_bench_needs_an_osv_snapshot_pin(tmp_path: Path) -> None:
    dataset, scans = _dataset(tmp_path, [])
    (dataset / "labels" / "osv-snapshot.yaml").unlink()
    result = CliRunner().invoke(
        cli.app, ["bench", str(dataset), "--scans", str(scans)], terminal_width=200
    )
    assert result.exit_code == 2
    assert "no OSV snapshot pin" in " ".join(result.output.split())


def test_live_osv_scans_are_kept_apart(tmp_path: Path) -> None:
    dataset, scans = _dataset(tmp_path, [])
    saved = scans / f"shop-{COMMIT[:12]}-no-model-osv-{SHA[:12]}.json"
    saved.rename(scans / f"shop-{COMMIT[:12]}-no-model-osv-live.json")
    out = tmp_path / "bench.md"
    result = CliRunner().invoke(
        cli.app,
        ["bench", str(dataset), "--scans", str(scans), "--live-osv", "--markdown", str(out)],
        terminal_width=200,
    )
    assert result.exit_code == 0, result.output
    assert "| Advisories | the live OSV API (not reproducible) |" in out.read_text()


def test_a_project_without_observations_is_unchecked(tmp_path: Path) -> None:
    dataset, scans = _dataset(tmp_path, [])
    for path in (dataset / "observations" / "shop").iterdir():
        path.unlink()
    result = CliRunner().invoke(
        cli.app, ["bench", str(dataset), "--scans", str(scans)], terminal_width=200
    )
    assert result.exit_code == 0, result.output
    text = " ".join(result.output.split())
    assert "3 clears with no run-time check, not counted in the bounds (shop" in text
    assert "0 clears in 0 independent groups" in text


def test_bench_reads_the_dataset_labels(tmp_path: Path) -> None:
    dataset, scans = _dataset(tmp_path, [])
    (dataset / "labels" / "shop.yaml").write_text(
        "project: shop\nlabels:\n"
        "  - {advisory: GHSA-ok, package: pillow, label: not-reachable,"
        " second_method: {method: second-reader, result: agrees}}\n"
        "  - {advisory: GHSA-bad, package: pillow, label: reachable,"
        " second_method: {method: second-reader, result: agrees}}\n",
        encoding="utf-8",
    )
    out = tmp_path / "bench.md"
    result = CliRunner().invoke(
        cli.app,
        ["bench", str(dataset), "--scans", str(scans), "--markdown", str(out)],
        terminal_width=200,
    )
    # GHSA-bad is cleared, and its label says it is reached
    assert result.exit_code == 1, result.output
    text = " ".join(result.output.split())
    assert "labelled reachable shop GHSA-bad in pillow" in text
    assert "labels (1 projects): 1 of 3 clears labelled not-reachable, 1 labelled reachable" in text
    assert "reachable verdicts: 0 labelled reachable, 0 labelled not-reachable" in text
    assert "## Labels" in out.read_text()
    # another folder, as a held-out release passes the sealed labels
    elsewhere = tmp_path / "sealed"
    elsewhere.mkdir()
    again = CliRunner().invoke(
        cli.app,
        ["bench", str(dataset), "--scans", str(scans), "--labels", str(elsewhere)],
        terminal_width=200,
    )
    assert again.exit_code == 0, again.output
    assert "labels (" not in again.output


def test_bench_without_the_investigation_reads_its_own_scans(tmp_path: Path) -> None:
    """`--model --no-investigate` keeps its scans apart from `--model` ones, to compare the two."""
    dataset, scans = _dataset(tmp_path, [])
    saved = scans / f"shop-{COMMIT[:12]}-no-model-osv-{SHA[:12]}.json"
    saved.rename(scans / f"shop-{COMMIT[:12]}-model-no-investigate-osv-{SHA[:12]}.json")
    args = ["bench", str(dataset), "--scans", str(scans), "--project", "shop", "--model"]
    result = CliRunner().invoke(cli.app, [*args, "--no-investigate"], terminal_width=200)
    assert result.exit_code == 0, result.output
    assert "3 clears in 1 independent groups" in " ".join(result.output.split())


def _with_a_second_project(dataset: Path) -> None:
    projects = dataset / "projects.yaml"
    projects.write_text(
        projects.read_text()
        + f"  - {{name: wms, repo: 'https://github.com/o/wms', commit: {'d' * 40}, role: tuning,"
        " selection: rule-v3}\n"
    )


def test_a_project_that_fails_does_not_lose_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset, scans = _dataset(tmp_path, [])
    _with_a_second_project(dataset)

    def crash(*_: object, **__: object) -> None:
        raise RuntimeError("the clone\nfailed")

    monkeypatch.setattr(cli, "run_scan", crash)
    monkeypatch.setattr(cli._BenchAdvisories, "snapshot", lambda _: None)
    out = tmp_path / "bench.md"
    result = CliRunner().invoke(
        cli.app,
        ["bench", str(dataset), "--scans", str(scans), "--markdown", str(out)],
        terminal_width=200,
    )
    assert result.exit_code == 2, result.output  # the report is written, and the run is incomplete
    text = " ".join(result.output.split())
    assert "3 clears in 1 independent groups" in text
    assert "1 projects failed and are in no figure above: wms" in text
    assert "rule-v3 (chosen by rule, headline): 0 clears" in text
    assert "- wms (rule-v3): RuntimeError: the clone failed" in out.read_text()


def test_a_mistake_in_the_dataset_stops_the_run_before_any_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset, scans = _dataset(tmp_path, [])
    _with_a_second_project(dataset)
    (dataset / "labels" / "wms.yaml").write_text("labels: 3\n")
    scanned: list[object] = []
    monkeypatch.setattr(cli, "run_scan", lambda *a, **_: scanned.append(a))
    for path in scans.iterdir():
        path.unlink()
    result = CliRunner().invoke(
        cli.app, ["bench", str(dataset), "--scans", str(scans)], terminal_width=200
    )
    assert result.exit_code == 2
    assert "not a labels file" in " ".join(result.output.split())
    assert scanned == []


def test_a_project_cut_short_by_the_spending_cap_is_not_scored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset, scans = _dataset(tmp_path, [])
    _with_a_second_project(dataset)
    asked: list[str] = []

    def scan(settings: Settings, request: ScanRequest) -> None:
        asked.append(request.target)
        assert request.spending is not None
        assert settings.model_max_tokens > 10**9  # the cap in dollars is the limit, not the tokens
        request.spending.add(3.0, purpose="trace_path", model="claude-test")
        with contextlib.suppress(BudgetExceededError):  # a stage notes it and goes on
            request.spending.check()

    monkeypatch.setattr(cli, "run_scan", scan)
    monkeypatch.setattr(cli._BenchAdvisories, "snapshot", lambda _: None)
    command = ["bench", str(dataset), "--scans", str(scans), "--model", "--max-usd", "2"]
    before = set(scans.iterdir())
    for _ in range(2):  # the second start remembers what the first one spent, and asks nothing
        result = CliRunner().invoke(cli.app, command, terminal_width=200)
        text = " ".join(result.output.split())
        assert result.exit_code == 2, result.output
        assert "2 projects failed" in text
        assert "spending cap of $2.00 reached" in text
        assert "spent $3.00 of $2.00" in text
    assert len(asked) == 1
    assert set(scans.iterdir()) - before == {scans / "spending.jsonl"}


def test_a_held_out_run_without_the_sealed_material_scans_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset, scans = _dataset(tmp_path, [])
    scanned: list[object] = []

    def scan(*args: object, **_: object) -> None:
        scanned.append(args)
        raise RuntimeError("stop here")

    monkeypatch.setattr(cli, "run_scan", scan)
    monkeypatch.setattr(cli._BenchAdvisories, "snapshot", lambda _: None)
    command = ["bench", str(dataset), "--scans", str(scans), "--role", "held-out", "--release"]

    def run(*more: str) -> str:
        result = CliRunner().invoke(cli.app, [*command, *more], terminal_width=200)
        assert result.exit_code == 2, result.output
        return " ".join(result.output.split())

    assert "nothing was scanned: 1 held-out projects lack material: sealed (observations" in run()
    assert "sealed (observations and labels)" in run("--allow-missing", "shop")
    assert not scanned

    sealed = tmp_path / "sealed"
    (sealed / "observations" / "sealed").mkdir(parents=True)
    (sealed / "labels").mkdir()
    folders = ["--observations", str(sealed / "observations"), "--labels", str(sealed / "labels")]
    sweep = (dataset / "observations" / "shop" / "sweep.json").read_text()
    (sealed / "observations" / "sealed" / "sweep.json").write_text(sweep)
    (sealed / "labels" / "sealed.yaml").write_text("labels: []\n")
    assert "sealed (observations)" in run(*folders)  # the sweep alone is half of it
    assert not scanned

    assert "stop here" in run(*folders, "--allow-missing", "sealed")
    (sealed / "observations" / "sealed" / "workload.json").write_text(sweep)
    assert "stop here" in run(*folders)
    assert len(scanned) == 2
