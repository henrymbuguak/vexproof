"""Library calls that run only on a condition the path does not show.

A call the index sees is certain once its caller runs, but a few library calls sit behind a
condition on the data that most callers never meet. `PdfParser.__init__` parses an existing PDF
(`self.read_pdf_info()`) only when the file it is given already holds bytes: Pillow's PDF save
plugin gives it the output file, empty unless the caller asked to append. Such a hop is possible,
not certain, and its note tells the reviewer the condition.
"""

from __future__ import annotations

import ast

from vexproof.static.codeindex import CodeIndex
from vexproof.static.django_requests import _functions
from vexproof.static.django_routes import _tree

# (caller, method called on self, note)
GUARDED: tuple[tuple[str, str, str], ...] = (
    (
        "PIL.PdfParser.PdfParser.__init__",
        "read_pdf_info",
        "`if buf: self.read_pdf_info()`: PdfParser parses an existing PDF only when the file "
        "it is given already holds bytes. Pillow's PDF save gives it the output file, which "
        "is empty unless the save appends to an existing PDF (append=True)",
    ),
)
# (caller, callee, text on the calling line, note): a call made in one branch of the caller
GUARDED_LINES: tuple[tuple[str, str, str, str], ...] = (
    (
        "PIL.PdfImagePlugin._save",
        "PIL.PdfParser.PdfParser.__init__",
        'mode="r+b"',
        "this is the `if is_appending:` branch: it runs only when the caller passes "
        "append=True to Image.save; otherwise the parser is built over the empty output file "
        '(mode="w+b") and parses nothing',
    ),
)


def guarded_calls(index: CodeIndex) -> dict[tuple[str, int, str], str]:
    found: dict[tuple[str, int, str], str] = {}
    for caller, method, note in GUARDED:
        scope, module = index.scope(caller), index.module_of(caller)
        parsed = _tree(index, module) if scope and module else None
        node = _functions(parsed[0], module).get(caller) if parsed and module else None
        callee = f"{scope.cls}.{method}" if scope and scope.cls else ""
        if node is None or index.scope(callee) is None:
            continue
        for call in ast.walk(node):
            if (
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == method
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id == "self"
            ):
                found[(caller, call.func.end_lineno or call.lineno, callee)] = note
    for caller, callee, text, note in GUARDED_LINES:
        scope = index.scope(caller)
        if scope is None or index.scope(callee) is None:
            continue
        for number in range(scope.start, scope.end + 1):
            if text in index.line(scope.module, number):
                found[(caller, number, callee)] = note
    return found
