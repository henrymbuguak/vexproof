"""Find and verify call paths from the project's code to a vulnerable function, hop by hop.

A path is a list of steps `(symbol, line)`: each step's `line` is where its code mentions the
next step. It is accepted only if every check holds:

- the first step is the project's own production code (a function or module-level code);
- the last step is the target function;
- every step exists and lives in a module the project can load;
- every hop is *grounded*: at the cited line, the step's code calls or refers to the next step
  (see `CodeIndex.edge`), or a named dispatch rule below applies;
- types carried along the path agree: once `form = CartAddProductForm(...)` and
  `form.is_valid()` are on the path, `self` is a `CartAddProductForm` in the hops that follow, so
  `self.clean()` there cannot reach `AuthenticationForm.clean`.

A hop is *certain* when the class of the object is known (or a function is called by name), and
*possible* when a method is called on an object of unknown type. Python decides at run time which
method such a call reaches, so a path with possible hops needs a reviewer (the model) to judge
them. A verified path is evidence that the code can reach the function; never the basis for
"not reachable".
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from vexproof.domain import Hop
from vexproof.static.codeindex import CodeIndex, Scope, Site
from vexproof.static.django_files import file_save_routes
from vexproof.static.django_requests import request_routes
from vexproof.static.django_routes import (
    admin_login_routes,
    admin_upload_routes,
    server_entry_routes,
    view_routes,
)
from vexproof.static.django_validators import validator_routes
from vexproof.static.guards import guarded_calls
from vexproof.static.pillow_decoders import decoder_steps
from vexproof.static.steps import LibraryStep
from vexproof.static.thumbnails import thumbnail_steps

MAX_HOPS = 30
MAX_SEARCHES = 6


@dataclass(frozen=True)
class Step:
    symbol: str
    line: int


@dataclass(frozen=True)
class VerifiedPath:
    hops: tuple[Hop, ...]

    @property
    def possible_hops(self) -> int:
        return sum(1 for h in self.hops if not h.certain)

    def render(self) -> str:
        return " -> ".join(h.symbol for h in self.hops)


def route_notes(path: VerifiedPath, index: CodeIndex) -> list[str]:
    """Explanations of the framework routes a path takes."""
    hops = path.hops
    keys = [(hops[i - 1].symbol, hops[i - 1].line, hops[i].symbol) for i in range(1, len(hops))]
    notes = {**index.guards, **{k: note for k, (_, note) in index.rule_edges.items()}}
    return [notes[key] for key in keys if key in notes]


@dataclass(frozen=True)
class PathRejected:
    reasons: tuple[str, ...]
    blame: str | None = None  # the step whose choice made the path fail, for a new search


# -- dispatch rules: calls that go through a registry rather than a name ------------------------

Rule = Callable[[Scope, Scope, CodeIndex], bool]


def _pillow_open(caller: Scope, callee: Scope, index: CodeIndex) -> bool:
    """`Image.open` instantiates the classes plugins register with `register_open`."""
    if caller.qualname != "PIL.Image.open" or callee.name != "__init__" or callee.cls is None:
        return False
    registered = {
        name
        for module in index.reach.reached
        if module.startswith("PIL.")
        for name in index.registered(module, ["register_open"])
    }
    if callee.cls in registered:
        return True
    # ImageFile.__init__ runs for every registered plugin class that inherits it
    return bool(registered & index.subclasses(callee.cls))


def _pillow_save(caller: Scope, callee: Scope, index: CodeIndex) -> bool:
    """`Image.save` calls the function a plugin registers with `register_save(_all)`."""
    return caller.qualname == "PIL.Image.Image.save" and callee.qualname in index.registered(
        callee.module, ["register_save", "register_save_all"]
    )


DJANGO_VIEW = "django.views.generic.base.View"
HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete", "head", "options", "trace"})


def _django_view_dispatch(caller: Scope, callee: Scope, index: CodeIndex) -> bool:
    """`View.dispatch` calls the handler named by the request method: `getattr(self, "post")`."""
    return (
        caller.qualname == f"{DJANGO_VIEW}.dispatch"
        and callee.name in HTTP_METHODS
        and callee.cls is not None
        and (callee.cls == DJANGO_VIEW or callee.cls in index.subclasses(DJANGO_VIEW))
    )


RULES: dict[str, Rule] = {
    "pillow_open_registry": _pillow_open,
    "pillow_save_registry": _pillow_save,
    "django_view_dispatch": _django_view_dispatch,
}
_SAME_OBJECT = frozenset({"django_view_dispatch"})  # rules that call a method of `self`
_DISPATCHERS = {
    "PIL.Image.open": "factory(",
    "PIL.Image.Image.save": "save_handler(",
    f"{DJANGO_VIEW}.dispatch": "request.method",
}


def _dispatch_line(caller: Scope, index: CodeIndex, marker: str) -> int:
    code = index.code(caller.module)
    if code is not None:
        for number in range(caller.start, caller.end + 1):
            if marker in code.lines[number - 1]:
                return number
    return caller.start


TRANSLATION = "django.utils.translation"
TRANS_RULE = "django_trans_delegation"


def _translation_delegation(index: CodeIndex) -> list[tuple[Scope, int, Scope]]:
    """`django.utils.translation` forwards each call to `_trans`, an object that hands it to
    `trans_real` when the project translates (USE_I18N, on unless a project setting turns it
    off) and to `trans_null` otherwise: `return _trans.gettext(message)`.

    The edge runs from the line of `_trans.<name>` to `trans_real.<name>`."""
    real = f"{TRANSLATION}.trans_real"
    if not (index.reach.is_reached(TRANSLATION) and index.reach.is_reached(real)):
        return []
    if _i18n_off(index):
        return []
    code = index.code(TRANSLATION)
    if code is None:
        return []
    found = []
    for scope in code.scopes.values():
        if scope.kind != "function" or scope.cls is not None:
            continue
        for site in scope.sites:
            callee = index.scope(f"{real}.{site.name}")
            line = code.lines[site.line - 1] if 0 < site.line <= len(code.lines) else ""
            if callee is not None and callee.kind == "function" and f"_trans.{site.name}" in line:
                found.append((scope, site.line, callee))
    return found


def _i18n_off(index: CodeIndex) -> bool:
    """Does a project module set `USE_I18N = False`?"""
    for module in index.reach.project_modules:
        code = index.code(module)
        if code is not None and any(
            line.replace(" ", "").startswith("USE_I18N=False") for line in code.lines
        ):
            return True
    return False


def _framework_routes(index: CodeIndex, edges: dict[str, list[tuple[Scope, int, str]]]) -> None:
    """Routes Django takes on the project's behalf (`django_routes`) and translation calls."""
    added: set[tuple[str, int, str]] = set()
    entries, steps = file_save_routes(index)
    routes = [
        *admin_upload_routes(index),
        *admin_login_routes(index),
        *view_routes(index),
        *server_entry_routes(index),
        *request_routes(index),
        *entries,
    ]
    for route in routes:
        caller, callee = index.scope(route.caller), index.scope(route.callee)
        if caller is None or callee is None:
            continue
        key = (caller.qualname, route.line, callee.qualname)
        if key not in added:
            added.add(key)
            edges.setdefault(callee.qualname, []).append((caller, route.line, route.rule))
        index.rule_edges[key] = (route.rule, route.note)
        if route.view:  # one line can route a shared handler for several views
            index.rule_self[key] = index.rule_self.get(key, frozenset()) | {route.view}
    for found in validator_routes(index):
        caller, callee = index.scope(found.caller), index.scope(found.callee)
        if caller is None or callee is None:
            continue
        key = (caller.qualname, found.line, callee.qualname)
        index.rule_edges[key] = (VALIDATOR_RULE, found.note)
        index.rule_caller_self[key] = found.fields
        edges.setdefault(callee.qualname, []).append((caller, found.line, VALIDATOR_RULE))
    _register_steps(index, [*steps, *decoder_steps(index), *thumbnail_steps(index)], edges)
    index.guards.update(guarded_calls(index))
    for caller, line, callee in _translation_delegation(index):
        note = f"django.utils.translation hands {callee.name}() to trans_real (USE_I18N)"
        index.rule_edges[(caller.qualname, line, callee.qualname)] = (TRANS_RULE, note)
        edges.setdefault(callee.qualname, []).append((caller, line, TRANS_RULE))


