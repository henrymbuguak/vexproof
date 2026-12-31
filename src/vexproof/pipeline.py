"""Orchestrates the stages. This is the only module where stages meet.

Stages: ingest -> intel -> analyze (Level 0 import closure, fix-commit shortlists)
-> select (a model picks the vulnerable function; a verifier checks it)
-> prove (module-level clears; call paths found by search, reviewed by Claude, verified).
Reports (report/) and evaluation (evaluate/) read the result; they never change it.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import structlog

from vexproof.domain import (
    PICK_FAILED,
    PICK_SKIPPED,
    TRACE_SKIPPED,
    Evidence,
    Finding,
    Level,
    Package,
    Verdict,
)
from vexproof.evidence.apply import PATH_REVIEWED, apply_trace
from vexproof.evidence.clear import MODULE_NOT_LOADED, clear_by_module
from vexproof.evidence.paths import registry_edges
from vexproof.evidence.trace import PROMPT_VERSION as TRACE_PROMPT
from vexproof.evidence.trace import Learned, Tracer, TraceRecord
from vexproof.ingest.deploy_installs import deploy_outside, deploy_requirements, installs_itself
from vexproof.ingest.direct import direct_dependency_names
from vexproof.ingest.inventory import (
    Inventory,
    add_own,
    merge,
    not_locked,
    not_read,
    resolve_roots,
    without_ranges,
)
from vexproof.ingest.lockfiles import read_lockfiles
from vexproof.ingest.own import own_requirements
from vexproof.ingest.python import commit_cutoff, project_python
from vexproof.ingest.requirements import RequirementsRead, read_requirements
from vexproof.ingest.resolve import Index
from vexproof.ingest.sbom import load_sbom, packages_from_sbom
from vexproof.ingest.syft import generate_sbom
from vexproof.intel.disputes import find_disputes
from vexproof.intel.enrich import build_findings
from vexproof.intel.epss import load_epss
from vexproof.intel.http import JsonHttp
from vexproof.intel.kev import load_kev
from vexproof.intel.osv import OSVClient
from vexproof.intel.osv_snapshot import OSVSnapshot
from vexproof.llm.factory import ModelStack
from vexproof.llm.types import BudgetExceededError, ModelError
from vexproof.sources.git import GitFixFetcher
from vexproof.sources.store import SourceStore
from vexproof.static.build import run_in_build
from vexproof.static.closure import reachability
from vexproof.static.codeindex import CodeIndex
from vexproof.static.deploy import deploy_packages
from vexproof.static.levels import NOT_IN_EXECUTE_PATH, level0
from vexproof.static.modules import ModuleReach, module_reachability
from vexproof.static.project import scan_project
from vexproof.static.shortlist import FixSource, build_shortlist
from vexproof.symbols.apply import apply_outcome
from vexproof.symbols.select import pick_symbols
from vexproof.symbols.verify import Rejected, Verified, verify

log = structlog.get_logger(__name__)

# Stage names in order, as `scan(progress=...)` reports them; a stage with nothing to do is skipped.
STAGES = ("ingest", "intel", "analyze", "select", "prove")
MAX_PICKS = 3  # functions traced per alert


@dataclass(frozen=True, slots=True)
class IntelConfig:
    osv_url: str
    kev_url: str
    epss_url: str
    workers: int = 8
    osv: OSVSnapshot | None = None  # a fixed snapshot instead of the live API (benchmarks)


@dataclass(frozen=True, slots=True)
class Analyzers:
    """Collaborators for the analyze stage; tests pass fakes or local repositories."""

    store: SourceStore
    fetcher: GitFixFetcher | FixSource
    workers: int = 8


@dataclass(frozen=True, slots=True)
class ScanResult:
    source: str
    commit: str | None
    packages: tuple[Package, ...]
    findings: tuple[Finding, ...]
    timings_s: Mapping[str, float] = field(default_factory=dict)
    closure: ModuleClosure | None = None
    inventory: Inventory | None = None
    traces: tuple[TraceRecord, ...] = ()  # every trace loop the scan ran, in order
    learned: Learned = field(default_factory=Learned)  # what those loops settled
    code_digest: str | None = None  # the project's code as scanned (static.project)
    project: str | None = None  # stable identity approvals belong to (ingest.project)


@dataclass(frozen=True, slots=True)
class ModuleClosure:
    """Which modules the scan says your code can load; recorded so it can be checked later."""

    reached: tuple[str, ...]
    unreached: tuple[str, ...]
    blockers: tuple[str, ...]

    @classmethod
    def of(cls, reach: ModuleReach) -> ModuleClosure:
        return cls(
            reached=tuple(sorted(reach.reached)),
            unreached=tuple(sorted(set(reach.modules) - set(reach.reached))),
            blockers=tuple(reach.blockers),
        )


def collect_inventory(
    repo: Path,
    sbom_path: Path | None,
    sbom_generator: Callable[[Path], dict[str, Any]] = generate_sbom,
    index: Index | None = None,
) -> Inventory:
    """What the project installs (ADR 0024): a given SBOM as it is; otherwise Syft's packages
    and the requirements files' pins, and, with an index, every package pip would install for
    the requirements and deploy files as of the commit's day."""
    document = load_sbom(sbom_path) if sbom_path else sbom_generator(repo)
    direct = direct_dependency_names(repo)
    listed = packages_from_sbom(document, direct)
    if sbom_path:
        return Inventory(tuple(p.model_copy(update={"found": "sbom"}) for p in listed))
    listed = tuple(p.model_copy(update={"found": "syft"}) for p in listed)
    listed, dropped = without_ranges(listed)
    read = read_requirements(repo)
    locked = read_lockfiles(repo)
    outside = {**read.outside, **locked.outside, **deploy_outside(repo)}
    if index is None:
        _warn_unpinned(listed, read)
        return Inventory(
            merge(listed, read, direct, locked=locked.packages),
            blockers=not_read(outside, read.folders),
            outside=tuple(sorted(outside)),
            notes=(*locked.notes, *dropped),
        )
    cutoff = commit_cutoff(repo)
    python = project_python(repo, cutoff)
    deploy = deploy_requirements(repo)
    itself, extras = installs_itself(repo, read.files)
    latest = python.versions[-1]
    declared = (  # a lockfile already lists what the project's own metadata asks for
        ()
        if locked.files
        else own_requirements(repo, (latest.major, latest.minor), extras, nested=not read.roots)
    )
    names = tuple(sorted({*outside, *(name for o in declared for name in o.outside)}))
    own = add_own(read, deploy, declared, needed=itself or not read.roots)
    to_resolve, deploy = own.read, own.deploy
    if locked.files:  # the lock is the record; only what it does not name is resolved
        to_resolve, deploy = not_locked(to_resolve, deploy, locked.names)
    roots = resolve_roots(to_resolve, deploy, index=index, python=python, cutoff=cutoff)
    return Inventory(
        merge(listed, read, direct | own.names, roots.packages, locked.packages),
        blockers=(*not_read(names, read.folders), *own.blockers, *roots.blockers),
        outside=names,
        python=str(python),
        cutoff=cutoff.isoformat(),
        unresolved=roots.unresolved,
        fallbacks=roots.fallbacks,
        notes=(*locked.notes, *dropped, *own.notes, *roots.notes),
    )


