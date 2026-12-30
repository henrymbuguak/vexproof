"""What each tool returns: compact, bounded, and clear about which text is untrusted.

Text written by others (the advisory's prose) is only ever under `advisory_text`. Everything
else is vexproof's own wording around names and paths it read. All of it is stripped of control
and invisible characters and cut to a length, since it goes straight into a model's context.
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import quote

from pydantic import ValidationError

from vexproof import __version__
from vexproof.config import Settings
from vexproof.domain import Finding, ServiceProfile, Verdict
from vexproof.errors import VexproofError
from vexproof.report.context import ReportContext
from vexproof.report.openvex import openvex
from vexproof.report.priority import Ranked, rank, severity, upgrade_plan
from vexproof.service import (
    Draft,
    clear_facts,
    clear_reviews,
    investigation_refused,
    lapsed_approvals,
)

VerdictName = Literal["affected", "not_affected", "under_investigation"]
SeverityName = Literal["low", "medium", "high", "critical"]
SEVERITY_FLOOR = {"low": 0.1, "medium": 4.0, "high": 7.0, "critical": 9.0}
SHORT, LONG = 300, 2000
MAX_ITEMS = 30
REVIEW_NOTE = {
    "none": "no person has reviewed this clear, so it exports as under_investigation",
    "pending_review": "drafted; waiting for a person to approve it with `vexproof approve` in "
    "their own terminal or on the web app's Reviews page",
    "approved": "a person approved this clear on the facts it rests on now",
    "rejected": "a person rejected this clear, so it exports as under_investigation",
}


class Scan:
    """One finished scan, ranked, with where each clear's review stands."""

    def __init__(
        self,
        scan_id: str,
        document: Mapping[str, Any],
        profile: ServiceProfile | None,
        settings: Settings,
    ) -> None:
        try:
            self.findings = tuple(Finding.model_validate(f) for f in document["findings"])
        except (KeyError, TypeError, ValidationError) as exc:
            raise VexproofError(f"scan {scan_id} cannot be read; scan again") from exc
        self.id = scan_id
        self.document = document
        self.ranked = rank(self.findings, profile)
        self.reviews = clear_reviews(settings, document, self.findings)
        self.lapsed = lapsed_approvals(settings, document, self.findings)
        self.profile = profile

    def find(self, alert: str) -> Ranked:
        """By alert id, or by advisory id or alias when only one package has it."""
        wanted = alert.strip().upper()
        exact = [r for r in self.ranked if r.finding.id.upper() == wanted]
        found = exact or [
            r
            for r in self.ranked
            if wanted in {a.upper() for a in (r.finding.advisory.id, *r.finding.advisory.aliases)}
        ]
        if not found:
            raise VexproofError(f"scan {self.id} has no alert {clean(alert, 80)}; see list_alerts")
        if len(found) > 1:
            ids = ", ".join(r.finding.id for r in found[:10])
            raise VexproofError(f"several alerts match {clean(alert, 80)}: use one of {ids}")
        return found[0]

    def review(self, finding: Finding) -> str:
        draft = self.reviews.get(finding.id)
        return draft.status.value if draft else "none"


def clean(text: str, limit: int = SHORT) -> str:
    kept = "".join(
        c if c in "\n\t" or unicodedata.category(c) not in {"Cc", "Cf"} else " " for c in text
    )
    return kept if len(kept) <= limit else kept[: limit - 3] + "..."


def _several(values: Sequence[str]) -> list[str]:
    shown = [clean(v) for v in values[:MAX_ITEMS]]
    return [*shown, f"and {len(values) - MAX_ITEMS} more"] if len(values) > MAX_ITEMS else shown


def verdict(finding: Finding) -> VerdictName:
    return (finding.verdict or Verdict.NEEDS_REVIEW).value


def evidence_uri(scan_id: str, finding: Finding) -> str:
    return f"vexproof://scan/{scan_id}/alert/{quote(finding.id, safe='')}/evidence"


def summary(scan: Scan) -> dict[str, Any]:
    verdicts = [verdict(f) for f in scan.findings]
    clears = [f for f in scan.findings if f.verdict is Verdict.NOT_AFFECTED]
    reviews = [scan.review(f) for f in clears]
    model = scan.document.get("model")
    return {
        "source": clean(str(scan.document.get("source") or "")),
        "commit": scan.document.get("commit"),
        "alerts": len(verdicts),
        "verdicts": {
            v: verdicts.count(v) for v in ("affected", "not_affected", "under_investigation")
        },
        "probably_not_loaded": sum(f.probably_not_loaded is not None for f in scan.findings),
        "clears": {
            "approved_by_a_person": reviews.count("approved"),
            "not_approved": len(reviews) - reviews.count("approved"),
        },
        "model": clean(str(model.get("label"))) if isinstance(model, Mapping) else None,
        "report": f"vexproof://scan/{scan.id}/report",
    }


