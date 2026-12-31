"""Clear an alert when no module its fix changes is ever loaded.

The modules that decide a clear are every module the fix changes: those of every changed
function and of every module-level change, taken from the fix commits the advisory references.
A model may block a clear but never enable or narrow one (ADR 0020):
- verified picks do not narrow the set; they only steer the call-path search;
- the model said none of the changed functions matches the advisory: never cleared here, since
  the vulnerable code may lie outside the changed functions.

Not even "never loaded" is said when the project installs code from outside PyPI, which is not read
(ADR 0032). Never cleared when the fix also changes compiled code in the package (C sources can run
without any Python module naming them), when module reach has blockers, or when a build or CI
command runs the package (ADR 0027).
"""

from __future__ import annotations

from packaging.utils import canonicalize_name

from vexproof.domain import NEVER_LOADED, NOT_CLEARED, Finding, Level, Verdict
from vexproof.static.levels import NOT_IN_EXECUTE_PATH
from vexproof.static.modules import ModuleReach

MODULE_NOT_LOADED = "module_not_loaded"
NOT_IMPORTED = "not imported by your code"  # all that is known of a package a command may run


def relevant_modules(finding: Finding) -> set[str] | None:
    """The modules whose loading decides this alert, or None if it cannot be decided here.

    Every module the fix changes, whatever the model picked: a pick never narrows the set.
    A function mapped across version drift (`Candidate.mapped_from`) plays no part: the set
    and the decision are what they would be without it.
    """
    evidence = finding.evidence
    if evidence is None or evidence.level not in {Level.L1_SYMBOL, Level.L2_MODULE}:
        return None
    named = [c for c in evidence.candidates if not c.mapped_from]
    if named and evidence.symbol_model and not evidence.vulnerable_symbols:
        return None  # the model looked and found no matching changed function: blocks the clear
    return {c.module for c in named} | set(evidence.changed_modules)


def clear_by_module(  # noqa: PLR0911 - one return per reason not to clear
    finding: Finding, reach: ModuleReach
) -> Finding:
    evidence = finding.evidence
    if evidence is None or finding.verdict is not None:
        return finding
    modules = relevant_modules(finding)
    if not modules:
        return finding
    loaded = sorted(m for m in modules if reach.is_reached(m))
    if loaded:
        note = f"module loaded by your code: {reach.why(loaded[0], limit=3)}"
        return _with(finding, notes=(*evidence.notes, note))
    shown = ", ".join(sorted(modules)[:4])
    ran = reach.built.get(finding.package)
    if ran is not None and (ran.named or ran.any_tool or not _used(finding, reach)):
        note = f"{NOT_IMPORTED}: {shown}{NOT_CLEARED}{ran.reason}"
        return _with(finding, notes=(*evidence.notes, note))
    if reach.outside:  # code nobody read may load it, so not even the claim is made
        note = f"{NOT_IMPORTED}: {shown}{NOT_CLEARED}{outside_note(reach)}"
        return _with(finding, notes=(*evidence.notes, note))
    if reach.blockers:
        note = f"{NEVER_LOADED}: {shown}{NOT_CLEARED}{reach.blockers[0]}"
        return _with(finding, notes=(*evidence.notes, note))
    if evidence.native_changes:
        files = ", ".join(evidence.native_changes[:3])
        note = f"{NEVER_LOADED}: {shown}{NOT_CLEARED}the fix also changes compiled code ({files})"
        return _with(finding, notes=(*evidence.notes, note))
    updated = evidence.model_copy(
        update={
            "checks_passed": (*evidence.checks_passed, MODULE_NOT_LOADED),
            "notes": (
                *evidence.notes,
                f"{NEVER_LOADED}: {shown} (nothing your code loads imports it, names "
                "it in a string, or loads it through a framework rule)",
            ),
        }
    )
    return finding.model_copy(
        update={
            "verdict": Verdict.NOT_AFFECTED,
            "justification": NOT_IN_EXECUTE_PATH,
            "evidence": updated,
        }
    )


def outside_note(reach: ModuleReach) -> str:
    names = ", ".join(reach.outside[:3])
    return f"the project installs {names} from outside PyPI, and what that loads is unknown"


def _used(finding: Finding, reach: ModuleReach) -> bool:
    """Does the project's code load any module of this package?"""
    owner = canonicalize_name(finding.package.name)
    return any(canonicalize_name(reach.modules[m].owner) == owner for m in reach.reached)


def _with(finding: Finding, *, notes: tuple[str, ...]) -> Finding:
    assert finding.evidence is not None  # noqa: S101 - checked by callers
    return finding.model_copy(
        update={"evidence": finding.evidence.model_copy(update={"notes": notes})}
    )
