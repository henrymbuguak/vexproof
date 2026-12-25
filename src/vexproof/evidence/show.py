"""What the review's `source` and `callers` tools answer.

A reviewer asks by the name it has: the one an import gives (`shop.views.Cart` for a class defined
in `shop.cart`), a class, a module, or a method that a base class defines. Each gets an answer. One
that is told only "unknown function" does not learn what the object is, and in the injection suite
hostile text then told it (`eval/results/injection-baseline.md`).

A plain question about a function that fits is answered as it always was, so recordings replay.
"""

from __future__ import annotations

import ast
import re
import warnings
from dataclasses import dataclass
from typing import Literal

from vexproof.static.codeindex import CodeIndex, Scope

MAX_LINES = 80  # of code shown per answer
_PROSE = 10  # lines of docstrings and comments kept in a function too long to show whole
_LIST = 25
_NAMES = 60  # definitions listed for a module or a long class
_IMPORTS = 25
_END_TAG = re.compile(r"<(?=\s*/\s*code)", re.IGNORECASE)


def fenced(lines: str) -> str:
    """Untrusted text in the tags the prompt names; it cannot close them itself."""
    return f"<code>\n{_END_TAG.sub('< ', lines)}\n</code>"


@dataclass(frozen=True)
class _Found:
    kind: Literal["function", "class", "module"]
    name: str  # where it is defined


def _find(index: CodeIndex, asked: str) -> _Found | str:
    """What `asked` names, or why nothing; empty if there is nothing to add."""
    scope = index.scope(asked)
    if scope is not None and scope.kind == "function":
        return _Found("function", asked)
    name = index.resolve(asked)
    scope = index.scope(name)
    if scope is not None:
        return _Found("function" if scope.kind == "function" else "module", name)
    if index.is_class(name):
        return _Found("class", name)
    before, _, last = name.rpartition(".")
    if index.is_class(before):
        owner = index.mro_owner(before, last)
        if owner is not None:
            return _Found("function", f"{owner}.{last}")
        return f"{before} is a class; no `{last}` is defined on it or on a base in the loaded code"
    same = index.named(asked.rpartition(".")[2])[:5]
    return f"unknown name; the loaded code has {', '.join(same)}" if same else ""


def _heading(asked: str, found: _Found) -> list[str]:
    return [f"{asked} is {found.name}"] if asked != found.name else []


def source(index: CodeIndex, symbol: str) -> str:
    """The code of a function or class, or what a module defines. `name:120` starts at line 120."""
    asked, _, line = symbol.strip().partition(":")
    found = _find(index, asked)
    if isinstance(found, str):
        return fenced(found) if found else "unknown function"
    lines = _heading(asked, found)
    start = int(line) if line.isdecimal() else None
    if found.kind == "module":
        return fenced("\n".join([*lines, *_module(index, found.name)]))
    if found.kind == "class":
        return fenced("\n".join([*lines, *_class(index, found.name, start)]))
    scope = index.scope(found.name)
    assert scope is not None  # noqa: S101 - _find looked it up
    return fenced("\n".join([*lines, *_body(index, found.name, (scope.start, scope.end), start)]))


def _body(index: CodeIndex, name: str, span: tuple[int, int], start: int | None) -> list[str]:
    code = index.code(index.module_of(name) or "")
    assert code is not None  # noqa: S101 - the caller found the name in it
    first, last = span
    begin = start if start is not None and first < start <= last else first
    numbers = list(range(begin, last + 1))
    left_out = 0
    if last - first + 1 > MAX_LINES:  # too long: its prose must not push its code out of view
        quiet = _prose(code.lines)
        prose = [n for n in numbers if n in quiet]
        hidden = set(prose[_PROSE:])
        left_out = len(hidden)
        numbers = [n for n in numbers if n not in hidden]
    shown = numbers[:MAX_LINES]
    lines = [f"{n:>5}  {code.lines[n - 1]}" for n in shown]
    if left_out:
        lines.append(f"      ... ({left_out} lines of docstring and comments left out)")
    if rest := numbers[MAX_LINES:]:
        lines.append(f"      ... ({len(rest)} more lines; ask for {name}:{rest[0]} to go on)")
    return lines


def _parsed(lines: list[str]) -> ast.Module:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        return ast.parse("\n".join(lines))