def _register_steps(
    index: CodeIndex, steps: list[LibraryStep], edges: dict[str, list[tuple[Scope, int, str]]]
) -> None:
    """Steps a library takes on its own (`static.steps`), as rule edges."""
    for step in steps:
        caller, callee = index.scope(step.caller), index.scope(step.callee)
        if caller is None or callee is None:
            continue
        key = (caller.qualname, step.line, callee.qualname)
        if key not in index.rule_edges:
            edges.setdefault(callee.qualname, []).append((caller, step.line, step.rule))
        index.rule_edges[key] = (step.rule, step.note)
        if not step.search_certain:
            index.rule_unsure.add(key)
        if step.self_picked:
            index.rule_self_picked.add(key)
        if step.caller_self is not None:
            index.rule_caller_self[key] = (
                index.rule_caller_self.get(key, frozenset()) | step.caller_self
            )
        if step.callee_self is not None:
            index.rule_self[key] = index.rule_self.get(key, frozenset()) | step.callee_self
        if step.receiver:
            index.rule_receivers[(caller.qualname, step.line)] = step.receiver


def registry_edges(index: CodeIndex) -> dict[str, list[tuple[Scope, int, str]]]:
    """Dispatch edges for the path search, keyed by the callee they reach."""
    edges: dict[str, list[tuple[Scope, int, str]]] = {}
    callees: list[Scope] = []
    for module in sorted(index.reach.reached):
        code = index.code(module)
        if code is None:
            continue
        if module.startswith("PIL."):
            callees += [s for s in code.scopes.values() if s.kind == "function"]
        else:
            callees += [s for s in code.scopes.values() if s.name in HTTP_METHODS and s.cls]
    _framework_routes(index, edges)
    for caller_name, marker in _DISPATCHERS.items():
        caller = index.scope(caller_name)
        if caller is None or not index.reach.is_reached(caller.module):
            continue
        line = _dispatch_line(caller, index, marker)
        for callee in callees:
            for name, rule in RULES.items():
                if rule(caller, callee, index):
                    edges.setdefault(callee.qualname, []).append((caller, line, name))
    return edges


