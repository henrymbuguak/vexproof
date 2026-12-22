"""Validators Django runs on a field's value, found in the field classes' own declarations.

`Field.run_validators` (forms and model fields alike) calls every validator in the field's list
with `v(value)`, a call through a variable that no name search can follow. The list starts with
the class's `default_validators`:

    class EmailField(CharField):
        default_validators = [validators.validate_email]

where `validate_email = EmailValidator()` in `django.core.validators`. So validating an
`EmailField` (or a subclass) runs `EmailValidator.__call__`, and validating a `URLField` runs
`URLValidator.__call__`.

A route runs from the line of `v(value)` in the `run_validators` a field class uses to the
`__call__` of each validator class in its `default_validators`, when code the project loads
builds that field class or a subclass of it. It holds only when `self` in `run_validators` is
such a field: the route carries those field classes, and the verifier makes the hop certain when
the path shows the field's class, possible when it does not.

Validators a field sets in `__init__` (`GenericIPAddressField`) and validators passed as
arguments (`validators=[...]`) are not followed.
"""

from __future__ import annotations

import ast
import warnings
from dataclasses import dataclass

from vexproof.static.codeindex import CodeIndex

RULE = "django_field_validators"
_MARKER = "v(value)"


@dataclass(frozen=True)
class ValidatorRoute:
    caller: str  # the run_validators the fields use
    line: int  # the line of `v(value)`
    callee: str  # the validator class's __call__
    fields: frozenset[str]  # `self` in the caller must be one of these classes (or a subclass)
    note: str


def _tree(index: CodeIndex, module: str) -> ast.Module | None:
    source = index.reach.modules.get(module)
    if source is None:
        return None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            return ast.parse(source.path.read_text(encoding="utf-8", errors="replace"))
    except (SyntaxError, ValueError):
        return None


def _instance_class(index: CodeIndex, dotted: str) -> str | None:
    """`django.core.validators.validate_email` -> the class it is a module-level instance of."""
    named = index.resolve(dotted)
    module = index.module_of(named)
    code = index.code(module) if module else None
    if module is None or code is None:
        return None
    name = named[len(module) + 1 :]
    tree = _tree(index, module)
    for node in tree.body if tree else []:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == name
            and isinstance(node.value, ast.Call)
        ):
            return _class_of(index, module, code.bindings, node.value.func)
    return None


def _class_of(
    index: CodeIndex, module: str, bindings: dict[str, str], node: ast.expr
) -> str | None:
    """The class a name or `mod.Name` refers to, from inside `module`."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    head = bindings.get(node.id, f"{module}.{node.id}")
    built = index.resolve(".".join([head, *reversed(parts)]))
    return built if index.is_class(built) else None


def _validators(index: CodeIndex, module: str, value: ast.expr) -> set[str]:
    """Validator classes listed in a `default_validators = [...]` literal."""
    code = index.code(module)
    if code is None or not isinstance(value, ast.List | ast.Tuple):
        return set()
    found: set[str] = set()
    for item in value.elts:
        if isinstance(item, ast.Call):  # URLValidator()
            cls = _class_of(index, module, code.bindings, item.func)
        else:  # validators.validate_email, an instance built at module level
            cls = _class_of(index, module, code.bindings, item)
            if cls is None:
                ref = _ref(code.bindings, module, item)
                cls = _instance_class(index, ref) if ref else None
        if cls is not None:
            found.add(cls)
    return found


def _ref(bindings: dict[str, str], module: str, node: ast.expr) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return ""
    return ".".join([bindings.get(node.id, f"{module}.{node.id}"), *reversed(parts)])


def _declared(index: CodeIndex) -> dict[str, set[str]]:
    """Field class (dotted) -> validator classes its body lists in `default_validators`."""
    found: dict[str, set[str]] = {}
    for module in sorted(index.reach.reached):
        code = index.code(module)
        if code is None or not any("default_validators" in line for line in code.lines):
            continue
        tree = _tree(index, module)
        for node in ast.walk(tree) if tree else []:
            if not isinstance(node, ast.ClassDef):
                continue
            for stmt in node.body:
                if (
                    isinstance(stmt, ast.Assign)
                    and any(
                        isinstance(t, ast.Name) and t.id == "default_validators"
                        for t in stmt.targets
                    )
                    and (classes := _validators(index, module, stmt.value))
                ):
                    found[f"{module}.{node.name}"] = classes
    return found


def _marker_line(index: CodeIndex, qualname: str) -> int | None:
    scope = index.scope(qualname)
    code = index.code(scope.module) if scope else None
    if scope is None or code is None:
        return None
    for number in range(scope.start, scope.end + 1):
        if _MARKER in code.lines[number - 1]:
            return number
    return None


def validator_routes(index: CodeIndex) -> list[ValidatorRoute]:
    """Routes from `run_validators` to the validators of the field classes loaded code builds."""
    merged: dict[tuple[str, int, str], set[str]] = {}
    for field, classes in _declared(index).items():
        if not index.reach.is_reached(index.module_of(field) or ""):
            continue
        if not index.constructed(field):
            continue
        owner = index.mro_owner(field, "run_validators")
        line = _marker_line(index, f"{owner}.run_validators") if owner else None
        if owner is None or line is None:
            continue
        for cls in sorted(classes):
            call_owner = index.mro_owner(cls, "__call__")
            if call_owner is None:
                continue
            key = (f"{owner}.run_validators", line, f"{call_owner}.__call__")
            merged.setdefault(key, set()).add(field)
    return [
        ValidatorRoute(
            caller,
            line,
            callee,
            frozenset(fields),
            f"{', '.join(sorted(f.rsplit('.', 1)[-1] for f in fields))} lists "
            f"{callee.rsplit('.', 2)[-2]} in default_validators; run_validators calls it on "
            f"every non-empty value",
        )
        for (caller, line, callee), fields in sorted(merged.items())
    ]
