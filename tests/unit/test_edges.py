"""Typed edges: each kind's check, anchored in reached code, and their use in path review."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.codebase import write_project
from tests.llm_fakes import scripted_stack, tool_reply
from tests.trees import make_tree
from vexproof.domain import Package
from vexproof.evidence.edges import EdgeProposal, TypedEdge, check_edge
from vexproof.evidence.trace import Learned, Tracer
from vexproof.llm.types import ModelResponse
from vexproof.static.codeindex import CodeIndex
from vexproof.static.modules import module_reachability

DJANGO = Package(name="django", version="4.2.0")

LIBRARY = {
    "django/__init__.py": "",
    "django/dispatch/__init__.py": "from django.dispatch.dispatcher import Signal, receiver\n",
    "django/dispatch/dispatcher.py": """\
class Signal:
    def __init__(self):
        self.receivers = []

    def connect(self, receiver, sender=None):
        self.receivers.append(receiver)

    def send(self, sender, **named):
        return [r(sender, **named) for r in self.receivers]


def receiver(signal, **kwargs):
    def _decorator(func):
        signal.connect(func, **kwargs)
        return func

    return _decorator
""",
    "django/db/__init__.py": "",
    "django/db/models/__init__.py": "",
    "django/db/models/signals.py": """\
from django.dispatch import Signal

post_save = Signal()
pre_delete = Signal()
""",
    "django/db/models/base.py": """\
from django.db.models import signals


class Model:
    def save(self):
        self.save_base()

    def save_base(self):
        signals.post_save.send(sender=self.__class__, instance=self)
""",
    "django/contrib/__init__.py": "",
    "django/contrib/auth/__init__.py": "",
    "django/contrib/auth/vulnerable.py": """\
class Parser:
    def parse(self, value):
        return value


def helper(value):
    return value
""",
    "django/contrib/auth/handlers.py": """\
from django.db.models.signals import post_save, pre_delete
from django.dispatch import receiver
from django.contrib.auth.vulnerable import Parser, helper


@receiver(post_save)
def on_save(sender, instance, **kwargs):
    return Parser().parse(instance)


def on_delete(sender, **kwargs):
    return helper(sender)


def late(sender, **kwargs):
    return helper(sender)


def unconnected(sender, **kwargs):
    return sender


pre_delete.connect(on_delete)
""",
    "django/contrib/auth/apps.py": """\
from django.db.models.signals import post_save
from django.contrib.auth import handlers


class AuthConfig:
    def ready(self):
        if self.name:
            post_save.connect(handlers.late, dispatch_uid="late")
""",
    "django/core/__init__.py": "",
    "django/core/serializers/__init__.py": """\
from django.core.serializers import base

SERIALIZERS = {}
FORMATS = {"python": base.PythonSerializer}


def register_serializer(format, serializer):
    SERIALIZERS[format] = serializer


def get_serializer(format):
    return SERIALIZERS[format]()


def get_json():
    return FORMATS["json"]
""",
    "django/core/serializers/base.py": """\
class Serializer:
    def __init__(self):
        self.out = []


class PythonSerializer(Serializer):
    pass


class YamlSerializer(Serializer):
    def __init__(self):
        self.out = parse_yaml()


class XmlSerializer(Serializer):
    def __init__(self):
        self.out = parse_yaml()


def parse_yaml():
    return 1
""",
    "django/core/serializers/yaml.py": """\
from django.core import serializers
from django.core.serializers import base, register_serializer

register_serializer("yaml", base.YamlSerializer)
serializers.SERIALIZERS["xml"] = base.XmlSerializer
""",
    "django/core/serializers/unloaded.py": """\
from django.core.serializers import base, register_serializer

register_serializer("python", base.PythonSerializer)
""",
}

PROJECT = {
    "shop/__init__.py": "",
    "shop/models.py": """\
from django.db.models.base import Model


class Order(Model):
    pass
""",
    "shop/views.py": """\
from django.contrib.auth import apps, handlers
from django.core import serializers
import django.core.serializers.yaml
from shop.models import Order


def checkout():
    order = Order()
    order.save()


def export(fmt):
    return serializers.get_serializer(fmt)


