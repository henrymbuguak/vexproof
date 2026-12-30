"""The held-out evaluation's draw and target, without the command line."""

from __future__ import annotations

from typing import Any

import pytest

from tests.report_fixtures import finding
from tests.unit.test_bench import _observation
from tests.unit.test_evaluate import _cleared
from vexproof.domain import NEVER_LOADED, Finding, Verdict
from vexproof.errors import IngestError
from vexproof.evaluate import bench, held_out
from vexproof.evaluate.bench import BenchProject, Label, ProjectResult, score, score_project
from vexproof.evaluate.score import load_record


def _claimed(advisory: str, module: str) -> Finding:
    """An open alert that the scan calls never loaded without clearing it."""
    f = _cleared(advisory, module)
    evidence = f.evidence.model_copy(update={"notes": (f"{NEVER_LOADED}: {module}",)})
    claimed: Finding = f.model_copy(update={"verdict": None, "evidence": evidence})
    assert bench.is_held(claimed)
    return claimed


def _scan(prefix: str) -> dict[str, Any]:
    findings = [
        _cleared(f"{prefix}-clear", "PIL.ImageMath"),
        _claimed(f"{prefix}-claim", "PIL.TarIO"),
        *(finding(f"{prefix}-open{i}") for i in range(4)),
        finding(f"{prefix}-hit", verdict=Verdict.AFFECTED),
    ]
    return {"source": prefix, "findings": [f.model_dump(mode="json") for f in findings]}


def _output(**scans: Any) -> dict[str, Any]:
    projects = [BenchProject(n, f"r/{n}", "a" * 40, "held-out", "rule-v4") for n in scans]
    output = held_out.new_output({"role": "held-out", "advisories": "x"}, projects)
    for row in output["projects"]:
        row["scan"] = scans[row["name"]]
    return {**output, "finished": True}


def _findings(*findings: Any) -> dict[str, Any]:
    return {"findings": [f.model_dump(mode="json") for f in findings]}


def test_the_draw_follows_the_seed() -> None:
    output = _output(one=_scan("one"), two=_scan("two"))
    first = held_out.draw(output, "s1")
    assert held_out.draw(output, "s1") == first
    draws = {held_out.draw(output, f"s{i}").listed for i in range(20)}
    assert len(draws) == 20
    # over many seeds every other alert is drawn, and no place in the list belongs to the claims
    assert {a for d in draws for a in d if a not in first.claims} == {
        (p, "pillow", first.listed[0][2], f"{p}-{k}")
        for p in ("one", "two")
        for k in ("open0", "open1", "open2", "open3", "hit")
    }
    assert {place for d in draws for place, a in enumerate(d) if a in first.claims} == set(range(8))


def test_others_come_only_from_projects_with_a_scored_alert() -> None:
    output = _output(one=_scan("one"), none=_findings(finding("quiet")), failed=None)
    assert {a[0] for a in held_out.draw(output, "s").listed} == {"one"}


def test_too_few_others_are_all_used_and_reported() -> None:
    claims = [_claimed(f"c{i}", "PIL.TarIO") for i in range(3)]
    drawn = held_out.draw(_output(one=_findings(*claims, finding("other"))), "s")
    assert drawn.others == 1
    assert drawn.short
    assert len(drawn.listed) == 4


def test_a_label_is_found_by_an_alias() -> None:
    output = _output(one=_findings(_claimed("GHSA-1", "PIL.TarIO")))
    drawn = held_out.draw(output, "s")
    label = Label("PYSEC-1", frozenset({"PYSEC-1", "GHSA-1"}), "pillow", "unknown", "module")
    runs = {"one": [_observation(), _observation(workload="w.py")]}
    result = held_out.score_output(output, drawn, runs, {"one": [label]})
    assert result.listed == 1
    extra = Label("GHSA-9", frozenset({"GHSA-9"}), "pillow", "reachable", "module")
    assert held_out.score_output(output, drawn, runs, {"one": [label, extra]}) == result
    with pytest.raises(IngestError, match="1 listed alerts without"):
        held_out.score_output(output, drawn, runs, {"one": None})


def _result(groups: int, wrong: int) -> ProjectResult:
    """Never-loaded claims in this many groups: one package version for each."""
    findings = []
    for i in range(groups):
        f = _claimed(f"c{i}", "gone" if i < wrong else "quiet")
        package = f.package.model_copy(update={"version": f"{i}.0"})
        findings.append(f.model_copy(update={"package": package}))
    project = BenchProject("one", "r", "a" * 40, "held-out", "rule-v4")
    return score_project(project, load_record(_findings(*findings)), [_observation(("gone",))])


@pytest.mark.parametrize(
    ("groups", "wrong", "met"),
    [(28, 0, False), (29, 0, True), (45, 1, False), (46, 1, True), (60, 2, False), (61, 2, True)],
)
def test_the_target_is_the_table_of_adr_0030(groups: int, wrong: int, met: bool) -> None:
    target = held_out.target(score("held-out", [_result(groups, wrong)]))
    assert (target.claim_groups, target.wrong_claim_groups) == (groups, wrong)
    assert target.met is met
    assert ("NOT met" in target.text) is not met


def test_an_output_of_another_format_is_refused() -> None:
    with pytest.raises(IngestError, match="unknown output format"):
        held_out.load_output(held_out.to_bytes({"format": 99}))


def test_a_second_attempt_must_be_the_same_run() -> None:
    first = held_out.to_bytes({**_output(one=None), "finished": False})
    other = _output(two=None)
    with pytest.raises(IngestError, match="covers other projects"):
        held_out.second_attempt(first, other, (), "x")
    with pytest.raises(IngestError, match="another role"):
        held_out.second_attempt(first, {**_output(one=None), "role": "tuning"}, (), "x")


def test_projects_picked_by_hand_are_not_judged() -> None:
    project = BenchProject("one", "r", "a" * 40, "tuning", "hand")
    by_hand = score_project(project, load_record(_findings(finding("x"))), [_observation()])
    target = held_out.target(score("tuning", [by_hand]))
    assert not target.met
    assert "not judged" in target.text
