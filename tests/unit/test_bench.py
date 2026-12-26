"""The benchmark's scoring: clear checks, ADR 0019 groups and the bounds."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from tests.report_fixtures import DJANGO, PILLOW, finding
from tests.unit.test_evaluate import _cleared
from vexproof.domain import Candidate, Finding, Level, Package, Verdict
from vexproof.errors import IngestError
from vexproof.evaluate import bench
from vexproof.evaluate.score import Observation, ScanRecord

PILLOW_5 = Package(name="Pillow", version="5.0.0")


def _observation(
    loaded: tuple[str, ...] = (),
    owners: dict[str, tuple[str, ...]] | None = None,
    workload: str = "import_sweep.py",
) -> Observation:
    return Observation(
        workload=workload,
        python="3.8.17",
        loaded_modules=frozenset(loaded),
        executed_functions=frozenset(),
        module_distributions=owners or {},
        coverage={
            "production_modules": 10,
            "production_modules_loaded": 9,
            "production_lines": 100,
            "production_lines_executed": 40,
        },
    )


def _module_clear(
    advisory: str, *modules: str, package: Package = PILLOW, project: str = "p"
) -> bench.Clear:
    f = _cleared(advisory, modules[0]).model_copy(update={"package": package})
    assert f.evidence is not None
    evidence = f.evidence.model_copy(
        update={
            "candidates": tuple(
                Candidate(qualname=f"{m}.fn", module=m, file="x.py", changed_lines=1)
                for m in modules
            )
        }
    )
    return bench.check_clear(project, f.model_copy(update={"evidence": evidence}), _observation())


def _package_clear(advisory: str, package: Package = PILLOW, project: str = "p") -> bench.Clear:
    f = finding(
        advisory, package=package, verdict=Verdict.NOT_AFFECTED, level=Level.L0_NOT_IMPORTED
    )
    return bench.check_clear(project, f, _observation())


def test_clears_sharing_a_module_in_one_version_are_one_group() -> None:
    groups = bench.group_clears(
        [
            _module_clear("A", "PIL.GifImagePlugin", project="shop"),
            _module_clear("B", "PIL.GifImagePlugin", "PIL.Image", project="justdjango"),
            _module_clear("C", "PIL.Image"),  # joins through B: transitive
            _module_clear("D", "PIL.TiffImagePlugin"),
        ]
    )
    assert sorted(len(g) for g in groups) == [1, 3]


def test_the_same_module_in_another_version_is_another_group() -> None:
    groups = bench.group_clears(
        [
            _module_clear("A", "PIL.GifImagePlugin"),
            _module_clear("B", "PIL.GifImagePlugin", package=PILLOW_5),
        ]
    )
    assert len(groups) == 2


def test_a_package_level_clear_joins_every_clear_of_its_version() -> None:
    groups = bench.group_clears(
        [
            _package_clear("A"),
            _package_clear("B", project="other"),
            _module_clear("C", "PIL.Image"),
            _module_clear("D", "PIL.TiffImagePlugin"),
            _module_clear("E", "PIL.Image", package=PILLOW_5),
            _package_clear("F", package=DJANGO),
        ]
    )
    assert sorted(len(g) for g in groups) == [1, 1, 4]


def test_bound() -> None:
    assert bench.upper_bound(0) == 1.0
    assert bench.upper_bound(28) == pytest.approx(0.1015, abs=1e-4)
    assert bench.upper_bound(150) == pytest.approx(0.0198, abs=1e-4)
    # with wrong clears: Clopper-Pearson, checked against published tables
    assert bench.upper_bound(10, 1) == pytest.approx(0.3942, abs=1e-4)
    assert bench.upper_bound(20, 1) == pytest.approx(0.2161, abs=1e-4)
    assert bench.upper_bound(30, 1) == pytest.approx(0.1486, abs=1e-4)
    assert bench.upper_bound(3, 3) == 1.0
    assert bench.upper_bound(2000, 5) < bench.upper_bound(2000, 6) < 0.01  # no overflow


def test_check_clear() -> None:
    f = _cleared("A", "PIL.GifImagePlugin")
    hit = bench.check_clear("p", f, _observation(("PIL", "PIL.GifImagePlugin")))
    assert hit.contradicted
    assert hit.loaded == ("PIL.GifImagePlugin",)
    assert not bench.check_clear("p", f, _observation(("PIL",))).contradicted

    l0 = finding("B", verdict=Verdict.NOT_AFFECTED, level=Level.L0_NOT_IMPORTED)
    seen = bench.check_clear("p", l0, _observation(owners={"pillow": ("PIL", "PIL.Image")}))
    assert seen.kind == "package"
    assert seen.loaded == ("PIL", "PIL.Image")
    assert not bench.check_clear("p", l0, _observation(owners={"django": ("django",)})).loaded

    model_found_nothing = finding("C", verdict=Verdict.NOT_AFFECTED, model="m")
    with pytest.raises(IngestError, match="no deciding modules"):
        bench.check_clear("p", model_found_nothing, _observation())


def test_merge_unions_the_runs() -> None:
    merged = bench.merge(
        [
            _observation(("a",), {"x": ("a",)}),
            _observation(("b",), {"x": ("b",), "y": ("c",)}, workload="shop.py"),
        ]
    )
    assert merged.loaded_modules == {"a", "b"}
    assert merged.module_distributions == {"x": ("a", "b"), "y": ("c",)}
    assert merged.workload == "import_sweep.py + shop.py"


def _dataset(tmp_path: Path) -> Path:
    (tmp_path / "projects.yaml").write_text(
        "schema: 1\nprojects:\n"
        "  - {name: shop, repo: 'https://github.com/o/shop', commit: "
        + "a"
        * 40
        + ", role: tuning, selection: hand}\n"
        "  - {name: secret, repo: 'https://github.com/o/s', commit: "
        + "b" * 40
        + ", role: held-out, selection: rule-v3}\n"
    )
    return tmp_path


def test_load_projects_and_runs(tmp_path: Path) -> None:
    dataset = _dataset(tmp_path)
    assert [p.name for p in bench.load_projects(dataset, "tuning")] == ["shop"]
    assert [p.selection for p in bench.load_projects(dataset, "held-out")] == ["rule-v3"]
    with pytest.raises(IngestError, match="not a py-reachability-bench dataset"):
        bench.load_projects(tmp_path / "nowhere", "tuning")
    assert bench.load_runs(tmp_path / "observations" / "shop") == ()  # no run-time check


def test_score_and_report() -> None:
    project = bench.BenchProject("shop", "https://github.com/o/shop", "a" * 40, "tuning", "hand")
    findings = (
        _cleared("GHSA-ok", "PIL.ImageMath"),
        _cleared("GHSA-also", "PIL.ImageMath"),
        finding(
            "GHSA-l0", package=DJANGO, verdict=Verdict.NOT_AFFECTED, level=Level.L0_NOT_IMPORTED
        ),
        finding("GHSA-open"),
    )
    runs = (_observation(("PIL",)), _observation(("PIL",), workload="shop.py"))
    result = bench.score(
        "tuning", [bench.score_project(project, ScanRecord(findings=findings), runs)]
    )
    assert len(result.clears) == 3
    assert len(result.groups) == 2
    assert result.sound
    assert result.group_bound == pytest.approx(bench.upper_bound(2))
    text = bench.render_markdown(result)
    assert "| Upper bound per group (headline) | 77.6% |" in text
    assert "| shop | hand | 4 | 1 | 3 | 2 | 0 | - | 0/0 | 9/10 | 9/10 | 40/100 |" in text
    assert "the whole package" in text
    data = bench.to_json(result)
    assert data["groups"] == 2
    assert data["projects"][0]["contradicted"] == []

    broken = bench.score(
        "tuning",
        [
            bench.score_project(
                project, ScanRecord(findings=findings[:1]), (_observation(("PIL.ImageMath",)),)
            )
        ],
    )
    assert not broken.sound
    assert (broken.wrong_clears, broken.wrong_groups) == (1, 1)
    assert broken.group_bound == 1.0  # the only group is wrong
    assert "## Contradicted clears" in bench.render_markdown(broken)


def test_a_project_with_no_runs_is_reported_unchecked() -> None:
    checked = bench.BenchProject("shop", "https://github.com/o/shop", "a" * 40, "tuning", "hand")
    broken = bench.BenchProject("wms", "https://github.com/o/wms", "b" * 40, "held-out", "rule-v3")
    findings = (_cleared("GHSA-ok", "PIL.ImageMath"), finding("GHSA-open"))
    result = bench.score(
        "held-out",
        [
            bench.score_project(checked, ScanRecord(findings=findings), (_observation(("PIL",)),)),
            bench.score_project(broken, ScanRecord(findings=findings), ()),
        ],
    )
    # the unchecked clear is reported but counts in neither bound: 1 clear, 1 group
    assert [f.advisory.id for f in result.unchecked] == ["GHSA-ok"]
    assert result.unchecked_projects == ("wms",)
    assert len(result.clears) == 1
    assert result.group_bound == pytest.approx(bench.upper_bound(1))
    text = bench.render_markdown(result)
    assert "| Clears with no run-time check (not in the bounds) | 1 (wms) |" in text
    assert "| wms | rule-v3 | 2 | 1 | 1, no run-time check | - |" in text
    data = bench.to_json(result)
    assert data["unchecked_clears"] == 1
    assert data["projects"][1]["unchecked"] == ["GHSA-ok"]


def _labels_file(tmp_path: Path, rows: list[dict[str, object]]) -> Path:
    path = tmp_path / "shop.yaml"
    path.write_text(yaml.safe_dump({"project": "shop", "labels": rows}), encoding="utf-8")
    return path


def _row(
    advisory: str,
    label: str,
    *,
    package: str = "Pillow",
    scope: str = "function",
    second: bool = True,
    aliases: tuple[str, ...] = (),
) -> dict[str, object]:
    return {
        "advisory": advisory,
        "aliases": list(aliases),
        "package": package,
        "label": label,
        "vulnerable": {"scope": scope},
        "second_method": {"method": "second-reader", "result": "agrees"} if second else {},
    }


def test_labels_without_a_second_method_are_not_used(tmp_path: Path) -> None:
    labels = bench.load_labels(
        _labels_file(tmp_path, [_row("A", "reachable"), _row("B", "reachable", second=False)])
    )
    assert labels is not None
    assert [label.advisory for label in labels] == ["A"]
    assert labels[0].package == "pillow"  # PEP 503, as the dataset names packages
    assert bench.load_labels(tmp_path / "none.yaml") is None
    (tmp_path / "bad.yaml").write_text("labels: [1]\n", encoding="utf-8")
    with pytest.raises(IngestError):
        bench.load_labels(tmp_path / "bad.yaml")


def test_clears_and_alerts_are_read_against_the_labels(tmp_path: Path) -> None:
    labels = bench.load_labels(
        _labels_file(
            tmp_path,
            [
                _row("GHSA-ok", "not-reachable"),
                _row("GHSA-bad", "reachable"),
                _row("GHSA-idle", "unknown"),
                _row("CVE-GHSA-open", "not-reachable"),  # matched through the alert's alias
                _row("GHSA-alarm", "not-reachable"),
                _row("GHSA-unseen", "reachable", package="urllib3"),
                _row("GHSA-quiet", "not-reachable", package="certifi"),
                _row("GHSA-pkg", "reachable", package="pip", scope="none"),
            ],
        )
    )
    assert labels is not None
    findings = (
        _cleared("GHSA-ok", "PIL.ImageMath"),
        _cleared("GHSA-bad", "PIL.GifImagePlugin"),
        _cleared("GHSA-idle", "PIL.TarIO"),
        _cleared("GHSA-nolabel", "PIL.FontFile"),
        finding("GHSA-open"),
        finding("GHSA-alarm", verdict=Verdict.AFFECTED),
    )
    check = bench.check_labels(findings, labels)
    assert [f.advisory.id for f in check.agree] == ["GHSA-ok"]
    assert [f.advisory.id for f in check.wrong] == ["GHSA-bad"]
    assert [f.advisory.id for f in check.undecided] == ["GHSA-idle", "GHSA-nolabel"]
    assert check.open_not_reachable == 1
    assert [f.advisory.id for f in check.affected_not_reachable] == ["GHSA-alarm"]
    # scope none is out of scope, whatever its label
    assert [label.advisory for label in check.not_raised] == ["GHSA-unseen", "GHSA-quiet"]
    assert [label.advisory for label in check.missed_reachable] == ["GHSA-unseen"]


def test_an_alert_matching_several_labels_is_read_cautiously(tmp_path: Path) -> None:
    # the dataset keeps two records apart that the scan's advisory joins through an alias
    labels = bench.load_labels(
        _labels_file(
            tmp_path,
            [
                _row("GHSA-ok", "not-reachable"),
                _row("PYSEC-1", "reachable", aliases=("CVE-GHSA-ok",)),
            ],
        )
    )
    assert labels is not None
    check = bench.check_labels((_cleared("GHSA-ok", "PIL.ImageMath"),), labels)
    assert [f.advisory.id for f in check.wrong] == ["GHSA-ok"]
    assert check.not_raised == ()  # both labels were raised by the one alert


def test_a_clear_labelled_reachable_makes_the_run_unsound(tmp_path: Path) -> None:
    project = bench.BenchProject("shop", "https://github.com/o/shop", "a" * 40, "tuning", "hand")
    findings = (_cleared("GHSA-ok", "PIL.ImageMath"), _cleared("GHSA-bad", "PIL.GifImagePlugin"))
    run = (_observation(("PIL",)),)
    unlabelled = bench.score(
        "tuning", [bench.score_project(project, ScanRecord(findings=findings), run)]
    )
    assert unlabelled.sound
    assert "## Labels" not in bench.render_markdown(unlabelled)
    assert bench.to_json(unlabelled)["projects"][0]["labels"] is None

    labels = bench.load_labels(
        _labels_file(
            tmp_path,
            [
                _row("GHSA-ok", "not-reachable"),
                _row("GHSA-bad", "reachable"),
                _row("GHSA-unseen", "reachable", package="urllib3"),
            ],
        )
    )
    result = bench.score(
        "tuning", [bench.score_project(project, ScanRecord(findings=findings), run, labels)]
    )
    assert not result.sound
    # a label calls one clear reachable: it counts as wrong, and the bounds still say how much
    assert result.wrong_clears == 1
    assert result.wrong_groups == 1
    assert result.clear_bound == bench.upper_bound(len(result.clears), 1)
    assert result.group_bound == bench.upper_bound(len(result.groups), 1)
    text = bench.render_markdown(result)
    assert "| Clears on an advisory labelled reachable (shop) | 1 |" in text
    assert "| Advisories labelled reachable that no alert raised (shop) | 1 |" in text
    assert "| shop | 3 | 1 | 1 | 0 | 0 | 0 | 1 | 1 |" in text
    assert "- shop: GHSA-bad in pillow 4.3.0" in text
    assert "- shop: urllib3 (GHSA-unseen)" in text
    data = bench.to_json(result)
    assert data["labelled_reachable_clears"] == ["shop:GHSA-bad"]
    assert data["missed_reachable"] == ["shop:GHSA-unseen:urllib3"]
    assert data["projects"][0]["labels"]["clears_not_reachable"] == ["GHSA-ok"]


def test_clears_on_package_versions_no_run_installed_are_kept_out_of_the_bounds() -> None:
    shop = bench.BenchProject("shop", "https://github.com/o/shop", "a" * 40, "tuning", "hand")
    installed = _cleared("GHSA-in", "PIL.ImageMath")  # Pillow 4.3.0
    other = Package(name="pip", version="21.1.2")
    newer = _cleared("GHSA-pip", "pip._internal").model_copy(update={"package": other})
    missing = _cleared("GHSA-lock", "filelock").model_copy(
        update={"package": Package(name="filelock", version="3.0.12")}
    )
    observation = Observation(
        workload="import_sweep.py",
        python="3.8.17",
        loaded_modules=frozenset({"PIL"}),
        executed_functions=frozenset(),
        packages={"Pillow": "4.3.0", "pip": "23.0.1"},
    )
    result = bench.score(
        "tuning",
        [
            bench.score_project(
                shop, ScanRecord(findings=(installed, newer, missing)), (observation,)
            )
        ],
    )
    assert [c.finding.advisory.id for c in result.clears] == ["GHSA-in"]
    assert [f.advisory.id for f in result.unobserved] == ["GHSA-pip", "GHSA-lock"]
    assert result.group_bound == pytest.approx(bench.upper_bound(1))
    text = bench.render_markdown(result)
    assert (
        "| Clears on package versions no run installed (not in the bounds) | 2 (shop 2) |" in text
    )
    data = bench.to_json(result)
    assert data["unobserved_clears"] == 2
    assert data["projects"][0]["unobserved"] == [
        "GHSA-pip:pip@21.1.2",
        "GHSA-lock:filelock@3.0.12",
    ]


def test_runs_that_record_no_packages_check_every_clear() -> None:
    shop = bench.BenchProject("shop", "https://github.com/o/shop", "a" * 40, "tuning", "hand")
    result = bench.score(
        "tuning",
        [
            bench.score_project(
                shop, ScanRecord(findings=(_cleared("GHSA-x", "PIL.A"),)), (_observation(("PIL",)),)
            )
        ],
    )
    assert len(result.clears) == 1
    assert result.unobserved == ()


def test_reachable_verdicts_and_open_alerts_are_read_against_the_labels(tmp_path: Path) -> None:
    """False alarms (reported reachable, labelled not-reachable), split by whether a model judged
    the path, and misses (open, labelled reachable), split by whether a verified pick exists."""
    project = bench.BenchProject("shop", "https://github.com/o/shop", "a" * 40, "tuning", "hand")
    labels = bench.load_labels(
        _labels_file(
            tmp_path,
            [
                _row("GHSA-hit", "reachable"),
                _row("GHSA-judged", "not-reachable"),
                _row("GHSA-certain", "not-reachable"),
                _row("GHSA-picked", "reachable"),
                _row("GHSA-bare", "reachable"),
            ],
        )
    )
    findings = (
        finding("GHSA-hit", verdict=Verdict.AFFECTED),
        finding("GHSA-judged", verdict=Verdict.AFFECTED, reviewed=True),
        finding("GHSA-certain", verdict=Verdict.AFFECTED),
        finding("GHSA-picked", picks=("PIL.Image.open",)),
        finding("GHSA-bare"),
    )
    check = bench.check_labels(findings, labels or ())
    assert check.affected_reachable == 1
    assert [f.advisory.id for f in check.open_reachable] == ["GHSA-picked", "GHSA-bare"]
    result = bench.score(
        "tuning",
        [bench.score_project(project, ScanRecord(findings=findings), (_observation(()),), labels)],
    )
    text = bench.render_markdown(result)
    assert "| Reported reachable, labelled reachable (shop) | 1 |" in text
    assert (
        "| Reported reachable, labelled not-reachable (shop) "
        "| 2 (1 on reviewed hops, 1 on certain ones) |"
    ) in text
    assert "| Open, labelled reachable (shop) | 2 (1 with a verified pick) |" in text
    data = bench.to_json(result)
    assert data["affected_reachable"] == 1
    assert data["false_alarms"] == [
        {"project": "shop", "advisory": "GHSA-judged", "package": "pillow", "reviewed": True},
        {"project": "shop", "advisory": "GHSA-certain", "package": "pillow", "reviewed": False},
    ]
    assert [(m["advisory"], m["picked"]) for m in data["open_reachable"]] == [
        ("GHSA-picked", True), ("GHSA-bare", False)
    ]  # fmt: skip


def _one(name: str, selection: str, module: str, loaded: tuple[str, ...]) -> bench.ProjectResult:
    project = bench.BenchProject(
        name, f"https://github.com/o/{name}", "a" * 40, "tuning", selection
    )
    record = ScanRecord(findings=(_cleared("GHSA-ok", module),))
    return bench.score_project(project, record, (_observation(loaded),))


def test_projects_picked_by_hand_are_scored_apart() -> None:
    crashed = bench.BenchProject("wms", "https://github.com/o/wms", "b" * 40, "tuning", "rule-v3")
    result = bench.score(
        "tuning",
        [
            _one("shop", "hand", "PIL.ImageMath", ("PIL.ImageMath",)),  # wrong
            _one("blog", "rule-v3", "PIL.ImageMath", ("PIL",)),
            _one("wiki", "rule-v3", "PIL.GifImagePlugin", ("PIL",)),
        ],
        failed=[bench.FailedProject(crashed, "IngestError: no lock file")],
    )
    tiers = dict(result.tiers)
    assert list(tiers) == ["rule-v3", "hand"]  # the headline comes first
    # shop and blog share a module, so pooled they are one group, and in its own tier each has one
    assert (len(result.groups), result.wrong_groups) == (2, 1)
    assert (len(tiers["rule-v3"].groups), tiers["rule-v3"].wrong_groups) == (2, 0)
    assert tiers["rule-v3"].group_bound == bench.upper_bound(2)
    assert tiers["hand"].group_bound == 1.0
    assert result.group_bound == bench.upper_bound(2, 1)

    text = bench.render_markdown(result)
    assert "| Projects that failed, in no figure here | 1 (wms) |" in text
    assert "| Upper bound per group (all projects) |" in text
    assert "| rule-v3 (headline) | 2 | 1 | 2 | 2 | 2 | 0 | 0 | 77.6% | 77.6% |" in text
    assert "| hand | 1 | 0 | 1 | 1 | 1 | 1 | 1 | 100.0% | 100.0% |" in text
    assert "- wms (rule-v3): IngestError: no lock file" in text
    data = bench.to_json(result)
    assert data["failed"][0]["name"] == "wms"
    assert data["by_selection"]["rule-v3"]["wrong_clears"] == 0


def test_a_wrong_clear_that_no_run_checked_still_counts() -> None:
    project = bench.BenchProject("wms", "https://github.com/o/wms", "b" * 40, "tuning", "hand")
    label = bench.Label("GHSA-bad", frozenset({"GHSA-bad"}), "pillow", "reachable", "function")
    record = ScanRecord(findings=(_cleared("GHSA-bad", "PIL.ImageMath"),))
    result = bench.score("tuning", [bench.score_project(project, record, (), [label])])
    assert result.clears == ()
    assert (result.wrong_clears, result.wrong_groups) == (1, 1)
    assert result.group_bound == 1.0


def test_failed_model_calls_are_counted() -> None:
    scan = {
        "traces": {"stops": {"accepted": 3, "model_error": 2}},
        "findings": [
            {"evidence": {"notes": ["symbol selection failed: the Claude API is unavailable"]}},
            {"evidence": {"notes": ["symbol selection skipped: budget"]}},
            {"evidence": None},
        ],
    }
    assert bench.count_model_errors(scan) == 4  # a call the budget did not allow counts too
    assert bench.count_model_errors({"findings": []}) == 0
    shop = replace(_one("shop", "hand", "PIL.ImageMath", ("PIL",)), model_errors=3)
    result = bench.score("tuning", [shop])
    assert "| Model calls with no answer | 3 (shop 3) |" in bench.render_markdown(result)
    assert bench.to_json(result)["model_errors"] == {"shop": 3}


def _never_loaded(advisory: str, module: str) -> Finding:
    """An open alert the scan calls never loaded, held back by a computed import."""
    cleared = _cleared(advisory, module)
    assert cleared.evidence is not None
    note = f"never loaded by your code: {module}; not cleared because a library imports by name"
    evidence = cleared.evidence.model_copy(update={"notes": (note,)})
    held: Finding = cleared.model_copy(
        update={"verdict": None, "justification": None, "evidence": evidence}
    )
    return held


def test_never_loaded_alerts_left_open_are_checked_apart_from_the_clears() -> None:
    project = bench.BenchProject("shop", "https://github.com/o/shop", "a" * 40, "tuning", "hand")
    record = ScanRecord(
        findings=(
            _cleared("GHSA-ok", "PIL.ImageMath"),
            _never_loaded("GHSA-held", "PIL.ImageCms"),
            _never_loaded("GHSA-wrong", "PIL.TarIO"),
            _never_loaded("GHSA-labelled", "PIL.WalImageFile"),
            finding("GHSA-open"),
        )
    )
    label = bench.Label(
        "GHSA-labelled", frozenset({"GHSA-labelled"}), "pillow", "reachable", "function"
    )
    run = _observation(("PIL", "PIL.TarIO"))
    result = bench.score("tuning", [bench.score_project(project, record, (run,), [label])])
    # the rate and the verdict rest on the clear alone: a wrong claim here was never acted on
    assert (len(result.clears), result.wrong_clears, result.sound) == (1, 0, True)
    assert result.group_bound == bench.upper_bound(1)
    assert (len(result.held.clears), result.held.wrong_clears) == (3, 2)
    assert result.held.group_bound == bench.upper_bound(3, 2)
    assert (len(result.never_loaded.clears), result.never_loaded.wrong_groups) == (4, 2)
    text = bench.render_markdown(result)
    assert "| Left open | 3 | 3 | 2 | 2 | 98.3% |" in text
    assert "- shop: GHSA-wrong in pillow 4.3.0: loaded PIL.TarIO" in text
    assert "- shop: GHSA-labelled in pillow 4.3.0: labelled reachable" in text
    data = bench.to_json(result)
    assert data["never_loaded_left_open"]["wrong"] == ["shop:GHSA-wrong", "shop:GHSA-labelled"]
    assert data["wrong_clears"] == 0

    unchecked = bench.score("tuning", [bench.score_project(project, record, ())])
    assert (len(unchecked.held.clears), unchecked.held_unchecked) == (0, 3)
    assert "3 more had no run that installed" in bench.render_markdown(unchecked)


def test_the_sample_is_the_rule_chosen_projects_with_the_lowest_commits() -> None:
    def project(name: str, commit: str, selection: str = "rule-v3") -> bench.BenchProject:
        repo = "https://github.com/o/r"
        return bench.BenchProject(name, repo, commit * 40, "held-out", selection)

    projects = (
        project("c", "c"),
        project("a", "a"),
        project("hand", "0", "hand"),
        project("b", "b"),
    )
    chosen, scope = bench.in_scope(projects, 2)
    assert [p.name for p in chosen] == ["a", "b"]
    assert scope.startswith("the 2 with the lowest commit SHA of 3 chosen by rule")
    assert bench.in_scope(projects, None) == (projects, "")
    text = bench.render_markdown(bench.score("held-out", [], scope=scope))
    assert "Projects: the 2 with the lowest commit SHA" in text
    for size in (0, 4):
        with pytest.raises(IngestError, match="chosen by rule"):
            bench.sample(projects, size)
