"""Programs that the project's own Python code starts: `subprocess.run("black .", shell=True)`.

No import shows such a use, so vexproof cleared `black` on a project that runs it on every call
(found by the held-out evaluation, ADR 0029). Two things are read here, from production files:

- the text that may name a command. Once the project starts any program, every string in its code is
  read, because the name often stands elsewhere: `args = ["gunicorn"]`, or a setting;
- the launches whose program the code does not show, such as a command that comes from a user or
  the environment. Any installed tool could be the one.

Reading too much can cost a clear and never cause a wrong one.
"""

from __future__ import annotations

import ast
import re
import warnings
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from vexproof.static.project import MAX_FILE_BYTES, inside_file, is_test_path, python_files

_LAUNCHERS = frozenset(
    {f"subprocess.{n}" for n in (
        "run", "call", "check_call", "check_output", "Popen", "getoutput", "getstatusoutput",
    )}
    | {f"os.{n}" for n in (
        "system", "popen", "startfile", "posix_spawn", "posix_spawnp",
        *(f"exec{s}" for s in ("v", "ve", "vp", "vpe", "l", "le", "lp", "lpe")),
        *(f"spawn{s}" for s in ("v", "ve", "vp", "vpe", "l", "le", "lp", "lpe")),
    )}
    | {"asyncio.create_subprocess_exec", "asyncio.create_subprocess_shell", "pty.spawn"}
    | {"commands.getoutput", "commands.getstatusoutput"}  # Python 2
)  # fmt: skip
_LOOP_LAUNCHERS = frozenset({"subprocess_exec", "subprocess_shell"})  # methods of an event loop
# Launchers that take the program and its arguments one by one, not as a list.
_ONE_BY_ONE = re.compile(r"^(?:exec|spawn)l|^(?:create_)?subprocess_exec$")
# Libraries whose use is itself a way to start programs: what they run is not worked out.
_LAUNCH_LIBRARIES = frozenset(
    {"sh", "plumbum", "invoke", "fabric", "pexpect", "delegator", "envoy", "sarge"}
)
_COMMAND_KEYWORDS = frozenset({"args", "cmd", "command", "program", "file", "path"})
_UNKNOWN = "\0"  # stands where a command's text is worked out while the program runs
_PY2_LAUNCH = re.compile(r"\b(?:subprocess|commands)\b|\bos\.(?:system|popen|exec|spawn)")
_QUOTED = re.compile(r"\"([^\"\n]+)\"|'([^'\n]+)'")
# A part worked out at run time that stands where a program's name goes: `cd x && {cmd}`
_HIDES = re.compile(
    r"(?:^|&&|\|\||[;|&\n]|\$\(|(?:^|\s)(?:sudo|env|nohup|exec|time|xargs|nice|run|-m|-c))"
    r"\s*[\"']?(?:\0|\{|%[sr(])"
)


@dataclass(frozen=True)
class Launches:
    texts: tuple[tuple[str, str], ...] = ()  # (file:line, text that may name a command)
    unknown: tuple[str, ...] = ()  # file:line of launches whose program the code does not show


def project_launches(root: Path) -> Launches:
    """What the project's production code may start. Empty when it starts nothing."""
    texts: list[tuple[str, str]] = []
    unknown: list[str] = []
    launches = False
    for rel in python_files(root):
        path = root.joinpath(*rel.parts)
        if is_test_path(rel) or not inside_file(path, root):
            continue
        if path.stat().st_size > MAX_FILE_BYTES:
            continue
        source = path.read_text(encoding="utf-8", errors="replace")
        found, hidden, strings = _read(source)
        launches |= found
        unknown += [f"{rel}:{line}" for line in hidden]
        texts += [(f"{rel}:{line}", text) for line, text in strings]
    return Launches(tuple(texts), tuple(unknown)) if launches else Launches()


_Strings = list[tuple[int, str]]  # line, text


