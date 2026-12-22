"""The request object Django hands the project's views, found in the project's own code.

A project that builds its application with `get_wsgi_application()` (or
`get_asgi_application()`) serves every request through that handler, and the handler builds the
request from its `request_class`: `WSGIRequest` (or `ASGIRequest`). Django passes that object to
each view as its first argument (after `self` in a class-based view's handler). So in a view,
`request.POST` runs `WSGIRequest._get_post`, which parses the body with `MultiPartParser`, and
`request.get_host()` runs `HttpRequest.get_host`; nothing in the view's own code says so.

A route is reported only when all three are visible:
- the project's server entry (`get_wsgi_application()` or `get_asgi_application()`);
- a view the project defines: a handler (`get`, `post`, ..., `dispatch`) of a project subclass
  of Django's `View`, or a function a project URL config routes with `path()`, `re_path()` or
  `url()`. Subclasses of Django REST framework's `APIView` are left out: their handlers get
  REST framework's own `Request`;
- in that view, a read of a property of the request class on the view's request parameter, or a
  call of one of its methods.

The route runs from the line of that read or call to the method that runs, and `self` there is
the request class.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

from vexproof.static.codeindex import CodeIndex
from vexproof.static.django_routes import (
    DJANGO_VIEW,
    SERVER_ENTRIES,
    VIEW_HANDLERS,
    Route,
    _dotted,
    _modules,
)

RULE = "django_request"
_HANDLERS = (*VIEW_HANDLERS, "dispatch")
_ROUTERS = {"django.urls.path", "django.urls.re_path", "django.conf.urls.url"}
_DRF_VIEW = "rest_framework.views.APIView"


@dataclass(frozen=True)
class _View:
    qualname: str  # the view function or handler method
    param: str  # the name its request argument is bound to
    node: ast.FunctionDef | ast.AsyncFunctionDef


def request_classes(index: CodeIndex) -> dict[str, str]:
    """Request class -> the handler that builds it, for each server entry the project uses."""
    found: dict[str, str] = {}
    for _, tree, bindings, _ in _modules(index):
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                handler = SERVER_ENTRIES.get(index.resolve(_dotted(node.func, bindings)))
                built = index.class_attr(handler, "request_class") if handler else None
                if built:
                    found[built] = handler or ""
    return found


def _functions(tree: ast.Module, module: str) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    """Every def in a module by qualname, methods included."""
    found: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}

    def visit(body: list[ast.stmt], prefix: str) -> None:
        for node in body:
            if isinstance(node, ast.ClassDef):
                visit(node.body, f"{prefix}{node.name}.")
            elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                found[f"{prefix}{node.name}"] = node

    visit(tree.body, "")
    return {f"{module}.{name}": node for name, node in found.items()}


def _request_param(node: ast.FunctionDef | ast.AsyncFunctionDef, skip: int) -> str:
    args = [*node.args.posonlyargs, *node.args.args]
    return args[skip].arg if len(args) > skip else ""


def _routed_functions(index: CodeIndex) -> set[str]:
    """Project functions a project URL config routes: `path("x/", views.f)`."""
    routers = _ROUTERS | {index.resolve(r) for r in _ROUTERS}  # django.urls.conf.path
    routed: set[str] = set()
    for _, tree, bindings, _ in _modules(index):
        for call in ast.walk(tree):
            if not (isinstance(call, ast.Call) and len(call.args) >= 2):  # noqa: PLR2004 - route, view
                continue
            if index.resolve(_dotted(call.func, bindings)) not in routers:
                continue
            view = index.resolve(_dotted(call.args[1], bindings))
            scope = index.scope(view)
            if scope is not None and scope.kind == "function" and scope.cls is None:
                routed.add(view)
    return routed


def _views(index: CodeIndex) -> list[_View]:
    """The project's views, with the parameter each one receives the request in."""
    views_of = {DJANGO_VIEW, *index.subclasses(DJANGO_VIEW)}
    drf = {_DRF_VIEW, *index.subclasses(_DRF_VIEW)}
    routed = _routed_functions(index)
    found: list[_View] = []
    for module, tree, _, _ in _modules(index):
        for qualname, node in _functions(tree, module).items():
            scope = index.scope(qualname)
            if scope is None or scope.kind != "function":
                continue
            if scope.cls is None:
                param = _request_param(node, 0) if qualname in routed else ""
            elif scope.cls in views_of and scope.cls not in drf and node.name in _HANDLERS:
                param = _request_param(node, 1)
            else:
                param = ""
            if param:
                found.append(_View(qualname, param, node))
    return found


def _uses(view: _View) -> list[tuple[int, str, bool]]:
    """(line, name, called) for each `request.<name>` in the view, on the index's site lines."""
    called = {
        id(n.func)
        for n in ast.walk(view.node)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    }
    uses: set[tuple[int, str, bool]] = set()
    for node in ast.walk(view.node):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.ctx, ast.Load)
            and isinstance(node.value, ast.Name)
            and node.value.id == view.param
        ):
            uses.add((node.end_lineno or node.lineno, node.attr, id(node) in called))
    return sorted(uses)


def request_routes(index: CodeIndex) -> list[Route]:
    """From each request property read or method call in a project view to what it runs."""
    classes = request_classes(index)
    if not classes:
        return []
    routes: set[Route] = set()
    for view in _views(index):
        for line, name, called in _uses(view):
            for cls, handler in classes.items():
                if called:
                    owner = index.mro_owner(cls, name)
                    target = f"{owner}.{name}" if owner else None
                    if target and index.property_getter(cls, name):
                        target = None  # calling what a property returns, not a method
                else:
                    target = index.property_getter(cls, name)
                if target is None or index.scope(target) is None:
                    continue
                routes.add(
                    Route(
                        caller=view.qualname,
                        line=line,
                        callee=target,
                        rule=RULE,
                        note=(
                            f"{handler} builds every request as a {cls}, and Django passes it to "
                            f"{view.qualname} as {view.param}: {view.param}.{name} runs {target}"
                        ),
                        view=cls,
                    )
                )
    return sorted(routes, key=lambda r: (r.caller, r.line, r.callee, r.view))
