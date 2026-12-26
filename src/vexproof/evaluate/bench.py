"""The benchmark: scans of the dataset's projects scored against the harness's observations.

The dataset is py-reachability-bench: `projects.yaml` pins the projects, and its harness writes
`observations/<name>/sweep.json` and `workload.json`, the two production-shaped runs that may
contradict a clear (ADR 0019). This module only reads files; the command line runs the scans.

The false-clear rate gets two approximate 95% upper bounds, assuming independent units: per
clear, and per group, the headline. A group joins clears that share a deciding module within
one package version, transitively and across projects (ADR 0019, docs/design.md "Statistics"):
a closure error is a missing rule for how one module loads, and every clear resting on that
module fails with it. A module-level clear is decided by every module its fix changes; a
package-level clear (the package is never imported) by every module of the package, so it joins
any group of the same package version.

Where the dataset has advisory labels (`labels/<name>.yaml`, each confirmed by a second method),
they are a second, independent check. A clear on an advisory labelled reachable is a wrong
clear, as a contradicted one is. A reachable label with no alert at all is a vulnerability the
scan never raised, which no false-clear figure can show.

A second figure is kept apart from the false-clear rate (ADR 0028). For many open alerts the
scan says "never loaded by your code" and still refuses to clear, because something could load a
module it cannot see. The same runs and labels check that claim, with the same groups and bounds.
A wrong one is no wrong clear: the alert was left open.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

import yaml
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from vexproof.domain import (
    PICK_FAILED,
    PICK_SKIPPED,
    TRACE_SKIPPED,
    Finding,
    Level,
    Verdict,
)
from vexproof.errors import IngestError
from vexproof.evaluate.score import Evaluation, Observation, ScanRecord, evaluate, load_observation
from vexproof.evidence.clear import NEVER_LOADED, relevant_modules

ClearKind = Literal["module", "package"]
RUNS = ("sweep", "workload")
BY_HAND = "hand"  # the selection of a project a person picked, not a rule
_NO_ANSWER = (PICK_FAILED, PICK_SKIPPED, TRACE_SKIPPED)
MISS = 0.05  # the chance left that the true rate is over a 95% bound
SHOWN = 4  # deciding modules listed per group in the report


@dataclass(frozen=True)
class BenchProject:
    name: str
    repo: str
    commit: str
    role: str
    selection: str


def load_projects(dataset: Path, role: str) -> tuple[BenchProject, ...]:
    """The pinned projects with this role, in the file's order."""
    try:
        data = yaml.safe_load((dataset / "projects.yaml").read_text(encoding="utf-8"))
        rows = data["projects"]
        return tuple(
            BenchProject(p["name"], p["repo"], p["commit"], p["role"], str(p["selection"]))
            for p in rows
            if p["role"] == role
        )
    except (OSError, yaml.YAMLError, KeyError, TypeError) as exc:
        raise IngestError(f"not a py-reachability-bench dataset at {dataset}: {exc}") from exc


def load_runs(folder: Path) -> tuple[Observation, ...]:
    """The project's sweep and workload observations, or none: then it has no run-time check.

    The dataset keeps a project the harness can't run and reports its clears as unchecked, so
    that the set isn't biased toward projects that are easy to run (its SELECTION.md).
    """
    return tuple(
        load_observation(json.loads(path.read_text(encoding="utf-8")))
        for kind in RUNS
        if (path := folder / f"{kind}.json").is_file()
    )


def require_material(
    material: Iterable[tuple[BenchProject, Sequence[Observation], Sequence[Label] | None]],
    allowed: Collection[str],
) -> None:
    """Refuse a held-out run that lacks what it is checked against (ADR 0028).

    Without it the clears are reported as unchecked, and the only run there is would be spent on
    a wrong path. Every project needs both observations and every project chosen by rule needs
    labels, unless it is named in `allowed`: a gap that Curation has explained.
    """
    gaps = []
    for project, runs, labels in material:
        lacks = ["observations"] if len(runs) < len(RUNS) else []
        if labels is None and project.selection != BY_HAND:
            lacks.append("labels")
        if lacks and project.name not in allowed:
            gaps.append(f"{project.name} ({' and '.join(lacks)})")
    if gaps:
        raise IngestError(
            f"nothing was scanned: {len(gaps)} held-out projects lack material: {', '.join(gaps)}."
            " Pass the sealed folders with --observations and --labels, and name a project whose"
            " gap is explained with --allow-missing"
        )


def merge(runs: Sequence[Observation]) -> Observation:
    """One observation holding everything any production-shaped run loaded or executed."""
    owners: dict[str, set[str]] = {}
    for run in runs:
        for dist, modules in run.module_distributions.items():
            owners.setdefault(dist, set()).update(modules)
    return Observation(
        workload=" + ".join(r.workload for r in runs),
        python=runs[0].python,
        packages={k: v for r in runs for k, v in r.packages.items()},
        seconds=sum(r.seconds for r in runs),
        loaded_modules=frozenset().union(*(r.loaded_modules for r in runs)),
        executed_functions=frozenset().union(*(r.executed_functions for r in runs)),
        module_distributions={d: tuple(sorted(ms)) for d, ms in sorted(owners.items())},
    )


