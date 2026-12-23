from __future__ import annotations

from pathlib import Path

from tests.codebase import LIBRARY, build
from tests.llm_fakes import scripted_stack
from tests.unit.test_trace import _act, _said
from vexproof.evidence.paths import Step, VerifiedPath, registry_edges, route_notes, verify_path
from vexproof.evidence.trace import Tracer
from vexproof.static.guards import guarded_calls

PDF = """\
class PdfParser:
    def __init__(self, f=None):
        self.buf = f
        if self.buf:
            self.read_pdf_info()

    def read_pdf_info(self):
        return self.buf

    def next_object_id(self):
        return 1
"""
PROJECT = {
    "shop/__init__.py": "",
    "shop/pdf.py": """\
from PIL.PdfParser import PdfParser


def write(fp):
    pdf = PdfParser(f=fp)
    return pdf.next_object_id()
""",
}
INIT = "PIL.PdfParser.PdfParser.__init__"
READ = "PIL.PdfParser.PdfParser.read_pdf_info"


def test_a_guarded_call_is_a_possible_hop_with_its_condition(tmp_path: Path) -> None:
    index = build(tmp_path, library={**LIBRARY, "PIL/PdfParser.py": PDF}, project=PROJECT)[1]
    assert set(guarded_calls(index)) == {(INIT, 5, READ)}
    registry_edges(index)
    path = verify_path([Step("shop.pdf.write", 5), Step(INIT, 5), Step(READ, 8)], READ, index)
    assert isinstance(path, VerifiedPath), path
    assert [h.certain for h in path.hops] == [True, True, False]
    assert any("append" in note for note in route_notes(path, index))
    target = index.scope(READ)
    assert target is not None
    assert index.shortest_path(target, certain_only=True) is None


def test_the_reviewer_sees_the_condition_on_the_guarded_hop(tmp_path: Path) -> None:
    index = build(tmp_path, library={**LIBRARY, "PIL/PdfParser.py": PDF}, project=PROJECT)[1]
    stack, live = scripted_stack([_act("give_up", reason="the file is empty")], tmp_path)
    Tracer(index, registry_edges(index), stack.caller).trace(READ)
    shown = _said(live.requests[0])
    assert f"^ the uncertain call is line 5 of {INIT}: self.read_pdf_info()" in shown
    assert "it runs only on a condition: `if buf: self.read_pdf_info()`" in shown


def test_a_call_in_one_branch_is_guarded_by_its_line(tmp_path: Path) -> None:
    plugin = """\
from PIL import PdfParser


def _save(im, fp, append=False):
    if append:
        pdf = PdfParser.PdfParser(f=fp, mode="r+b")
    else:
        pdf = PdfParser.PdfParser(f=fp, mode="w+b")
    return pdf
"""
    library = {**LIBRARY, "PIL/PdfParser.py": PDF, "PIL/PdfImagePlugin.py": plugin}
    project = {"shop/__init__.py": "", "shop/pdf.py": "import PIL.PdfImagePlugin\n"}
    index = build(tmp_path, library=library, project=project)[1]
    assert set(guarded_calls(index)) == {(INIT, 5, READ), ("PIL.PdfImagePlugin._save", 6, INIT)}
