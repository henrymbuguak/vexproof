"""Versioned prompt templates. A prompt never changes in place: edits get a new version file.

A template may hold `{frameworks}`: the notes in `frameworks/<name>.md` for the frameworks the
project uses go there (design: "framework knowledge is data"). A version names the composition
it was recorded with (`DEFAULT_FRAMEWORKS`), so that composition keeps the version's name and its
recordings; any other gets the frameworks in its version, `trace_path.v6+none` with no notes.
"""

from __future__ import annotations

from collections.abc import Iterable
from importlib.resources import files

FRAMEWORKS = ("django",)  # frameworks with a notes file
DEFAULT_FRAMEWORKS: dict[str, tuple[str, ...]] = {"trace_path.v6": ("django",)}
_SLOT = "{frameworks}"


def load_prompt(name: str) -> str:
    """Load e.g. `symbol_pick.v1` from `symbol_pick.v1.md` next to this module."""
    return files(__package__).joinpath(f"{name}.md").read_text(encoding="utf-8")


def framework_note(framework: str) -> str:
    return (
        files(__package__)
        .joinpath("frameworks", f"{framework}.md")
        .read_text(encoding="utf-8")
        .rstrip("\n")
    )


def compose_prompt(name: str, frameworks: Iterable[str]) -> tuple[str, str]:
    """(prompt version, system text) for a project that uses `frameworks`."""
    template = load_prompt(name)
    if _SLOT not in template:
        return name, template
    used = tuple(f for f in FRAMEWORKS if f in set(frameworks))
    if used:
        text = template.replace(_SLOT, "\n\n".join(framework_note(f) for f in used))
    else:
        text = template.replace(f"{_SLOT}\n\n", "")
    if used == DEFAULT_FRAMEWORKS.get(name):
        return name, text
    return f"{name}+{'+'.join(used) or 'none'}", text