def collect_packages(
    repo: Path,
    sbom_path: Path | None,
    sbom_generator: Callable[[Path], dict[str, Any]] = generate_sbom,
) -> tuple[Package, ...]:
    return collect_inventory(repo, sbom_path, sbom_generator).packages


def _warn_unpinned(listed: Sequence[Package], read: RequirementsRead) -> None:
    if not read.unpinned:
        return
    names = {p.name for p in listed} | {n for n, _ in read.pins}
    missing = sorted(n for n in read.unpinned if n not in names)
    if missing:
        log.warning(
            "requirements_unpinned",
            count=len(missing),
            names=missing[:10],
            note="ranges are not installed versions; resolution is off, so they are left out",
        )


def gather_intel(
    packages: Sequence[Package], http: JsonHttp, config: IntelConfig
) -> tuple[Finding, ...]:
    osv: OSVClient | OSVSnapshot = config.osv or OSVClient(http, config.osv_url)
    ids_by_package = osv.advisory_ids(packages)
    unique_ids = sorted({i for ids in ids_by_package.values() for i in ids})
    with ThreadPoolExecutor(max_workers=config.workers) as pool:
        fetched = dict(zip(unique_ids, pool.map(osv.record, unique_ids), strict=True))
    records = {pkg: [fetched[i] for i in ids] for pkg, ids in ids_by_package.items() if ids}
    cves = {
        alias
        for recs in records.values()
        for rec in recs
        for alias in (str(rec["id"]), *(str(a) for a in rec.get("aliases") or []))
        if alias.startswith("CVE-")
    }
    kev = load_kev(http, config.kev_url)
    epss = load_epss(http, config.epss_url, cves)
    with ThreadPoolExecutor(max_workers=config.workers) as pool:
        dispute_maps = list(
            pool.map(lambda item: find_disputes(item[0], item[1], osv.record), records.items())
        )
    disputes = dict(zip(records, dispute_maps, strict=True))
    return build_findings(records, kev, epss, disputes)