# -- verification -------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Hop:
    via: str
    certain: bool
    self_type: str | None  # concrete class of `self` in the callee, when the path shows it


def _edge(
    caller: Scope, line: int, callee: Scope, index: CodeIndex, self_type: str | None
) -> _Hop | str:
    """How `caller` reaches `callee` at `line`, or the reason it does not."""
    if not caller.start <= line <= caller.end:
        return f"line {line} is outside {caller.qualname}"
    routed = _route_hop((caller.qualname, line, callee.qualname), callee, index, self_type)
    if routed is not None:
        return routed
    receiver = index.rule_receivers.get((caller.qualname, line))
    best: _Hop | None = None
    for site in caller.sites:
        if site.line != line:
            continue
        how = index.edge(callee, site, caller)
        if how is None or (how == "possible" and receiver):
            continue  # a rule says what the receiver is: a name-only match does not count
        if (
            site.recv == "self"
            and site.name == callee.name  # self.method(), not self.held_class(...)
            and self_type
            and callee.cls
            and not _dispatches(index, self_type, callee)
        ):
            continue  # self is exactly a `self_type`: only the method its class resolves to
        if (
            site.kind == "store"
            and site.recv == "self"
            and self_type
            and not any(
                index.property_setter(t, site.name) == callee.qualname for t in _classes(self_type)
            )
        ):
            continue  # `self.x = ...` runs the setter only if the class of self has that property
        hop = _Hop(site.kind, how == "certain", _next_self_type(site, callee, self_type, index))
        if best is None or (hop.certain and not best.certain):
            best = hop
    if best is not None:
        if best.certain and (caller.qualname, line, callee.qualname) in index.guards:
            return _Hop(best.via, False, best.self_type)  # runs only on a condition: review it
        return best
    ruled = _rule_hop(caller, callee, index, self_type)
    if ruled is not None:
        return ruled
    return _no_edge(caller, line, callee, self_type, receiver)


