"""Approvals that stopped counting because the facts they covered have changed (ADR 0017).

This only explains. Whether an approval counts is decided by the hash alone (`store.review`), so
nothing here can make a clear count.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from vexproof.approvals.facts import DecidingFacts, deciding_facts
from vexproof.approvals.store import Draft, Status
from vexproof.domain import Finding


def lapsed(
    drafts: Iterable[Draft], findings: Sequence[Finding], blockers: Sequence[str]
) -> dict[str, str]:
    """Finding id -> why the approval a person gave it no longer counts.

    `drafts` are one project's. They are matched on advisory and package, because an alert's id
    holds the package version, so an upgrade gives the same alert a new id.
    """
    now = {f.id: deciding_facts(f, blockers) for f in findings}
    current = {(alert, facts.digest) for alert, facts in now.items() if facts}
    decided = [d for d in drafts if d.decided_at is not None]
    # decided on facts that hold now: that decision stands, whatever was decided before it
    settled = {d.alert_id for d in decided if (d.alert_id, d.digest) in current}
    latest: dict[tuple[str, str], Draft] = {}
    for draft in sorted(decided, key=lambda d: str(d.decided_at)):
        if (draft.alert_id, draft.digest) not in current:
            latest[draft.facts.advisory, draft.facts.package] = draft
    found: dict[str, str] = {}
    for finding in findings:
        earlier = latest.get((finding.advisory.id, finding.package.name))
        if earlier is None or earlier.status is not Status.APPROVED:
            continue  # nobody approved it, or the last word on it was a rejection
        if finding.id in settled or finding.evidence is None:  # no evidence: nothing to compare
            continue
        found[finding.id] = _why(earlier, now[finding.id])
    return found


def _why(earlier: Draft, now: DecidingFacts | None) -> str:
    when = f"{earlier.decided_at:%Y-%m-%d}"
    said = f"A person approved this clear on {when} (approval {earlier.id}), but"
    if now is None:
        return f"{said} the evidence no longer supports it, so the approval no longer counts."
    return f"{said} {_changes(earlier.facts, now)} since. It needs a new review."


def _changes(old: DecidingFacts, new: DecidingFacts) -> str:
    labels: Mapping[str, str] = {
        "version": f"the package version ({old.version} to {new.version})",
        "fix_commits": "the advisory's fix commits",
        "modules": "the modules the fix changes",
        "reasons": "the check it passed",
    }
    changed = [said for name, said in labels.items() if getattr(old, name) != getattr(new, name)]
    if not changed:  # only a new HASH_VERSION does this
        return "what vexproof checks has changed"
    listed = " and ".join([", ".join(changed[:-1]), changed[-1]] if changed[1:] else changed)
    return f"{listed} {'have' if changed[1:] or listed.endswith('s') else 'has'} changed"
