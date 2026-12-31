"""Run a scan from settings: the wiring shared by the command line and the web app."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from vexproof.approvals.facts import DecidingFacts, deciding_facts
from vexproof.approvals.lapsed import lapsed
from vexproof.approvals.store import Draft as Draft  # noqa: PLC0414 - exported for callers
from vexproof.approvals.store import open_store
from vexproof.config import Settings
from vexproof.domain import Finding, Package, Verdict
from vexproof.errors import ApprovalError, InvestigationError
from vexproof.evidence.trace import Learned, TraceRecord
from vexproof.ingest.project import github_id, project_id
from vexproof.ingest.python import commit_cutoff
from vexproof.ingest.repo import checkout
from vexproof.intel.cache import Cache
from vexproof.intel.http import HOUR, JsonHttp, make_client
from vexproof.intel.osv_snapshot import OSVSnapshot
from vexproof.llm.budget import TargetBudget
from vexproof.llm.factory import Api, ModelConfig, ModelStack, build_stack
from vexproof.llm.recording import Mode
from vexproof.llm.spending import Spending
from vexproof.llm.types import Effort
from vexproof.pipeline import (
    Analyzers,
    IntelConfig,
    ScanResult,
    can_investigate,
    investigate,
    level_counts,
    module_closure,
    scan,
    selection_counts,
    verdict_counts,
)
from vexproof.sources.git import GitFixFetcher
from vexproof.sources.pypi import PyPIClient
from vexproof.sources.pypi_index import PyPIIndex
from vexproof.sources.store import SourceStore
from vexproof.static.modules import ModuleReach
from vexproof.static.project import code_digest

Progress = Callable[[str], None]


@dataclass(frozen=True)
class ScanRequest:
    target: str  # a local directory, or https://github.com/<owner>/<repo>
    commit: str | None = None  # required for a GitHub URL
    sbom: Path | None = None
    analysis: bool = True
    model: bool | None = None  # None: on when one is configured
    trace: bool = True
    workspace: Path = Path(".vexproof-cache/repos")
    osv: OSVSnapshot | None = None  # advisories from a fixed snapshot, not the live API
    spending: Spending | None = None  # a cap in dollars shared by several scans


@dataclass(frozen=True)
class ScanOutcome:
    result: ScanResult
    stack: ModelStack | None
    usage: dict[str, object] | None


_DEFAULT_REVIEWER = "claude-sonnet-5-5"
_DEFAULT_EFFORT: Effort = "high"


def model_config(
    settings: Settings, *, api: Api | None = None, mode: Mode | None = None
) -> ModelConfig:
    key = settings.model_api_key.get_secret_value() if settings.model_api_key else None
    api = api or settings.model_api
    # With no model named, the pair the benchmark was measured with. A named one also reviews
    # paths, unless VEXPROOF_TRACE_MODEL says otherwise.
    named = "model" in settings.model_fields_set
    pair = api == "anthropic" and not named
    return ModelConfig(
        api_key=key or None,
        base_url=_through_alias(settings.model_base_url, settings.localhost_alias),
        model=settings.model,
        api=api,
        chosen=named or "model_api" in settings.model_fields_set,
        mode=mode or settings.model_mode,
        max_tokens=settings.model_max_tokens,
        recordings_dir=settings.cache_dir / "model",
        timeout_s=settings.model_timeout_s,
        workers=settings.model_workers,
        effort=settings.model_effort or (_DEFAULT_EFFORT if pair else None),
        trace_model=settings.trace_model or (_DEFAULT_REVIEWER if pair else None),
        trace_effort=settings.trace_effort,
        fallbacks=settings.model_fallbacks,
        price_input_per_m=settings.price_input_per_m,
        price_output_per_m=settings.price_output_per_m,
        target_budget=TargetBudget(
            turns=settings.trace_max_turns,
            input_tokens=settings.trace_max_input_tokens,
            seconds=settings.trace_max_seconds,
        ),
        investigate=settings.trace_investigate,
    )


def _through_alias(url: str, alias: str | None) -> str:
    """`http://localhost:11434/v1` -> `http://host.docker.internal:11434/v1` inside a container."""
    parts = urlsplit(url)
    if not alias or parts.hostname not in {"localhost", "127.0.0.1", "::1"}:
        return url
    netloc = alias + (f":{parts.port}" if parts.port else "")
    return urlunsplit(parts._replace(netloc=netloc))


def usage(stack: ModelStack | None) -> dict[str, object] | None:
    """Model use for the whole scan: what this run cost, and what a run without recordings costs.

    The keys from before per-model prices are kept as they were (`by_purpose` still counts
    calls); `purposes` adds tokens and cost for each purpose.
    """
    if stack is None or not stack.budget.report.total.calls:
        return None
    report = stack.budget.report
    total = report.total
    priced = report.priced
    return {
        "label": stack.label,
        "trace_label": stack.trace_label,
        "calls": total.calls,
        "replayed": total.replayed,
        "input_tokens": total.input_tokens,
        "output_tokens": total.output_tokens,
        "cache_read_tokens": total.cache_read_tokens,
        "cache_write_tokens": total.cache_write_tokens,
        "recorded_input_tokens": total.recorded_input_tokens,
        "recorded_output_tokens": total.recorded_output_tokens,
        "cost_usd": report.cost_usd(),
        "fresh_cost_usd": report.cost_usd(fresh=True),
        "prices": stack.prices if priced else None,
        "by_purpose": {k: v.calls for k, v in sorted(report.by_purpose.items())},
        "purposes": {
            purpose: {
                "calls": u.calls,
                "replayed": u.replayed,
                "input_tokens": u.input_tokens + u.recorded_input_tokens,
                "output_tokens": u.output_tokens + u.recorded_output_tokens,
                "cache_read_tokens": u.cache_read_tokens + u.recorded_cache_read_tokens,
                "cache_write_tokens": u.cache_write_tokens + u.recorded_cache_write_tokens,
                "fresh_cost_usd": u.cost_usd + u.recorded_cost_usd if priced else None,
            }
            for purpose, u in sorted(report.by_purpose.items())
        },
    }


def run_scan(
    settings: Settings, request: ScanRequest, progress: Progress | None = None
) -> ScanOutcome:
    """Check out the target if it is a URL, then run every stage. Raises VexproofError."""
    tell = progress or (lambda _: None)
    resolved_commit = request.commit
    if request.target.startswith("https://"):
        if not request.commit:
            raise ValueError("a commit is required when scanning a GitHub URL")
        tell("checkout")
        repo = checkout(request.target, request.commit, request.workspace)
        repo_path, resolved_commit = repo.path, repo.commit
    else:
        repo_path = Path(request.target).resolve()
        if not repo_path.is_dir():
            raise ValueError(f"{request.target} is not a directory")
    code = code_digest(repo_path)  # before the scan: an edit made while it runs must show
    config = model_config(settings)
    use_model = request.model if request.model is not None else config.ready
    stack = (
        build_stack(config, spending=request.spending) if use_model and request.analysis else None
    )
    cache = Cache(settings.cache_dir / "http.sqlite3")
    try:
        with make_client(settings.user_agent, settings.http_timeout_s) as client:
            http = JsonHttp(client, cache)
            index = _index(settings, http, client, repo_path) if settings.resolve else None
            analyzers = _analyzers(settings, http, client) if request.analysis else None
            result = scan(
                repo_path,
                http=http,
                config=IntelConfig(
                    settings.osv_url,
                    settings.kev_url,
                    settings.epss_url,
                    settings.workers,
                    osv=request.osv,
                ),
                analyzers=analyzers,
                model=stack,
                trace=request.trace,
                sbom_path=request.sbom,
                source=request.target,
                commit=resolved_commit,
                progress=progress,
                index=index,
            )
    finally:
        cache.close()
    result = replace(result, project=project_id(request.target, repo_path), code_digest=code)
    return ScanOutcome(result=result, stack=stack, usage=usage(stack))


def _analyzers(settings: Settings, http: JsonHttp, client: httpx.Client) -> Analyzers:
    pypi = PyPIClient(http, client, settings.pypi_url, settings.max_download_mb * 10**6)
    return Analyzers(
        store=SourceStore(settings.cache_dir, pypi),
        fetcher=GitFixFetcher(settings.cache_dir),
        workers=settings.workers,
    )


@dataclass(frozen=True)
class InvestigationCase:
    """One open alert with the code its scan read, ready for a model. No model was called yet."""

    finding: Finding
    reach: ModuleReach
    learned: Learned


@dataclass(frozen=True)
class Investigation:
    finding: Finding  # as it stands after this; the scan's own record is not touched
    traces: tuple[TraceRecord, ...]
    usage: dict[str, object] | None


def investigation_refused(finding: Finding) -> str | None:
    """Why a model could not help with this alert, or None if it might."""
    if finding.verdict is not None:
        return f"{finding.id} is already decided: only an open alert can be investigated"
    if not can_investigate(finding):
        return f"{finding.id} has no changed Python function to trace, so a model cannot help"
    return None


def open_case(
    settings: Settings, document: Mapping[str, Any], finding: Finding, workspace: Path
) -> InvestigationCase:
    """Read the scanned code again: the same commit, or a folder that has not changed since."""
    if refused := investigation_refused(finding):
        raise InvestigationError(refused)
    source = str(document.get("source") or "")
    scanned = document.get("code")
    if source.startswith("https://"):
        repo = checkout(source, str(document.get("commit") or ""), workspace).path
    else:
        repo = Path(source)
        if not scanned:
            raise InvestigationError("this scan did not record its code; scan again first")
    if not repo.is_dir() or (scanned and scanned != code_digest(repo)):
        raise InvestigationError("the project's code changed since this scan; scan again first")
    packages = [Package.model_validate(p) for p in document.get("packages") or ()]
    inventory = document.get("inventory") or {}
    blockers = inventory.get("blockers") or ()
    outside = inventory.get("outside") or ()
    cache = Cache(settings.cache_dir / "http.sqlite3")
    try:
        with make_client(settings.user_agent, settings.http_timeout_s) as client:
            analyzers = _analyzers(settings, JsonHttp(client, cache), client)
            reach = module_closure(repo, packages, analyzers, blockers, outside)
    finally:
        cache.close()
    return InvestigationCase(finding, reach, Learned.from_json(document.get("traces") or {}))


def investigation_unavailable(settings: Settings) -> str | None:
    """Why no alert can be investigated with these settings, or None."""
    config = model_config(settings)
    if not config.ready:
        return "no model is configured, and an investigation needs one"
    if not config.reviews:
        return f"an investigation needs Claude; {config.model} can only pick functions"
    return None


def run_investigation(settings: Settings, case: InvestigationCase) -> Investigation:
    """Its requests are recorded apart from the scans', so a replay of a scan never sees them."""
    if unavailable := investigation_unavailable(settings):
        raise InvestigationError(unavailable)
    config = model_config(settings)
    stack = build_stack(replace(config, recordings_dir=settings.cache_dir / "model-investigations"))
    finding, traces = investigate(case.finding, case.reach, stack, case.learned)
    return Investigation(finding, traces, usage(stack))


