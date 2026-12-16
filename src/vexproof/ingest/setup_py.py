"""A setup script's `install_requires` and `extras_require`, read without running it (ADR 0024).

Setup scripts rarely pass a bare list to `setup()`. They build it: a dict of keyword arguments
passed with `**`, a list extended under `if sys.version_info < (3,)`, a requirements file read
into a variable, a helper function that calls `setup()`. This module follows those steps over
the syntax tree, statement by statement, as data:

- literals (strings, numbers, lists, tuples, dicts), `dict(...)`, list `+`, `+=`, `.append`,
  `.extend`, `.update` and `d[key] = value`;
- `sys.version_info` tests, decided for the target Python, so the branch that runs is the only
  one read;
- `open("<file in the sdist>").read()`, `.splitlines()`, `.readlines()`, also through `with`;
- `setup()` called at module level or inside a function the module defines (its parameters are
  unknown).

Everything else is unknown. An unknown value never stands for "no requirements": if any
`setup()` call's requirements are unknown, or two calls disagree, the script is unreadable. A
branch whose condition is unknown is followed both ways, and a name the two ways bind
differently is unknown.
"""

from __future__ import annotations

# ruff: noqa: ANN401 - this evaluates Python values of any type, as Python itself does
import ast
import itertools
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

UNKNOWN: Any = type("Unknown", (), {"__repr__": lambda _: "UNKNOWN"})()
_KEYS = ("install_requires", "extras_require")


@dataclass(frozen=True)
class _File:
    name: str


@dataclass
class _Dict:
    """A dict whose keys are all known; values may be UNKNOWN."""

    items: dict[str, Any] = field(default_factory=dict)


Env = dict[str, Any]


class Unreadable(Exception):  # noqa: N818 - a result, raised to unwind the walk
    pass


