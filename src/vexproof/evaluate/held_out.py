"""The held-out evaluation in three steps: run, draw a list to label, score (ADR 0030, point 6).

The order keeps the two sides apart. The run reads only the public pins, so its output is fixed
before any label exists. The list that Curation labels mixes the alerts that decide the score
with as many others and does not say which are which. Scoring comes last, and refuses material
that is not what the run and the draw wrote down.

Nothing here scans or reads the network: the command line does, and passes the results in.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from packaging.utils import canonicalize_name

from vexproof.domain import Finding, Verdict
from vexproof.errors import IngestError
from vexproof.evaluate.bench import (
    BY_HAND,
    RUNS,
    BenchProject,
    BenchResult,
    FailedProject,
    Label,
    count_model_errors,
    is_held,
    score,
    score_project,
)
from vexproof.evaluate.score import Observation, load_record

FORMAT = 1
COLUMNS = ("project", "package", "version", "advisory")
MAX_BOUND = 0.10  # ADR 0030: the "never loaded" bound per group has to be below this
THIN = 14  # ADR 0030: with fewer checked groups of clears, the evidence for them is called thin

Alert = tuple[str, str, str, str]  # COLUMNS


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def to_bytes(document: Mapping[str, Any]) -> bytes:
    return (json.dumps(document, indent=2) + "\n").encode()


# --- run ----------------------------------------------------------------------------------------


def new_output(header: Mapping[str, Any], projects: Sequence[BenchProject]) -> dict[str, Any]:
    """The run's document before any scan: every project is there, and none has a result yet."""
    return {
        "format": FORMAT,
        **header,
        "finished": False,
        "projects": [
            {
                "name": p.name,
                "repo": p.repo,
                "commit": p.commit,
                "role": p.role,
                "selection": p.selection,
                "error": None,
                "scan": None,
            }
            for p in projects
        ],
    }


def second_attempt(
    first: bytes, output: dict[str, Any], retry: Collection[str], reason: str
) -> None:
    """Carry over what an interrupted run finished, so that only the rest is scanned.

    A failure stands unless it is named in `retry`: a fault in vexproof is no reason to run
    again. The first attempt's hash and the reason stay in the output.
    """
    before = load_output(first, unfinished=True)
    for key in ("tool", "role", "osv"):
        if before.get(key) != output.get(key):
            raise IngestError(f"the first attempt was run with another {key}; nothing was scanned")
    pins = [[p[k] for k in ("name", "repo", "commit")] for p in before["projects"]]
    if pins != [[p[k] for k in ("name", "repo", "commit")] for p in output["projects"]]:
        raise IngestError("the first attempt covers other projects; nothing was scanned")
    failed = {p["name"] for p in before["projects"] if p["error"]}
    if unknown := sorted(set(retry) - failed):
        raise IngestError(f"did not fail in the first attempt: {', '.join(unknown)}")
    if before["finished"] and not retry:
        raise IngestError("the first attempt finished; name a failed project with --retry")
    for row, old in zip(output["projects"], before["projects"], strict=True):
        if row["name"] not in retry:
            row.update(error=old["error"], scan=old["scan"])
    output["earlier_attempts"] = [
        *before.get("earlier_attempts", []),
        {"sha256": sha256(first), "reason": reason, "retried": sorted(retry)},
    ]


def load_output(data: bytes, *, unfinished: bool = False) -> dict[str, Any]:
    try:
        output: dict[str, Any] = json.loads(data)
        if output["format"] != FORMAT:
            raise IngestError(f"unknown output format {output['format']}")
        done = output["finished"]
        for p in output["projects"]:
            _project(p)
    except (ValueError, KeyError, TypeError) as exc:
        raise IngestError(f"not an output of bench-run: {exc!r}") from exc
    if not done and not unfinished:
        raise IngestError("this run was interrupted; finish it first with bench-run --after")
    return output


def _project(row: Mapping[str, Any]) -> BenchProject:
    return BenchProject(row["name"], row["repo"], row["commit"], row["role"], row["selection"])


# --- list ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Draw:
    """The list to label, in its random order, and which of its alerts are scored."""

    listed: tuple[Alert, ...]
    claims: Mapping[Alert, str]  # scored alert -> "clear" or "never loaded"

    @property
    def others(self) -> int:
        return len(self.listed) - len(self.claims)

    @property
    def short(self) -> bool:
        """There were fewer other alerts than scored ones, so all of them are on the list."""
        return self.others < len(self.claims)


def draw(output: Mapping[str, Any], seed: str) -> Draw:
    """Every clear and "never loaded" claim, and as many other alerts of the same projects.

    Chance comes from SHA-256 over the seed and the alert, not from a random generator, so anyone
    with the seed can draw the same list again, in any language.
    """
    claims: dict[Alert, str] = {}
    rest: set[Alert] = set()
    for row in output["projects"]:
        if row["scan"] is None:
            continue
        for f in load_record(row["scan"]).findings:
            alert = _alert(row["name"], f)
            if f.verdict is Verdict.NOT_AFFECTED:
                claims[alert] = "clear"
            elif is_held(f):
                claims.setdefault(alert, "never loaded")
            else:
                rest.add(alert)
    projects = {alert[0] for alert in claims}
    pool = [a for a in rest if a not in claims and a[0] in projects]
    others = _shuffled(pool, seed, "draw")[: len(claims)]
    return Draw(tuple(_shuffled([*claims, *others], seed, "order")), claims)