def guess(obj):
    return obj.parse(2)
""",
}

SAVE_BASE = "django.db.models.base.Model.save_base"
ON_SAVE = "django.contrib.auth.handlers.on_save"
PARSE = "django.contrib.auth.vulnerable.Parser.parse"


@pytest.fixture
def index(tmp_path: Path) -> CodeIndex:
    trees = {DJANGO: make_tree(tmp_path / "sources", DJANGO, LIBRARY)}
    root = write_project(tmp_path / "project", PROJECT)
    return CodeIndex(module_reachability(root, trees, {}))


def _check(index: CodeIndex, kind: str, file: str, name: str, target: str) -> list[TypedEdge]:
    edges = check_edge(EdgeProposal(kind, file, name, target), index)
    assert not isinstance(edges, str), edges
    return edges


def test_a_decorated_receiver_is_reached_from_every_send(index: CodeIndex) -> None:
    (edge,) = _check(index, "signal", "django.contrib.auth.handlers", "on_save", ON_SAVE)
    assert (edge.caller.qualname, edge.callee.qualname, edge.rule) == (
        SAVE_BASE, ON_SAVE, "signal_edge"
    )  # fmt: skip
    assert index.line("django.db.models.base", edge.line).startswith("signals.post_save.send(")
    assert edge.note.endswith(f"django/contrib/auth/handlers.py:6 connects {ON_SAVE} to it")


def test_connect_calls_count_at_the_top_level_and_in_app_ready(index: CodeIndex) -> None:
    (edge,) = _check(
        index, "signal", "django/contrib/auth/apps.py", "handlers.late",
        "django.contrib.auth.handlers.late",
    )  # fmt: skip
    assert edge.caller.qualname == SAVE_BASE
    assert "django/contrib/auth/apps.py:8 (ready, under a condition) connects" in edge.note


@pytest.mark.parametrize(
    ("proposal", "reason"),
    [
        (("template", "django/contrib/auth/handlers.py", "f", ON_SAVE), "no check exists"),
        (("signal", "nowhere.py", "on_save", ON_SAVE), "is not a module"),
        (("signal", "django.contrib.auth.handlers", "x", "django.nope"), "not a known function"),
        (("signal", "django.contrib.auth.handlers", "on_delete", ON_SAVE), "does not name"),
        # connected, but nothing loaded sends pre_delete
        (("signal", "django.contrib.auth.handlers", "on_delete",
          "django.contrib.auth.handlers.on_delete"), "but no reached code sends it"),
        (("signal", "django.contrib.auth.handlers", "unconnected",
          "django.contrib.auth.handlers.unconnected"), "has no @receiver(...) or .connect(...)"),
        # the registration must be in a module the project loads
        (("registry", "django.core.serializers.unloaded", "python",
          "django.core.serializers.base.PythonSerializer"), "is never loaded"),
        (("registry", "django.core.serializers.yaml", "json",
          "django.core.serializers.base.YamlSerializer"), "does not register"),
        # registered in a dict literal, but the only read asks for another key
        (("registry", "django.core.serializers", "python",
          "django.core.serializers.base.PythonSerializer"), "no reached code reads that entry"),
    ],
)  # fmt: skip
def test_proposals_that_do_not_hold_are_rejected_with_a_reason(
    index: CodeIndex, proposal: tuple[str, str, str, str], reason: str
) -> None:
    result = check_edge(EdgeProposal(*proposal), index)
    assert isinstance(result, str)
    assert reason in result


def test_a_register_call_reaches_the_class_from_each_read(index: CodeIndex) -> None:
    (edge,) = _check(
        index, "registry", "django/core/serializers/yaml.py", "yaml",
        "django.core.serializers.base.YamlSerializer",
    )  # fmt: skip
    assert edge.caller.qualname == "django.core.serializers.get_serializer"
    assert edge.callee.qualname == "django.core.serializers.base.YamlSerializer.__init__"
    assert "with a computed key" in edge.note
    # a subscript assignment from another module stores into the same registry
    (xml,) = _check(
        index, "registry", "django.core.serializers.yaml", "xml",
        "django.core.serializers.base.XmlSerializer",
    )  # fmt: skip
    assert xml.caller.qualname == "django.core.serializers.get_serializer"


def _edge_call(kind: str, file: str, name: str, target: str) -> ModelResponse:
    return tool_reply(
        ("propose_edge", {"kind": kind, "file": file, "name": name, "target": target})
    )


def test_review_uses_a_verified_edge_and_later_targets_reuse_it(
    index: CodeIndex, tmp_path: Path
) -> None:
    stack, live = scripted_stack(
        [
            _edge_call("signal", "django/contrib/auth/handlers.py", "nope", ON_SAVE),
            _edge_call("signal", "django/contrib/auth/handlers.py", "on_save", ON_SAVE),
            tool_reply(("search", {"avoid": ["shop.views.guess"], "through": [], "reason": "r"})),
            tool_reply(("accept", {"reason": "saving an order sends post_save"})),
        ],
        tmp_path,
    )
    tracer = Tracer(index, {}, stack.caller)
    outcome = tracer.trace(PARSE)  # first candidate: guess() -> obj.parse, a possible hop
    results = [
        b["content"] for r in live.requests[1:] for b in r.messages[-1].blocks
    ]  # what each call returned
    assert results[0].startswith("edge rejected: 'nope' does not name")
    assert results[1].startswith(f"edge verified:\n- {SAVE_BASE} sends")
    assert " signal   " in results[2]  # the edge hop is marked as such
    assert outcome.path is not None
    assert [h.symbol for h in outcome.path.hops] == [
        "shop.views.checkout", "django.db.models.base.Model.save", SAVE_BASE, ON_SAVE, PARSE
    ]  # fmt: skip
    assert outcome.path.hops[3].via == "signal_edge"
    assert outcome.note.startswith("saving an order sends post_save; ")
    assert f"connects {ON_SAVE} to it" in outcome.note
    # the edge is a fact about the code: a later target finds a certain path through it
    later = tracer.trace(ON_SAVE)
    assert later.path is not None
    assert later.note.startswith("every hop of the path is certain; ")
    assert f"connects {ON_SAVE} to it" in later.note
    assert len(live.requests) == 4
    # saved with the scan, both the edge and the judged hops serve a new tracer without a model
    saved = json.loads(json.dumps(tracer.learned.to_json()))
    assert [e["name"] for e in saved["edges"]] == ["on_save"]
    resumed = Tracer(CodeIndex(index.reach), {}, None, learned=Learned.from_json(saved))
    assert resumed.trace(ON_SAVE).stop == "certain"
    assert resumed.learned == tracer.learned
    # code checks a saved edge again: one that does not hold is dropped
    saved["edges"][0]["name"] = "nope"
    dropped = Tracer(CodeIndex(index.reach), {}, None, learned=Learned.from_json(saved))
    assert dropped.learned.edges == ()


def test_without_the_edge_the_receiver_has_no_path(index: CodeIndex) -> None:
    outcome = Tracer(index, {}, None).trace("django.contrib.auth.vulnerable.helper")
    assert outcome.path is None
    assert outcome.note == "no call path from your code was found (searched by name)"


def test_an_investigation_ends_when_an_edge_gives_a_certain_path(
    index: CodeIndex, tmp_path: Path
) -> None:
    """No candidate path: the model proposes the signal edge, the search then finds certain hops
    through it, and the loop ends by itself, with no `accept`."""
    stack, live = scripted_stack(
        [_edge_call("signal", "django/contrib/auth/handlers.py", "on_save", ON_SAVE)], tmp_path
    )
    tracer = Tracer(index, {}, stack.caller)
    outcome = tracer.trace(ON_SAVE)
    assert len(live.requests) == 1
    assert "There is no candidate path" in live.requests[0].messages[0].content
    assert outcome.path is not None
    assert outcome.stop == "found"
    assert not outcome.reviewed  # every hop is certain: nothing was judged
    assert outcome.note.startswith("every hop of the path is certain (found by the model's search)")
    assert outcome.path.hops[-1].via == "signal_edge"
    [record] = tracer.records
    assert (record.mode, record.stop, record.turns) == ("investigate", "found", 1)
    assert len(record.edges) == 1
    assert f"connects {ON_SAVE} to it" in record.edges[0]
