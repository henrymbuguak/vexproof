"""Assemble the model stack from explicit settings (no global configuration here)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import openai

from vexproof.llm.budget import BudgetTransport, TargetBudget
from vexproof.llm.claude import ClaudeTransport, list_claude_models
from vexproof.llm.meta import MetaTransport
from vexproof.llm.pricing import price_lookup
from vexproof.llm.recording import Mode, RecordingTransport
from vexproof.llm.route import PurposeRouter
from vexproof.llm.spending import Spending
from vexproof.llm.structured import StructuredCaller
from vexproof.llm.types import Effort, ModelError, Transport, is_local_endpoint

# "anthropic": Claude's Messages API through ClaudeTransport. "responses" and "chat":
# OpenAI-compatible endpoints (Muse Spark, Ollama) through MetaTransport, for picks only.
Api = Literal["responses", "chat", "anthropic"]


@dataclass(frozen=True)
class ModelConfig:
    api_key: str | None
    base_url: str
    model: str
    api: Api = "anthropic"
    chosen: bool = True  # someone asked for a model in the settings; the default alone does not
    mode: Mode = "cache"
    max_tokens: int = 1_000_000
    recordings_dir: Path = Path(".vexproof-cache/model")
    timeout_s: float = 120.0
    workers: int = 4
    effort: Effort | None = None  # sent on every request when set (Claude's output_config.effort)
    # path review's own model and effort (ADR 0018); None: the same as picks
    trace_model: str | None = None
    trace_effort: Effort | None = None
    fallbacks: bool = True  # Claude: retry a refused request on the server's fallback model
    # flat USD per million tokens, for every model; both unset: the list prices in pricing.py
    price_input_per_m: float | None = None
    price_output_per_m: float | None = None
    target_budget: TargetBudget = field(default_factory=TargetBudget)  # per target's trace loop
    investigate: bool = True  # trace targets with no candidate path too

    @property
    def local(self) -> bool:
        return self.api != "anthropic" and is_local_endpoint(self.base_url)

    @property
    def ready(self) -> bool:
        """Whether a run may use a model without being told to. For Claude someone must have chosen
        it: its SDK would find credentials set for another purpose, and spend on them. A missing
        credential fails at the call."""
        if self.mode == "replay":
            return True
        if self.api == "anthropic":
            return self.chosen
        return bool(self.api_key) or self.local

    @property
    def reviews(self) -> bool:
        """Path review calls tools, which only the Claude transport can offer (ADR 0026)."""
        return self.api == "anthropic"


@dataclass
class ModelStack:
    caller: StructuredCaller  # picks (`symbol_pick`)
    budget: BudgetTransport
    workers: int = 4
    prices: str = ""  # where the prices in usage reports come from
    target_budget: TargetBudget = field(default_factory=TargetBudget)
    investigate: bool = True
    trace_caller: StructuredCaller | None = None  # path review, when its model or effort differs
    trace_model: str = ""
    reviews: bool = True  # off: this model picks functions, and no path is reviewed

    @property
    def label(self) -> str:
        return self.caller.model

    @property
    def tracer(self) -> StructuredCaller | None:
        return (self.trace_caller or self.caller) if self.reviews else None

    @property
    def trace_label(self) -> str:
        return (self.trace_model or self.label) if self.reviews else ""


def build_stack(
    config: ModelConfig,
    live: Transport | None = None,
    live_trace: Transport | None = None,
    spending: Spending | None = None,
) -> ModelStack:
    """Budget -> router by purpose -> recording -> live transport, one per model. `live` and
    `live_trace` let tests inject scripted transports."""
    if config.mode != "replay" and live is None:
        if config.api != "anthropic" and not (config.api_key or config.local):
            raise ModelError("MODEL_API_KEY is not set; add it to .env or use --no-model")
        if config.api == "anthropic" and not config.model.startswith("claude"):
            raise ModelError(
                f"{config.model} is not a Claude model; for another provider set "
                "VEXPROOF_MODEL_API to `responses` or `chat`"
            )
    recorder = RecordingTransport(
        live or _live(config, config.model), config.recordings_dir, config.mode, model=config.model
    )
    trace_model = config.trace_model or config.model
    trace_effort = config.trace_effort or config.effort
    routes: dict[str, Transport] = {}
    if config.reviews and trace_model != config.model:
        routes["trace_path"] = RecordingTransport(
            live_trace or _live(config, trace_model),
            config.recordings_dir,
            config.mode,
            model=trace_model,
        )
    price_of, prices = price_lookup(config.price_input_per_m, config.price_output_per_m)
    budget = BudgetTransport(PurposeRouter(recorder, routes), config.max_tokens, price_of, spending)
    caller = StructuredCaller(budget, effort=config.effort)
    separate = bool(routes) or trace_effort != config.effort
    return ModelStack(
        caller=caller,
        budget=budget,
        workers=config.workers,
        prices=prices,
        target_budget=config.target_budget,
        investigate=config.investigate,
        trace_caller=StructuredCaller(budget, effort=trace_effort) if separate else None,
        trace_model=trace_model,
        reviews=config.reviews,
    )


def _live(config: ModelConfig, model: str) -> Transport | None:
    """The live transport for `model`; none in replay mode."""
    if config.mode == "replay":
        return None
    if config.api == "anthropic":
        return ClaudeTransport(model=model, timeout_s=config.timeout_s, fallbacks=config.fallbacks)
    return MetaTransport(
        api_key=config.api_key or "local",  # local servers ignore it; the SDK needs one
        base_url=config.base_url,
        model=model,
        api=config.api,
        timeout_s=config.timeout_s,
    )


def list_models(
    api_key: str, base_url: str, client: openai.OpenAI | None = None, *, api: Api = "responses"
) -> list[str]:
    """Model ids the credentials can use, if the endpoint supports listing."""
    if api == "anthropic":
        return list_claude_models()
    try:
        client = client or openai.OpenAI(
            api_key=api_key, base_url=base_url, max_retries=1, timeout=30
        )
        return sorted(m.id for m in client.models.list())
    except openai.OpenAIError as exc:
        raise ModelError(f"could not list models: {exc}") from exc