def analyze(
    repo: Path,
    packages: Sequence[Package],
    findings: Sequence[Finding],
    analyzers: Analyzers,
    blockers: Sequence[str] = (),
    *,
    reach: ModuleReach | None = None,
) -> tuple[Finding, ...]:
    """Attach evidence to every finding: Level 0 clears, otherwise a fix-commit shortlist.

    `reach` knows of more ways to load a module than the package closure does, so a package with
    a module in it is not cleared here (ADR 0032).
    """
    trees, failures = analyzers.store.get_many(packages, workers=analyzers.workers)
    packaged = reachability(
        scan_project(repo), trees, failures, deploy_packages(repo, trees), blockers
    )
    if reach is None:
        reach = module_closure(repo, packages, analyzers, blockers)
    loaded = reach.loaded_packages()
    built = run_in_build(repo, trees)
    decisions = {
        p: level0(p, packaged, trees, failures, built, loaded=loaded)
        for p in {f.package for f in findings}
    }
    pending = [f for f in findings if not decisions[f.package].cleared]
    if isinstance(analyzers.fetcher, GitFixFetcher):
        analyzers.fetcher.prefetch({c for f in pending for c in f.advisory.fix_commits})

    def evidence_for(finding: Finding) -> Finding:
        decision = decisions[finding.package]
        if decision.cleared:
            return finding.model_copy(
                update={
                    "verdict": Verdict.NOT_AFFECTED,
                    "justification": NOT_IN_EXECUTE_PATH,
                    "evidence": Evidence(
                        level=Level.L0_NOT_IMPORTED,
                        checks_passed=decision.checks,
                        notes=decision.notes,
                    ),
                }
            )
        tree = trees.get(finding.package)
        if tree is None:
            reason = failures.get(finding.package, "package source unavailable")
            evidence = Evidence(level=Level.L3_NONE, notes=(*decision.notes, reason))
            return finding.model_copy(update={"evidence": evidence})
        shortlist = build_shortlist(finding.advisory, tree, analyzers.fetcher)
        evidence = Evidence(
            level=shortlist.level,
            candidates=shortlist.candidates,
            changed_modules=shortlist.changed_modules,
            fix_commits=shortlist.fix_commits,
            native_changes=shortlist.native_changes,
            notes=(*decision.notes, *shortlist.notes),
        )
        return finding.model_copy(update={"evidence": evidence})

    with ThreadPoolExecutor(max_workers=analyzers.workers) as pool:
        return tuple(pool.map(evidence_for, findings))


def needs_selection(finding: Finding) -> bool:
    evidence = finding.evidence
    return bool(evidence and evidence.level is Level.L1_SYMBOL and evidence.candidates)


def select_symbols(
    findings: Sequence[Finding], stack: ModelStack, workers: int | None = None
) -> tuple[Finding, ...]:
    """Ask the model to pick the vulnerable function(s) for every L1 finding, then verify."""

    def one(finding: Finding) -> Finding:
        if not needs_selection(finding):
            return finding
        try:
            outcome: Verified | Rejected = verify(pick_symbols(finding, stack.caller), finding)
        except BudgetExceededError as exc:
            return _note(finding, f"{PICK_SKIPPED}: {exc}")
        except ModelError as exc:
            return _note(finding, f"{PICK_FAILED}: {exc}")
        return apply_outcome(finding, outcome, f"{stack.label} / symbol_pick.v1")

    with ThreadPoolExecutor(max_workers=workers or stack.workers) as pool:
        return tuple(pool.map(one, findings))


def _note(finding: Finding, note: str) -> Finding:
    if finding.evidence is None:
        return finding
    evidence = finding.evidence.model_copy(update={"notes": (*finding.evidence.notes, note)})
    return finding.model_copy(update={"evidence": evidence})


