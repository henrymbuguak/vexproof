"""The facts that decide a clear, and their hash: what a reviewer's approval covers (ADR 0017).

An approval holds for as long as these facts do. Free text (notes, the model's quote and
reasons, the advisory's prose) and the model's picks are left out, because none of them decides
a clear (ADR 0020), so a re-run that only rewords them does not void an approval.

A record that says "not affected" without the facts to support it has no hash, so it can never
be approved.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from typing import Literal

from vexproof.domain import Finding, Level, Verdict
from vexproof.domain.models import Frozen
from vexproof.evidence.clear import MODULE_NOT_LOADED, relevant_modules

HASH_VERSION = "v1"  # a change to what is hashed needs a new version, and voids old approvals


class DecidingFacts(Frozen):
    kind: Literal["module", "package"]
    advisory: str
    package: str
    version: str
    # why the closure rules the code out: the closure check(s) this clear passed
    reasons: tuple[str, ...]
    # module clears only: a package clear holds whatever the fix changed
    fix_commits: tuple[str, ...] = ()
    modules: tuple[str, ...] = ()

    @property
    def digest(self) -> str:
        body = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return f"{HASH_VERSION}:{hashlib.sha256(body.encode()).hexdigest()}"


def deciding_facts(finding: Finding, blockers: Sequence[str]) -> DecidingFacts | None:
    """What decides this clear, or None if it is not a clear or its record does not support one.

    `blockers` are the scan's module-closure blockers. No module clear can stand beside one, so
    a blocker that appears later voids an approval by leaving nothing to match. They do not
    apply to a package clear, which rests on the package closure and is only made when that
    closure has no blockers of its own (`static.levels`).
    """
    evidence = finding.evidence
    if finding.verdict is not Verdict.NOT_AFFECTED or evidence is None:
        return None
    if evidence.level is Level.L0_NOT_IMPORTED:
        if not evidence.checks_passed:
            return None
        return DecidingFacts(
            kind="package",
            advisory=finding.advisory.id,
            package=finding.package.name,
            version=finding.package.version,
            reasons=_sorted(evidence.checks_passed),
        )
    modules = relevant_modules(finding)
    if (
        not modules
        or MODULE_NOT_LOADED not in evidence.checks_passed
        or evidence.native_changes
        or blockers
    ):
        return None
    return DecidingFacts(
        kind="module",
        advisory=finding.advisory.id,
        package=finding.package.name,
        version=finding.package.version,
        reasons=(MODULE_NOT_LOADED,),
        fix_commits=_sorted(c.url for c in finding.advisory.fix_commits),
        modules=_sorted(modules),
    )


def _sorted(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted(set(values)))