def read_setup_py(
    source: str, files: Mapping[str, str], python: tuple[int, int]
) -> tuple[list[str], dict[str, list[str]]]:
    """(install_requires, extras_require) of a setup script; raises Unreadable."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError) as exc:
        raise Unreadable("setup.py does not parse as Python 3") from exc
    reader = _Reader(files, python)
    reader.functions = {
        n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    reader.block(tree.body, {})
    if not reader.calls:
        raise Unreadable("setup.py calls no setup() that can be followed")
    first = reader.calls[0]
    if any(call != first for call in reader.calls[1:]):
        raise Unreadable("setup.py's setup() calls give different requirements")
    return first


class _Reader:
    def __init__(self, files: Mapping[str, str], python: tuple[int, int]) -> None:
        self.files = files
        self.python = python
        self.functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
        self.calls: list[tuple[list[str], dict[str, list[str]]]] = []
        self.sys_names: set[str] = set()
        self.version_names: set[str] = set()
        self._depth = 0

    # statements

    def block(self, body: list[ast.stmt], env: Env) -> None:
        for statement in body:
            self.statement(statement, env)

    def statement(self, node: ast.stmt, env: Env) -> None:  # noqa: PLR0912 - one case per statement kind
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            self._import(node, env)
        elif isinstance(node, ast.Assign):
            value = self.value(node.value, env)
            for target in node.targets:
                self._bind(target, value, env)
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            self._bind(node.target, self.value(node.value, env), env)
        elif isinstance(node, ast.AugAssign):
            self._augment(node, env)
        elif isinstance(node, ast.Expr):
            self.value(node.value, env)
        elif isinstance(node, ast.If):
            self._branches(self.value(node.test, env), node.body, node.orelse, env)
        elif isinstance(node, ast.Try):
            self._branches(UNKNOWN, node.body + node.orelse, _handlers(node), env)
            self.block(node.finalbody, env)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                value = self.value(item.context_expr, env)
                if item.optional_vars is not None:
                    self._bind(item.optional_vars, value, env)
            self.block(node.body, env)
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
            # A loop may run any number of times: what it binds is unknown afterwards.
            for name in _bound_names(node):
                env[name] = UNKNOWN
            self.block(node.body, {**env})  # setup() calls inside still count
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            env[node.name] = UNKNOWN
        elif isinstance(node, (ast.Global, ast.Nonlocal, ast.Pass, ast.Return, ast.Raise)):
            if isinstance(node, ast.Return) and node.value is not None:
                self.value(node.value, env)
        elif isinstance(node, ast.Delete):
            for target in node.targets:
                self._bind(target, UNKNOWN, env)
        elif isinstance(node, (ast.Assert, ast.Break, ast.Continue)):
            pass
        else:
            for name in _bound_names(node):
                env[name] = UNKNOWN

    def _branches(self, test: Any, body: list[ast.stmt], orelse: list[ast.stmt], env: Env) -> None:
        if test is True or test is False:
            self.block(body if test else orelse, env)
            return
        left, right = _copy(env), _copy(env)
        self.block(body, left)
        self.block(orelse, right)
        for name in set(left) | set(right):
            env[name] = _merge(left.get(name, UNKNOWN), right.get(name, UNKNOWN))

    def _import(self, node: ast.Import | ast.ImportFrom, env: Env) -> None:
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name.split(".")[0]
                env[bound] = UNKNOWN
                if alias.name == "sys":
                    self.sys_names.add(bound)
            return
        for alias in node.names:
            bound = alias.asname or alias.name
            env[bound] = UNKNOWN
            if node.module == "sys" and alias.name == "version_info":
                self.version_names.add(bound)

    def _bind(self, target: ast.expr, value: Any, env: Env) -> None:
        if isinstance(target, ast.Name):
            env[target.id] = value
        elif isinstance(target, (ast.Tuple, ast.List)):
            values = value if isinstance(value, (list, tuple)) else None
            for i, element in enumerate(target.elts):
                part = values[i] if values is not None and i < len(values) else UNKNOWN
                self._bind(element, part, env)
        elif isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name):
            container = env.get(target.value.id, UNKNOWN)
            key = self.value(target.slice, env)
            if isinstance(container, _Dict) and isinstance(key, str):
                container.items[key] = value
            elif isinstance(container, (_Dict, list)):
                env[target.value.id] = UNKNOWN
        elif isinstance(target, ast.Starred):
            self._bind(target.value, UNKNOWN, env)

    def _augment(self, node: ast.AugAssign, env: Env) -> None:
        if not isinstance(node.target, ast.Name):
            self._bind(node.target, UNKNOWN, env)
            return
        current = env.get(node.target.id, UNKNOWN)
        added = self.value(node.value, env)
        if isinstance(node.op, ast.Add) and isinstance(current, list) and isinstance(added, list):
            env[node.target.id] = current + added
        else:
            env[node.target.id] = UNKNOWN

    # expressions

    def value(self, node: ast.expr, env: Env) -> Any:  # noqa: PLR0911, PLR0912 - one case per expression kind
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, (ast.List, ast.Tuple)):
            items = [self.value(e, env) for e in node.elts]
            if any(isinstance(e, ast.Starred) for e in node.elts):
                return UNKNOWN
            return items if isinstance(node, ast.List) else tuple(items)
        if isinstance(node, ast.Dict):
            result = _Dict()
            for key, item in zip(node.keys, node.values, strict=True):
                if key is None:  # {**other}
                    other = self.value(item, env)
                    if not isinstance(other, _Dict):
                        return UNKNOWN
                    result.items.update(other.items)
                    continue
                k = self.value(key, env)
                if not isinstance(k, str):
                    return UNKNOWN
                result.items[k] = self.value(item, env)
            return result
        if isinstance(node, ast.Name):
            return env.get(node.id, UNKNOWN)
        if isinstance(node, ast.BinOp):
            left, right = self.value(node.left, env), self.value(node.right, env)
            if isinstance(node.op, ast.Add) and isinstance(left, list) and isinstance(right, list):
                return left + right
            return UNKNOWN
        if isinstance(node, ast.Compare):
            return self._compare(node, env)
        if isinstance(node, ast.BoolOp):
            values = [self.value(v, env) for v in node.values]
            if all(v is True or v is False for v in values):
                return all(values) if isinstance(node.op, ast.And) else any(values)
            return UNKNOWN
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            inner = self.value(node.operand, env)
            return (not inner) if inner is True or inner is False else UNKNOWN
        if isinstance(node, ast.IfExp):
            test = self.value(node.test, env)
            if test is True or test is False:
                return self.value(node.body if test else node.orelse, env)
            return _merge(self.value(node.body, env), self.value(node.orelse, env))
        if isinstance(node, ast.Subscript):
            return self._subscript(node, env)
        if isinstance(node, ast.Attribute):
            return self._attribute(node, env)
        if isinstance(node, ast.Call):
            return self._call(node, env)
        return UNKNOWN

    def _version(self, node: ast.expr) -> tuple[int, ...] | None:
        """The target's `sys.version_info` if `node` names it."""
        info = (*self.python, 0)
        if isinstance(node, ast.Name) and node.id in self.version_names:
            return info
        if (
            isinstance(node, ast.Attribute)
            and node.attr == "version_info"
            and isinstance(node.value, ast.Name)
            and node.value.id in self.sys_names
        ):
            return info
        return None

    def _compare(self, node: ast.Compare, env: Env) -> Any:
        values = [self.value(node.left, env)] + [self.value(c, env) for c in node.comparators]
        if any(v is UNKNOWN or isinstance(v, (_Dict, _File)) for v in values):
            return UNKNOWN
        ops: dict[type, Callable[[Any, Any], bool]] = {
            ast.Lt: lambda a, b: a < b,
            ast.LtE: lambda a, b: a <= b,
            ast.Gt: lambda a, b: a > b,
            ast.GtE: lambda a, b: a >= b,
            ast.Eq: lambda a, b: a == b,
            ast.NotEq: lambda a, b: a != b,
        }
        values = [tuple(v) if isinstance(v, list) else v for v in values]
        result = True
        for op, (left, right) in zip(node.ops, itertools.pairwise(values), strict=True):
            compare = ops.get(type(op))
            if compare is None:
                return UNKNOWN
            try:
                result = result and compare(left, right)
            except TypeError:
                return UNKNOWN
        return result

    def _subscript(self, node: ast.Subscript, env: Env) -> Any:
        version = self._version(node.value)
        container = version if version is not None else self.value(node.value, env)
        if isinstance(node.slice, ast.Slice):
            parts = [node.slice.lower, node.slice.upper, node.slice.step]
            bounds = [None if p is None else self.value(p, env) for p in parts]
            if isinstance(container, (tuple, list, str)) and all(
                b is None or isinstance(b, int) for b in bounds
            ):
                return container[slice(*bounds)]
            return UNKNOWN
        key = self.value(node.slice, env)
        if isinstance(container, _Dict) and isinstance(key, str):
            return container.items.get(key, UNKNOWN)
        if isinstance(container, (tuple, list)) and isinstance(key, int):
            return container[key] if -len(container) <= key < len(container) else UNKNOWN
        return UNKNOWN

    def _attribute(self, node: ast.Attribute, env: Env) -> Any:
        version = self._version(node)
        if version is not None:
            return version
        base = self._version(node.value)
        if base is not None and node.attr in {"major", "minor", "micro"}:
            return base[("major", "minor", "micro").index(node.attr)]
        return UNKNOWN

    def _call(self, node: ast.Call, env: Env) -> Any:  # noqa: PLR0911 - one case per known call
        func = node.func
        if isinstance(func, ast.Name) and func.id in self.functions:
            # the module's own function, even one named setup: follow it
            if self._depth < 3:  # noqa: PLR2004
                self._run_function(self.functions[func.id], env)
            return UNKNOWN
        if _is_setup(func):
            self._setup(node, env)
            return None
        if isinstance(func, ast.Name):
            if func.id == "dict" and not any(isinstance(a, ast.Starred) for a in node.args):
                return self._dict_call(node, env)
            if func.id in {"list", "tuple"} and len(node.args) == 1 and not node.keywords:
                inner = self.value(node.args[0], env)
                return list(inner) if isinstance(inner, (list, tuple)) else UNKNOWN
            if func.id == "open":
                return self._open(node, env)
        if isinstance(func, ast.Attribute):
            if (
                func.attr == "open"
                and isinstance(func.value, ast.Name)
                and func.value.id
                in {
                    "io",
                    "codecs",
                }
            ):
                return self._open(node, env)
            receiver = self.value(func.value, env)
            args = [self.value(a, env) for a in node.args]
            return self._method(func, receiver, args, node, env)
        for arg in node.args:
            self.value(arg, env)
        return UNKNOWN

    def _method(  # noqa: PLR0911, PLR0912 - one case per method
        self, func: ast.Attribute, receiver: Any, args: list[Any], node: ast.Call, env: Env
    ) -> Any:
        name = func.attr
        target = func.value.id if isinstance(func.value, ast.Name) else None
        if isinstance(receiver, _File) and name == "read":
            return self.files.get(receiver.name, UNKNOWN)
        if isinstance(receiver, _File) and name == "readlines":
            text = self.files.get(receiver.name)
            return text.splitlines(keepends=True) if text is not None else UNKNOWN
        if isinstance(receiver, str) and name == "splitlines":
            return receiver.splitlines()
        if isinstance(receiver, str) and name == "split" and args in ([], ["\n"]):
            return receiver.split(*args)
        if isinstance(receiver, str) and name == "strip" and not args:
            return receiver.strip()
        if isinstance(receiver, list) and name in {"append", "extend", "insert"} and target:
            if name == "append" and len(args) == 1:
                receiver.append(args[0])
            elif name == "extend" and len(args) == 1 and isinstance(args[0], (list, tuple)):
                receiver.extend(args[0])
            else:
                env[target] = UNKNOWN
            return None
        if isinstance(receiver, _Dict) and name == "update" and target:
            if len(args) == 1 and isinstance(args[0], _Dict) and not node.keywords:
                receiver.items.update(args[0].items)
            elif not args and all(k.arg for k in node.keywords):
                receiver.items.update(
                    {k.arg: self.value(k.value, env) for k in node.keywords if k.arg}
                )
            else:
                env[target] = UNKNOWN
            return None
        if isinstance(receiver, _Dict) and name == "copy" and not args:
            return _Dict(dict(receiver.items))
        if isinstance(receiver, _Dict) and name == "get" and args and isinstance(args[0], str):
            return receiver.items.get(args[0], args[1] if len(args) > 1 else None)
        if target and isinstance(receiver, (list, _Dict)):
            env[target] = UNKNOWN  # any other method may change it
        return UNKNOWN

    def _dict_call(self, node: ast.Call, env: Env) -> Any:
        result = _Dict()
        if node.args:
            if len(node.args) != 1:
                return UNKNOWN
            base = self.value(node.args[0], env)
            if not isinstance(base, _Dict):
                return UNKNOWN
            result.items.update(base.items)
        for keyword in node.keywords:
            if keyword.arg is None:
                other = self.value(keyword.value, env)
                if not isinstance(other, _Dict):
                    return UNKNOWN
                result.items.update(other.items)
            else:
                result.items[keyword.arg] = self.value(keyword.value, env)
        return result

    def _open(self, node: ast.Call, env: Env) -> Any:
        name = self.value(node.args[0], env) if node.args else UNKNOWN
        if isinstance(name, str) and name.lstrip("./") in self.files:
            return _File(name.lstrip("./"))
        return UNKNOWN

    def _run_function(self, function: ast.FunctionDef | ast.AsyncFunctionDef, env: Env) -> None:
        """Follow a helper that calls setup(): its parameters are unknown, globals as now."""
        local = _copy(env)
        for arg in [*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs]:
            local[arg.arg] = UNKNOWN
        self._depth += 1
        try:
            self.block(function.body, local)
        finally:
            self._depth -= 1

    def _setup(self, node: ast.Call, env: Env) -> None:
        given: dict[str, Any] = {}
        closed = True  # every keyword setup() gets is known by name
        for keyword in node.keywords:
            if keyword.arg is None:
                spread = self.value(keyword.value, env)
                if isinstance(spread, _Dict):
                    given.update(spread.items)
                else:
                    closed = False
            else:
                given[keyword.arg] = self.value(keyword.value, env)
        if any(isinstance(a, ast.Starred) for a in node.args):
            closed = False
        if not closed and not all(key in given for key in _KEYS):
            raise Unreadable("setup.py passes setup() keywords that cannot be read")
        requires = _strings(given.get("install_requires", []))
        extras = _extras(given.get("extras_require", _Dict()))
        if requires is None:
            raise Unreadable("setup.py install_requires cannot be read")
        if extras is None:
            raise Unreadable("setup.py extras_require cannot be read")
        self.calls.append((requires, extras))