def _index(settings: Settings, http: JsonHttp, client: httpx.Client, repo: Path) -> PyPIIndex:
    """PyPI for the resolver. A project page read after the cutoff lists every file the cutoff
    can see, so for a commit older than a day any cached page will do (a rescan repeats)."""
    cutoff = commit_cutoff(repo)
    recent = datetime.now(UTC) - cutoff < timedelta(days=1)
    return PyPIIndex(
        http,
        client,
        settings.cache_dir / "pypi-files",
        base_url=settings.pypi_url,
        max_bytes=settings.max_download_mb * 10**6,
        page_ttl_s=HOUR if recent else None,
    )


def payload(result: ScanResult, usage: dict[str, object] | None = None) -> dict[str, Any]:
    """The `findings.json` document: everything later commands and the web app read."""
    closure = result.closure
    return {
        "source": result.source,
        "commit": result.commit,
        "project": result.project,
        "code": result.code_digest,
        "timings_s": {k: round(v, 2) for k, v in result.timings_s.items()},
        "model": usage,
        "closure": None
        if closure is None
        else {
            "reached": list(closure.reached),
            "unreached": list(closure.unreached),
            "blockers": list(closure.blockers),
        },
        "summary": {
            "alerts": len(result.findings),
            "levels": level_counts(result.findings),
            "cleared": sum(1 for f in result.findings if f.verdict is Verdict.NOT_AFFECTED),
            "selection": selection_counts(result.findings),
            "verdicts": verdict_counts(result.findings),
        },
        "inventory": _inventory(result),
        "traces": _traces(result),
        "packages": [p.model_dump(mode="json") for p in result.packages],
        "findings": [f.model_dump(mode="json") for f in result.findings],
    }


