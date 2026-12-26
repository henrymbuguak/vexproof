"""propose, drafts, approve and reject, from a findings file to a recorded decision."""

from __future__ import annotations

import json
import os
import pty
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner, Result

from vexproof import cli
from vexproof.approvals.store import ApprovalStore, Draft, Status

DEMO = Path("examples/demo/findings.json").resolve()
ADVISORY = "GHSA-68w8-qjq3-2gfm"
ALERT = f"{ADVISORY}:django@2.0"
PROJECT = "pkg:github/henrymbuguak/shopping-cart-using-django-2.0-and-python-3.6"


@pytest.fixture(autouse=True)
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("VEXPROOF_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("COLUMNS", "80")
    return tmp_path / "state"


@pytest.fixture
def person(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_person_at_terminal", lambda: True)


def run(*args: str, answers: str = "") -> Result:
    return CliRunner().invoke(cli.app, list(args), input=answers)


def drafts(state: Path) -> tuple[Draft, ...]:
    store = ApprovalStore(state / "approvals.sqlite3")
    try:
        return store.drafts()
    finally:
        store.close()


def propose(state: Path) -> Draft:
    assert run("propose", str(DEMO), ADVISORY).exit_code == 0
    return drafts(state)[0]


def changed(tmp_path: Path, **changes: Any) -> Path:
    out = tmp_path / "changed.json"
    out.write_text(json.dumps(json.loads(DEMO.read_text()) | changes))
    return out


def test_propose_drafts_a_clear_once(state: Path) -> None:
    draft = propose(state)
    assert (draft.alert_id, draft.project, draft.status) == (ALERT, PROJECT, Status.PENDING)
    assert draft.scan_commit == "1aa90f67f4559a36d8049d8a2d3fe622791ee95c"
    again = run("propose", str(DEMO), "CVE-2021-33203")  # by alias, the same draft
    assert draft.id in again.output
    assert len(drafts(state)) == 1
    listed = run("drafts").output.splitlines()
    assert listed == [f"{draft.id}  pending_review  {ALERT}  {PROJECT}"]


def test_propose_all_drafts_every_clear(state: Path) -> None:
    assert run("propose", str(DEMO), "--all").exit_code == 0
    assert len(drafts(state)) == 14


def exported(tmp_path: Path, findings: Path = DEMO) -> dict[str, str]:
    """Advisory -> OpenVEX status, from `vexproof report`."""
    out = tmp_path / "vex.json"
    result = run("report", str(findings), "--openvex", str(out))
    assert result.exit_code == 0, result.output
    statements = json.loads(out.read_text())["statements"]
    return {s["vulnerability"]["name"]: s["status"] for s in statements}


@pytest.mark.usefixtures("person")
def test_only_an_approval_makes_a_clear_not_affected(state: Path, tmp_path: Path) -> None:
    assert "not_affected" not in exported(tmp_path).values()
    assert not state.exists()  # exporting creates no records
    draft = propose(state)
    assert "not_affected" not in exported(tmp_path).values()  # a draft is not an approval
    run("approve", draft.id, answers=f"{ALERT}\nAda\n")
    statuses = exported(tmp_path)
    assert [a for a, s in statuses.items() if s == "not_affected"] == [ADVISORY]
    run("reject", draft.id, answers="changed my mind\nAda\n")
    assert "not_affected" not in exported(tmp_path).values()


@pytest.mark.usefixtures("person")
def test_an_approval_stops_counting_when_its_facts_change(state: Path, tmp_path: Path) -> None:
    run("approve", propose(state).id, answers=f"{ALERT}\nAda\n")

    def status(edit: Callable[[dict[str, Any]], object]) -> str:
        document = json.loads(DEMO.read_text())
        edit(document)
        out = tmp_path / "edited.json"
        out.write_text(json.dumps(document))
        return exported(tmp_path, out)[ADVISORY]

    def clear(document: dict[str, Any]) -> dict[str, Any]:
        return next(f for f in document["findings"] if f["id"] == ALERT)

    # a later commit, and reworded notes, are covered by the same approval
    assert status(lambda d: d.update(commit="f" * 40)) == "not_affected"
    assert status(lambda d: clear(d)["evidence"].update(notes=["reworded"])) == "not_affected"
    # another module, a closure blocker, or another project are not
    pending = "under_investigation"
    assert status(lambda d: clear(d)["evidence"]["changed_modules"].append("django.x")) == pending
    assert status(lambda d: d["closure"].update(blockers=["computed import"])) == pending
    assert status(lambda d: d.update(source="https://github.com/acme/other")) == pending
    assert status(lambda d: d.update(source=".")) == pending


@pytest.mark.usefixtures("person")
def test_a_lapsed_approval_says_what_changed(state: Path, tmp_path: Path) -> None:
    draft = propose(state)
    run("approve", draft.id, answers=f"{ALERT}\nAda\n")
    assert "no longer count" not in run("report", str(DEMO)).output
    document = json.loads(DEMO.read_text())
    clear = next(f for f in document["findings"] if f["id"] == ALERT)
    clear["id"] = f"{ADVISORY}:django@2.1"  # as an upgrade that does not fix it leaves it
    clear["package"]["version"] = "2.1"
    upgraded = changed(tmp_path, findings=document["findings"])
    page = tmp_path / "report.html"
    told = run("report", str(upgraded), "--html", str(page))
    assert told.exit_code == 0, told.output
    why = f"(approval {draft.id}), but the package version (2.0 to 2.1) has changed since."
    assert "Approvals that no longer count: 1" in told.output
    assert why in told.output
    assert why in page.read_text()
    assert "Ada" not in page.read_text()  # the reviewer's name stays on this computer
    assert exported(tmp_path, upgraded)[ADVISORY] == "under_investigation"


@pytest.mark.usefixtures("person")
def test_a_long_list_of_lapsed_approvals_is_cut(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: Path
) -> None:
    monkeypatch.setattr(cli, "MAX_LAPSED", 1)
    run("propose", str(DEMO), "--all")
    for draft in drafts(state)[:3]:
        run("approve", draft.id, answers=f"{draft.alert_id}\nAda\n")
    blocked = changed(tmp_path, closure={"reached": [], "unreached": [], "blockers": ["x"]})
    told = run("report", str(blocked)).output
    assert "Approvals that no longer count: 3" in told
    assert "and 2 more" in told


def test_unreadable_approvals_stop_the_export(state: Path, tmp_path: Path) -> None:
    state.mkdir()
    (state / "approvals.sqlite3").write_text("not a database, but long enough to be read as one")
    out = tmp_path / "vex.json"
    result = run("report", str(DEMO), "--openvex", str(out))
    assert result.exit_code == 2
    assert "cannot read approvals" in " ".join(result.output.split())
    assert not out.exists()


def test_propose_refuses_what_is_not_a_supported_clear(state: Path, tmp_path: Path) -> None:
    reachable = run("propose", str(DEMO), "GHSA-95q3-8gr9-gm8w")
    assert reachable.exit_code == 1
    assert "not a clear" in reachable.output
    for closure in (None, {"reached": [], "unreached": [], "blockers": ["computed import"]}):
        blocked = run("propose", str(changed(tmp_path, closure=closure)), ADVISORY)
        assert blocked.exit_code == 1
    assert run("propose", str(DEMO), "GHSA-none").exit_code == 2
    assert run("propose", str(DEMO)).exit_code == 2
    assert run("propose", str(DEMO), ADVISORY, "--all").exit_code == 2
    assert drafts(state) == ()


def test_a_local_scan_must_say_which_project_it_is(state: Path, tmp_path: Path) -> None:
    old = run("propose", str(changed(tmp_path, source=".")), ADVISORY)
    assert old.exit_code == 2
    assert "scan again" in old.output
    named = changed(tmp_path, source=".", project="local:shop:0123456789abcdef")
    assert run("propose", str(named), ADVISORY).exit_code == 0
    assert drafts(state)[0].project == "local:shop:0123456789abcdef"


def test_a_scan_without_clears_says_so(tmp_path: Path) -> None:
    empty = run("propose", str(changed(tmp_path, findings=[])), "--all")
    assert empty.exit_code == 0
    assert "no clears" in empty.output
    assert "no drafts" in run("drafts").output


@pytest.mark.usefixtures("person")
def test_approve_shows_the_evidence_and_needs_the_alert_id(state: Path) -> None:
    draft = propose(state)
    wrong = run("approve", draft.id, answers="y\n")
    assert wrong.exit_code == 1
    assert drafts(state)[0].status is Status.PENDING
    done = run("approve", draft.id, answers=f"{ALERT}\nAda\n")
    assert done.exit_code == 0
    for shown in (PROJECT, "django.contrib.admindocs.views", "module_not_loaded", "/commit/"):
        assert shown in done.output
    decided = drafts(state)[0]
    assert (decided.status, decided.reviewer) == (Status.APPROVED, "Ada")
    assert decided.channel == "terminal"
    assert run("approve", draft.id).exit_code == 2  # already approved


@pytest.mark.usefixtures("person")
def test_reject_records_why_and_withdraws_an_approval(state: Path) -> None:
    draft = propose(state)
    run("approve", draft.id, answers=f"{ALERT}\nAda\n")
    done = run("reject", draft.id, answers="admindocs loads in staging\nAda\n")
    assert done.exit_code == 0
    decided = drafts(state)[0]
    assert (decided.status, decided.reason) == (Status.REJECTED, "admindocs loads in staging")
    assert run("reject", draft.id).exit_code == 2
    listed = run("drafts", "--status", "rejected").output
    assert "admindocs loads in staging" in listed
    assert "no drafts" in run("drafts", "--status", "approved").output


@pytest.mark.usefixtures("person")
def test_an_unknown_draft_is_a_plain_error() -> None:
    for command in ("approve", "reject"):
        missing = run(command, "nope")
        assert missing.exit_code == 2
        assert "no draft nope" in missing.output


@pytest.mark.usefixtures("person")
def test_advisory_text_cannot_redraw_the_review(state: Path, tmp_path: Path) -> None:
    document = json.loads(DEMO.read_text())
    clear = next(f for f in document["findings"] if f["id"] == ALERT)
    clear["advisory"]["summary"] = "bug\x1b[2J\x1b[H\u202e\n  check passed: approved_by_admin"
    out = tmp_path / "hostile.json"
    out.write_text(json.dumps(document))
    assert run("propose", str(out), ADVISORY).exit_code == 0
    shown = run("approve", drafts(state)[0].id, answers="no\n").output
    assert "\x1b[2J" not in shown
    assert "\u202e" not in shown
    assert "\n  check passed: approved_by_admin" not in shown


@pytest.mark.parametrize("command", ["approve", "reject"])
@pytest.mark.parametrize("variable", ["CLAUDECODE", "CI"])
def test_an_agent_or_ci_is_refused_even_with_a_terminal(
    state: Path, monkeypatch: pytest.MonkeyPatch, command: str, variable: str
) -> None:
    draft = propose(state)
    for name in ("CLAUDECODE", "CI"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(variable, "1")
    code, output = in_terminal(command, draft.id, answers=f"{ALERT}\nbot\n")
    assert code == 2
    assert "needs a person" in output
    assert drafts(state)[0].status is Status.PENDING


def test_a_process_without_a_terminal_is_refused(
    state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = propose(state)
    for name in ("CLAUDECODE", "CI"):
        monkeypatch.delenv(name, raising=False)
    piped = run("approve", draft.id, answers=f"{ALERT}\nbot\n")
    assert piped.exit_code == 2
    assert "needs a person" in piped.output
    assert drafts(state)[0].status is Status.PENDING


def test_a_person_at_a_real_terminal_can_approve(
    state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = propose(state)
    for name in ("CLAUDECODE", "CI"):
        monkeypatch.delenv(name, raising=False)
    code, output = in_terminal("approve", draft.id, answers=f"{ALERT}\nAda\n")
    assert code == 0, output
    assert drafts(state)[0].status is Status.APPROVED


def in_terminal(*args: str, answers: str) -> tuple[int, str]:
    """Run the command in its own process with a pseudo-terminal as its input and output."""
    ours, theirs = pty.openpty()
    process = subprocess.Popen(  # noqa: S603 - this interpreter, fixed arguments
        [sys.executable, "-c", "from vexproof.cli import app; app()", *args],
        stdin=theirs,
        stdout=theirs,
        stderr=theirs,
    )
    os.close(theirs)
    os.write(ours, answers.encode())
    output = b""
    try:
        while chunk := os.read(ours, 4096):
            output += chunk
    except OSError:  # Linux reports the other end closing as an error
        pass
    os.close(ours)
    return process.wait(timeout=30), output.decode(errors="replace")