def _strings(value: Any) -> list[str] | None:
    if isinstance(value, str):
        value = value.splitlines()
    if not isinstance(value, (list, tuple)) or not all(isinstance(v, str) for v in value):
        return None
    lines = [s for v in value if (s := v.split("#", 1)[0].strip())]
    if any(line.startswith("-") for line in lines):
        return None  # pip options (-r, -e, --hash): not something setup() accepts
    return lines


def _extras(value: Any) -> dict[str, list[str]] | None:
    if not isinstance(value, _Dict):
        return None
    found: dict[str, list[str]] = {}
    for key, reqs in value.items.items():
        lines = _strings(reqs)
        if lines is None:
            return None
        found[key] = lines
    return found


def _is_setup(func: ast.expr) -> bool:
    if isinstance(func, ast.Name):
        return func.id == "setup"
    return isinstance(func, ast.Attribute) and func.attr == "setup"


def _handlers(node: ast.Try) -> list[ast.stmt]:
    return [s for handler in node.handlers for s in handler.body]


def _bound_names(node: ast.AST) -> set[str]:
    return {
        n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
    }


def _copy(env: Env) -> Env:
    """A copy whose lists and dicts can change without changing `env`'s."""
    return {k: _copy_value(v) for k, v in env.items()}


def _copy_value(value: Any) -> Any:
    if isinstance(value, list):
        return [_copy_value(v) for v in value]
    if isinstance(value, _Dict):
        return _Dict({k: _copy_value(v) for k, v in value.items.items()})
    return value


def _merge(a: Any, b: Any) -> Any:
    """What a name holds after a branch that bound it to `a` one way and `b` the other: a dict
    keeps its keys, each unknown where the two ways differ (a key set in one way only too)."""
    if isinstance(a, _Dict) and isinstance(b, _Dict):
        keys = a.items.keys() | b.items.keys()
        return _Dict(
            {
                k: a.items[k]
                if k in a.items and k in b.items and _same(a.items[k], b.items[k])
                else UNKNOWN
                for k in keys
            }
        )
    return a if _same(a, b) else UNKNOWN


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, _Dict) and isinstance(b, _Dict):
        return a.items.keys() == b.items.keys() and all(
            _same(a.items[k], b.items[k]) for k in a.items
        )
    if a is UNKNOWN or b is UNKNOWN:
        return False
    return bool(type(a) is type(b) and a == b)
