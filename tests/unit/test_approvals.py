"""What an approval covers (the hash) and how drafts are kept and decided."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from vexproof.approvals.facts import DecidingFacts, deciding_facts
from vexproof.approvals.store import ApprovalStore, Status
from vexproof.config import Settings
from vexproof.domain import (
    Advisory,
    Candidate,
    Evidence,
    Finding,
    FixCommit,
    Level,
    Package,
    Verdict,
)
from vexproof.errors import ApprovalError

WHEN = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)
PROJECT = "pkg:github/acme/shop"
ALERT = "GHSA-x:pillow@4.3.0"
FIX = FixCommit(owner="python-pillow", repo="Pillow", sha="756fff3")
GD = Candidate(
    qualname="PIL.GdImageFile.open", module="PIL.GdImageFile", file="f.py", changed_lines=2
)


def _evidence(**changes: Any) -> Evidence:
    values: dict[str, Any] = {
        "level": Level.L1_SYMBOL,
        "candidates": (GD,),
        "changed_modules": ("PIL.ImageMath",),
        "checks_passed": ("module_not_loaded",),
        "vulnerable_symbols": (GD.qualname,),
        "symbol_model": "fake / symbol_pick.v1",
        "notes": ("never loaded by your code",),
    }
    return Evidence(**(values | changes))


def _finding(evidence: Evidence | None = None, **changes: Any) -> Finding:
    values: dict[str, Any] = {
        "id": ALERT,
        "package": Package(name="Pillow", version="4.3.0"),
        "advisory": Advisory(id="GHSA-x", summary="a bug", fix_commits=(FIX,)),
        "verdict": Verdict.NOT_AFFECTED,
        "justification": "vulnerable_code_not_in_execute_path",
        "evidence": evidence or _evidence(),
    }
    return Finding(**(values | changes))


PACKAGE_CLEAR = _finding(
    Evidence(level=Level.L0_NOT_IMPORTED, checks_passed=("not_in_import_closure",))
)


def _facts(finding: Finding) -> DecidingFacts:
    facts = deciding_facts(finding, ())
    assert facts is not None
    return facts


CLEAR = _finding()
BASE = _facts(CLEAR)


def test_a_module_clear_is_decided_by_every_changed_module() -> None:
    assert BASE.kind == "module"
    assert BASE.modules == ("PIL.GdImageFile", "PIL.ImageMath")
    assert BASE.fix_commits == (FIX.url,)
    assert BASE.package == "pillow"


def test_the_hash_is_stable() -> None:
    # stored approvals depend on this value: if it moves, HASH_VERSION must change with it
    assert BASE.digest == "v1:b57e9ab015ef6eb846fccf40c3916cf5225a93de95bbf40c0558476c2acf05b9"


@pytest.mark.parametrize(
    "finding",
    [
        _finding(_evidence(notes=("reworded",), symbol_quote="another quote")),
        _finding(_evidence(vulnerable_symbols=("PIL.ImageMath",), symbol_model="another model")),
        _finding(_evidence(checks_passed=("quote_found_in_advisory", "module_not_loaded"))),
        _finding(_evidence(candidates=(GD.model_copy(update={"diff": "@@", "changed_lines": 9}),))),
        _finding(advisory=Advisory(id="GHSA-x", summary="reworded", fix_commits=(FIX, FIX))),
        _finding(package=Package(name="pillow", version="4.3.0", direct=True, found="resolved")),
        # version drift never decides a clear (ADR 0020)
        _finding(
            _evidence(
                candidates=(GD, GD.model_copy(update={"module": "PIL.New", "mapped_from": "old"}))
            )
        ),
    ],
    ids=["notes", "pick", "model-checks", "diff", "advisory-prose", "found-how", "drift"],
)
def test_what_does_not_decide_a_clear_does_not_void_it(finding: Finding) -> None:
    assert _facts(finding).digest == BASE.digest


@pytest.mark.parametrize(
    "finding",
    [
        _finding(package=Package(name="pillow", version="4.3.1")),
        _finding(package=Package(name="pillow-simd", version="4.3.0")),
        _finding(advisory=Advisory(id="GHSA-y", fix_commits=(FIX,))),
        _finding(advisory=Advisory(id="GHSA-x")),
        _finding(_evidence(changed_modules=("PIL.ImageMath", "PIL.Image"))),
        _finding(_evidence(changed_modules=())),
        PACKAGE_CLEAR,
    ],
    ids=["version", "package", "advisory", "fix-commit", "module-added", "module-gone", "level"],
)
def test_any_deciding_fact_changes_the_hash(finding: Finding) -> None:
    assert _facts(finding).digest != BASE.digest


def test_a_package_clear_has_its_own_facts() -> None:
    facts = _facts(PACKAGE_CLEAR)
    assert (facts.kind, facts.modules, facts.fix_commits) == ("package", (), ())
    assert facts.reasons == ("not_in_import_closure",)
    tests_only = PACKAGE_CLEAR.model_copy(
        update={
            "evidence": Evidence(
                level=Level.L0_NOT_IMPORTED,
                checks_passed=("not_in_production_import_closure", "imported_only_by_tests"),
            )
        }
    )
    assert _facts(tests_only).digest != facts.digest
    # the module closure's blockers say nothing about a package clear
    assert deciding_facts(PACKAGE_CLEAR, ("computed import",)) == facts


@pytest.mark.parametrize(
    "finding",
    [
        _finding(verdict=None),
        _finding(verdict=Verdict.AFFECTED),
        _finding().model_copy(update={"evidence": None}),
        _finding(_evidence(checks_passed=())),
        _finding(_evidence(candidates=(), changed_modules=())),
        _finding(_evidence(vulnerable_symbols=())),
        _finding(_evidence(native_changes=("decode.c",))),
        _finding(Evidence(level=Level.L3_NONE, checks_passed=("module_not_loaded",))),
        _finding(Evidence(level=Level.L0_NOT_IMPORTED)),
    ],
    ids=[
        "open",
        "affected",
        "no-evidence",
        "unchecked",
        "no-modules",
        "none-match",
        "native-code",
        "no-source",
        "unchecked-package",
    ],
)
def test_a_record_that_does_not_support_a_clear_has_no_facts(finding: Finding) -> None:
    assert deciding_facts(finding, ()) is None


def test_a_closure_blocker_leaves_nothing_to_approve() -> None:
    assert deciding_facts(_finding(), ("computed import in x.py",)) is None


def test_every_clear_in_the_demo_can_be_approved() -> None:
    document = json.loads(Path("examples/demo/findings.json").read_text(encoding="utf-8"))
    findings = [Finding.model_validate(f) for f in document["findings"]]
    clears = [f for f in findings if f.verdict is Verdict.NOT_AFFECTED]
    facts = [deciding_facts(f, document["closure"]["blockers"]) for f in clears]
    assert len(clears) == 14
    assert None not in facts
    assert len({f.digest for f in facts if f}) == 14


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ApprovalStore]:
    opened = ApprovalStore(tmp_path / "state" / "approvals.sqlite3", clock=lambda: WHEN)
    yield opened
    opened.close()


def approved(store: ApprovalStore, project: str, finding: Finding, blockers: Any) -> bool:
    found = store.review(project, finding, blockers)
    return found is not None and found.status is Status.APPROVED


def test_a_proposal_is_pending_and_approves_nothing(store: ApprovalStore) -> None:
    draft = store.propose(PROJECT, CLEAR, (), "1aa90f6")
    assert (draft.status, draft.digest, draft.facts) == (Status.PENDING, BASE.digest, BASE)
    assert (draft.alert_id, draft.finding) == (ALERT, CLEAR)
    assert (draft.proposed_at, draft.scan_commit) == (WHEN, "1aa90f6")
    assert draft.reviewer is None
    assert not approved(store, PROJECT, CLEAR, ())
    assert store.propose(PROJECT, CLEAR, (), "another") == draft  # proposing again adds nothing


def test_an_approval_covers_one_project_alert_and_set_of_facts(store: ApprovalStore) -> None:
    draft = store.propose(PROJECT, CLEAR, ())
    decided = store.approve(draft.id, reviewer=" Ada ", channel="terminal")
    assert (decided.status, decided.reviewer) == (Status.APPROVED, "Ada")
    assert (decided.channel, decided.decided_at) == ("terminal", WHEN)
    assert approved(store, PROJECT, CLEAR, ())
    assert store.propose(PROJECT, CLEAR, ()) == decided
    assert not approved(store, "pkg:github/acme/other", CLEAR, ())
    assert not approved(store, PROJECT, CLEAR.model_copy(update={"id": "GHSA-y"}), ())
    assert not approved(store, PROJECT, _finding(_evidence(changed_modules=("PIL",))), ())
    assert not approved(store, PROJECT, CLEAR, ("computed import",))


def test_rejecting_withdraws_an_approval_and_is_final(store: ApprovalStore) -> None:
    draft = store.propose(PROJECT, CLEAR, ())
    store.approve(draft.id, reviewer="Ada", channel="web")
    rejected = store.reject(draft.id, reviewer="Ada", channel="web", reason=" loads at start ")
    assert (rejected.status, rejected.reason) == (Status.REJECTED, "loads at start")
    assert not approved(store, PROJECT, CLEAR, ())
    with pytest.raises(ApprovalError, match="already rejected"):
        store.approve(draft.id, reviewer="Ada", channel="web")
    again = store.propose(PROJECT, CLEAR, ())
    assert again.id != draft.id
    assert again.status is Status.PENDING
    assert store.drafts(PROJECT, Status.REJECTED) == (rejected,)
    assert len(store.drafts()) == 2
    assert store.drafts("pkg:github/acme/other") == ()


def test_a_decision_needs_a_name_a_reason_and_a_pending_draft(store: ApprovalStore) -> None:
    draft = store.propose(PROJECT, CLEAR, ())
    with pytest.raises(ApprovalError, match="reviewer"):
        store.approve(draft.id, reviewer=" ", channel="terminal")
    with pytest.raises(ApprovalError, match="reason"):
        store.reject(draft.id, reviewer="Ada", channel="terminal", reason=" ")
    with pytest.raises(ApprovalError, match="no draft nope"):
        store.approve("nope", reviewer="Ada", channel="terminal")
    assert store.get(draft.id) == draft
    store.approve(draft.id, reviewer="Ada", channel="terminal")
    with pytest.raises(ApprovalError, match="already approved"):
        store.approve(draft.id, reviewer="Bob", channel="terminal")
    assert store.get(draft.id).reviewer == "Ada"


def test_two_stores_on_one_file_share_drafts_and_decisions(tmp_path: Path) -> None:
    # the command line, the web app and the MCP server are separate processes
    path = tmp_path / "approvals.sqlite3"
    stores = [ApprovalStore(path) for _ in range(4)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        drafts = list(pool.map(lambda s: s.propose(PROJECT, CLEAR, ()), stores))
    assert len({d.id for d in drafts}) == 1
    stores[0].approve(drafts[0].id, reviewer="Ada", channel="terminal")
    assert approved(stores[1], PROJECT, CLEAR, ())
    for opened in stores:
        opened.close()


def test_a_file_from_a_newer_version_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "approvals.sqlite3"
    ApprovalStore(path).close()
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = 99")
    conn.close()
    with pytest.raises(ApprovalError, match="newer vexproof"):
        ApprovalStore(path)


def test_approvals_are_kept_apart_from_the_cache() -> None:
    settings = Settings(_env_file=None)
    assert settings.approvals_path.parent == settings.state_dir
    assert settings.cache_dir not in settings.approvals_path.parents


def test_only_a_supported_clear_can_be_proposed(store: ApprovalStore) -> None:
    for finding, blockers in ((_finding(verdict=None), ()), (CLEAR, ("computed import",))):
        with pytest.raises(ApprovalError, match="not a clear"):
            store.propose(PROJECT, finding, blockers)
    assert store.drafts() == ()


def test_a_review_stands_at_the_live_draft_or_the_last_rejection(store: ApprovalStore) -> None:
    assert store.review(PROJECT, CLEAR, ()) is None
    first = store.propose(PROJECT, CLEAR, ())
    assert store.review(PROJECT, CLEAR, ()) == first
    rejected = store.reject(first.id, reviewer="Ada", channel="web", reason="no")
    assert store.review(PROJECT, CLEAR, ()) == rejected
    second = store.propose(PROJECT, CLEAR, ())
    assert store.review(PROJECT, CLEAR, ()) == second
    # a rejection covers the facts it was made on, like an approval
    assert store.review(PROJECT, _finding(_evidence(changed_modules=("PIL",))), ()) is None
