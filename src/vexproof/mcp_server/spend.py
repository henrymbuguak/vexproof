"""A ceiling on the model tokens a client can spend through one server process.

A scan uses a model only when the call asks for it, and an investigation always does. The ceiling
covers them all together, so asking many times spends no more than asking once.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from vexproof.errors import VexproofError

_LIVE = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")


class Hold:
    """What one run may spend."""

    def __init__(self, tokens: int) -> None:
        self.tokens = tokens
        self.unused = 0

    def settle(self, usage: Mapping[str, Any] | None) -> None:
        """Say what was used (None: no live call), so the rest is free again."""
        used = sum(int((usage or {}).get(key) or 0) for key in _LIVE)
        self.unused = max(self.tokens - used, 0)


class SpendLimit:
    def __init__(self, max_tokens: int) -> None:
        self._max = max_tokens
        self._left = max_tokens
        self._held = False
        self._lock = threading.Lock()

    @property
    def used_up(self) -> bool:
        """False while a run holds the rest: what it does not use will be free again."""
        with self._lock:
            return self._left <= 0 and not self._held

    @contextmanager
    def hold(self) -> Iterator[Hold]:
        """Everything that is left, for one run. A run that dies without settling counts as
        having spent it all, so it cannot be repeated for free."""
        with self._lock:
            if self._left <= 0:
                raise VexproofError(self.reached())
            held, self._left, self._held = Hold(self._left), 0, True
        try:
            yield held
        finally:
            with self._lock:
                self._left, self._held = held.unused, False

    def reached(self) -> str:
        return (
            f"this server's limit of {self._max:,} model tokens is used up "
            "(VEXPROOF_MCP_MAX_TOKENS). Continue without the model, or ask the user to raise it"
        )