def selection_counts(findings: Sequence[Finding]) -> dict[str, int]:
    counts = {"picked": 0, "none_match": 0, "rejected": 0, "failed": 0}
    for finding in findings:
        evidence = finding.evidence
        if evidence is None or evidence.level is not Level.L1_SYMBOL:
            continue
        notes = " ".join(evidence.notes)
        if evidence.vulnerable_symbols:
            counts["picked"] += 1
        elif "none of the changed functions" in notes:
            counts["none_match"] += 1
        elif "rejected by verifier" in notes:
            counts["rejected"] += 1
        elif "symbol selection" in notes:
            counts["failed"] += 1
    return counts


def level_counts(findings: Sequence[Finding]) -> dict[str, int]:
    counts = {level.value: 0 for level in Level}
    for finding in findings:
        if finding.evidence is not None:
            counts[finding.evidence.level.value] += 1
    return counts


def module_closure(
    repo: Path,
    packages: Sequence[Package],
    analyzers: Analyzers,
    blockers: Sequence[str] = (),
    outside: Sequence[str] = (),
) -> ModuleReach:
    trees, failures = analyzers.store.get_many(packages, workers=analyzers.workers)
    needs = {package: analyzers.store.requires(package) for package in failures}
    return module_reachability(repo, trees, failures, blockers, needs, outside=outside)


def prove(
    repo: Path,
    packages: Sequence[Package],
    findings: Sequence[Finding],
    analyzers: Analyzers,
    model: ModelStack | None = None,
    *,
    trace: bool = True,
    reach: ModuleReach | None = None,
    traces: list[TraceRecord] | None = None,
    learned: list[Learned] | None = None,
) -> tuple[Finding, ...]:
    """Clear alerts whose vulnerable module is never loaded; find call paths to verified picks.
    Every trace loop's record is added to `traces`, and what they settled to `learned`, when
    given."""
    if reach is None:
        reach = module_closure(repo, packages, analyzers)
    cleared = tuple(clear_by_module(f, reach) for f in findings)
    if not trace or model is None:
        return cleared
    pending = [
        f for f in cleared if f.verdict is None and f.evidence and f.evidence.vulnerable_symbols
    ]
    if not pending:
        return cleared
    index = CodeIndex(reach)
    tracer = Tracer(
        index,
        registry_edges(index),
        model.tracer,
        model.target_budget,
        investigate=model.investigate,
    )
    label = f"{model.trace_label} / {TRACE_PROMPT}"
    budget_note: list[str] = []

    def one(finding: Finding) -> Finding:
        evidence = finding.evidence
        if finding.verdict is not None or evidence is None or not evidence.vulnerable_symbols:
            return finding
        if budget_note:
            return _note(finding, budget_note[0])
        finding, stopped = _trace_picks(finding, index, tracer, label)
        if stopped:
            budget_note.append(stopped)
        return finding

    # one at a time, in report order: a hop approved in one review is reused by later paths,
    # so the order must be fixed for runs (and their recordings) to be reproducible
    proved = tuple(one(f) for f in cleared)
    if traces is not None:
        traces.extend(tracer.records)
    if learned is not None:
        learned.append(tracer.learned)
    return proved


def _trace_picks(
    finding: Finding, index: CodeIndex, tracer: Tracer, label: str
) -> tuple[Finding, str | None]:
    """Trace the finding's picks until one has a path; with the note that ended it early, if the
    run's token budget did."""
    assert finding.evidence is not None  # noqa: S101 - checked by callers
    for symbol in finding.evidence.vulnerable_symbols[:MAX_PICKS]:
        module = index.module_of(symbol)
        if module is None or not index.reach.is_reached(module):
            continue
        try:
            outcome = tracer.trace(symbol)
        except BudgetExceededError as exc:
            note = f"{TRACE_SKIPPED}: {exc}"
            return _note(finding, note), note
        finding = apply_trace(finding, symbol, outcome, label)
        if outcome.path is not None:
            break
    return finding, None


def can_investigate(finding: Finding) -> bool:
    """An open alert with a function to trace, or changed functions to pick one from."""
    evidence = finding.evidence
    return (
        finding.verdict is None
        and evidence is not None
        and (bool(evidence.vulnerable_symbols) or needs_selection(finding))
    )


