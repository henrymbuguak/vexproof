"""`vexproof bench`: saved scans scored against a dataset's observations, and its guards."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from tests.unit.test_evaluate import _findings
from vexproof import cli

COMMIT = "a" * 40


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
    scans = tmp_path / "scans"
    scans.mkdir()
    (scans / f"shop-{COMMIT[:12]}-no-model.json").write_text(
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
