"""Saving a project model that has a file field writes the upload through the storage.

Django commits an uploaded file when the model holding it is saved. `Model.save` runs
`save_base` and `_save_table`, which calls `pre_save` on each field. `FileField.pre_save` calls
`save()` on the field's file, an instance of the field's `attr_class` (`FieldFile`, or
`ImageFieldFile` for an `ImageField`). `FieldFile.save` hands the content to `Storage.save`,
which writes it with the storage's `_save`. Each of these calls goes through a variable (`f`,
`file`, `self.storage`) the index cannot type, so the rule names them.

A route is reported only for project models with a `models.FileField(...)` or
`models.ImageField(...)` attribute, from two entries visible in project code:
- the admin: the model is registered with a mounted admin site, whose change page saves it;
- a project `ModelForm` whose `Meta.model` is such a model: `BaseModelForm.save` calls
  `self.instance.save()`, which holds only when `self` there is that form.

`_save_table` reaches `FileField.pre_save` only when `self` is one of those models. The file
and storage steps hold for any file field.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

from vexproof.static.codeindex import CodeIndex
from vexproof.static.django_requests import _functions
from vexproof.static.django_routes import (
    MODEL_FILE_FIELDS,
    Route,
    _admin_mounted,
    _dotted,
    _file_fields,
    _modules,
    _registrations,
    _tree,
)

RULE = "django_file_save"
_MODEL = "django.db.models.base.Model"
_MODEL_FORM = "django.forms.models.BaseModelForm"
_STORAGE_SAVE = "django.core.files.storage.Storage.save"


@dataclass(frozen=True)
class FileRoute:
    caller: str  # a library function
    line: int
    callee: str
    note: str
    caller_self: frozenset[str] | None = None  # the edge holds only when `self` is one of these
    callee_self: frozenset[str] | None = None  # what `self` is in the callee
    receiver: str = ""  # when the rule knows the call's receiver: what it is


def _call_line(index: CodeIndex, qualname: str, name: str, on: str) -> int | None:
    """The line of `<on>.<name>(...)` in a library function, `on` written as source."""
    module = index.module_of(qualname)
    parsed = _tree(index, module) if module else None
    node = _functions(parsed[0], module).get(qualname) if parsed and module else None
    if node is None:
        return None
    for call in ast.walk(node):
        func = call.func if isinstance(call, ast.Call) else None
        if isinstance(func, ast.Attribute) and func.attr == name and ast.unparse(func.value) == on:
            return func.end_lineno or func.lineno
    return None


def _save_of(index: CodeIndex, model: str) -> str | None:
    owner = index.mro_owner(model, "save")
    return f"{owner}.save" if owner else None


def admin_save_routes(index: CodeIndex, models: set[str]) -> list[Route]:
    """The admin change page saves each registered model with a file field."""
    if not index.reach.is_reached("django.contrib.admin.options") or not _admin_mounted(index):
        return []
    routes: set[Route] = set()
    for module, line, model in _registrations(index):
        save = _save_of(index, model) if model in models else None
        if save and index.scope(save) is not None:
            routes.add(
                Route(
                    caller=module,
                    line=line,
                    callee=save,
                    rule=RULE,
                    note=f"the admin change page for {model} saves it with {save}",
                    view=model,
                )
            )
    return sorted(routes, key=lambda r: (r.caller, r.line, r.callee))


def _model_forms(index: CodeIndex, models: set[str]) -> dict[str, str]:
    """Project ModelForm class -> its `Meta.model`, for models with a file field."""
    forms = index.subclasses(_MODEL_FORM)
    found: dict[str, str] = {}
    for module, tree, bindings, _ in _modules(index):
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef) or f"{module}.{node.name}" not in forms:
                continue
            for meta in node.body:
                if not (isinstance(meta, ast.ClassDef) and meta.name == "Meta"):
                    continue
                for stmt in meta.body:
                    if (
                        isinstance(stmt, ast.Assign)
                        and any(isinstance(t, ast.Name) and t.id == "model" for t in stmt.targets)
                        and (model := index.resolve(_dotted(stmt.value, bindings))) in models
                    ):
                        found[f"{module}.{node.name}"] = model
    return found


def _form_routes(index: CodeIndex, models: set[str]) -> list[FileRoute]:
    caller = f"{_MODEL_FORM}.save"
    line = _call_line(index, caller, "save", "self.instance")
    if line is None:
        return []
    by_save: dict[str, dict[str, str]] = {}
    for form, model in _model_forms(index, models).items():
        if save := _save_of(index, model):
            by_save.setdefault(save, {})[form] = model
    return [
        FileRoute(
            caller,
            line,
            save,
            f"{', '.join(sorted(forms))} save their {', '.join(sorted(set(forms.values())))} "
            f"with self.instance.save()",
            frozenset(forms),
            frozenset(forms.values()),
        )
        for save, forms in sorted(by_save.items())
    ]


def _internal_routes(index: CodeIndex, models: set[str]) -> list[FileRoute]:
    routes: list[FileRoute] = []
    table = f"{_MODEL}._save_table"
    if (line := _call_line(index, table, "pre_save", "f")) is not None:
        for field in sorted(MODEL_FILE_FIELDS):
            if owner := index.mro_owner(field, "pre_save"):
                routes.append(
                    FileRoute(
                        table,
                        line,
                        f"{owner}.pre_save",
                        f"_save_table calls pre_save on every field; {field} is one of them "
                        "on a model with a file field",
                        caller_self=frozenset(models),
                        callee_self=frozenset({field}),
                    )
                )
    for field in sorted(MODEL_FILE_FIELDS):
        owner = index.mro_owner(field, "pre_save")
        held = index.class_attr(field, "attr_class")
        save = index.mro_owner(held, "save") if held else None
        line = _call_line(index, f"{owner}.pre_save", "save", "file") if owner else None
        if owner and held and save and line is not None:
            routes.append(
                FileRoute(
                    f"{owner}.pre_save",
                    line,
                    f"{save}.save",
                    f"the file of a {field} is its attr_class, {held}",
                    callee_self=frozenset({held}),
                    receiver="the field's file (its attr_class)",
                )
            )
    saver = index.mro_owner("django.db.models.fields.files.FieldFile", "save")
    line = _call_line(index, f"{saver}.save", "save", "self.storage") if saver else None
    if line is not None and index.scope(_STORAGE_SAVE) is not None:
        routes.append(
            FileRoute(
                f"{saver}.save",
                line,
                _STORAGE_SAVE,
                "a file field's storage is a Storage (default_storage unless the field names one)",
                receiver="the field's storage",
            )
        )
    return routes


def file_save_routes(index: CodeIndex) -> tuple[list[Route], list[FileRoute]]:
    """Project entries that save a model with a file field, and Django's steps to the storage."""
    models = set(_file_fields(index))
    if not models:
        return [], []
    internal = [*_form_routes(index, models), *_internal_routes(index, models)]
    return admin_save_routes(index, models), internal
