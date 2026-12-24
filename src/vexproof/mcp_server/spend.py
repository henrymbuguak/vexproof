"""A ceiling on the model tokens a client can spend through one server process.

A scan uses a model only when the call asks for it. The ceiling covers every such scan together,
so asking many times spends no more than asking once.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from typing import Any

from vexproof.errors import VexproofError

_LIVE = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")


class SpendLimit:
    def __init__(self, max_tokens: int) -> None:
        self._max = max_tokens
        self._left = max_tokens
        self._lock = threading.Lock()

    @property
    def left(self) -> int:
        with self._lock:
            return self._left

    def take(self) -> int:
        """Everything that is left, for one scan. It counts as spent until `give_back`, so a
        scan that dies without reporting its usage cannot be repeated for free."""
        with self._lock:
            taken, self._left = self._left, 0
        if taken <= 0:
            raise VexproofError(self.reached())
        return taken

    def give_back(self, taken: int, usage: Mapping[str, Any] | None) -> None:
        used = sum(int((usage or {}).get(key) or 0) for key in _LIVE)
        with self._lock:
            self._left += max(taken - used, 0)

    def reached(self) -> str:
        return (
            f"this server's limit of {self._max:,} model tokens is used up "
            "(VEXPROOF_MCP_MAX_TOKENS). Scan without the model, or ask the user to raise it"
        )
