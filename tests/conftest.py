"""Fixtures shared by every test. Tests never touch the network unless marked `network`."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
import stamina
import structlog
from stamina.instrumentation import set_on_retry_hooks


@pytest.fixture(autouse=True)
def _no_retry_waits() -> Iterator[None]:
    """Keep retry behaviour but skip the backoff sleeps."""
    stamina.set_testing(True, attempts=4)
    yield
    stamina.set_testing(False)


@pytest.fixture(autouse=True)
def _no_real_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never pick up the developer's real key or model settings from .env (env beats .env)."""
    monkeypatch.setenv("MODEL_API_KEY", "")
    monkeypatch.setenv("VEXPROOF_MODEL_BASE_URL", "https://api.meta.test/v1")
    monkeypatch.setenv("VEXPROOF_MODEL", "muse-spark-1.1")
    monkeypatch.setenv("VEXPROOF_MODEL_API", "responses")
    monkeypatch.setenv("VEXPROOF_MODEL_MODE", "cache")
    monkeypatch.setenv("VEXPROOF_MODEL_MAX_TOKENS", "1000000")
    monkeypatch.setenv("VEXPROOF_TRACE_MODEL", "")
    monkeypatch.delenv("VEXPROOF_TRACE_EFFORT", raising=False)
    monkeypatch.setenv("VEXPROOF_TRACE_MAX_TURNS", "12")
    monkeypatch.setenv("VEXPROOF_TRACE_MAX_INPUT_TOKENS", "150000")
    monkeypatch.setenv("VEXPROOF_TRACE_MAX_SECONDS", "300")
    monkeypatch.setenv("VEXPROOF_TRACE_INVESTIGATE", "true")


@pytest.fixture(autouse=True)
def _no_real_approvals(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Never read or write the developer's own approvals."""
    monkeypatch.setenv("VEXPROOF_STATE_DIR", str(tmp_path / "state"))


@pytest.fixture(autouse=True)
def _fresh_logging_state() -> Iterator[None]:
    """Logging and retry hooks are process-wide; reset them so no test leaks into the next."""
    structlog.reset_defaults()
    yield
    structlog.reset_defaults()
    set_on_retry_hooks(None)
