"""easy-thumbnails opens, loads and saves a thumbnail's source with Pillow.

`get_thumbnailer(model.photo)["alias"]` makes a thumbnail. `get_thumbnailer` returns a
`Thumbnailer` (a `ThumbnailerFieldFile` for a model's file), and the subscript calls its
`__getitem__`, which goes on through `get_thumbnail` and `generate_thumbnail` to the engine. The
index follows the methods but not the three steps where a value hides the callee:

- the subscript on `get_thumbnailer(...)`'s result: `Thumbnailer.__getitem__`;
- `engine.generate_source_image` calls each function named in `THUMBNAIL_SOURCE_GENERATORS`
  (`generator(source, ...)`), Pillow's `pil_image` unless the project's settings name others;
- `pil_image` calls `.load()` on what `Image.open` returned: an instance of whichever class a
  plugin registered with `register_open` matches the upload, so each registered class's `load`;
- `engine.save_image` calls `.save()` on the processed `PIL.Image.Image`.

Every step is certain: each is what the library does with any source.
"""

from __future__ import annotations

import ast

from vexproof.static.codeindex import CodeIndex
from vexproof.static.django_requests import _functions
from vexproof.static.django_routes import _dotted, _tree
from vexproof.static.steps import LibraryStep

RULE = "easy_thumbnails_pipeline"
_FILES = "easy_thumbnails.files"
_GET = f"{_FILES}.get_thumbnailer"
_FIELD_FILE = f"{_FILES}.ThumbnailerFieldFile"
_ENGINE = "easy_thumbnails.engine"
_SETTING = "THUMBNAIL_SOURCE_GENERATORS"
_IMAGE = "PIL.Image.Image"


def _function(index: CodeIndex, qualname: str) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    module = index.module_of(qualname)
    parsed = _tree(index, module) if module else None
    return _functions(parsed[0], module).get(qualname) if parsed and module else None


def _method_lines(node: ast.AST, name: str, on: type[ast.expr] = ast.Name) -> list[int]:
    """Lines of `<name>.<method>(` calls on a plain variable (or a call, for `on=ast.Call`)."""
    return sorted(
        {
            call.func.end_lineno or call.func.lineno
            for call in ast.walk(node)
            if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == name
            and isinstance(call.func.value, on)
        }
    )


def _subscript_routes(index: CodeIndex) -> list[LibraryStep]:
    getitem = index.mro_owner(_FIELD_FILE, "__getitem__")
    if getitem is None:
        return []
    steps = []
    for module in sorted(index.reach.project_modules):
        parsed = _tree(index, module)
        if parsed is None:
            continue
        tree, bindings = parsed
        for qualname, node in _functions(tree, module).items():
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Subscript)
                    and isinstance(sub.ctx, ast.Load)
                    and isinstance(sub.value, ast.Call)
                    and index.resolve(_dotted(sub.value.func, bindings)) == _GET
                ):
                    steps.append(
                        LibraryStep(
                            qualname,
                            sub.lineno,
                            f"{getitem}.__getitem__",
                            RULE,
                            "get_thumbnailer(...) returns a Thumbnailer; [alias] makes that "
                            "thumbnail",
                            callee_self=frozenset({_FIELD_FILE}),
                        )
                    )
    return steps


def _configured(index: CodeIndex) -> list[str]:
    """The source generators: the project's setting if it names any, else the default."""
    for module in sorted(index.reach.project_modules):
        parsed = _tree(index, module)
        for stmt in parsed[0].body if parsed else []:
            if (
                isinstance(stmt, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == _SETTING for t in stmt.targets)
                and isinstance(stmt.value, ast.Tuple | ast.List)
            ):
                return [
                    c.value
                    for c in stmt.value.elts
                    if isinstance(c, ast.Constant) and isinstance(c.value, str)
                ]
    conf = _tree(index, "easy_thumbnails.conf")
    for node in ast.walk(conf[0]) if conf else []:
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == _SETTING for t in node.targets)
            and isinstance(node.value, ast.Tuple | ast.List)
        ):
            return [
                c.value
                for c in node.value.elts
                if isinstance(c, ast.Constant) and isinstance(c.value, str)
            ]
    return []


def _generator_routes(index: CodeIndex) -> list[LibraryStep]:
    caller = f"{_ENGINE}.generate_source_image"
    node = _function(index, caller)
    if node is None:
        return []
    lines = sorted(
        {
            call.lineno
            for call in ast.walk(node)
            if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Name)
            and call.func.id == "generator"
        }
    )
    return [
        LibraryStep(caller, line, name, RULE, f"{_SETTING} names {name}")
        for name in _configured(index)
        if index.scope(name) is not None
        for line in lines
    ]


def _load_routes(index: CodeIndex, generators: list[str]) -> list[LibraryStep]:
    opened = {
        cls
        for module in index.reach.reached
        if module.startswith("PIL.")
        for cls in index.registered(module, ["register_open"])
    }
    owners: dict[str, set[str]] = {}
    for cls in opened:
        owner = index.mro_owner(cls, "load")
        if owner is not None and index.scope(f"{owner}.load") is not None:
            owners.setdefault(owner, set()).add(cls)
    steps = []
    for generator in generators:
        node = _function(index, generator)
        for line in _method_lines(node, "load") if node else []:
            steps += [
                LibraryStep(
                    generator,
                    line,
                    f"{owner}.load",
                    RULE,
                    "Image.open returns an instance of the registered plugin class that matches "
                    "the source",
                    callee_self=frozenset(classes),
                    self_picked=True,
                )
                for owner, classes in sorted(owners.items())
            ]
    return steps


def _save_routes(index: CodeIndex) -> list[LibraryStep]:
    caller = f"{_ENGINE}.save_image"
    node = _function(index, caller)
    if node is None or index.scope(f"{_IMAGE}.save") is None:
        return []
    return [
        LibraryStep(
            caller,
            line,
            f"{_IMAGE}.save",
            RULE,
            "save_image saves the processed PIL image",
            callee_self=frozenset({_IMAGE}),
        )
        for line in _method_lines(node, "save")
    ]


def thumbnail_steps(index: CodeIndex) -> list[LibraryStep]:
    if not index.reach.is_reached(_FILES) or index.scope(_GET) is None:
        return []
    generators = [s.callee for s in _generator_routes(index)]
    return [
        *_subscript_routes(index),
        *_generator_routes(index),
        *_load_routes(index, sorted(set(generators))),
        *_save_routes(index),
    ]
