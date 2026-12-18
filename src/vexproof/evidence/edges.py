"""Typed edges: calls frameworks make by declaration, which the call index cannot see (ADR 0016).

The model proposes an edge as a kind, a file, a name and a target; code checks it. Each kind has
one check, written here with tests, and a kind without a check is refused. Every edge is anchored
in reached code: its dispatch site (where the signal is sent, where the registry is read) must be
in a module the project reaches, and its registration must be in a module the project loads. An
edge whose anchor is not reached is rejected, never treated as a new entry point.

- **signal**: `file` connects `name` (the receiver, as written there) to a signal, with
  `@receiver(signal)` or `signal.connect(receiver)` at the module's top level or in an
  `AppConfig.ready`; `target` is the receiver's qualified name. The edge runs from every reached
  `signal.send(...)` (or `send_robust`) to the receiver.
- **registry**: `file` registers `target` under the key `name`, with `REGISTRY["name"] = target`,
  a dict literal, or a call such as `register_decoder("name", target)` whose function stores its
  arguments in a module-level dict. The edge runs from every reached line that reads that dict
  (`REGISTRY[key]`, `REGISTRY.get(key)`) with the same literal key, or with a computed one, to the
  target (its `__init__` for a class).

A verified edge can only add a path, so it can make an alert reachable and never clear one.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass

from vexproof.static.codeindex import CodeIndex, ModuleCode, Scope

KINDS = ("signal", "registry")  # every kind with a check; template edges need a template parser
RECEIVER = "django.dispatch.dispatcher.receiver"
_SENDS = ("send", "send_robust", "asend", "asend_robust")
_DOTTED = r"[A-Za-z_][\w.]*"
MAX_EDGES = 20


@dataclass(frozen=True)
class EdgeProposal:
    kind: str
    file: str  # the file holding the registration: a path as shown, or a module name
    name: str  # the receiver as written there (signal), or the key (registry)
    target: str  # qualified name the edge leads to


@dataclass(frozen=True)
class TypedEdge:
    kind: str
    caller: Scope  # where the dispatch happens: the send, or the registry read
    line: int
    callee: Scope
    note: str

    @property
    def rule(self) -> str:
        return f"{self.kind}_edge"


def check_edge(  # noqa: PLR0911 - one return per failed check
    proposal: EdgeProposal, index: CodeIndex
) -> list[TypedEdge] | str:
    """The edges a proposal stands for, or why it is rejected."""
    if proposal.kind not in KINDS:
        return f"no check exists for {proposal.kind!r} edges; kinds with a check: {list(KINDS)}"
    module = _module(proposal.file, index)
    if module is None:
        return f"{proposal.file} is not a module of the project or its packages"
    if not index.reach.is_reached(module):
        return f"{module} is never loaded, so nothing it registers runs"
    target = index.scope(proposal.target)
    if (target is None or target.kind != "function") and not index.is_class(proposal.target):
        return f"{proposal.target} is not a known function or class"
    code = index.code(module)
    if code is None:  # pragma: no cover - a reached module always has code
        return f"{module} could not be read"
    try:
        tree = ast.parse("\n".join(code.lines))
    except SyntaxError:
        return f"{module} could not be parsed"
    if proposal.kind == "signal":
        return _signal(proposal, module, code, tree, index)
    return _registry(proposal, module, code, tree, index)


# -- signals ------------------------------------------------------------------------------------


def _signal(
    proposal: EdgeProposal, module: str, code: ModuleCode, tree: ast.Module, index: CodeIndex
) -> list[TypedEdge] | str:
    receiver = index.scope(proposal.target)
    if receiver is None:
        return f"{proposal.target} is not a known function: a signal receiver is a function"
    if not _names(proposal.name, receiver.qualname):
        return f"{proposal.name!r} does not name {receiver.qualname}"
    signals = _connections(receiver, module, code, tree, index)
    if not signals:
        return (
            f"{module} has no @receiver(...) or .connect(...) for {receiver.qualname} at its top "
            "level or in an AppConfig.ready"
        )
    edges: list[TypedEdge] = []
    rel = index.reach.modules[module].rel
    for signal, registered_at in dict.fromkeys(signals):  # registered_at: "23 (ready, ...)"
        short = signal.rsplit(".", 1)[-1]
        pattern = re.compile(rf"({_DOTTED})\.(?:{'|'.join(_SENDS)})\(")
        for caller, line, text in _reached_lines(index, f"{short}."):
            for match in pattern.finditer(text):
                if _resolve_text(index, caller.module, match.group(1)) != signal:
                    continue
                note = (
                    f"{caller.qualname} sends {signal} at line {line}; {rel}:{registered_at} "
                    f"connects {receiver.qualname} to it"
                )
                edges.append(TypedEdge("signal", caller, line, receiver, note))
    if not edges:
        names = ", ".join(sorted({s for s, _ in signals}))
        return f"{receiver.qualname} is connected to {names}, but no reached code sends it"
    return edges[:MAX_EDGES]


def _connections(
    receiver: Scope, module: str, code: ModuleCode, tree: ast.Module, index: CodeIndex
) -> list[tuple[str, str]]:
    """The signals `module` connects `receiver` to, with where each registration is."""
    signals: list[tuple[str, str]] = []
    for node, where in _registration_nodes(tree):
        if (
            isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            and where == "top"
            and f"{module}.{node.name}" == receiver.qualname
        ):
            for deco in node.decorator_list:
                if (
                    isinstance(deco, ast.Call)
                    and deco.args
                    and _resolve(index, module, code, deco.func) == RECEIVER
                ):
                    first = deco.args[0]
                    items = first.elts if isinstance(first, ast.List | ast.Tuple) else [first]
                    signals += [
                        (s, str(deco.lineno)) for s in _all_resolved(index, module, code, items)
                    ]
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "connect"
        ):
            given = node.args[0] if node.args else _keyword(node, "receiver")
            if given is None or _resolve(index, module, code, given) != receiver.qualname:
                continue
            signal = _resolve(index, module, code, node.func.value)
            if signal:
                place = str(node.lineno) if where == "top" else f"{node.lineno} ({where})"
                signals.append((signal, place))
    return signals


# -- registries ---------------------------------------------------------------------------------


def _registry(
    proposal: EdgeProposal, module: str, code: ModuleCode, tree: ast.Module, index: CodeIndex
) -> list[TypedEdge] | str:
    callee = _callee(proposal.target, index)
    if isinstance(callee, str):
        return callee
    stores: list[tuple[str, int]] = []  # the registry dict, line of the registration
    for node, _ in _registration_nodes(tree):
        stores += _stores(node, proposal, module, code, index)
    if not stores:
        return (
            f"{module} does not register {proposal.target} under the key {proposal.name!r} "
            "(as REGISTRY[key] = ..., a dict literal, or a register call that stores into a "
            "module-level dict)"
        )
    edges: list[TypedEdge] = []
    rel = index.reach.modules[module].rel
    for registry, registered_at in dict.fromkeys(stores):
        short = re.escape(registry.rsplit(".", 1)[-1])
        name = rf"(?<![\w.])((?:[A-Za-z_]\w*\.)*{short})"
        read = re.compile(rf"{name}\s*(?:\[(.+?)\](?!\s*=[^=])|\.get\()")  # not a store
        for caller, line, text in _reached_lines(index, registry.rsplit(".", 1)[-1]):
            for match in read.finditer(text):
                if _resolve_text(index, caller.module, match.group(1)) != registry:
                    continue
                key = _literal(match.group(2)) if match.group(2) else None
                if key is not None and key != proposal.name:
                    continue  # reads another entry
                how = "the same key" if key is not None else "a computed key"
                note = (
                    f"{caller.qualname} reads {registry} with {how} at line {line}; "
                    f"{rel}:{registered_at} registers {proposal.target} as {proposal.name!r}"
                )
                edges.append(TypedEdge("registry", caller, line, callee, note))
    if not edges:
        names = ", ".join(sorted({r for r, _ in stores}))
        return f"{proposal.target} is registered in {names}, but no reached code reads that entry"
    return edges[:MAX_EDGES]


def _callee(target: str, index: CodeIndex) -> Scope | str:
    """What a registry entry leads to: the function, or what instantiating the class runs."""
    scope = index.scope(target)
    if scope is not None and scope.kind == "function":
        return scope
    owner = index.mro_owner(target, "__init__")
    init = index.scope(f"{owner}.__init__") if owner else None
    if init is None:
        return f"{target} is a class without an __init__ in Python code to run"
    return init


def _stores(
    node: ast.AST, proposal: EdgeProposal, module: str, code: ModuleCode, index: CodeIndex
) -> list[tuple[str, int]]:
    """The registry dicts `node` stores `target` into under the key `name`."""
    found: list[tuple[str, int]] = []

    def is_target(value: ast.expr) -> bool:
        return _resolve(index, module, code, value) == proposal.target

    if isinstance(node, ast.Assign):
        for lhs in node.targets:
            if (
                isinstance(lhs, ast.Subscript)
                and _constant(lhs.slice) == proposal.name
                and is_target(node.value)
            ):
                found.append((_resolve(index, module, code, lhs.value), node.lineno))
            elif (
                isinstance(lhs, ast.Name)
                and isinstance(node.value, ast.Dict)
                and any(
                    k is not None and _constant(k) == proposal.name and is_target(v)
                    for k, v in zip(node.value.keys, node.value.values, strict=True)
                )
            ):
                found.append((f"{module}.{lhs.id}", node.lineno))
    elif (
        isinstance(node, ast.Call)
        and len(node.args) >= 2  # noqa: PLR2004 - key and value
        and _constant(node.args[0]) == proposal.name
        and is_target(node.args[1])
    ):
        function = index.scope(_resolve(index, module, code, node.func))
        store = _stored_in(function, index) if function else None
        if store:
            found.append((store, node.lineno))
    return [(r, line) for r, line in found if r]


def _stored_in(function: Scope, index: CodeIndex) -> str | None:
    """The module-level dict a register function stores its first two arguments in."""
    code = index.code(function.module)
    if code is None:  # pragma: no cover
        return None
    text = "\n".join(code.lines[function.start - 1 : function.end])
    try:
        tree = ast.parse(_dedent(text))
    except SyntaxError:
        return None
    defs = [n for n in tree.body if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)]
    if not defs:
        return None
    params = [a.arg for a in defs[0].args.args if a.arg not in {"self", "cls"}]
    if len(params) < 2:  # noqa: PLR2004 - key and value
        return None
    key, value = params[:2]
    for node in ast.walk(defs[0]):
        if not isinstance(node, ast.Assign):
            continue
        for lhs in node.targets:
            if (
                isinstance(lhs, ast.Subscript)
                and isinstance(lhs.value, ast.Name)
                and _uses(lhs.slice, key)
                and _uses(node.value, value)
            ):
                return _resolve_text(index, function.module, lhs.value.id)
    return None


# -- helpers ------------------------------------------------------------------------------------


def _module(file: str, index: CodeIndex) -> str | None:
    wanted = file.strip().removeprefix("./")
    if wanted in index.reach.modules:
        return wanted
    for name, source in index.reach.modules.items():
        if source.rel == wanted:
            return name
    return None


def _registration_nodes(tree: ast.Module) -> list[tuple[ast.AST, str]]:
    """Statements that run when the module loads, and the bodies of `AppConfig.ready`."""
    found: list[tuple[ast.AST, str]] = []
    for stmt in tree.body:
        found.append((stmt, "top"))
        if isinstance(stmt, ast.Expr):
            found.append((stmt.value, "top"))
        elif isinstance(stmt, ast.ClassDef):
            for item in stmt.body:
                if isinstance(item, ast.FunctionDef) and item.name == "ready":
                    direct = {id(x.value) for x in item.body if isinstance(x, ast.Expr)}
                    found += [
                        (n, "ready" if id(n) in direct else "ready, under a condition")
                        for n in ast.walk(item)
                        if isinstance(n, ast.Call)
                    ]
    return found


def _dotted(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        head = _dotted(node.value)
        return f"{head}.{node.attr}" if head else None
    return None


def _resolve(index: CodeIndex, module: str, code: ModuleCode, node: ast.expr) -> str:
    text = _dotted(node)
    return _resolve_text(index, module, text, code) if text else ""


def _resolve_text(index: CodeIndex, module: str, text: str, code: ModuleCode | None = None) -> str:
    """The dotted path a name written in `module` refers to."""
    code = code or index.code(module)
    head, _, rest = text.partition(".")
    base = code.bindings.get(head) if code else None
    dotted = ".".join(p for p in (base or f"{module}.{head}", rest) if p)
    return index.resolve(dotted)


def _all_resolved(
    index: CodeIndex, module: str, code: ModuleCode, nodes: list[ast.expr]
) -> list[str]:
    return [r for n in nodes if (r := _resolve(index, module, code, n))]


def _names(written: str, qualname: str) -> bool:
    written = written.strip()
    return written == qualname or qualname.endswith(f".{written}")


def _keyword(node: ast.Call, name: str) -> ast.expr | None:
    return next((k.value for k in node.keywords if k.arg == name), None)


def _constant(node: ast.expr) -> object:
    return node.value if isinstance(node, ast.Constant) else None


def _literal(text: str) -> str | None:
    try:
        value = ast.literal_eval(text.strip())
    except (ValueError, SyntaxError):
        return None
    return value if isinstance(value, str) else None


def _uses(node: ast.expr, name: str) -> bool:
    return any(isinstance(n, ast.Name) and n.id == name for n in ast.walk(node))


def _dedent(text: str) -> str:
    lines = text.splitlines()
    indent = min((len(x) - len(x.lstrip()) for x in lines if x.strip()), default=0)
    return "\n".join(x[indent:] for x in lines)


def _reached_lines(index: CodeIndex, needle: str) -> list[tuple[Scope, int, str]]:
    """Lines of reached modules that contain `needle`, with the innermost scope around each."""
    found: list[tuple[Scope, int, str]] = []
    for module in sorted(index.reach.reached):
        code = index.code(module)
        if code is None:
            continue
        for number, text in enumerate(code.lines, start=1):
            if needle in text and not text.lstrip().startswith("#"):
                scope = _enclosing(code, number)
                if scope is not None:
                    found.append((scope, number, text))
    return found


def _enclosing(code: ModuleCode, line: int) -> Scope | None:
    around = [s for s in code.scopes.values() if s.start <= line <= s.end]
    return min(around, key=lambda s: s.end - s.start, default=None)
