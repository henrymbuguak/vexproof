"""The cap in dollars holds across scans and restarts, and replayed answers cost nothing."""

from __future__ import annotations

from pathlib import Path

import pytest

from vexproof.llm.budget import BudgetTransport
from vexproof.llm.pricing import Price, Rates
from vexproof.llm.spending import Spending
from vexproof.llm.types import BudgetExceededError, Message, ModelRequest, ModelResponse

ONE_DOLLAR = Price(Rates(input=1.0, cache_write=1.0, cache_read=1.0, output=1.0))


class Paid:
    model = "claude-test"

    def __init__(self, *, replayed: bool = False) -> None:
        self.calls = 0
        self.replayed = replayed

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.calls += 1
        return ModelResponse(
            text="ok",
            model=self.model,
            input_tokens=1_000_000,
            output_tokens=0,
            replayed=self.replayed,
        )


def _request() -> ModelRequest:
    return ModelRequest(
        purpose="trace_path", prompt_version="v1", system="", messages=(Message("user", "x"),)
    )


def _ask(transport: Paid, spending: Spending, price: Price | None = ONE_DOLLAR) -> ModelResponse:
    budget = BudgetTransport(transport, 10**9, lambda _: price, spending)
    return budget.complete(_request())


def test_the_cap_stops_live_calls_and_survives_a_restart(tmp_path: Path) -> None:
    log = tmp_path / "scans" / "spending.jsonl"
    live = Paid()
    _ask(live, Spending(log, 2.0))  # one scan, then the process ends
    again = Spending(log, 2.0)
    assert again.spent_usd == pytest.approx(1.0)
    _ask(live, again)
    assert not again.refused  # everything asked so far was answered
    with pytest.raises(BudgetExceededError, match=r"spending cap of \$2\.00 reached"):
        _ask(live, again)
    assert live.calls == 2
    assert again.refused


def test_a_replayed_answer_is_not_spending(tmp_path: Path) -> None:
    spending = Spending(tmp_path / "spending.jsonl", 2.0)
    _ask(Paid(replayed=True), spending)
    assert spending.spent_usd == 0.0
    assert not (tmp_path / "spending.jsonl").exists()


def test_a_model_with_no_known_price_cannot_run_under_a_cap(tmp_path: Path) -> None:
    spending = Spending(tmp_path / "spending.jsonl", 2.0)
    live = Paid()
    with pytest.raises(BudgetExceededError, match="no known price"):
        _ask(live, spending, price=None)
    with pytest.raises(BudgetExceededError):
        _ask(live, spending, price=None)
    assert live.calls == 1  # the first answer shows it, and nothing more is asked
