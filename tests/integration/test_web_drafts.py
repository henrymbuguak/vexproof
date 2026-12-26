"""Reviewing clears in the browser: the pages, the decisions, and everything that is refused."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from html import unescape
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.report_fixtures import HOSTILE
from vexproof.approvals.store import Draft, Status, open_store
from vexproof.config import Settings
from vexproof.domain import Finding
from vexproof.jobs import Job
from vexproof.web.app import WebConfig, create_app
from vexproof.web.guard import FORM_LIFETIME_S, FormTokens

DEMO: dict[str, Any] = json.loads(Path("examples/demo/findings.json").read_text())
CLEAR = next(f for f in DEMO["findings"] if f["verdict"] == "not_affected")
ADVISORY = CLEAR["advisory"]["id"]
ALERT = CLEAR["id"]
PROJECT = "pkg:github/acme/shop"
LOCAL = "http://127.0.0.1:8000"
OWN_PAGE = {"sec-fetch-site": "same-origin"}


def _settings(tmp_path: Path) -> Settings:
    return Settings.model_validate({"VEXPROOF_CACHE_DIR": tmp_path / "cache", "MODEL_API_KEY": ""})


def _app(settings: Settings, document: dict[str, Any] | None = None) -> TestClient:
    def run(job: Job, progress: Callable[[str], None]) -> dict[str, Any]:
        return document or DEMO | {"source": job.target}

    config = WebConfig(demo_findings=Path("examples/demo/findings.json"))
    return TestClient(create_app(settings, run, config), base_url=LOCAL)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return _settings(tmp_path)


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with _app(settings) as opened:
        yield opened


@pytest.fixture
def draft(settings: Settings) -> Draft:
    return propose(settings, CLEAR)


def propose(settings: Settings, finding: dict[str, Any]) -> Draft:
    with open_store(settings.approvals_path) as store:
        return store.propose(PROJECT, Finding.model_validate(finding), (), "abc1234")


def stored(settings: Settings, draft_id: str) -> Draft:
    with open_store(settings.approvals_path) as store:
        return store.get(draft_id)


def token(client: TestClient, draft_id: str, action: str) -> str:
    html = client.get(f"/drafts/{draft_id}").text
    form = html.split(f'action="/drafts/{draft_id}/{action}"', 1)[1]
    found = re.search(r'name="token" value="([^"]+)"', form)
    assert found is not None
    return found[1]


def decide(
    client: TestClient, draft_id: str, action: str, headers: dict[str, str] = OWN_PAGE, **form: str
) -> Any:
    data = {"token": token(client, draft_id, action), "reviewer": "Ada", "alert": ALERT} | form
    return client.post(
        f"/drafts/{draft_id}/{action}", data=data, headers=headers, follow_redirects=False
    )


def scan(client: TestClient) -> str:
    form = {"repo": "https://github.com/acme/shop", "commit": "abc1234", "criticality": "high"}
    started = client.post("/scans", data=form, follow_redirects=False)
    job = started.headers["location"].rsplit("/", 1)[-1]
    for _ in range(500):
        if client.get(f"/scans/{job}/status").json()["state"] == "done":
            return str(job)
    raise AssertionError("scan did not finish")


def test_from_a_scan_to_an_approved_export_and_back(client: TestClient, settings: Settings) -> None:
    job = scan(client)
    alert = f"/scans/{job}/alerts/{ADVISORY}--django"

    def exported() -> str:
        document = client.get(f"/scans/{job}/download/openvex.json").json()
        found = [s for s in document["statements"] if s["vulnerability"]["name"] == ADVISORY]
        return str(found[0]["status"])

    assert "Review this clear</button>" in client.get(alert).text
    proposed = client.post(f"{alert}/propose", headers=OWN_PAGE, follow_redirects=False)
    assert proposed.status_code == 303
    draft_id = proposed.headers["location"].rsplit("/", 1)[-1]
    review = client.get(f"/drafts/{draft_id}")
    for shown in (ADVISORY, PROJECT, "django.contrib.admindocs.views", "module not loaded"):
        assert shown in review.text
    for shown in ("the package itself is imported by production code",):
        assert shown in review.text
    assert f'href="/drafts/{draft_id}">Review this clear' in client.get(alert).text
    assert exported() == "under_investigation"

    done = decide(client, draft_id, "approve")
    assert (done.status_code, done.headers["location"]) == (303, f"/drafts/{draft_id}")
    decided = stored(settings, draft_id)
    assert (decided.status, decided.reviewer, decided.channel) == (Status.APPROVED, "Ada", "web")
    page = client.get(f"/drafts/{draft_id}").text
    assert "Approved by <strong>Ada</strong>" in page
    assert "in the web app" in page
    assert exported() == "not_affected"

    withdrawn = decide(client, draft_id, "reject", reason="admindocs is on in staging")
    assert withdrawn.status_code == 303
    assert exported() == "under_investigation"
    assert "Rejected by a person" in client.get(alert).text
    assert "Review this clear again</button>" in client.get(alert).text
    page = client.get(f"/drafts/{draft_id}").text
    assert "admindocs is on in staging" in page
    assert "<form" not in page  # a rejection is final


def test_the_list_shows_what_waits_and_what_was_decided(
    client: TestClient, settings: Settings
) -> None:
    empty = client.get("/drafts").text
    assert "Nothing is waiting" in empty
    assert not settings.approvals_path.exists()  # looking creates nothing
    assert client.get("/drafts/abc").status_code == 404
    first = propose(settings, CLEAR)
    other = next(f for f in DEMO["findings"] if f["verdict"] == "not_affected" and f != CLEAR)
    second = propose(settings, other)
    decide(client, first.id, "reject", reason="not convinced")
    waiting, decided = client.get("/drafts").text.split('id="decided-title"')
    assert f"/drafts/{second.id}" in waiting
    assert f"/drafts/{first.id}" in decided
    assert "Decided by Ada: not convinced" in decided
    assert client.get("/drafts/abc").status_code == 404


@pytest.mark.parametrize("action", ["approve", "reject"])
@pytest.mark.parametrize(
    "headers",
    [{}, {"sec-fetch-site": "none"}, {"sec-fetch-site": "cross-site"}, {"origin": LOCAL}],
    ids=["curl", "typed", "other-site", "origin-only"],
)
def test_a_request_from_outside_the_app_is_refused(
    client: TestClient, settings: Settings, draft: Draft, action: str, headers: dict[str, str]
) -> None:
    refused = decide(client, draft.id, action, headers, reason="x")  # even with a valid token
    assert refused.status_code == 403
    assert "did not come from this app" in refused.text
    assert stored(settings, draft.id).status is Status.PENDING


def test_a_form_needs_its_own_token(client: TestClient, settings: Settings, draft: Draft) -> None:
    other = next(f for f in DEMO["findings"] if f["verdict"] == "not_affected" and f != CLEAR)
    borrowed = token(client, propose(settings, other).id, "approve")
    issued, _, signature = token(client, draft.id, "approve").partition(".")
    later = f"{int(issued) + 1}.{signature}"
    wrong = ["", "x", ".", "é.é", borrowed, token(client, draft.id, "reject"), later]
    for value in wrong:
        refused = decide(client, draft.id, "approve", token=value)
        assert refused.status_code == 403, value
        assert "has expired" in refused.text
    assert stored(settings, draft.id).status is Status.PENDING


def test_a_token_expires_and_does_not_outlive_the_app() -> None:
    now = 1000.0
    tokens = FormTokens(clock=lambda: now)
    issued = tokens.issue("d", "approve")
    assert tokens.valid(issued, "d", "approve")
    now += FORM_LIFETIME_S + 1
    assert not tokens.valid(issued, "d", "approve")
    assert not FormTokens(clock=lambda: 1000.0).valid(issued, "d", "approve")


@pytest.mark.parametrize("host", ["http://192.168.1.20:8000", "http://rebound.example:8000"])
def test_only_this_computer_can_decide(
    client: TestClient, settings: Settings, draft: Draft, host: str
) -> None:
    valid = token(client, draft.id, "approve")
    away = TestClient(client.app, base_url=host)
    page = away.get(f"/drafts/{draft.id}").text
    assert "Decide on the computer running vexproof" in page
    assert "<form" not in page
    form = {"token": valid, "alert": ALERT, "reviewer": "Ada"}
    refused = away.post(f"/drafts/{draft.id}/approve", data=form, headers=OWN_PAGE)
    assert refused.status_code == 403
    assert stored(settings, draft.id).status is Status.PENDING


def test_missing_answers_are_explained_and_kept(
    client: TestClient, settings: Settings, draft: Draft
) -> None:
    wrong = decide(client, draft.id, "approve", alert="yes", reviewer="")
    assert wrong.status_code == 422
    assert "<title>Error: " in wrong.text
    assert '<a href="#alert">Type the alert ID exactly' in wrong.text
    assert '<a href="#approve-reviewer">Enter your name' in wrong.text
    assert 'value="yes"' in wrong.text
    unexplained = decide(client, draft.id, "reject")
    assert unexplained.status_code == 422
    assert '<a href="#reason">Say why' in unexplained.text
    huge = decide(client, draft.id, "reject", reason="x" * 5000)
    assert huge.status_code == 413
    assert stored(settings, draft.id).status is Status.PENDING


def test_a_draft_decided_elsewhere_is_not_decided_twice(
    client: TestClient, settings: Settings, draft: Draft
) -> None:
    opened = token(client, draft.id, "approve")
    with open_store(settings.approvals_path) as store:
        store.approve(draft.id, reviewer="Bob", channel="terminal")
    late = client.post(
        f"/drafts/{draft.id}/approve",
        data={"token": opened, "alert": ALERT, "reviewer": "Ada"},
        headers=OWN_PAGE,
    )
    assert late.status_code == 409
    assert "already approved" in late.text
    assert stored(settings, draft.id).reviewer == "Bob"


def test_an_alert_page_explains_a_lapsed_approval(client: TestClient, settings: Settings) -> None:
    job = scan(client)
    alert = f"/scans/{job}/alerts/{ADVISORY}--django"
    assert "A person approved this clear" not in client.get(alert).text
    older = json.loads(json.dumps(CLEAR))
    older["evidence"]["changed_modules"].append("django.other")
    draft = propose(settings, older)
    with open_store(settings.approvals_path) as store:
        store.approve(draft.id, reviewer="Ada", channel="web")
    page = client.get(alert).text
    assert f"(approval {draft.id}), but the modules the fix changes have changed since" in page
    assert "Awaiting approval" in page
    assert "Review this clear</button>" in page


def test_what_cannot_be_proposed(client: TestClient, settings: Settings) -> None:
    demo = client.post(f"/scans/demo/alerts/{ADVISORY}--django/propose", headers=OWN_PAGE)
    assert demo.status_code == 404  # the demo is read-only
    assert "Review this clear" not in client.get(f"/scans/demo/alerts/{ADVISORY}--django").text
    job = scan(client)
    alert = f"/scans/{job}/alerts/{ADVISORY}--django/propose"
    assert client.post(alert, headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert client.post(f"/scans/{job}/alerts/nope/propose", headers=OWN_PAGE).status_code == 404
    assert not settings.approvals_path.exists()


def test_untrusted_text_is_escaped_on_the_review_pages(
    client: TestClient, settings: Settings
) -> None:
    hostile = json.loads(json.dumps(CLEAR))
    hostile["advisory"] |= {"summary": HOSTILE, "details": HOSTILE}
    hostile["evidence"]["notes"] = [HOSTILE]
    draft = propose(settings, hostile)
    decide(client, draft.id, "reject", reason=HOSTILE, reviewer=HOSTILE)
    for path in ("/drafts", f"/drafts/{draft.id}"):
        html = client.get(path).text
        assert "<script>alert(1)</script>" not in html
        assert HOSTILE in unescape(html)


def test_an_unreadable_store_is_reported(client: TestClient, settings: Settings) -> None:
    settings.approvals_path.parent.mkdir(parents=True)
    settings.approvals_path.write_text("not a database, but long enough to be read as one")
    broken = client.get("/drafts")
    assert broken.status_code == 503
    assert "cannot read approvals" in broken.text


def test_a_finished_scan_survives_a_restart(settings: Settings) -> None:
    with _app(settings) as before:
        job = scan(before)
    with _app(settings) as after:
        page = after.get(f"/scans/{job}")
        assert page.status_code == 200
        assert "high criticality" in page.text  # its service profile too
        assert after.get(f"/scans/{job}/status").json()["state"] == "done"
        proposed = after.post(
            f"/scans/{job}/alerts/{ADVISORY}--django/propose",
            headers=OWN_PAGE,
            follow_redirects=False,
        )
        assert proposed.status_code == 303
        web = settings.cache_dir / "web"
        (web / job / "profile.json").unlink()
        (web / ("a" * 12)).mkdir()
        (web / ("a" * 12) / "findings.json").write_text('{"cut off')
        (settings.cache_dir / "findings.json").write_text("{}")
        for missing in ("a" * 12, "b" * 12, "..", "%2e%2e"):
            assert after.get(f"/scans/{missing}/status").status_code == 404
    with _app(settings) as again:
        assert "no profile" in again.get(f"/scans/{job}").text