def _no_edge(
    caller: Scope, line: int, callee: Scope, self_type: str | None, receiver: str | None
) -> str:
    where = f"line {line} of {caller.qualname}"
    if receiver:
        return f"at {where} the receiver is {receiver}, which does not reach {callee.qualname}"
    if self_type:
        return (
            f"{where} does not reach {callee.qualname} when self is "
            f"a {' or '.join(_classes(self_type))}"
        )
    return f"{where} does not call or refer to {callee.qualname}"


_SEP = "|"  # self_type may name several classes: `self` is exactly one of them
_PICK = "^"  # ... and with this separator, the input picks which one (any can be made to occur)


def _classes(self_type: str) -> list[str]:
    return self_type.replace(_PICK, _SEP).split(_SEP)


VALIDATOR_RULE = "django_field_validators"


def _route_hop(
    key: tuple[str, int, str], callee: Scope, index: CodeIndex, self_type: str | None
) -> _Hop | str | None:
    """The hop a framework route gives, if `key` is one."""
    route = index.rule_edges.get(key)
    if route is None:
        return None
    needs = index.rule_caller_self.get(key)
    views = index.rule_self.get(key)
    sep = _PICK if key in index.rule_self_picked else _SEP
    if needs is not None:
        inside = sep.join(sorted(views)) if views else callee.cls
        return _caller_self_hop(route[0], needs, inside, index, self_type)
    return _Hop(route[0], True, sep.join(sorted(views)) if views else None)


def _caller_self_hop(
    rule: str, needs: frozenset[str], inside: str | None, index: CodeIndex, self_type: str | None
) -> _Hop | str:
    """A rule edge that holds only when `self` in the caller is one of `needs` (or a subclass):
    certain when the path shows that, possible when the class of `self` is unknown. `inside` is
    what `self` is in the callee."""
    if not self_type:
        return _Hop(rule, False, inside)
    fits = [any(t == n or t in index.subclasses(n) for n in needs) for t in _classes(self_type)]
    if all(fits) or (_PICK in self_type and any(fits)):
        return _Hop(rule, True, inside)  # the input can make `self` one of those that fit
    if any(fits):
        return _Hop(rule, False, inside)
    names = ", ".join(sorted(n.rsplit(".", 1)[-1] for n in needs))
    return f"{rule} holds only when self is a {names}, not a {' or '.join(_classes(self_type))}"


def _dispatches(index: CodeIndex, self_type: str, callee: Scope) -> bool:
    """Does `self.<name>()` reach `callee` when `self` is exactly one of `self_type`'s classes?"""
    return any(index.dispatches_to(t, callee, exact=True) for t in _classes(self_type))


def _rule_hop(caller: Scope, callee: Scope, index: CodeIndex, self_type: str | None) -> _Hop | None:
    """A dispatch rule that connects `caller` to `callee`, if any."""
    for name, rule in RULES.items():
        if not rule(caller, callee, index):
            continue
        if name not in _SAME_OBJECT:
            return _Hop(name, True, None)
        if self_type and callee.cls and not _dispatches(index, self_type, callee):
            continue  # the handler must be the one the class of `self` resolves to
        return _Hop(name, True, self_type)
    return None


def _next_self_type(
    site: Site, callee: Scope, self_type: str | None, index: CodeIndex
) -> str | None:
    """The concrete class of `self` inside `callee`, if this hop shows it."""
    if callee.name in {"__init__", "__new__"} and site.kind == "call" and site.recv != "super":
        built = index.resolve(site.ref) if site.ref else ""
        return built if index.is_class(built) else None  # instantiating that class
    if site.kind == "string" and callee.name in {"__init__", "__call__"}:
        named = index.resolve(site.name)
        return named if index.is_class(named) else None  # the class a setting names
    if site.recv in {"self", "super"}:
        return self_type
    if site.recv.startswith("@"):
        known = index.resolve(site.recv[1:])
        return known if index.is_class(known) else None
    if site.recv.startswith("%") and site.ref:
        owner = index.resolve(site.ref.rsplit(".", 1)[0])
        return owner if index.is_class(owner) else None  # Class.classmethod(): cls is Class
    return None