def project_of(document: Mapping[str, Any]) -> str | None:
    """The project a findings document belongs to; None for a local scan older than `project`."""
    project = document.get("project")
    return str(project) if project else github_id(str(document.get("source") or ""))


def closure_blockers(document: Mapping[str, Any]) -> tuple[str, ...]:
    """The scan's module-closure blockers. A record without its closure supports no module
    clear, so the missing closure is itself a blocker."""
    closure = document.get("closure")
    if not isinstance(closure, Mapping):
        return ("the scan did not record its module closure",)
    return tuple(str(b) for b in closure.get("blockers") or ())


def clear_reviews(
    settings: Settings, document: Mapping[str, Any], findings: Sequence[Finding]
) -> dict[str, Draft]:
    """Finding id -> where its review stands, for each clear someone has proposed on the facts
    it rests on now."""
    project = project_of(document)
    if project is None or not settings.approvals_path.is_file():
        return {}
    blockers = closure_blockers(document)
    with open_store(settings.approvals_path) as store:
        found = {f.id: store.review(project, f, blockers) for f in findings}
    return {alert: draft for alert, draft in found.items() if draft is not None}


def lapsed_approvals(
    settings: Settings, document: Mapping[str, Any], findings: Sequence[Finding]
) -> dict[str, str]:
    """Finding id -> why the approval a person once gave it no longer counts."""
    project = project_of(document)
    if project is None or not settings.approvals_path.is_file():
        return {}
    with open_store(settings.approvals_path) as store:
        return lapsed(store.drafts(project), findings, closure_blockers(document))


