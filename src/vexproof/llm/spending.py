"""A cap in dollars on what live model calls may cost, across scans and restarts.

The token budget (`budget.py`) limits one scan. An evaluation is many scans, may crash and be
started again, and must not cost more than was agreed, so each paid call is written to a file the
moment its answer arrives and the file is read back at the start. Calls already on their way when
the cap is reached still finish: the total can pass it by the cost of those few.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

from vexproof.llm.types import BudgetExceededError


class Spending:
    def __init__(self, path: Path, max_usd: float) -> None:
        self._path = path
        self.max_usd = max_usd
        self.refused = False  # a call was not made, so a scan that ran under this is incomplete
        self._lock = threading.Lock()
        lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
        self._spent = sum(float(json.loads(line)["usd"]) for line in lines if line.strip())

    @property
    def spent_usd(self) -> float:
        return self._spent

    def check(self) -> None:
        """Before a call: raise once the cap is reached."""
        with self._lock:
            if self.refused or self._spent >= self.max_usd:
                self.refused = True
                raise BudgetExceededError(f"spending cap of ${self.max_usd:.2f} reached")

    def unpriced(self, model: str) -> BudgetExceededError:
        """An answer whose cost is unknown: a cap that cannot be kept allows nothing more."""
        self.refused = True
        return BudgetExceededError(
            f"{model} has no known price, so the spending cap cannot be kept"
            " (set VEXPROOF_PRICE_INPUT_PER_M and VEXPROOF_PRICE_OUTPUT_PER_M)"
        )

    def add(self, usd: float, *, purpose: str, model: str) -> None:
        with self._lock:
            self._spent += usd
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as log:
                log.write(json.dumps({"usd": usd, "purpose": purpose, "model": model}) + "\n")
