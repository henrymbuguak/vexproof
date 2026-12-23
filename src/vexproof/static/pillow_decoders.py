"""Pillow decodes an image with the decoder its plugin names in the image's tiles.

`ImageFile.load` builds each tile's decoder with `Image._getdecoder`, which looks the name up in
`DECODERS`, where a plugin put its Python decoder class with `Image.register_decoder("MSP",
MspDecoder)`. `load` then calls the decoder's `decode`. Which decoder runs depends on the image:
`MspImageFile._open` sets `self.tile = [("MSP", ...)]`, so the MSP decoder runs only when `self`
in `load` is an `MspImageFile`.

For each registered decoder, the rule adds an edge from `load`'s `decoder.decode(...)` lines to
the decoder's `decode`, holding only when `self` is an image class of the same plugin module
that names the decoder (a string constant equal to the registered name in the class body; BLP
picks `"BLP1"` or `"BLP2"` into a variable first). When the class of `self` is unknown, the
step is possible and left to review.
"""

from __future__ import annotations

import ast

from vexproof.static.codeindex import CodeIndex
from vexproof.static.django_requests import _functions
from vexproof.static.django_routes import _tree
from vexproof.static.steps import LibraryStep

RULE = "pillow_decoder_registry"
_LOAD = "PIL.ImageFile.ImageFile.load"


def _decode_lines(index: CodeIndex) -> list[int]:
    module = index.module_of(_LOAD)
    parsed = _tree(index, module) if module else None
    node = _functions(parsed[0], module).get(_LOAD) if parsed and module else None
    if node is None:
        return []
    return sorted(
        {
            call.func.end_lineno or call.func.lineno
            for call in ast.walk(node)
            if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == "decode"
            and ast.unparse(call.func.value) == "decoder"
        }
    )


def _registrations(tree: ast.Module) -> list[tuple[str, str]]:
    """(name, class name) for each top-level `register_decoder("NAME", Cls)`."""
    found = []
    for stmt in tree.body:
        call = stmt.value if isinstance(stmt, ast.Expr) else None
        if not isinstance(call, ast.Call) or len(call.args) < 2:  # noqa: PLR2004 - name, class
            continue
        func = call.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        first, second = call.args[0], call.args[1]
        if (
            name == "register_decoder"
            and isinstance(first, ast.Constant)
            and isinstance(first.value, str)
            and isinstance(second, ast.Name)
        ):
            found.append((first.value, second.id))
    return found


def _users(tree: ast.Module, module: str, decoder_name: str) -> set[str]:
    """Classes of the module whose body mentions the decoder's registered name."""
    return {
        f"{module}.{node.name}"
        for node in tree.body
        if isinstance(node, ast.ClassDef)
        and any(isinstance(c, ast.Constant) and c.value == decoder_name for c in ast.walk(node))
    }


def decoder_steps(index: CodeIndex) -> list[LibraryStep]:
    lines = _decode_lines(index)
    if not lines:
        return []
    steps: list[LibraryStep] = []
    for module in sorted(m for m in index.reach.reached if m.startswith("PIL.")):
        parsed = _tree(index, module)
        if parsed is None:
            continue
        tree = parsed[0]
        for name, cls_name in _registrations(tree):
            owner = index.mro_owner(f"{module}.{cls_name}", "decode")
            images = _users(tree, module, name) - {f"{module}.{cls_name}"}
            images = {c for c in images if index.mro_owner(c, "load") == "PIL.ImageFile.ImageFile"}
            if owner is None or not images or index.scope(f"{owner}.decode") is None:
                continue
            for line in lines:
                steps.append(
                    LibraryStep(
                        _LOAD,
                        line,
                        f"{owner}.decode",
                        RULE,
                        f"{', '.join(sorted(images))} name the '{name}' decoder in their tiles; "
                        f"load builds it from DECODERS ({module}.{cls_name})",
                        caller_self=frozenset(images),
                        callee_self=frozenset({f"{module}.{cls_name}"}),
                        search_certain=False,
                    )
                )
    return steps
