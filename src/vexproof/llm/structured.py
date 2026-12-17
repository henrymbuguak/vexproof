"""Ask for a Pydantic object, get a validated Pydantic object, or a clear error.

A reply that was refused or cut off at the output limit is a typed failure, never bad JSON to
repair: repairing a truncated answer would ask the model to guess the rest.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ValidationError

from vexproof.llm.types import (
    Effort,
    Message,
    ModelOutputInvalidError,
    ModelRefusedError,
    ModelRequest,
    ModelResponse,
    ModelTruncatedError,
    ToolSpec,
    Transport,
)

_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """JSON schema in the strict form structured-output APIs require.

    Every object lists all of its properties as required and forbids extra keys; titles and
    defaults are removed. Optional values must therefore be expressed as nullable types.
    """
    schema = model.model_json_schema()

    def tidy(node: object) -> None:
        if isinstance(node, dict):
            node.pop("title", None)
            node.pop("default", None)
            if node.get("type") == "object" and "properties" in node:
                node["required"] = list(node["properties"])
                node["additionalProperties"] = False
            for value in node.values():
                tidy(value)
        elif isinstance(node, list):
            for item in node:
                tidy(item)

    tidy(schema)
    return schema


def _parse[M: BaseModel](text: str, schema: type[M]) -> M:
    body = text.strip()
    fenced = _FENCE.match(body)
    if fenced:
        body = fenced.group(1)
    return schema.model_validate(json.loads(body))


class StructuredCaller:
    def __init__(
        self, transport: Transport, *, effort: Effort | None = None, tools: bool = False
    ) -> None:
        """`effort` goes on every request; None leaves it to the transport's default. `tools`:
        the transport takes native tool calls (Claude), so loops may use `converse`."""
        self._transport = transport
        self._effort = effort
        self.tools = tools

    @property
    def model(self) -> str:
        return self._transport.model

    def ask[M: BaseModel](
        self,
        schema: type[M],
        *,
        purpose: str,
        prompt_version: str,
        system: str,
        user: str,
        max_output_tokens: int = 2000,
    ) -> M:
        request = ModelRequest.single(
            purpose=purpose,
            prompt_version=prompt_version,
            system=system,
            user=user,
            schema_name=schema.__name__,
            schema=strict_schema(schema),
            max_output_tokens=max_output_tokens,
            effort=self._effort,
        )
        reply = _finished(self._transport.complete(request), purpose, max_output_tokens)
        try:
            return _parse(reply.text, schema)
        except (ValueError, ValidationError) as first:
            # still one user message, so repairs recorded before ADR 0013 keep their keys
            repair = ModelRequest.single(
                purpose=purpose,
                prompt_version=prompt_version,
                system=system,
                user=(
                    f"{user}\n\nYour previous reply was not valid: {_brief(first)}\n"
                    "Reply again with only a JSON object that matches the schema."
                ),
                schema_name=request.schema_name,
                schema=request.schema,
                max_output_tokens=max_output_tokens,
                effort=self._effort,
            )
            second = _finished(self._transport.complete(repair), purpose, max_output_tokens)
            try:
                return _parse(second.text, schema)
            except (ValueError, ValidationError) as exc:
                raise ModelOutputInvalidError(
                    f"{purpose}: reply did not match {schema.__name__}: {_brief(exc)}; "
                    f"the reply began {second.text.strip()[:160]!r}"
                ) from exc

    def converse(
        self,
        *,
        purpose: str,
        prompt_version: str,
        system: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
        max_output_tokens: int = 2000,
    ) -> ModelResponse:
        """One turn of a tool-calling conversation. The history only grows, so the latest message
        ends a cacheable prefix: every earlier turn is read from the prompt cache."""
        request = ModelRequest(
            purpose=purpose,
            prompt_version=prompt_version,
            system=system,
            messages=tuple(messages),
            tools=tuple(tools),
            cache_points=(len(messages) - 1,),
            max_output_tokens=max_output_tokens,
            effort=self._effort,
        )
        return _finished(self._transport.complete(request), purpose, max_output_tokens)


def _finished(reply: ModelResponse, purpose: str, limit: int) -> ModelResponse:
    """The reply, if the model finished it; a typed error if it declined or ran out of room."""
    if reply.stop_reason == "refusal":
        raise ModelRefusedError(f"{purpose}: {reply.model} declined the request")
    if reply.stop_reason == "max_tokens":
        raise ModelTruncatedError(
            f"{purpose}: the reply reached the {limit:,}-token output limit before it was complete"
        )
    return reply


def _brief(exc: Exception) -> str:
    return str(exc).splitlines()[0][:300]