def row(scan: Scan, item: Ranked) -> dict[str, Any]:
    f = item.finding
    shown: dict[str, Any] = {
        "alert_id": f.id,
        "package": f"{f.package.name} {f.package.version}",
        "verdict": verdict(f),
        "priority": item.tier.value,
        "severity": severity(f),
        "epss": f.signals.epss,
        "known_exploited": f.signals.in_kev,
        "fixed_in": f.advisory.fixed_in,
        "why": clean(item.brief),
        "advisory_text": {"summary": clean(f.advisory.summary)},
    }
    if f.verdict is Verdict.NOT_AFFECTED:
        shown["review"] = scan.review(f)
    elif f.verdict is None:
        shown["can_investigate"] = investigation_refused(f) is None
    return shown


def page(
    scan: Scan,
    *,
    verdict_is: VerdictName | None,
    package: str | None,
    min_severity: SeverityName | None,
    offset: int,
    limit: int,
) -> dict[str, Any]:
    """Most urgent first. An alert with no known severity passes a severity filter, because
    leaving it out would hide it."""
    floor = SEVERITY_FLOOR[min_severity] if min_severity else 0.0
    wanted = package.strip().lower().replace("_", "-") if package else None
    matches = []
    for item in scan.ranked:
        known = severity(item.finding)
        if (
            verdict_is in {None, verdict(item.finding)}
            and wanted in {None, item.finding.package.name}
            and (known is None or known >= floor)
        ):
            matches.append(item)
    end = offset + limit
    return {
        "scan_id": scan.id,
        "total": len(matches),
        "offset": offset,
        "next_offset": end if end < len(matches) else None,
        "alerts": [row(scan, item) for item in matches[offset:end]],
    }


def detail(scan: Scan, item: Ranked) -> dict[str, Any]:
    f, ev = item.finding, item.finding.evidence
    shown = row(scan, item) | {
        "aliases": _several(f.advisory.aliases),
        "reasons": _several(item.reasons),
        "evidence_level": ev.level.value if ev else None,
        "vulnerable_functions": _several(ev.vulnerable_symbols) if ev else [],
        "changed_functions": _several([c.qualname for c in ev.candidates]) if ev else [],
        "changed_modules": _several(ev.changed_modules) if ev else [],
        "fix_commits": _several(ev.fix_commits) if ev else [],
        "call_path": call_path(f),
        "advisory_text": {
            "summary": clean(f.advisory.summary),
            "details": clean(f.advisory.details, LONG),
        },
        "evidence": evidence_uri(scan.id, f),
    }
    if f.verdict is Verdict.NOT_AFFECTED:
        shown["review_note"] = REVIEW_NOTE[scan.review(f)]
    if f.id in scan.lapsed:
        shown["earlier_approval"] = clean(scan.lapsed[f.id])
    return shown


def call_path(finding: Finding) -> list[dict[str, Any]]:
    chain = finding.evidence.call_chain if finding.evidence else ()
    return [
        {
            "function": clean(hop.symbol),
            "at": f"{clean(hop.file)}:{hop.line}",
            "via": hop.via,
            "certain": hop.certain,
        }
        for hop in chain
    ]


def reachable(finding: Finding) -> dict[str, Any]:
    path = call_path(finding)
    unsure = sum(1 for hop in path if not hop["certain"])
    return {
        "claim": "a call path runs from the project's code to a function the fix changed",
        "call_path": path,
        "how_sure": f"{unsure} of {len(path)} steps call a method on an object whose type "
        "the code does not show; a model judged those plausible"
        if unsure
        else "the code itself shows every step",
        "limits": "the path ignores runtime conditions such as configuration and input "
        "values, so this is a strong lead for a fix, not proof of an exploit",
    }


OPEN_CLAIM = "nothing is proven either way: do not treat this alert as safe"
UNLOADED_CLAIM = (
    "the scan found nothing that loads the vulnerable module, but could not rule it out: "
    "do not treat this alert as safe"
)


