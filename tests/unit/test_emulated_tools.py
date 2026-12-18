"""Tool calls for transports without them: a structured answer per turn, repaired."""

from __future__ import annotations

import json

import pytest

from vexproof.evidence.trace import TOOLS
from vexproof.llm import emulated_tools
from vexproof.llm.types import Message, ModelRequest


def _request() -> ModelRequest:
    return ModelRequest(
        purpose="trace_path",
        prompt_version="trace_path.v4",
        system="You review call paths.",
        messages=(
            Message("user", "Target: a.b"),
            Message("assistant", '{"tool": "callers", "input": {"symbol": "a.b"}}'),
            Message(
                "user",
                "",
                blocks=(
                    {"type": "tool_result", "tool_use_id": "call-1", "content": "x.y line 3"},
                    {"type": "tool_result", "tool_use_id": "call-2", "content": "bad",
                     "is_error": True},
                ),
            ),
        ),
        tools=TOOLS,
    )  # fmt: skip


def test_the_tools_join_the_system_prompt_and_the_schema() -> None:
    request = _request()
    system = emulated_tools.system_prompt(request)
    assert system.startswith("You review call paths.\n")
    assert '{"tool": "<name>", "input": {...}}' in system
    assert "- give_up: No plausible path exists. Ends the review." in system
    schema = emulated_tools.schema(request)
    assert schema["properties"]["tool"]["enum"] == [
        "accept", "search", "callers", "source", "propose_edge", "give_up"
    ]  # fmt: skip
    assert len(schema["properties"]["input"]["anyOf"]) == 6
    assert schema["additionalProperties"] is False


def test_tool_results_are_sent_as_text_naming_their_call() -> None:
    turns = emulated_tools.transcript(_request())
    assert [t["role"] for t in turns] == ["user", "assistant", "user"]
    assert turns[2]["content"] == "[result of call-1]\nx.y line 3\n\n[error from call-2]\nbad"


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        # the shape asked for
        ({"tool": "search", "input": {"avoid": ["a"], "through": [], "reason": "r"}},
         ("search", {"avoid": ["a"], "through": [], "reason": "r"})),
        # empty fields left out
        ({"action": "accept"}, ("accept", {"reason": ""})),
        # tool-call shape, a string for a list, null for a list
        ({"name": "search", "arguments": {"avoid": "x.y", "through": None}},
         ("search", {"avoid": ["x.y"], "through": [], "reason": ""})),
        # wrapped in the schema's name, another spelling, another field name
        ({"ToolCall": {"tool": "Give Up", "explanation": "no"}}, ("give_up", {"reason": "no"})),
        # another field name, an unknown field dropped
        ({"action": "callers", "target": "a.b", "extra": 1}, ("callers", {"symbol": "a.b"})),
        # what Muse Spark Open actually sent
        ({"action": "avoid", "reason": "a QuerySet"},
         ("search", {"avoid": [], "through": [], "reason": "a QuerySet"})),
        ({"reply": "search_again", "avoid": ["x"]},
         ("search", {"avoid": ["x"], "through": [], "reason": ""})),
        ({"decision": "Reject"}, ("give_up", {"reason": ""})),
        # an unknown tool stays unknown: the loop reports it back as an error
        ({"action": "dance", "steps": 3}, ("dance", {"steps": 3})),
    ],
)  # fmt: skip
def test_replies_in_other_shapes_are_repaired(
    reply: dict[str, object], expected: tuple[str, dict[str, object]]
) -> None:
    call = emulated_tools.parse(json.dumps(reply), TOOLS, "call-4")
    assert call is not None
    assert (call.id, call.name, call.input) == ("call-4", *expected)


def test_fenced_json_is_read_and_non_json_is_no_call() -> None:
    fenced = '```json\n{"tool": "accept", "input": {"reason": "ok"}}\n```'
    call = emulated_tools.parse(fenced, TOOLS, "c")
    assert call is not None
    assert call.name == "accept"
    assert emulated_tools.parse("I think the path holds.", TOOLS, "c") is None
    assert emulated_tools.parse('["accept"]', TOOLS, "c") is None