def verify_path(
    steps: Sequence[Step], target: str, index: CodeIndex
) -> VerifiedPath | PathRejected:
    reasons: list[str] = []
    if not steps:
        return PathRejected(("the path is empty",))
    if len(steps) > MAX_HOPS:
        return PathRejected((f"the path has more than {MAX_HOPS} steps",))
    if steps[-1].symbol != target:
        reasons.append(f"the path must end at {target}")
    symbols = [s.symbol for s in steps]
    if len(set(symbols)) != len(symbols):
        reasons.append("the path visits the same step twice")
    scopes: list[Scope] = []
    for step in steps:
        scope = index.scope(step.symbol)
        if scope is None:
            reasons.append(f"{step.symbol} is not a known function or module")
        elif not index.reach.is_reached(scope.module):
            reasons.append(f"{step.symbol} is in {scope.module}, which the project never loads")
        else:
            scopes.append(scope)
    if reasons:
        return PathRejected(tuple(reasons))
    if scopes[0].module not in index.reach.project_modules:
        return PathRejected(
            (f"the path must start in the project's own code, not {scopes[0].qualname}",)
        )
    walked = _walk(scopes, steps, index)
    if isinstance(walked, PathRejected):
        return walked
    lines, hops = walked
    return VerifiedPath(
        tuple(
            Hop(
                file=index.reach.modules[scope.module].rel,
                line=lines[i] if i < len(scopes) - 1 else scope.start,
                symbol=scope.qualname,
                via=hops[i].via,
                certain=hops[i].certain,
            )
            for i, scope in enumerate(scopes)
        )
    )


MAX_ALTERNATIVES = 12  # other lines tried per step
MAX_ATTEMPTS = 400  # edge checks per verification


def _walk(
    scopes: list[Scope], steps: Sequence[Step], index: CodeIndex
) -> tuple[list[int], list[_Hop]] | PathRejected:
    """Check every hop, trying other lines of a step when the cited one leads to a type conflict.

    A step can mention the next one on several lines (seven middleware classes in one settings
    list); the line decides the class of `self` further on. The cited line is tried first.
    """
    budget = [MAX_ATTEMPTS]
    first_failure: list[PathRejected] = []

    def alternatives(i: int) -> list[int]:
        cited = steps[i].line
        others = sorted(
            {
                site.line
                for site in scopes[i].sites
                if site.line != cited and index.edge(scopes[i + 1], site, scopes[i]) is not None
            }
        )
        return [cited, *others[:MAX_ALTERNATIVES]]

    def go(
        i: int, self_type: str | None, typed_at: str | None
    ) -> tuple[list[int], list[_Hop]] | None:
        if i == len(scopes) - 1:
            return [], [_Hop("start", True, None)]
        for line in alternatives(i):
            if budget[0] <= 0:
                return None
            budget[0] -= 1
            result = _edge(scopes[i], line, scopes[i + 1], index, self_type)
            if isinstance(result, str):
                if not first_failure:
                    first_failure.append(
                        PathRejected((result,), blame=typed_at or scopes[i].qualname)
                    )
                continue
            changed = result.self_type != self_type
            rest = go(
                i + 1,
                result.self_type,
                (scopes[i].qualname if result.self_type else None) if changed else typed_at,
            )
            if rest is not None:
                lines, hops = rest
                return [line, *lines], [hops[0], result, *hops[1:]]
        return None

    found = go(0, None, None)
    if found is None:
        return first_failure[0] if first_failure else PathRejected(("no hop could be checked",))
    return found


# -- search -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SearchResult:
    path: VerifiedPath | None
    rejected: tuple[str, ...]  # why earlier candidates failed verification