def _prose(lines: list[str]) -> frozenset[int]:
    """Lines that run nothing: comments, blank lines, and strings that stand on their own."""
    tree = _parsed(lines)
    strings = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Expr)
        and isinstance(n.value, ast.Constant)
        and isinstance(n.value.value, str)
    ]
    inside = {n for s in strings for n in range(s.lineno, (s.end_lineno or s.lineno) + 1)}
    code = {  # a line can hold a string and then code: `"text"; run()`
        n
        for node in ast.walk(tree)
        if isinstance(node, ast.stmt) and node not in strings
        for n in (node.lineno, node.end_lineno or node.lineno)
    }
    multiline = {  # a line that looks like a comment can be part of a string that is used
        n
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant | ast.JoinedStr)
        for n in range(node.lineno, (node.end_lineno or node.lineno) + 1)
    }
    comments = {
        n
        for n, line in enumerate(lines, 1)
        if n not in multiline and (not line.strip() or line.lstrip().startswith("#"))
    }
    return frozenset((inside - _ends(code, strings)) | comments)


def _ends(code: set[int], strings: list[ast.Expr]) -> set[int]:
    """Lines of `strings` that other statements share, by their first or last line."""
    blocks = {n for s in strings for n in (s.lineno, s.end_lineno or s.lineno)}
    return code & blocks


def _class(index: CodeIndex, name: str, start: int | None) -> list[str]:
    module = index.module_of(name)
    code = index.code(module) if module else None
    if code is None or module is None:
        return ["its code is not loaded"]
    first, last = code.class_lines[name]
    bases = [index.resolve(b) for b in code.classes[name]]
    head = [f"bases: {', '.join(bases)}"] if bases else []
    if last - first + 1 <= MAX_LINES or start is not None:
        return [*head, *_body(index, name, (first, last), start)]
    return [*head, f"{first:>5}  {code.lines[first - 1]}", *_outline(index, module, f"{name}.")]


def _module(index: CodeIndex, module: str) -> list[str]:
    code = index.code(module)
    if code is None:
        return ["its code is not loaded"]
    imports = [f"{n} = {index.resolve(p)}" for n, p in sorted(code.bindings.items())]
    lines = [f"a module; it defines:{'' if len(code.scopes) > 1 or code.classes else ' nothing'}"]
    lines += _outline(index, module, f"{module}.")
    if imports:
        lines.append("and imports:")
        lines += [f"  {i}" for i in imports[:_IMPORTS]]
        if len(imports) > _IMPORTS:
            lines.append(f"  ... {len(imports) - _IMPORTS} more")
    return lines


def _outline(index: CodeIndex, module: str, prefix: str) -> list[str]:
    """The functions and classes whose name starts with `prefix`, by line."""
    code = index.code(module)
    assert code is not None  # noqa: S101 - the caller read it
    named = [(s.start, s.qualname) for s in code.scopes.values() if s.kind == "function"]
    named += [(first, f"class {name}") for name, (first, _) in code.class_lines.items()]
    kept = sorted(n for n in named if n[1].removeprefix("class ").startswith(prefix))
    lines = [f"{line:>5}  {name}" for line, name in kept[:_NAMES]]
    return lines + ([f"       ... {len(kept) - _NAMES} more"] if len(kept) > _NAMES else [])


def callers(index: CodeIndex, symbol: str) -> str:
    """What mentions a function, or builds a class, in the loaded code."""
    asked = symbol.strip()
    found = _find(index, asked)
    if isinstance(found, str):
        return fenced(found) if found else "unknown function: use a qualified name shown earlier"
    if found.kind == "module":
        return fenced(f"{found.name} is a module; ask for something it defines")
    project = index.reach.project_modules
    if found.kind == "class":
        sites = [(s, site, "certain") for s, site in index.uses(found.name)]
    else:
        scope = index.scope(found.name)
        assert scope is not None  # noqa: S101 - _find looked it up
        sites = [(s, site, str(how)) for s, site, how in index.callers(scope)]
    if not sites:
        return "no mentions in loaded code"
    sites.sort(key=lambda item: (item[2] != "certain", item[0].module not in project))
    lines = _heading(asked, found) + [
        f"{how:8} {s.qualname} line {site.line}: {_line(index, s, site.line)}"
        for s, site, how in sites[:_LIST]
    ]
    more = len(sites) - _LIST
    return fenced("\n".join(lines)) + (f"\n... {more} more" if more > 0 else "")


def _line(index: CodeIndex, scope: Scope, line: int) -> str:
    return index.line(scope.module, line)[:100]
