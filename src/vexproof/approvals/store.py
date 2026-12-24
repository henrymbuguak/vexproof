"""VEX drafts and the decisions people make on them, in SQLite.

This is a record, not a cache: it lives in the state folder (`Settings.state_dir`), so clearing
the cache never drops an approval. A draft is proposed once per project, alert and set of
deciding facts; a person then approves or rejects it. An approval can be withdrawn by rejecting
it; a rejection is final for that draft, and the alert can be proposed again.

The store trusts its callers to have checked that a person is deciding (the terminal and web
checks of ADR 0017). Whoever can write this file can forge an approval.
"""

from __future__ import annotations

import secrets
import sqlite3
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal

from vexproof.approvals.facts import DecidingFacts, deciding_facts
from vexproof.domain import Finding
from vexproof.domain.models import Frozen
from vexproof.errors import ApprovalError, UnknownDraftError

SCHEMA_VERSION = 1
_SCHEMA = """
CREATE TABLE IF NOT EXISTS drafts (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    alert_id TEXT NOT NULL,
    digest TEXT NOT NULL,
    facts TEXT NOT NULL,
    finding TEXT NOT NULL,
    scan_commit TEXT,
    status TEXT NOT NULL,
    proposed_at TEXT NOT NULL,
    reviewer TEXT,
    channel TEXT,
    decided_at TEXT,
    reason TEXT
)
"""
# one live draft per project, alert and facts, even when two processes propose at once
_ONE_LIVE = """
CREATE UNIQUE INDEX IF NOT EXISTS one_live_draft ON drafts (project, alert_id, digest)
WHERE status != 'rejected'
"""

Channel = Literal["terminal", "web"]


class Status(StrEnum):
    PENDING = "pending_review"
    APPROVED = "approved"
    REJECTED = "rejected"


class Draft(Frozen):
    id: str
    project: str
    alert_id: str
    digest: str
    facts: DecidingFacts
    finding: Finding  # as proposed: the evidence the reviewer is shown
    scan_commit: str | None  # the commit scanned when it was proposed; not part of the approval
    status: Status
    proposed_at: datetime
    reviewer: str | None = None
    channel: Channel | None = None
    decided_at: datetime | None = None
    reason: str | None = None


def _now() -> datetime:
    return datetime.now(UTC)


class ApprovalStore:
    def __init__(self, path: Path, clock: Callable[[], datetime] = _now) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        found = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
        if found > SCHEMA_VERSION:
            self._conn.close()
            raise ApprovalError(f"{path} was written by a newer vexproof; upgrade to read it")
        with self._conn:
            self._conn.execute(_SCHEMA)
            self._conn.execute(_ONE_LIVE)
            self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def propose(
        self,
        project: str,
        finding: Finding,
        blockers: Sequence[str],
        scan_commit: str | None = None,
    ) -> Draft:
        """The live draft for this clear: the pending or approved one, or else a new one.

        The facts come from the finding stored beside them, so what the reviewer is shown and
        what the approval covers cannot differ.
        """
        facts = deciding_facts(finding, blockers)
        if facts is None:
            raise ApprovalError(f"{finding.id} is not a clear its scan supports")
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO drafts (id, project, alert_id, digest, facts, finding, "
                "scan_commit, status, proposed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT DO NOTHING",
                (
                    secrets.token_hex(6),
                    project,
                    finding.id,
                    facts.digest,
                    facts.model_dump_json(),
                    finding.model_dump_json(),
                    scan_commit,
                    Status.PENDING,
                    self._clock().isoformat(),
                ),
            )
            row = self._conn.execute(
                "SELECT * FROM drafts WHERE project = ? AND alert_id = ? AND digest = ? "
                "AND status != ?",
                (project, finding.id, facts.digest, Status.REJECTED),
            ).fetchone()
        return _draft(row)

    def get(self, draft_id: str) -> Draft:
        with self._lock:
            return self._get(draft_id)

    def drafts(self, project: str | None = None, status: Status | None = None) -> tuple[Draft, ...]:
        """Oldest first."""
        with self._lock:
            rows = self._conn.execute("SELECT * FROM drafts ORDER BY proposed_at, id").fetchall()
        found = (_draft(row) for row in rows)
        return tuple(
            d for d in found if project in {None, d.project} and status in {None, d.status}
        )

    def approve(self, draft_id: str, *, reviewer: str, channel: Channel) -> Draft:
        return self._decide(
            draft_id,
            Status.APPROVED,
            (Status.PENDING,),
            reviewer=reviewer,
            channel=channel,
            reason=None,
        )

    def reject(self, draft_id: str, *, reviewer: str, channel: Channel, reason: str) -> Draft:
        """Reject a pending draft, or withdraw an approval."""
        if not reason.strip():
            raise ApprovalError("a rejection needs a reason")
        allowed = (Status.PENDING, Status.APPROVED)
        return self._decide(
            draft_id,
            Status.REJECTED,
            allowed,
            reviewer=reviewer,
            channel=channel,
            reason=reason.strip(),
        )

    def review(self, project: str, finding: Finding, blockers: Sequence[str]) -> Draft | None:
        """Where the review of this clear stands, on exactly the facts that decide it now: its
        live draft, else its latest rejection, else None."""
        facts = deciding_facts(finding, blockers)
        if facts is None:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM drafts WHERE project = ? AND alert_id = ? AND digest = ? "
                "ORDER BY status = ?, decided_at DESC LIMIT 1",
                (project, finding.id, facts.digest, Status.REJECTED),
            ).fetchone()
        return None if row is None else _draft(row)

    def _decide(
        self,
        draft_id: str,
        status: Status,
        allowed: tuple[Status, ...],
        *,
        reviewer: str,
        channel: Channel,
        reason: str | None,
    ) -> Draft:
        if not reviewer.strip():
            raise ApprovalError("a decision needs the reviewer's name")
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")  # no other process decides between read and write
            draft = self._get(draft_id)
            if draft.status not in allowed:
                raise ApprovalError(f"draft {draft_id} is already {draft.status}")
            self._conn.execute(
                "UPDATE drafts SET status = ?, reviewer = ?, channel = ?, decided_at = ?, "
                "reason = ? WHERE id = ?",
                (status, reviewer.strip(), channel, self._clock().isoformat(), reason, draft_id),
            )
            return self._get(draft_id)

    def _get(self, draft_id: str) -> Draft:
        row = self._conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
        if row is None:
            raise UnknownDraftError(draft_id)
        return _draft(row)


@contextmanager
def open_store(path: Path) -> Iterator[ApprovalStore]:
    """The store at `path`, closed afterwards; a file that cannot be used is an ApprovalError."""
    try:
        store = ApprovalStore(path)
        try:
            yield store
        finally:
            store.close()
    except (sqlite3.Error, OSError) as exc:
        raise ApprovalError(f"cannot read approvals in {path}: {exc}") from exc


def with_status(reviews: Mapping[str, Draft], status: Status) -> dict[str, str]:
    """Finding id -> draft id, for the reviews that stand at `status`."""
    return {alert: draft.id for alert, draft in reviews.items() if draft.status is status}


def _draft(row: sqlite3.Row) -> Draft:
    values = dict(row)
    values["facts"] = DecidingFacts.model_validate_json(values["facts"])
    values["finding"] = Finding.model_validate_json(values["finding"])
    return Draft.model_validate(values)