def investigate(
    finding: Finding, reach: ModuleReach, model: ModelStack, learned: Learned
) -> tuple[Finding, tuple[TraceRecord, ...]]:
    """Trace one open alert after its scan, picking its functions first if the scan did not.

    It starts from a copy of what the scan's loops settled, and what it settles itself is
    dropped, so neither the scan nor a replay of it changes. It can prove an alert reachable;
    it never clears one, since a model's pick must not (ADR 0020).
    """
    if finding.evidence is not None and not finding.evidence.vulnerable_symbols:
        [finding] = select_symbols([finding], model, workers=1)
    if finding.evidence is None or not finding.evidence.vulnerable_symbols:
        return finding, ()
    index = CodeIndex(reach)
    tracer = Tracer(
        index, registry_edges(index), model.tracer, model.target_budget, learned=learned
    )
    for symbol in finding.evidence.vulnerable_symbols[:MAX_PICKS]:
        module = index.module_of(symbol)
        if module is None or not reach.is_reached(module):
            finding = _note(finding, f"{symbol}: not in code the project loads, so not traced")
    finding, _ = _trace_picks(finding, index, tracer, f"{model.trace_label} / {TRACE_PROMPT}")
    return finding, tuple(tracer.records)


def verdict_counts(findings: Sequence[Finding]) -> dict[str, int]:
    """How each alert stands: cleared (and how), proven reachable (and how), or open."""
    counts = {
        "cleared_package": 0,
        "cleared_module": 0,
        "path_certain": 0,
        "path_reviewed": 0,
        "open": 0,
        "open_probably_not_loaded": 0,  # a part of `open`, not one more outcome
    }
    for finding in findings:
        checks = finding.evidence.checks_passed if finding.evidence else ()
        if finding.verdict is Verdict.NOT_AFFECTED:
            counts["cleared_module" if MODULE_NOT_LOADED in checks else "cleared_package"] += 1
        elif finding.verdict is Verdict.AFFECTED:
            counts["path_reviewed" if PATH_REVIEWED in checks else "path_certain"] += 1
        else:
            counts["open"] += 1
            counts["open_probably_not_loaded"] += finding.probably_not_loaded is not None
    return counts


def scan(
    repo: Path,
    *,
    http: JsonHttp,
    config: IntelConfig,
    analyzers: Analyzers | None = None,
    model: ModelStack | None = None,
    sbom_path: Path | None = None,
    source: str | None = None,
    commit: str | None = None,
    sbom_generator: Callable[[Path], dict[str, Any]] = generate_sbom,
    trace: bool = True,
    progress: Callable[[str], None] | None = None,
    index: Index | None = None,
) -> ScanResult:
    """Run every stage; `progress` hears each stage's name as it starts (see STAGES)."""
    timings: dict[str, float] = {}
    tell = progress or (lambda _: None)
    tell("ingest")
    started = time.perf_counter()
    inventory = collect_inventory(repo, sbom_path, sbom_generator, index)
    packages = inventory.packages
    timings["ingest"] = time.perf_counter() - started
    log.info("ingest_done", packages=len(packages), direct=sum(p.direct for p in packages))

    tell("intel")
    started = time.perf_counter()
    findings = gather_intel(packages, http, config)
    timings["intel"] = time.perf_counter() - started
    log.info("intel_done", findings=len(findings), kev=sum(f.signals.in_kev for f in findings))

    reach: ModuleReach | None = None
    if analyzers is not None and findings:
        tell("analyze")
        started = time.perf_counter()
        reach = module_closure(repo, packages, analyzers, inventory.blockers, inventory.outside)
        findings = analyze(repo, packages, findings, analyzers, inventory.blockers, reach=reach)
        timings["analyze"] = time.perf_counter() - started
        log.info("analyze_done", **level_counts(findings))

    if model is not None and any(needs_selection(f) for f in findings):
        tell("select")
        started = time.perf_counter()
        findings = select_symbols(findings, model)
        timings["select"] = time.perf_counter() - started
        log.info("select_done", **selection_counts(findings))

    closure: ModuleClosure | None = None
    traces: list[TraceRecord] = []
    learned: list[Learned] = []
    if analyzers is not None and reach is not None:
        tell("prove")
        started = time.perf_counter()
        closure = ModuleClosure.of(reach)
        findings = prove(
            repo,
            packages,
            findings,
            analyzers,
            model,
            trace=trace,
            reach=reach,
            traces=traces,
            learned=learned,
        )
        timings["prove"] = time.perf_counter() - started
        log.info("prove_done", **verdict_counts(findings))

    return ScanResult(
        source=source or str(repo),
        commit=commit,
        packages=packages,
        findings=findings,
        timings_s=timings,
        closure=closure,
        inventory=inventory,
        traces=tuple(traces),
        learned=learned[0] if learned else Learned(),
    )
