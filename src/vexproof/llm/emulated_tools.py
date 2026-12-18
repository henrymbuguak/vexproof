"""Tool calls for a model that has none: one JSON answer per turn, repaired into a tool call.

Claude takes native tools (ADR 0014); the OpenAI-compatible transport (Muse Spark, local servers)
sends the same request as a structured answer instead: the tools join the system prompt, the
reply must be `{"tool": <name>, "input": {...}}`, and earlier turns go as plain text. Every loop
then sees tool calls, whatever the transport.

The repair lives here, and only here, so it can never hide a Claude regression. Models without
enforced schemas often answer in other shapes: `{"action": "search", ...}` flat, the arguments
wrapped (`{"name": ..., "arguments": {...}}`), another word for the tool ("approve" for accept,
as a tool's `aliases` declare), other field names ("rationale" for reason), a string where a
list belongs, or a field left out. Those are normalised; an unknown tool is still an error the
loop reports back. A reply that is not JSON at all comes back as text with no tool call.
"""

from __future__ import annotations

import json
import re
from typing import Any

from vexproof.llm.types import Message, ModelRequest, ToolCall, ToolSpec

SCHEMA_NAME = "ToolCall"
_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)
_TOOL_KEYS = (
    "tool", "action", "name", "reply", "decision", "choice", "verb", "next_action", "type",
    "step",
)  # fmt: skip
_WRAPPERS = ("input", "arguments", "args", "parameters", "params")
# other names for common fields, used only when the tool has the field and it is missing
_FIELD_ALIASES = {
    "symbol": ("target", "function", "qualname", "qualified_name"),
    "reason": ("rationale", "explanation", "why"),
}


def system_prompt(request: ModelRequest) -> str:
    """The request's system prompt, followed by the tools and how to call one."""
    lines = [
        request.system,
        "",
        "Tools: reply with exactly one JSON object, "
        '{"tool": "<name>", "input": {...}}, to call one. Its result comes in the next message.',
    ]
    for tool in request.tools:
        lines.append(f"- {tool.name}: {tool.description}")
        lines.append(f"  input: {json.dumps(tool.input_schema, sort_keys=True)}")
    return "\n".join(lines)


def schema(request: ModelRequest) -> dict[str, Any]:
    """The answer's strict schema: a tool name and one of the tools' inputs."""
    return {
        "type": "object",
        "properties": {
            "tool": {"type": "string", "enum": [t.name for t in request.tools]},
            "input": {"anyOf": [t.input_schema for t in request.tools]},
        },
        "required": ["tool", "input"],
        "additionalProperties": False,
    }


def transcript(request: ModelRequest) -> list[dict[str, str]]:
    """Each message as plain text: a tool result says which call it answers."""
    out: list[dict[str, str]] = []
    for message in request.messages:
        out.append({"role": message.role, "content": _text(message)})
    return out


def _text(message: Message) -> str:
    results = [b for b in message.blocks if b.get("type") == "tool_result"]
    if not results:
        return message.content
    parts = []
    for block in results:
        label = "error from" if block.get("is_error") else "result of"
        parts.append(f"[{label} {block.get('tool_use_id')}]\n{block.get('content', '')}")
    return "\n\n".join(parts)


def parse(text: str, tools: tuple[ToolSpec, ...], call_id: str) -> ToolCall | None:
    """The tool call a reply makes, repaired; None if the reply is not a JSON object."""
    body = text.strip()
    if fenced := _FENCE.match(body):
        body = fenced.group(1)
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    data = _unwrap(data)
    name = _tool_name(data, tools)
    flat = {k: v for k, v in data.items() if k not in _TOOL_KEYS}
    tool = next((t for t in tools if t.name == name), None)
    return ToolCall(call_id, name, _fit(flat, tool) if tool else flat)


def _unwrap(data: dict[str, Any]) -> dict[str, Any]:
    """`{"ToolCall": {...}}` and `{"name": ..., "arguments": {...}}` -> one flat object."""
    if len(data) == 1:
        (only,) = data.values()
        if isinstance(only, dict) and not any(k in data for k in _TOOL_KEYS):
            data = only
    flat = dict(data)
    for key in _WRAPPERS:
        inner = flat.pop(key, None)
        if isinstance(inner, dict):
            flat = {**inner, **flat}
    return flat


def _tool_name(data: dict[str, Any], tools: tuple[ToolSpec, ...]) -> str:
    """The tool the reply names: "Give Up" -> "give_up", an alias -> its tool."""
    raw = next((data[k] for k in _TOOL_KEYS if isinstance(data.get(k), str)), "")
    word = raw.strip().lower().replace(" ", "_").replace("-", "_")
    for tool in tools:
        if word == tool.name or word in tool.aliases:
            return tool.name
    return word


def _fit(given: dict[str, Any], tool: ToolSpec) -> dict[str, Any]:
    """The input in the tool's shape: aliases renamed, strings listed, missing fields defaulted,
    unknown fields dropped (strict tools have no others)."""
    properties: dict[str, Any] = tool.input_schema.get("properties", {})
    out: dict[str, Any] = {}
    for field, spec in properties.items():
        value = given.get(field)
        if value is None:
            value = next(
                (given[a] for a in _FIELD_ALIASES.get(field, ()) if given.get(a) is not None),
                None,
            )
        kind = spec.get("type")
        if kind == "array":
            value = [value] if isinstance(value, str) and value else value
            out[field] = value if isinstance(value, list) else []
        elif kind == "string":
            out[field] = value if isinstance(value, str) else ""
        elif value is not None:
            out[field] = value
    return out