def explanation(scan: Scan, item: Ranked) -> dict[str, Any]:
    """What the verifier established, and nothing a model said about it."""
    f, ev = item.finding, item.finding.evidence
    shown: dict[str, Any] = {"alert_id": f.id, "verdict": verdict(f)}
    if f.verdict is Verdict.AFFECTED:
        shown |= reachable(f)
    elif f.verdict is Verdict.NOT_AFFECTED:
        facts = clear_facts(scan.document, f)
        shown |= {
            "claim": "the project never loads any module the fix changes"
            if facts and facts.kind == "module"
            else "the project's production code never imports this package",
            "modules_never_loaded": _several(facts.modules) if facts else [],
            "checks_passed": list(facts.reasons) if facts else [],
            "fix_commits": _several(facts.fix_commits) if facts else [],
            "review": scan.review(f),
            "review_note": REVIEW_NOTE[scan.review(f)],
        }
        if facts is None:
            shown["claim"] = "this record does not hold the facts to support its clear; scan again"
    else:
        shown |= {
            "claim": UNLOADED_CLAIM if f.probably_not_loaded is not None else OPEN_CLAIM,
            "why_open": _several(item.reasons),
            "fix_commits": _several(ev.fix_commits) if ev else [],
        }
    return shown


def drafted(scan: Scan, finding: Finding, draft: Draft) -> dict[str, Any]:
    status = draft.status.value
    return {
        "alert_id": finding.id,
        "draft_id": draft.id,
        "status": status,
        "covers": {
            "modules_never_loaded": _several(draft.facts.modules),
            "checks_passed": list(draft.facts.reasons),
        },
        "note": REVIEW_NOTE[status],
        "for_the_user": f"vexproof approve {draft.id}" if status == "pending_review" else None,
    }


def _saved_finding(result: Mapping[str, Any]) -> Finding:
    try:
        return Finding.model_validate(result["finding"])
    except (KeyError, ValidationError) as exc:
        raise VexproofError(
            "the saved investigation cannot be read; call again with again=true"
        ) from exc


def later_verdict(result: Mapping[str, Any]) -> str:
    now = verdict(_saved_finding(result))
    return f"{now} after an investigation; call investigate_alert to read it"


def investigated(scanned: Finding, result: Mapping[str, Any]) -> dict[str, Any]:
    """An investigation's result. Its `model_notes` hold a model's own words, unlike the rest."""
    found = _saved_finding(result)
    before = set(scanned.evidence.notes) if scanned.evidence else set()
    after = found.evidence.notes if found.evidence else ()
    usage = result.get("usage") or {}
    keys = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
    return {
        "verdict": verdict(found),
        **(reachable(found) if found.verdict is Verdict.AFFECTED else {"claim": OPEN_CLAIM}),
        "traced": [
            {"function": clean(t["target"]), "ended": t["stop"], "turns": t["turns"]}
            for t in result.get("traces") or ()
        ],
        "model_notes": _several([n for n in after if n not in before]),
        "spent": {
            "tokens": sum(int(usage.get(k) or 0) for k in keys),
            "cost_usd": usage.get("cost_usd"),
        },
        "scan_unchanged": "the scan's own verdict and its exports stay as they were",
    }


def report(scan: Scan) -> str:
    """The whole scan on one line per alert, with the upgrade plan and the OpenVEX statuses."""
    context = ReportContext(
        source=str(scan.document.get("source") or ""),
        commit=scan.document.get("commit"),
        findings=scan.findings,
        generated_at=datetime.now(UTC).replace(microsecond=0),
        tooling=f"vexproof {__version__}",
        profile=scan.profile,
        approvals={a: d.id for a, d in scan.reviews.items() if d.status.value == "approved"},
        rejections={a: d.id for a, d in scan.reviews.items() if d.status.value == "rejected"},
        lapsed=scan.lapsed,
    )
    statuses = [s["status"] for s in openvex(context)["statements"]]
    return json.dumps(
        {
            "scan_id": scan.id,
            **summary(scan),
            "openvex_statuses": {s: statuses.count(s) for s in sorted(set(statuses))},
            "upgrade_plan": [
                {
                    "package": plan.package,
                    "installed": plan.installed,
                    "fixes_reachable": plan.reachable_target,
                    "fixes_all": plan.target,
                    "priority": plan.tier.value,
                    "resolves": len(plan.resolves),
                    "without_a_fix": len(plan.no_fix),
                }
                for plan in upgrade_plan(scan.ranked)
            ],
            "alerts": [
                {
                    "alert_id": r.finding.id,
                    "verdict": verdict(r.finding),
                    "priority": r.tier.value,
                    "why": clean(r.brief),
                }
                for r in scan.ranked
            ],
        },
        indent=1,
    )


def evidence(scan: Scan, item: Ranked) -> str:
    """The alert's whole record, with the fix's changes. Diffs and prose here are untrusted."""
    record = item.finding.model_dump(mode="json")
    text = {key: record["advisory"].pop(key) for key in ("summary", "details")}
    record["advisory_text"] = {k: clean(v, 20_000) for k, v in text.items()}
    return json.dumps(record, indent=1)
