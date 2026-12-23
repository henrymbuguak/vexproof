"""Version-drift mapping: a fix changed a function the installed version does not have.

A fix is written against the code of its day; between the installed version and the fix the
function may have been renamed, or its body moved into a new function. The shortlist drops such
a function (`absent_functions`). This maps it onto the installed function that held its code,
when the evidence is plain: one function of the same installed module whose body, compared line
by line with the pre-fix body, is similar above `THRESHOLD`, and better than every other by at
least `MARGIN`. Functions that also exist under their own name in the pre-fix module are not
candidates: they are themselves, not the renamed one.

The check (ADR 0015) is the mapping itself: the function exists in the installed version and its
body is similar above the threshold. A mapped function only steers the symbol pick and the path
search; it never supplies or removes a module that decides a clear (ADR 0020, see
`evidence.clear.relevant_modules`). No model is asked: an unclear match leaves the function
unmapped, with the best scores in a note.
"""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher

from vexproof.static.functions import FunctionSpan

THRESHOLD = 0.6  # SequenceMatcher ratio of the normalised bodies
MARGIN = 0.15  # the best must beat the next by this much
MIN_BODY_LINES = 3  # shorter bodies match too easily


@dataclass(frozen=True)
class DriftMatch:
    source: str  # the pre-fix function, as named in the fix's parent
    target: str | None  # the installed function that holds its code, or None
    score: float  # similarity of the best installed function
    runner_up: float  # similarity of the next best

    def note(self, module: str) -> str:
        if self.target is None:
            return (
                f"{module}.{self.source} is not in the installed version and no installed "
                f"function clearly holds its code (best similarity {self.score:.2f}, next "
                f"{self.runner_up:.2f})"
            )
        return (
            f"{module}.{self.source} is not in the installed version; mapped to "
            f"{module}.{self.target} (body similarity {self.score:.2f}, next {self.runner_up:.2f})"
        )


def body(lines: list[str], span: FunctionSpan) -> list[str]:
    """The function's statements without its signature, decorators, blank lines or comments."""
    text = lines[span.start - 1 : span.end]
    while text and not text[0].lstrip().startswith(("def ", "async def ")):
        text = text[1:]  # decorators
    while text and not text[0].rstrip().endswith(":"):
        text = text[1:]  # a signature over several lines
    kept = (line.strip() for line in text[1:])
    return [line for line in kept if line and not line.startswith("#")]


def similarity(a: list[str], b: list[str]) -> float:
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def map_function(
    source: FunctionSpan,
    pre_fix: str,
    pre_fix_spans: list[FunctionSpan],
    installed: str,
    installed_spans: list[FunctionSpan],
) -> DriftMatch:
    """Map `source` (absent from the installed module) onto an installed function, if clear."""
    wanted = body(pre_fix.splitlines(), source)
    if len(wanted) < MIN_BODY_LINES:
        return DriftMatch(source.qualname, None, 0.0, 0.0)
    own_names = {s.qualname for s in pre_fix_spans}
    lines = installed.splitlines()
    scored = sorted(
        (
            (similarity(wanted, body(lines, span)), span.qualname)
            for span in installed_spans
            if span.qualname not in own_names
        ),
        reverse=True,
    )
    best, name = scored[0] if scored else (0.0, "")
    runner_up = scored[1][0] if len(scored) > 1 else 0.0
    clear = best >= THRESHOLD and best - runner_up >= MARGIN
    return DriftMatch(source.qualname, name if clear else None, best, runner_up)
