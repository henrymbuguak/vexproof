from __future__ import annotations

import hashlib

from vexproof.evidence.trace import PROMPT_VERSION
from vexproof.prompts import compose_prompt, framework_note, load_prompt

# sha256 of trace_path.v6.md before its Django notes moved to frameworks/django.md: every
# recording of v6 was made with this text, so a Django project must still get it
V6_WITH_DJANGO = "cafbe72ac5a0262b482834a0968875a33bcbfd342d9efffb116bcc530091bc78"


def test_a_django_project_gets_the_prompt_v6_was_recorded_with() -> None:
    version, text = compose_prompt(PROMPT_VERSION, ["django"])
    assert version == "trace_path.v6"
    assert hashlib.sha256(text.encode()).hexdigest() == V6_WITH_DJANGO


def test_a_project_without_django_gets_no_django_notes_and_its_own_version() -> None:
    version, text = compose_prompt(PROMPT_VERSION, ["flask"])  # no notes file for flask yet
    assert version == "trace_path.v6+none"
    assert "Django" not in text
    assert "{frameworks}" not in text
    assert "\n\n\n" not in text  # the slot's blank line goes with it


def test_the_notes_live_in_a_framework_file() -> None:
    assert framework_note("django").startswith("Useful facts: Django validates uploaded images")
    assert "Useful facts" not in load_prompt(PROMPT_VERSION)


def test_a_template_without_the_slot_is_unchanged() -> None:
    assert compose_prompt("symbol_pick.v1", ["django"]) == (
        "symbol_pick.v1",
        load_prompt("symbol_pick.v1"),
    )
