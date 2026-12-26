"""Why an approval no longer counts, and when to say nothing."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tests.unit.test_approvals import CLEAR, PACKAGE_CLEAR, PROJECT, _evidence, _finding
from vexproof.approvals import facts
from vexproof.approvals.lapsed import lapsed
from vexproof.approvals.store import ApprovalStore
from vexproof.domain import Advisory, Finding, Package, Verdict

START = datetime(2026, 12, 25, 9, 0, tzinfo=UTC)
UPGRADED = _finding(id="GHSA-x:pillow@4.4.0", package=Package(name="Pillow", version="4.4.0"))
OTHER_MODULES = _finding(_evidence(changed_modules=("PIL.Other",)))


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ApprovalStore]:
    days = iter(START + timedelta(days=n) for n in range(100))
    opened = ApprovalStore(tmp_path / "approvals.sqlite3", clock=lambda: next(days))
    yield opened
    opened.close()


def approve(store: ApprovalStore, finding: Finding) -> str:
    draft = store.propose(PROJECT, finding, ())
    return store.approve(draft.id, reviewer="Ada", channel="terminal").id


def reject(store: ApprovalStore, finding: Finding) -> None:
    draft = store.propose(PROJECT, finding, ())
    store.reject(draft.id, reviewer="Ada", channel="terminal", reason="wrong")


def why(store: ApprovalStore, *findings: Finding, blockers: tuple[str, ...] = ()) -> dict[str, str]:
    return lapsed(store.drafts(PROJECT), findings, blockers)


def test_an_upgrade_is_matched_although_the_alert_id_changed(store: ApprovalStore) -> None:
    approval = approve(store, CLEAR)
    assert why(store, UPGRADED) == {
        UPGRADED.id: f"A person approved this clear on 2026-12-26 (approval {approval}), but the "
        "package version (4.3.0 to 4.4.0) has changed since. It needs a new review."
    }


@pytest.mark.parametrize(
    ("finding", "said"),
    [
        (OTHER_MODULES, "but the modules the fix changes have changed since"),
        (
            _finding(advisory=Advisory(id="GHSA-x", summary="a bug")),
            "but the advisory's fix commits have changed since",
        ),
        (
            PACKAGE_CLEAR,
            "but the advisory's fix commits, the modules the fix changes and the check it passed "
            "have changed since",
        ),
    ],
)
def test_each_change_is_named(store: ApprovalStore, finding: Finding, said: str) -> None:
    approve(store, CLEAR)
    assert said in why(store, finding)[finding.id]


def test_a_clear_that_is_gone_is_not_offered_for_review(store: ApprovalStore) -> None:
    approve(store, CLEAR)
    for finding, blockers in (
        (_finding(verdict=None), ()),
        (_finding(verdict=Verdict.AFFECTED), ()),
        (CLEAR, ("computed import",)),
    ):
        said = why(store, finding, blockers=blockers)[finding.id]
        assert "the evidence no longer supports it" in said
        assert "new review" not in said


def test_nothing_is_said_while_an_approval_counts(store: ApprovalStore) -> None:
    assert why(store, CLEAR) == {}
    approve(store, CLEAR)
    assert why(store, CLEAR) == {}
    # both versions are installed, and the approval of one still counts
    assert why(store, CLEAR, UPGRADED) == {}
    approve(store, UPGRADED)
    assert why(store, UPGRADED) == {}


def test_only_the_last_decision_is_told(store: ApprovalStore) -> None:
    approve(store, CLEAR)
    second = approve(store, OTHER_MODULES)
    assert second in why(store, UPGRADED)[UPGRADED.id]
    store.reject(second, reviewer="Ada", channel="web", reason="wrong")  # withdrawn
    assert why(store, UPGRADED) == {}


def test_a_rejection_of_the_facts_as_they_are_settles_it(store: ApprovalStore) -> None:
    approve(store, CLEAR)
    reject(store, UPGRADED)
    assert why(store, UPGRADED) == {}


def test_other_alerts_and_scans_without_evidence_are_left_alone(store: ApprovalStore) -> None:
    approve(store, CLEAR)
    other = _finding(id="GHSA-y:pillow@4.3.0", advisory=Advisory(id="GHSA-y"))
    unread = CLEAR.model_copy(update={"evidence": None, "verdict": None})
    assert why(store, other, unread) == {}


def test_a_pending_draft_does_not_hide_the_lapse(store: ApprovalStore) -> None:
    approve(store, CLEAR)
    store.propose(PROJECT, UPGRADED, ())
    assert UPGRADED.id in why(store, UPGRADED)


def test_a_new_hash_version_says_so(store: ApprovalStore, monkeypatch: pytest.MonkeyPatch) -> None:
    approve(store, CLEAR)
    monkeypatch.setattr(facts, "HASH_VERSION", "v2")
    assert "but what vexproof checks has changed since" in why(store, CLEAR)[CLEAR.id]