def _read(source: str) -> tuple[bool, list[int], _Strings]:
    """(starts a program, lines where the program is not shown, strings with their lines)."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return _read_as_text(source)
    names = _imported(tree)
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and _launches(n, names)]
    called = {id(c.func) for c in calls}
    passed = [  # `runner = subprocess.run`: what it is given later is not worked out
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Attribute | ast.Name)
        and id(n) not in called
        and _dotted(n, names) in _LAUNCHERS
    ]
    library = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Import | ast.ImportFrom) and _imports_launcher(n)
    ]
    hidden = {n.lineno for n in (*library, *passed)}
    if calls:
        assigned = _assignments(tree)
        hidden |= {c.lineno for c in calls if not _shown(_program(c), assigned, names)}
    run = [(c.lineno, _text(p)) for c in calls if (p := _program(c)) is not None]
    return bool(calls or library or passed), sorted(hidden), [*run, *_strings(tree)]


def _read_as_text(source: str) -> tuple[bool, list[int], _Strings]:
    """A file that is not Python 3: a launch cannot be told apart, so its program is unknown."""
    lines = source.splitlines()
    hits = [i for i, line in enumerate(lines, 1) if _PY2_LAUNCH.search(line)]
    quoted = [(i, a or b) for i, line in enumerate(lines, 1) for a, b in _QUOTED.findall(line)]
    return bool(hits), hits, quoted


def _imported(tree: ast.Module) -> dict[str, str]:
    names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                names[alias.asname or top] = alias.name if alias.asname else top
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                names[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return names


def _imports_launcher(node: ast.Import | ast.ImportFrom) -> bool:
    if isinstance(node, ast.Import):
        return any(a.name.split(".")[0] in _LAUNCH_LIBRARIES for a in node.names)
    return not node.level and (node.module or "").split(".")[0] in _LAUNCH_LIBRARIES


def _dotted(node: ast.expr, names: dict[str, str]) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return ""
    return ".".join([names.get(node.id, node.id), *reversed(parts)])


def _launches(call: ast.Call, names: dict[str, str]) -> bool:
    by_loop = isinstance(call.func, ast.Attribute) and call.func.attr in _LOOP_LAUNCHERS
    return by_loop or _dotted(call.func, names) in _LAUNCHERS


def _program(call: ast.Call) -> ast.expr | None:
    """What the call runs. os.spawn* take a mode first, and an event loop a protocol."""
    func = call.func
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
    at = 1 if name in _LOOP_LAUNCHERS or (name.startswith("spawn") and name != "spawn") else 0
    if len(call.args) > at:
        if _ONE_BY_ONE.search(name):
            return ast.Tuple(elts=call.args[at:], ctx=ast.Load())
        return call.args[at]
    return next((k.value for k in call.keywords if k.arg in _COMMAND_KEYWORDS), None)


def _assignments(tree: ast.Module) -> dict[str, list[ast.expr | None]]:
    """Every value the file gives a plain name; None where it is not an expression to read."""
    found: dict[str, list[ast.expr | None]] = {}
    read: set[int] = set()
    for node in ast.walk(tree):
        targets: list[ast.expr] = []
        value: ast.expr | None = None
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign | ast.NamedExpr):
            targets, value = [node.target], node.value
        elif isinstance(node, ast.AugAssign):  # `cmd += [...]` keeps the program it starts with
            targets, value = [node.target], node.target
        for target in targets:
            if isinstance(target, ast.Name):
                read.add(id(target))
                if value is not target:
                    found.setdefault(target.id, []).append(value)
    for node in ast.walk(tree):  # parameters, loops, `with ... as`, unpacking
        if isinstance(node, ast.arg):
            found.setdefault(node.arg, []).append(None)
        elif (
            isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and id(node) not in read
        ):
            found.setdefault(node.id, []).append(None)
    return found


def _shown(  # noqa: PLR0911 - one line for each way a command is written
    node: ast.expr | None,
    assigned: dict[str, list[ast.expr | None]],
    names: dict[str, str],
    seen: frozenset[str] = frozenset(),
) -> bool:
    """Whether the code shows every program this command names."""
    match node:
        case ast.Constant(value=str() | bytes()) | ast.JoinedStr():
            text = _text(node)
            return bool(text.strip()) and not _HIDES.search(text)
        case ast.List(elts=[first, *_]) | ast.Tuple(elts=[first, *_]):
            words = [_text(e) for e in node.elts]
            words[0] = words[0].replace(_UNKNOWN, "x")  # judged by itself, on the next line
            return _shown(first, assigned, names, seen) and not _HIDES.search(" ".join(words))
        case ast.Starred(value=value):
            return _shown(value, assigned, names, seen)
        case ast.BinOp(left=left):  # "black " + path, "black %s" % path, ["black"] + options
            hidden = isinstance(node.op, ast.Add) and _HIDES.search("x " + _text(node))
            return not hidden and _shown(left, assigned, names, seen)
        case ast.IfExp(body=body, orelse=other):
            return all(_shown(n, assigned, names, seen) for n in (body, other))
        case ast.Call(func=func, args=[first, *_]) if _dotted(func, names) == "shlex.split":
            return _shown(first, assigned, names, seen)
        case ast.Call(func=ast.Attribute(value=value, attr="format" | "split" | "strip")):
            return _shown(value, assigned, names, seen)
        case ast.Attribute() if _dotted(node, names) == "sys.executable":
            return True  # what it runs is named after `-m`, or is the project's own script
        case ast.Name(id=name) if name in assigned and name not in seen:
            return all(_shown(v, assigned, names, seen | {name}) for v in assigned[name])
    return False


def _strings(tree: ast.Module) -> Iterator[tuple[int, str]]:
    """Every string but docstrings. The items of a list are also joined, as a command's words."""
    skip = {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.List | ast.Tuple) and len(node.elts) > 1:
            yield node.lineno, " ".join(_text(e) for e in node.elts)
        elif isinstance(node, ast.JoinedStr):
            yield node.lineno, _text(node)
        elif isinstance(node, ast.Call) and len(node.args) > 1:  # execlp("black", "black", ".")
            yield node.lineno, " ".join(_text(a) for a in node.args)
        elif isinstance(node, ast.Constant) and id(node) not in skip:
            text = _text(node)
            if text.strip(_UNKNOWN + " \n\t"):
                yield node.lineno, text


def _text(node: ast.expr) -> str:  # noqa: PLR0911 - one line for each kind of expression
    """The text of an expression, with a mark where it is worked out while the program runs."""
    match node:
        case ast.Constant(value=str() as text):
            return text
        case ast.Constant(value=bytes() as data):
            return data.decode("utf-8", errors="replace")
        case ast.JoinedStr(values=parts):
            return "".join(_text(p) for p in parts)
        case ast.List(elts=parts) | ast.Tuple(elts=parts):
            return " ".join(_text(p) for p in parts)
        case ast.BinOp(left=left, op=ast.Add(), right=right):
            space = " " if isinstance(left, ast.List | ast.Tuple) else ""
            return f"{_text(left)}{space}{_text(right)}"
        case ast.Attribute(attr="executable"):  # sys.executable
            return "python"
    return _UNKNOWN