def clear_facts(document: Mapping[str, Any], finding: Finding) -> DecidingFacts | None:
    """What decides this clear, or None when its record does not support one."""
    return deciding_facts(finding, closure_blockers(document))


def propose_clear(settings: Settings, document: Mapping[str, Any], finding: Finding) -> Draft:
    """Draft one clear of a scan for a person to review."""
    project = project_of(document)
    if project is None:
        raise ApprovalError(
            "this scan does not say which project it is of; scan again to propose its clears"
        )
    commit = str(document["commit"]) if document.get("commit") else None
    with open_store(settings.approvals_path) as store:
        return store.propose(project, finding, closure_blockers(document), commit)


def _traces(result: ScanResult) -> dict[str, Any]:
    """Every trace loop: how each stopped, and its steps, so an open target can be read later."""
    stops: dict[str, int] = {}
    for record in result.traces:
        stops[record.stop] = stops.get(record.stop, 0) + 1
    return {
        "stops": dict(sorted(stops.items())),
        "records": [record.to_json() for record in result.traces],
        **result.learned.to_json(),
    }


def _inventory(result: ScanResult) -> dict[str, Any] | None:
    inventory = result.inventory
    if inventory is None:
        return None
    found: dict[str, int] = {}
    for package in inventory.packages:
        key = package.found or "unknown"
        found[key] = found.get(key, 0) + 1
    return {
        "python": inventory.python,
        "cutoff": inventory.cutoff,
        "found": dict(sorted(found.items())),
        "unresolved": dict(sorted(inventory.unresolved.items())),
        "fallbacks": list(inventory.fallbacks),
        "blockers": list(inventory.blockers),
        "outside": list(inventory.outside),
        "notes": list(inventory.notes),
    }
