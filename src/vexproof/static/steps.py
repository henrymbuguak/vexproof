"""A step a library takes on its own, named by a rule: the call goes through a variable the
index cannot type (a registry, a field's file, a validator list), so the rule says where it
lands and when it holds."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LibraryStep:
    caller: str  # a library function
    line: int
    callee: str
    rule: str
    note: str
    caller_self: frozenset[str] | None = None  # the step holds only when `self` is one of these
    callee_self: frozenset[str] | None = None  # what `self` is in the callee
    receiver: str = ""  # when the rule knows the call's receiver: what it is (exclusive)
    # the path search takes the step as certain; False when it usually depends on `self`, so
    # the search prefers other routes and never builds a "certain only" path through it
    search_certain: bool = True
    # `self` in the callee is one of callee_self, and the input picks which: Image.open builds
    # whichever registered plugin class matches the upload, so a step that needs one is certain
    self_picked: bool = False