def find_path(
    target: Scope,
    index: CodeIndex,
    extra: dict[str, list[tuple[Scope, int, str]]],
    *,
    avoid: set[str] | None = None,
    through: Sequence[str] = (),
    certain_only: bool = False,
    trusted: set[tuple[str, int, str]] | None = None,
) -> SearchResult:
    """Cheapest verified path to `target`, optionally via the `through` steps in order.

    Searches, verifies, and searches again around the step a failed verification blames.
    """
    waypoints: list[Scope] = []
    for name in through:
        scope = index.scope(name)
        if scope is None or not index.reach.is_reached(scope.module):
            return SearchResult(None, (f"{name} is not a known function in loaded code",))
        waypoints.append(scope)
    avoided = set(avoid or set())
    rejected: list[str] = []
    for _ in range(MAX_SEARCHES):
        found = _search(
            target,
            waypoints,
            index=index,
            extra=extra,
            avoid=avoided,
            certain_only=certain_only,
            trusted=trusted,
        )
        if found is None:
            break
        result = verify_path(
            [Step(s.qualname, line) for s, line, _ in found], target.qualname, index
        )
        if isinstance(result, VerifiedPath):
            if not waypoints and result.possible_hops:
                result = _settle_self(
                    result, target, index=index, extra=extra, avoid=avoided, trusted=trusted
                )
            return SearchResult(result, tuple(rejected))
        rejected.append("; ".join(result.reasons))
        blame = result.blame or found[0][0].qualname
        if blame in {w.qualname for w in waypoints} or blame in avoided:
            break
        avoided.add(blame)
    return SearchResult(None, tuple(rejected))


def _settle_self(
    path: VerifiedPath,
    target: Scope,
    *,
    index: CodeIndex,
    extra: dict[str, list[tuple[Scope, int, str]]],
    avoid: set[str],
    trusted: set[tuple[str, int, str]] | None,
) -> VerifiedPath:
    """A rule step that holds only for some classes of `self` is possible on a route that does
    not show `self`. Try the routes through a rule step that sets `self` to one of those classes
    (e.g. a generator that loads any registered image, for a decoder only some images use), and
    keep the one with the fewest possible hops."""
    best = path
    hops = path.hops
    for i in range(1, len(hops)):
        needs = index.rule_caller_self.get((hops[i - 1].symbol, hops[i - 1].line, hops[i].symbol))
        if hops[i].certain or not needs:
            continue
        into = hops[i - 1].symbol
        for setter, line, _ in extra.get(into, []):
            if not index.rule_self.get((setter.qualname, line, into), frozenset()) & needs:
                continue
            found = _search(
                target,
                [setter],
                index=index,
                extra=extra,
                avoid=avoid,
                certain_only=False,
                trusted=trusted,
            )
            if found is None:
                continue
            steps = [Step(s.qualname, ln) for s, ln, _ in found]
            result = verify_path(steps, target.qualname, index)
            if isinstance(result, VerifiedPath) and result.possible_hops < best.possible_hops:
                best = result
    return best


def _search(
    target: Scope,
    waypoints: list[Scope],
    *,
    index: CodeIndex,
    extra: dict[str, list[tuple[Scope, int, str]]],
    avoid: set[str],
    certain_only: bool,
    trusted: set[tuple[str, int, str]] | None = None,
) -> list[tuple[Scope, int, str]] | None:
    """Project -> waypoint 1 -> ... -> target, each leg the cheapest available."""
    stops = [*waypoints, target]
    path: list[tuple[Scope, int, str]] = []
    for i, stop in enumerate(stops):
        if i == 0 and stop is not target and stop.module in index.reach.project_modules:
            path = [(stop, stop.start, "")]  # the route starts at this project function
            continue
        start_at = {stops[i - 1].qualname} if i else None
        leg = index.shortest_path(
            stop,
            extra,
            certain_only=certain_only,
            start_at=start_at,
            avoid=avoid,
            trusted=trusted,
        )
        if leg is None:
            return None
        path = [*path[:-1], *leg] if path else leg
    return path