def _alert(project: str, finding: Finding) -> Alert:
    package = finding.package
    return (project, str(canonicalize_name(package.name)), package.version, finding.advisory.id)


def _shuffled(alerts: Iterable[Alert], seed: str, purpose: str) -> list[Alert]:
    return sorted(alerts, key=lambda a: sha256("\n".join((seed, purpose, *a)).encode()))


def list_bytes(drawn: Draw) -> bytes:
    """What Curation gets: one alert a line, and nothing that tells two of them apart."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMNS)
    writer.writerows(drawn.listed)
    return out.getvalue().encode()


def key_bytes(drawn: Draw, seed: str, output: bytes) -> bytes:
    """What the evaluation keeps to itself until the result is published."""
    return to_bytes(
        {
            "format": FORMAT,
            "seed": seed,
            "output_sha256": sha256(output),
            "list_sha256": sha256(list_bytes(drawn)),
            "others": drawn.others,
            "fewer_others_than_scored": drawn.short,
            "scored": [
                dict(zip(COLUMNS, alert, strict=True)) | {"claim": claim}
                for alert, claim in sorted(drawn.claims.items())
            ],
        }
    )


# --- score --------------------------------------------------------------------------------------


def checked_draw(output: bytes, listed: bytes, key: bytes) -> Draw:
    """The draw again, from the output and the key's seed: all three files have to match."""
    try:
        seed = str(json.loads(key)["seed"])
    except (ValueError, KeyError, TypeError) as exc:
        raise IngestError(f"not a key of bench-list: {exc!r}") from exc
    drawn = draw(load_output(output), seed)
    if key_bytes(drawn, seed, output) != key:
        raise IngestError("the key does not belong to this output, or one of them was changed")
    if list_bytes(drawn) != listed:
        raise IngestError("the list is not the one that was drawn")
    return drawn


def score_output(
    output: Mapping[str, Any],
    drawn: Draw,
    runs: Mapping[str, Sequence[Observation]],
    labels: Mapping[str, Sequence[Label] | None],
    allowed: Collection[str] = (),
) -> BenchResult:
    """Score the run. Refuses, before any figure exists, if something it is checked against is
    missing: an observation (unless the project is in `allowed`: a gap that Curation has
    explained) or the label of a listed alert."""
    rows = output["projects"]
    gaps = [
        f"{row['name']} (observations)"
        for row in rows
        if row["scan"] is not None
        and row["name"] not in allowed
        and len(runs.get(row["name"], ())) < len(RUNS)
    ]
    labelled = {
        (project, label.package, advisory)
        for project, found in labels.items()
        for label in found or ()
        for advisory in label.ids
    }
    unlabelled = [a for a in drawn.listed if (a[0], a[1], a[3]) not in labelled]
    if unlabelled:
        first = ", ".join(" ".join(a) for a in unlabelled[:3])
        gaps.append(f"{len(unlabelled)} listed alerts without a confirmed label ({first})")
    if gaps:
        raise IngestError(f"nothing was scored, because material is missing: {'; '.join(gaps)}")
    # a label for any other alert decides nothing, and would only blur the counts
    wanted = {(a[0], a[1], a[3]) for a in drawn.listed}
    used = {
        project: None
        if found is None
        else [lb for lb in found if any((project, lb.package, i) in wanted for i in lb.ids)]
        for project, found in labels.items()
    }
    results = [
        score_project(
            _project(row),
            load_record(row["scan"]),
            runs.get(row["name"], ()),
            used.get(row["name"]),
            count_model_errors(row["scan"]),
        )
        for row in rows
        if row["scan"] is not None
    ]
    failed = [FailedProject(_project(r), str(r["error"])) for r in rows if r["scan"] is None]
    scored = score(output["role"], results, output["advisories"], failed)
    return replace(scored, listed=len(drawn.listed))


@dataclass(frozen=True)
class Target:
    """What ADR 0030 asks of the projects chosen by rule."""

    projects: int
    claims_bound: float
    claim_groups: int
    wrong_claim_groups: int
    clear_groups: int
    wrong_clears: int

    @property
    def met(self) -> bool:
        return self.claims_bound < MAX_BOUND and not self.wrong_clears

    @property
    def text(self) -> str:
        if not self.projects:
            return "target of ADR 0030 not judged: no project here was chosen by rule"
        clears = f"{self.wrong_clears} wrong clears in {self.clear_groups} checked groups"
        if self.clear_groups < THIN:
            clears += f" (thin evidence: fewer than {THIN})"
        return (
            f"target of ADR 0030 {'met' if self.met else 'NOT met'}: never loaded, left open:"
            f" {self.wrong_claim_groups} of {self.claim_groups} groups wrong, upper bound"
            f" {100 * self.claims_bound:.1f}% (has to be below {100 * MAX_BOUND:.0f}%); {clears}"
        )


def target(result: BenchResult) -> Target:
    by_rule = [p for p in result.projects if p.project.selection != BY_HAND]
    headline = score(result.role, by_rule)
    held = headline.held
    return Target(
        len(by_rule),
        held.group_bound,
        len(held.groups),
        held.wrong_groups,
        len(headline.groups),
        headline.wrong_clears,
    )