_NO_RUN = Observation(
    workload="none", python="", loaded_modules=frozenset(), executed_functions=frozenset()
)


@dataclass(frozen=True)
class Clear:
    project: str
    finding: Finding
    kind: ClearKind
    modules: frozenset[str]  # deciding modules; empty for a package-level clear
    loaded: tuple[str, ...]  # deciding modules that loaded: any one contradicts the clear

    @property
    def contradicted(self) -> bool:
        return bool(self.loaded)

    @property
    def version(self) -> tuple[str, str]:
        return (self.finding.package.name, self.finding.package.version)


def check_clear(project: str, finding: Finding, observation: Observation) -> Clear:
    evidence = finding.evidence
    if evidence is not None and evidence.level is Level.L0_NOT_IMPORTED:
        loaded = observation.module_distributions.get(finding.package.name, ())
        return Clear(project, finding, "package", frozenset(), tuple(sorted(loaded)))
    modules = frozenset(relevant_modules(finding) or ())
    if not modules:
        raise IngestError(f"{finding.id}: a clear with no deciding modules")
    loaded = tuple(sorted(m for m in modules if m in observation.loaded_modules))
    return Clear(project, finding, "module", modules, loaded)


def group_clears(clears: Iterable[Clear]) -> tuple[tuple[Clear, ...], ...]:
    """ADR 0019 groups, largest first: clears sharing a deciding module in one package version."""
    items = list(clears)
    parent = list(range(len(items)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        parent[find(i)] = find(j)

    first_by_key: dict[tuple[str, str, str], int] = {}
    by_version: dict[tuple[str, str], list[int]] = {}
    for i, clear in enumerate(items):
        by_version.setdefault(clear.version, []).append(i)
        for module in clear.modules:
            union(i, first_by_key.setdefault((*clear.version, module), i))
    for members in by_version.values():
        # a package-level clear is decided by every module of its package version
        if any(items[i].kind == "package" for i in members):
            for i in members:
                union(i, members[0])
    groups: dict[int, list[Clear]] = {}
    for i, clear in enumerate(items):
        groups.setdefault(find(i), []).append(clear)
    return tuple(
        sorted((tuple(g) for g in groups.values()), key=lambda g: (-len(g), g[0].finding.id))
    )


@dataclass(frozen=True)
class Label:
    """One advisory label from the dataset (its labels/README.md), as bench uses it."""

    advisory: str
    ids: frozenset[str]  # the advisory and its aliases
    package: str  # PEP 503 name
    value: str  # reachable | not-reachable | unknown
    scope: str  # function | module | none


def _pep503(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def load_labels(path: Path) -> tuple[Label, ...] | None:
    """A project's labels file, or None if it has none. A label with no second method is not
    used, as the dataset's labels/README.md says."""
    if not path.is_file():
        return None
    try:
        rows = yaml.safe_load(path.read_text(encoding="utf-8"))["labels"]
        labels = []
        for row in rows:
            second = row.get("second_method") or {}
            if not (second.get("method") and second.get("result")):
                continue
            labels.append(
                Label(
                    advisory=row["advisory"],
                    ids=frozenset({row["advisory"], *(row.get("aliases") or ())}),
                    package=_pep503(row["package"]),
                    value=row["label"],
                    scope=(row.get("vulnerable") or {}).get("scope") or "function",
                )
            )
        return tuple(labels)
    except (OSError, yaml.YAMLError, KeyError, TypeError, AttributeError) as exc:
        raise IngestError(f"not a labels file at {path}: {exc}") from exc


def _finding_keys(finding: Finding) -> set[tuple[str, str]]:
    name = _pep503(finding.package.name)
    return {(i, name) for i in (finding.advisory.id, *finding.advisory.aliases)}


@dataclass(frozen=True)
class LabelCheck:
    """A project's scan read against its labels."""

    used: int  # labels with a second method
    agree: tuple[Finding, ...]  # clears on an advisory labelled not-reachable
    wrong: tuple[Finding, ...]  # clears on an advisory labelled reachable
    undecided: tuple[Finding, ...]  # clears labelled unknown, or not labelled
    open_not_reachable: int  # open alerts labelled not-reachable: clears still to be had
    affected_not_reachable: tuple[Finding, ...]  # reported reachable, labelled not-reachable
    not_raised: tuple[Label, ...]  # labels in scope that match no alert of the scan
    affected_reachable: int = 0  # reported reachable, labelled reachable
    open_reachable: tuple[Finding, ...] = ()  # left open, labelled reachable: paths still to find

    @property
    def missed_reachable(self) -> tuple[Label, ...]:
        """Reachable advisories the scan never raised: unseen, not cleared."""
        return tuple(label for label in self.not_raised if label.value == "reachable")


def _value(matched: Sequence[Label]) -> str | None:
    """What the labels matching one alert say, read cautiously when several match (records
    the dataset keeps apart that the scan's advisory joins): reachable if any says so,
    not-reachable only if all do."""
    values = {label.value for label in matched}
    if "reachable" in values:
        return "reachable"
    return "not-reachable" if values == {"not-reachable"} else (None if not values else "unknown")


def check_labels(findings: Sequence[Finding], labels: Sequence[Label]) -> LabelCheck:
    index: dict[tuple[str, str], list[Label]] = {}
    for label in labels:
        for i in label.ids:
            index.setdefault((i, label.package), []).append(label)
    agree: list[Finding] = []
    wrong: list[Finding] = []
    undecided: list[Finding] = []
    open_not_reachable = 0
    affected_not_reachable: list[Finding] = []
    affected_reachable = 0
    open_reachable: list[Finding] = []
    raised: set[str] = set()
    for f in findings:
        matched = {
            f"{lb.advisory}:{lb.package}": lb for k in _finding_keys(f) for lb in index.get(k, ())
        }
        raised.update(matched)
        value = _value(list(matched.values()))
        if f.verdict is Verdict.NOT_AFFECTED:
            if value == "not-reachable":
                agree.append(f)
            elif value == "reachable":
                wrong.append(f)
            else:
                undecided.append(f)
        elif f.verdict is None and value == "not-reachable":
            open_not_reachable += 1
        elif f.verdict is None and value == "reachable":
            open_reachable.append(f)
        elif f.verdict is Verdict.AFFECTED and value == "not-reachable":
            affected_not_reachable.append(f)
        elif f.verdict is Verdict.AFFECTED and value == "reachable":
            affected_reachable += 1
    not_raised = tuple(
        label
        for label in labels
        if label.scope != "none" and f"{label.advisory}:{label.package}" not in raised
    )
    return LabelCheck(
        len(labels),
        tuple(agree),
        tuple(wrong),
        tuple(undecided),
        open_not_reachable,
        tuple(affected_not_reachable),
        not_raised,
        affected_reachable,
        tuple(open_reachable),
    )


def upper_bound(trials: int, failures: int = 0) -> float:
    """Exact one-sided 95% upper bound (Clopper-Pearson) on a rate with this many failures."""
    if failures >= trials:
        return 1.0
    if failures == 0:
        return float(1 - MISS ** (1 / trials))

    def at_most(rate: float) -> float:
        """The chance of seeing `failures` or fewer at this rate; it falls as the rate rises."""
        return sum(
            math.exp(
                math.lgamma(trials + 1)
                - math.lgamma(k + 1)
                - math.lgamma(trials - k + 1)
                + k * math.log(rate)
                + (trials - k) * math.log1p(-rate)
            )
            for k in range(failures + 1)
        )

    low, high = failures / trials, 1.0
    for _ in range(60):
        middle = (low + high) / 2
        if middle in (low, high):
            break
        low, high = (middle, high) if at_most(middle) > MISS else (low, middle)
    return high


def sample(projects: Sequence[BenchProject], size: int) -> tuple[BenchProject, ...]:
    """The `size` projects chosen by rule whose pinned commits have the lowest SHA (ADR 0028).

    The pins were published before this rule was written, and a SHA says nothing about the code,
    so nobody can pick easy projects. One that later fails keeps its place: nothing replaces it.
    """
    by_rule = sorted((p for p in projects if p.selection != BY_HAND), key=lambda p: p.commit)
    if not 0 < size <= len(by_rule):
        raise IngestError(f"cannot take {size} of {len(by_rule)} projects chosen by rule")
    return tuple(by_rule[:size])


def in_scope(
    projects: tuple[BenchProject, ...], size: int | None
) -> tuple[tuple[BenchProject, ...], str]:
    """The projects to score, and what the report calls them when they are a sample."""
    if size is None:
        return projects, ""
    of = sum(p.selection != BY_HAND for p in projects)
    return sample(projects, size), (
        f"the {size} with the lowest commit SHA of {of} chosen by rule (ADR 0028)"
    )


@dataclass(frozen=True)
class ProjectResult:
    project: BenchProject
    evaluation: Evaluation
    clears: tuple[Clear, ...]
    coverage: Mapping[str, Mapping[str, Any]]  # per run kind: the harness's coverage figures
    unchecked: tuple[Finding, ...] = ()  # clears with no run to check them against
    labels: LabelCheck | None = None  # None: the dataset has no labels for this project
    # clears on a package version no run installed: the scan counts more deployments than the
    # harness ran (a Dockerfile's extra installs), and no run can contradict these
    unobserved: tuple[Finding, ...] = ()
    model_errors: int = 0  # model calls that failed or were declined: alerts left with no answer
    held: tuple[Clear, ...] = ()  # open alerts called never loaded, checked as clears are
    held_unchecked: int = 0  # those with no run that installed their package version


@dataclass(frozen=True)
class FailedProject:
    """A project vexproof could not scan or score: reported by name, in no figure."""

    project: BenchProject
    error: str


@dataclass(frozen=True)
class BenchResult:
    role: str
    projects: tuple[ProjectResult, ...]
    groups: tuple[tuple[Clear, ...], ...]
    advisories: str = "the live OSV API"
    failed: tuple[FailedProject, ...] = ()
    scope: str = ""  # which of the dataset's projects these are, when not all of them

    @property
    def clears(self) -> tuple[Clear, ...]:
        return tuple(c for p in self.projects for c in p.clears)

    @property
    def contradicted(self) -> tuple[Clear, ...]:
        return tuple(c for c in self.clears if c.contradicted)

    @property
    def unchecked(self) -> tuple[Finding, ...]:
        """Clears of projects with no run-time check: reported, never counted in a bound."""
        return tuple(f for p in self.projects for f in p.unchecked)

    @property
    def unchecked_projects(self) -> tuple[str, ...]:
        return tuple(p.project.name for p in self.projects if p.unchecked)

    @property
    def unobserved(self) -> tuple[Finding, ...]:
        """Clears on package versions no run installed: reported, never counted in a bound."""
        return tuple(f for p in self.projects for f in p.unobserved)

    @property
    def contradicted_groups(self) -> int:
        return sum(1 for g in self.groups if any(c.contradicted for c in g))

    @property
    def closure_missed(self) -> int:
        return sum(len(p.evaluation.closure.missed) for p in self.projects if p.evaluation.closure)

    @property
    def labelled(self) -> tuple[tuple[str, LabelCheck], ...]:
        """The projects that have labels, with what their labels say."""
        return tuple((p.project.name, p.labels) for p in self.projects if p.labels is not None)

    @property
    def labelled_reachable(self) -> tuple[tuple[str, Finding], ...]:
        """Clears on an advisory labelled reachable: wrong clears, as contradicted ones are."""
        return tuple((name, f) for name, check in self.labelled for f in check.wrong)

    @property
    def missed_reachable(self) -> tuple[tuple[str, Label], ...]:
        """Advisories labelled reachable that the scan never raised."""
        return tuple((name, lb) for name, check in self.labelled for lb in check.missed_reachable)

    @property
    def false_alarms(self) -> tuple[tuple[str, Finding], ...]:
        """Alerts reported reachable that the labels say are not: the safe direction, but noise."""
        return tuple((n, f) for n, check in self.labelled for f in check.affected_not_reachable)

    @property
    def open_reachable(self) -> tuple[tuple[str, Finding], ...]:
        """Alerts left open that the labels say are reachable: the paths still to find."""
        return tuple((n, f) for n, check in self.labelled for f in check.open_reachable)

    @property
    def sound(self) -> bool:
        return not self.contradicted and not self.closure_missed and not self.labelled_reachable

    @property
    def _wrong_uncounted(self) -> int:
        """Clears labelled reachable that no run could check, so they are in no group."""
        counted = {(c.project, c.finding.id) for c in self.clears}
        return sum((name, f.id) not in counted for name, f in self.labelled_reachable)

    def is_wrong(self, clear: Clear) -> bool:
        return clear.contradicted or any(
            (name, f.id) == (clear.project, clear.finding.id) for name, f in self.labelled_reachable
        )

    @property
    def wrong_clears(self) -> int:
        """Clears a run contradicts or a label calls reachable, each counted once."""
        return sum(self.is_wrong(c) for c in self.clears) + self._wrong_uncounted

    @property
    def wrong_groups(self) -> int:
        """Groups with a wrong clear. A wrong clear in no group counts as a group of its own."""
        return sum(any(self.is_wrong(c) for c in g) for g in self.groups) + self._wrong_uncounted

    @property
    def clear_bound(self) -> float:
        return upper_bound(len(self.clears) + self._wrong_uncounted, self.wrong_clears)

    @property
    def group_bound(self) -> float:
        return upper_bound(len(self.groups) + self._wrong_uncounted, self.wrong_groups)

    @property
    def tiers(self) -> tuple[tuple[str, BenchResult], ...]:
        """The result for each way projects were chosen, chosen by rule first. Groups are worked
        out again inside each, so a group that spans two tiers counts once in both."""
        chosen = {p.project.selection for p in self.projects}
        chosen |= {f.project.selection for f in self.failed}
        return tuple(
            (
                selection,
                score(
                    self.role,
                    [p for p in self.projects if p.project.selection == selection],
                    self.advisories,
                    [f for f in self.failed if f.project.selection == selection],
                ),
            )
            for selection in sorted(chosen, key=lambda s: (s == BY_HAND, s))
        )

    def _claims(self, *, clears: bool) -> BenchResult:
        projects = []
        for p in self.projects:
            labels = p.labels
            if labels is not None:
                reachable = {f.id for f in labels.open_reachable}
                wrong = tuple(c.finding for c in p.held if c.finding.id in reachable)
                labels = replace(labels, wrong=(*(labels.wrong if clears else ()), *wrong))
            shown = (*p.clears, *p.held) if clears else p.held
            projects.append(replace(p, clears=shown, held=(), labels=labels))
        return score(self.role, projects, self.advisories, self.failed)

    @property
    def held(self) -> BenchResult:
        """The open alerts called never loaded, scored as if each were a clear. A figure about the
        analysis, never part of the false-clear rate (ADR 0028)."""
        return self._claims(clears=False)

    @property
    def never_loaded(self) -> BenchResult:
        """Every never-loaded claim, cleared or left open."""
        return self._claims(clears=True)

    @property
    def held_unchecked(self) -> int:
        return sum(p.held_unchecked for p in self.projects)

    @property
    def mixed(self) -> bool:
        """Some projects were chosen by rule and some by hand, so one figure must not pool them."""
        return len(self.tiers) > 1

    @property
    def model_errors(self) -> tuple[tuple[str, int], ...]:
        return tuple((p.project.name, p.model_errors) for p in self.projects if p.model_errors)


def score_project(
    project: BenchProject,
    record: ScanRecord,
    runs: Sequence[Observation],
    labels: Sequence[Label] | None = None,
    model_errors: int = 0,
) -> ProjectResult:
    cleared = tuple(f for f in record.findings if f.verdict is Verdict.NOT_AFFECTED)
    checked = None if labels is None else check_labels(record.findings, labels)
    claims = [f for f in record.findings if _held(f)]
    if not runs:
        return ProjectResult(
            project,
            evaluate(record, _NO_RUN),
            (),
            {},
            cleared,
            checked,
            model_errors=model_errors,
            held_unchecked=len(claims),
        )
    observation = merge(runs)
    installed = _installed(observation)
    unobserved = tuple(f for f in cleared if installed is not None and not _ran(f, installed))
    clears = tuple(
        check_clear(project.name, f, observation) for f in cleared if f not in unobserved
    )
    held = tuple(
        check_clear(project.name, f, observation)
        for f in claims
        if installed is None or _ran(f, installed)
    )
    coverage = {
        "sweep" if r.workload == "import_sweep.py" else "workload": r.coverage
        for r in runs
        if r.coverage
    }
    return ProjectResult(
        project,
        evaluate(record, observation),
        clears,
        coverage,
        (),
        checked,
        unobserved,
        model_errors,
        held,
        len(claims) - len(held),
    )


def _held(finding: Finding) -> bool:
    """An open alert whose vulnerable modules the scan calls never loaded, without clearing it."""
    return (
        finding.verdict is None
        and finding.evidence is not None
        and any(note.startswith(NEVER_LOADED) for note in finding.evidence.notes)
        and bool(relevant_modules(finding))
    )


def count_model_errors(scan: Mapping[str, Any]) -> int:
    """Model calls with no answer in a saved scan, reviews and picks: an API error, a refusal, or
    a budget that was already spent."""
    stops = (scan.get("traces") or {}).get("stops") or {}
    picks = sum(
        any(str(note).startswith(_NO_ANSWER) for note in (f.get("evidence") or {}).get("notes", ()))
        for f in scan.get("findings") or ()
    )
    return int(stops.get("model_error", 0)) + picks


def _installed(observation: Observation) -> dict[str, str] | None:
    """{canonical name: version} the runs installed; None if they did not record it."""
    if not observation.packages:
        return None
    return {str(canonicalize_name(n)): v for n, v in observation.packages.items()}


def _ran(finding: Finding, installed: Mapping[str, str]) -> bool:
    """The finding's package, at its version, was installed in a run."""
    version = installed.get(str(canonicalize_name(finding.package.name)))
    if version is None:
        return False
    try:
        return Version(version) == Version(finding.package.version)
    except InvalidVersion:
        return version == finding.package.version


def score(
    role: str,
    projects: Sequence[ProjectResult],
    advisories: str = "the live OSV API",
    failed: Sequence[FailedProject] = (),
    scope: str = "",
) -> BenchResult:
    groups = group_clears(c for p in projects for c in p.clears)
    return BenchResult(role, tuple(projects), groups, advisories, tuple(failed), scope)


def _pct(value: float) -> str:
    return f"{100 * value:.1f}%"


def _failed_row(result: BenchResult) -> list[str]:
    if not result.failed:
        return []
    names = ", ".join(f.project.name for f in result.failed)
    return [f"| Projects that failed, in no figure here | {len(result.failed)} ({names}) |"]


def _error_row(result: BenchResult) -> list[str]:
    if not result.model_errors:
        return []
    names = ", ".join(f"{name} {count}" for name, count in result.model_errors)
    return [f"| Model calls with no answer | {sum(n for _, n in result.model_errors)} ({names}) |"]


def _tier_section(result: BenchResult) -> list[str]:
    """The figures for projects chosen by rule and by hand, when the run has both."""
    if not result.mixed:
        return []
    lines = [
        "",
        "## By how the projects were chosen",
        "",
        "Projects picked by hand may be unlike the ones a rule finds, so the headline is the"
        " figure for projects chosen by rule.",
        "",
        "| Selection | Projects | Failed | Alerts | Clears | Groups | Wrong clears "
        "| Wrong groups | Upper bound per group | Upper bound per clear |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for selection, tier in result.tiers:
        lines.append(
            f"| {selection}{'' if selection == BY_HAND else ' (headline)'} "
            f"| {len(tier.projects)} | {len(tier.failed)} "
            f"| {sum(p.evaluation.alerts for p in tier.projects)} "
            f"| {len(tier.clears)} | {len(tier.groups)} | {tier.wrong_clears} "
            f"| {tier.wrong_groups} | {_pct(tier.group_bound)} | {_pct(tier.clear_bound)} |"
        )
    return lines


def _never_loaded_section(result: BenchResult) -> list[str]:
    """The second figure (ADR 0028): the analysis checked where the scan did not trust it alone."""
    held = result.held
    rows = [("Left open", held)]
    if result.mixed:
        rows += [(f"Left open, {selection}", tier) for selection, tier in held.tiers]
    rows.append(("Left open and cleared together", result.never_loaded))
    lines = [
        "",
        "## Never loaded, but left open",
        "",
        'For these alerts vexproof says "never loaded by your code" and still does not clear'
        " them. This checks that claim. It is **not** a false-clear rate: nobody was told that"
        " these are safe (ADR 0028).",
        "",
        "| Alerts | Checked | Groups | Wrong | Wrong groups | Upper bound per group |",
        "| --- | --- | --- | --- | --- | --- |",
        *(
            f"| {name} | {len(r.clears)} | {len(r.groups)} | {r.wrong_clears} | {r.wrong_groups} "
            f"| {_pct(r.group_bound)} |"
            for name, r in rows
        ),
    ]
    if result.held_unchecked:
        lines += [
            "",
            f"{result.held_unchecked} more had no run that installed their package version, so"
            " nothing could check them.",
        ]
    wrong = [
        f"- {c.project}: {c.finding.advisory.id} in {c.finding.package.name} "
        f"{c.finding.package.version}: "
        + (f"loaded {', '.join(c.loaded[:5])}" if c.contradicted else "labelled reachable")
        for c in held.clears
        if held.is_wrong(c)
    ]
    return lines + (["", *wrong] if wrong else [])


def _failed_section(result: BenchResult) -> list[str]:
    if not result.failed:
        return []
    return [
        "",
        "## Projects that failed",
        "",
        *(f"- {f.project.name} ({f.project.selection}): {f.error}" for f in result.failed),
    ]


def _coverage(cov: Mapping[str, Any] | None, done: str, total: str) -> str:
    if not cov or not cov.get(total):
        return "-"
    return f"{cov.get(done)}/{cov.get(total)}"


def _label_rows(result: BenchResult) -> list[str]:
    if not result.labelled:
        return []
    names = ", ".join(name for name, _ in result.labelled)
    return [
        f"| Clears on an advisory labelled reachable ({names}) "
        f"| {len(result.labelled_reachable)} |",
        f"| Advisories labelled reachable that no alert raised ({names}) "
        f"| {len(result.missed_reachable)} |",
        f"| Reported reachable, labelled reachable ({names}) "
        f"| {sum(check.affected_reachable for _, check in result.labelled)} |",
        f"| Reported reachable, labelled not-reachable ({names}) | {_alarms(result)} |",
        f"| Open, labelled reachable ({names}) | {_misses(result)} |",
    ]


def reviewed(finding: Finding) -> bool:
    """A path that rests on a model's judgment of uncertain hops, not on certain hops alone."""
    return finding.evidence is not None and finding.evidence.chain_model is not None


def picked(finding: Finding) -> bool:
    return finding.evidence is not None and bool(finding.evidence.vulnerable_symbols)


def _alarms(result: BenchResult) -> str:
    alarms = [f for _, f in result.false_alarms]
    by_model = sum(reviewed(f) for f in alarms)
    return f"{len(alarms)} ({by_model} on reviewed hops, {len(alarms) - by_model} on certain ones)"


def _misses(result: BenchResult) -> str:
    misses = [f for _, f in result.open_reachable]
    return f"{len(misses)} ({sum(picked(f) for f in misses)} with a verified pick)"


def _label_section(result: BenchResult) -> list[str]:
    """Each labelled project's scan read against its labels, and what they found."""
    if not result.labelled:
        return []
    lines = [
        "",
        "## Labels",
        "",
        "The dataset's advisory labels, each confirmed by a second method, read against the"
        " scan. A clear on an advisory labelled reachable is a wrong clear. An advisory"
        " labelled reachable that no alert raised was never seen, so no false-clear figure"
        " shows it.",
        "",
        "| Project | Labels | Clears, labelled not-reachable | Clears, labelled reachable "
        "| Clears, unknown or unlabelled | Open, labelled not-reachable "
        "| Reported reachable, labelled not-reachable | Labelled, never raised "
        "| Labelled reachable, never raised |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name, check in result.labelled:
        lines.append(
            f"| {name} | {check.used} | {len(check.agree)} | {len(check.wrong)} "
            f"| {len(check.undecided)} | {check.open_not_reachable} "
            f"| {len(check.affected_not_reachable)} | {len(check.not_raised)} "
            f"| {len(check.missed_reachable)} |"
        )
    if result.labelled_reachable:
        lines += ["", "Clears on an advisory labelled reachable:", ""]
        lines += [
            f"- {name}: {f.advisory.id} in {f.package.name} {f.package.version}"
            for name, f in result.labelled_reachable
        ]
    if result.missed_reachable:
        lines += ["", "Advisories labelled reachable that no alert raised:", ""]
        by_package: dict[tuple[str, str], list[str]] = {}
        for name, label in result.missed_reachable:
            by_package.setdefault((name, label.package), []).append(label.advisory)
        lines += [
            f"- {name}: {package} ({', '.join(sorted(ids))})"
            for (name, package), ids in sorted(by_package.items())
        ]
    return lines


def render_markdown(result: BenchResult) -> str:
    """The report: totals with both bounds first, then each project with its coverage."""
    role = result.role
    lines = [
        f"# vexproof bench: {role} projects",
        "",
        f"All figures are for **{role}** projects"
        + (" (rules were written against them)." if role == "tuning" else ".")
        + " Bounds are approximate 95% upper bounds on the false-clear rate, assuming"
        " independent units; the per-group bound is the headline (ADR 0019).",
        "",
        *([f"Projects: {result.scope}.", ""] if result.scope else []),
        "| Measure | Result |",
        "| --- | --- |",
        f"| Projects | {len(result.projects)} |",
        *_failed_row(result),
        *_error_row(result),
        f"| Advisories | {result.advisories} |",
        f"| Alerts | {sum(p.evaluation.alerts for p in result.projects)} |",
        f"| Clears | {len(result.clears)} "
        f"({sum(c.kind == 'module' for c in result.clears)} module-level, "
        f"{sum(c.kind == 'package' for c in result.clears)} package-level) |",
        f"| Independent groups | {len(result.groups)} |",
        f"| Clears contradicted by a production-shaped run | {len(result.contradicted)} "
        f"(in {result.contradicted_groups} group(s)) |",
        f"| Clears with no run-time check (not in the bounds) | {len(result.unchecked)}"
        + (f" ({', '.join(result.unchecked_projects)})" if result.unchecked else "")
        + " |",
        "| Clears on package versions no run installed (not in the bounds) | "
        f"{len(result.unobserved)}"
        + (f" ({_by_project(result)})" if result.unobserved else "")
        + " |",
        f"| Loaded modules missing from a closure | {result.closure_missed} |",
        *_label_rows(result),
        f"| Wrong clears, by a run or a label | {result.wrong_clears} "
        f"(in {result.wrong_groups} group(s)) |",
        f"| Upper bound per group ({'all projects' if result.mixed else 'headline'}) "
        f"| {_pct(result.group_bound)} |",
        f"| Upper bound per clear | {_pct(result.clear_bound)} |",
        "",
        "A clear counts as not contradicted, not as proven: code no run exercised goes unseen,"
        " so read the bounds with the coverage figures below.",
        *_tier_section(result),
        *_never_loaded_section(result),
        *_failed_section(result),
        "",
        "| Project | Selection | Alerts | Open | Clears | Groups touched | Contradicted "
        "| Missing from closure | Reachable, function ran | Sweep modules | Workload modules "
        "| Workload lines |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for p in result.projects:
        ev = p.evaluation
        touched = sum(1 for g in result.groups if any(c.project == p.project.name for c in g))
        sweep, workload = p.coverage.get("sweep"), p.coverage.get("workload")
        if p.unchecked:
            lines.append(
                f"| {p.project.name} | {p.project.selection} | {ev.alerts} | {ev.open} "
                f"| {len(p.unchecked)}, no run-time check | - | - | - | - | - | - | - |"
            )
            continue
        lines.append(
            f"| {p.project.name} | {p.project.selection} | {ev.alerts} | {ev.open} "
            f"| {len(p.clears)} | {touched} | {sum(c.contradicted for c in p.clears)} "
            f"| {len(ev.closure.missed) if ev.closure else '-'} "
            f"| {len(ev.confirmed)}/{len(ev.paths)} "
            f"| {_coverage(sweep, 'production_modules_loaded', 'production_modules')} "
            f"| {_coverage(workload, 'production_modules_loaded', 'production_modules')} "
            f"| {_coverage(workload, 'production_lines_executed', 'production_lines')} |"
        )
    if result.contradicted:
        lines += ["", "## Contradicted clears", ""]
        for c in result.contradicted:
            lines.append(
                f"- {c.project}: {c.finding.advisory.id} in {c.finding.package.name} "
                f"{c.finding.package.version} ({c.kind}-level): loaded {', '.join(c.loaded[:5])}"
            )
    lines += _label_section(result)
    lines += [
        "",
        "## Groups",
        "",
        "| Package | Version | Clears | Projects | Deciding modules |",
        "| --- | --- | --- | --- | --- |",
    ]
    for g in result.groups:
        name, version = g[0].version
        modules = sorted({m for c in g for m in c.modules})
        shown = ", ".join(modules[:SHOWN]) + (
            f" and {len(modules) - SHOWN} more" if len(modules) > SHOWN else ""
        )
        if any(c.kind == "package" for c in g):
            shown = "the whole package" + (f"; {shown}" if shown else "")
        projects = ", ".join(sorted({c.project for c in g}))
        lines.append(f"| {name} | {version} | {len(g)} | {projects} | {shown} |")
    return "\n".join(lines) + "\n"


def to_json(result: BenchResult) -> dict[str, Any]:
    return {
        "role": result.role,
        "advisories": result.advisories,
        "clears": len(result.clears),
        "groups": len(result.groups),
        "contradicted_clears": len(result.contradicted),
        "contradicted_groups": result.contradicted_groups,
        "unchecked_clears": len(result.unchecked),
        "unobserved_clears": len(result.unobserved),
        "closure_missed": result.closure_missed,
        "labelled_reachable_clears": [f"{n}:{f.advisory.id}" for n, f in result.labelled_reachable],
        "missed_reachable": [
            f"{n}:{lb.advisory}:{lb.package}" for n, lb in result.missed_reachable
        ],
        "affected_reachable": sum(check.affected_reachable for _, check in result.labelled),
        "false_alarms": [
            {
                "project": n,
                "advisory": f.advisory.id,
                "package": f.package.name,
                "reviewed": reviewed(f),
            }
            for n, f in result.false_alarms
        ],
        "open_reachable": [
            {
                "project": n,
                "advisory": f.advisory.id,
                "package": f.package.name,
                "picked": picked(f),
            }
            for n, f in result.open_reachable
        ],
        "wrong_clears": result.wrong_clears,
        "wrong_groups": result.wrong_groups,
        "group_upper_bound": result.group_bound,
        "clear_upper_bound": result.clear_bound,
        "scope": result.scope,
        "never_loaded_left_open": _claims_json(result.held) | {"unchecked": result.held_unchecked},
        "never_loaded_all": _claims_json(result.never_loaded),
        "model_errors": dict(result.model_errors),
        "failed": [
            {"name": f.project.name, "selection": f.project.selection, "error": f.error}
            for f in result.failed
        ],
        "by_selection": {
            selection: {
                "projects": len(tier.projects),
                "failed": len(tier.failed),
                "clears": len(tier.clears),
                "groups": len(tier.groups),
                "wrong_clears": tier.wrong_clears,
                "wrong_groups": tier.wrong_groups,
                "group_upper_bound": tier.group_bound,
                "clear_upper_bound": tier.clear_bound,
            }
            for selection, tier in result.tiers
        },
        "projects": [
            {
                "name": p.project.name,
                "commit": p.project.commit,
                "selection": p.project.selection,
                "alerts": p.evaluation.alerts,
                "open": p.evaluation.open,
                "clears": len(p.clears),
                "unchecked": [f.advisory.id for f in p.unchecked],
                "unobserved": [
                    f"{f.advisory.id}:{f.package.name}@{f.package.version}" for f in p.unobserved
                ],
                "contradicted": [c.finding.advisory.id for c in p.clears if c.contradicted],
                "closure_missed": list(p.evaluation.closure.missed) if p.evaluation.closure else [],
                "reachable": len(p.evaluation.paths),
                "reachable_confirmed": len(p.evaluation.confirmed),
                "coverage": p.coverage,
                "labels": None if p.labels is None else _label_json(p.labels),
            }
            for p in result.projects
        ],
        "group_list": [
            {
                "package": g[0].version[0],
                "version": g[0].version[1],
                "clears": [f"{c.project}:{c.finding.advisory.id}" for c in g],
                "package_level": any(c.kind == "package" for c in g),
                "modules": sorted({m for c in g for m in c.modules}),
            }
            for g in result.groups
        ],
    }


def _claims_json(claims: BenchResult) -> dict[str, Any]:
    return {
        "alerts": len(claims.clears),
        "groups": len(claims.groups),
        "wrong": [
            f"{c.project}:{c.finding.advisory.id}" for c in claims.clears if claims.is_wrong(c)
        ],
        "wrong_groups": claims.wrong_groups,
        "group_upper_bound": claims.group_bound,
        "by_selection": {
            selection: {
                "alerts": len(tier.clears),
                "groups": len(tier.groups),
                "wrong_groups": tier.wrong_groups,
                "group_upper_bound": tier.group_bound,
            }
            for selection, tier in claims.tiers
        },
    }


def _label_json(check: LabelCheck) -> dict[str, Any]:
    return {
        "used": check.used,
        "clears_not_reachable": [f.advisory.id for f in check.agree],
        "clears_reachable": [f.advisory.id for f in check.wrong],
        "clears_undecided": [f.advisory.id for f in check.undecided],
        "open_not_reachable": check.open_not_reachable,
        "reported_reachable_not_reachable": [f.advisory.id for f in check.affected_not_reachable],
        "never_raised": [f"{lb.advisory}:{lb.package}" for lb in check.not_raised],
        "reachable_never_raised": [f"{lb.advisory}:{lb.package}" for lb in check.missed_reachable],
    }


def _by_project(result: BenchResult) -> str:
    return ", ".join(
        f"{p.project.name} {len(p.unobserved)}" for p in result.projects if p.unobserved
    )
