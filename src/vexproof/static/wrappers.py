"""Functions that pass a name they are given on to Python's import functions (ADR 0032).

eventlet loads dnspython with `import_patched("dns")`, a function of its own that ends in
`__import__`. The scan of one module sees a computed import there and a plain string here, and
connects neither. This finds such functions in one distribution, or in the project, follows them
through the functions that call them, and records what each call names.

A function counts when it hands one of its parameters, unchanged, to an import function or to
another function that counts. A class counts when its constructor does, or keeps the parameter in
an attribute that a method imports (`LazyLoader("numpy")`). Functions are matched by name alone,
so two of the same name are taken for each other: that can only add modules to what may load.
"""

from __future__ import annotations

import ast
import warnings
from collections.abc import Iterator, Mapping
from dataclasses import dataclass

from vexproof.static.imports import (
    DYNAMIC,
    ModuleImports,
    call_name,
    classify,
    literal,
    relative,
)

Function = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True, slots=True)
class Wrapper:
    """A callable that imports the name it is given, and where that name goes in a call."""

    name: str
    position: int | None  # None: by keyword only
    keyword: str


@dataclass(frozen=True, slots=True)
class Source:
    text: str
    is_package: bool = False


_IMPORTERS = tuple(Wrapper(name, 0, "name") for name in sorted(DYNAMIC))


def follow_wrappers(
    sources: Mapping[str, Source],
    scans: Mapping[str, ModuleImports],
    known: Mapping[str, frozenset[Wrapper]] | None = None,
) -> frozenset[Wrapper]:
    """Add what calls to such functions name to each module's scan; return the functions found.

    `known`: functions of other distributions that a module (the key) can call.
    """
    trees: dict[str, ast.Module | None] = {}
    pending = {w for ws in (known or {}).values() for w in ws}
    own: set[Wrapper] = set()
    for module, scan in scans.items():
        if any(c.kind == "plain" for c in scan.computed):
            tree = _tree(module, sources, trees)
            own |= {w for i in _IMPORTERS for w in _wrapping(tree, i)}
    pending |= own
    done: set[Wrapper] = set()
    while pending:
        wrapper = pending.pop()
        done.add(wrapper)
        for module, source in sources.items():
            if wrapper.name not in source.text or not _callable(module, wrapper, own, known):
                continue
            tree = _tree(module, sources, trees)
            _record(tree, wrapper, module, source.is_package, scans[module])
            found = _wrapping(tree, wrapper)
            own |= found
            pending |= found - done
    return frozenset(own)


def _callable(
    module: str,
    wrapper: Wrapper,
    own: set[Wrapper],
    known: Mapping[str, frozenset[Wrapper]] | None,
) -> bool:
    return wrapper in own or wrapper in (known or {}).get(module, frozenset())


def _tree(
    module: str, sources: Mapping[str, Source], trees: dict[str, ast.Module | None]
) -> ast.Module | None:
    if module not in trees:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                trees[module] = ast.parse(sources[module].text)
        except (SyntaxError, ValueError, KeyError):
            trees[module] = None
    return trees[module]


def _argument(call: ast.Call, wrapper: Wrapper) -> ast.expr | None:
    if wrapper.position is not None and len(call.args) > wrapper.position:
        return call.args[wrapper.position]
    return next((k.value for k in call.keywords if k.arg == wrapper.keyword), None)


def _calls(node: ast.AST | None, wrapper: Wrapper) -> Iterator[ast.expr]:
    """The name argument of every call to the wrapper."""
    for found in ast.walk(node) if node is not None else ():
        if isinstance(found, ast.Call) and call_name(found) == wrapper.name:
            argument = _argument(found, wrapper)
            if argument is not None:
                yield argument


def _record(
    tree: ast.Module | None, wrapper: Wrapper, module: str, is_package: bool, scan: ModuleImports
) -> None:
    for argument in _calls(tree, wrapper):
        text = literal(argument, module, is_package)
        if text is None:
            made = classify(argument, argument.lineno, module, is_package=is_package)
            if made.kind == "pattern" and made not in scan.wrapped:
                scan.wrapped.append(made)
        elif text.startswith("."):
            package = module if is_package else module.rpartition(".")[0]
            resolved = relative(text, package)
            if resolved is not None:
                scan.dynamic_literals.add(resolved)
        elif text:
            scan.dynamic_literals.add(text)


def _wrapping(tree: ast.Module | None, inner: Wrapper) -> set[Wrapper]:
    """The functions and classes of a module that pass a parameter on to `inner`."""
    if tree is None:
        return set()
    found: set[Wrapper] = set()
    methods: dict[Function, ast.ClassDef] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            methods |= {f: node for f in node.body if isinstance(f, Function)}
            found |= _keeping(node, inner)
    for node in ast.walk(tree):
        if isinstance(node, Function):
            passed = {a.id for a in _calls(node, inner) if isinstance(a, ast.Name)}
            found |= _as_wrappers(node, passed, methods.get(node))
    return found


def _keeping(owner: ast.ClassDef, inner: Wrapper) -> set[Wrapper]:
    """`self._name = name` in the constructor, and `import_module(self._name)` in a method."""
    imported = {
        a.attr
        for a in _calls(owner, inner)
        if isinstance(a, ast.Attribute) and isinstance(a.value, ast.Name) and a.value.id == "self"
    }
    if not imported:
        return set()
    for node in owner.body:
        if isinstance(node, Function) and node.name == "__init__":
            kept = {
                n.value.id
                for n in ast.walk(node)
                if isinstance(n, ast.Assign)
                and isinstance(n.value, ast.Name)
                and any(isinstance(t, ast.Attribute) and t.attr in imported for t in n.targets)
            }
            return _as_wrappers(node, kept, owner)
    return set()


def _as_wrappers(node: Function, passed: set[str], owner: ast.ClassDef | None) -> set[Wrapper]:
    positional = [a.arg for a in (*node.args.posonlyargs, *node.args.args)]
    if owner is not None and positional and positional[0] in {"self", "cls", "mcs"}:
        positional = positional[1:]
    name = owner.name if owner is not None and node.name == "__init__" else node.name
    found = {Wrapper(name, i, p) for i, p in enumerate(positional) if p in passed}
    return found | {Wrapper(name, None, a.arg) for a in node.args.kwonlyargs if a.arg in passed}
