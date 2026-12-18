"""Send each purpose to its own model (ADR 0018): picks on one tier, path review on another.

Each route is a recording transport for one model, so recordings stay keyed by the model that
answered. The router sits under the budget, so one budget and one usage report cover the run.
"""

from __future__ import annotations

from collections.abc import Mapping

from vexproof.llm.types import ModelRequest, ModelResponse, Transport


class PurposeRouter:
    def __init__(self, default: Transport, routes: Mapping[str, Transport]) -> None:
        self._default = default
        self._routes = dict(routes)

    @property
    def model(self) -> str:
        return self._default.model

    def model_for(self, purpose: str) -> str:
        return self._routes.get(purpose, self._default).model

    def complete(self, request: ModelRequest) -> ModelResponse:
        return self._routes.get(request.purpose, self._default).complete(request)
