from __future__ import annotations

from pathlib import Path

from tests.codebase import LIBRARY, build
from vexproof.evidence.paths import Step, VerifiedPath, registry_edges, verify_path
from vexproof.static.pillow_decoders import RULE, decoder_steps

DECODERS = {
    "PIL/ImageFile.py": """\
from PIL import Image


class ImageFile:
    def __init__(self, fp):
        self.fp = fp
        self._open()

    def load(self):
        for name in self.tile:
            decoder = Image._getdecoder(name)
            decoder.decode(b"")


class PyDecoder:
    def decode(self, buffer):
        raise NotImplementedError
""",
    "PIL/MspImagePlugin.py": """\
from PIL import Image, ImageFile


class MspImageFile(ImageFile.ImageFile):
    def _open(self):
        self.tile = ["MSP"]


class MspDecoder(ImageFile.PyDecoder):
    def decode(self, buffer):
        return self._read(buffer)

    def _read(self, buffer):
        return buffer


Image.register_decoder("MSP", MspDecoder)
""",
    "PIL/GifImagePlugin.py": """\
from PIL import ImageFile


class GifImageFile(ImageFile.ImageFile):
    def _open(self):
        self.tile = ["gif"]
""",
}
PROJECT_PY = """\
from PIL.GifImagePlugin import GifImageFile
from PIL.MspImagePlugin import MspImageFile


def msp(fp):
    image = MspImageFile(fp)
    image.load()


def gif(fp):
    image = GifImageFile(fp)
    image.load()


def anything(image):
    image.load()
"""
LOAD = "PIL.ImageFile.ImageFile.load"
DECODE = "PIL.MspImagePlugin.MspDecoder.decode"


def _index(tmp_path: Path):  # type: ignore[no-untyped-def]
    image_py = LIBRARY["PIL/Image.py"] + (
        "\n\nDECODERS = {}\n\n\ndef register_decoder(name, decoder):\n"
        "    DECODERS[name] = decoder\n\n\ndef _getdecoder(name):\n    return DECODERS[name]()\n"
    )
    library = {**LIBRARY, **DECODERS, "PIL/Image.py": image_py}
    project = {"shop/__init__.py": "", "shop/images.py": PROJECT_PY}
    return build(tmp_path, library=library, project=project)[1]


def test_a_registered_decoder_runs_only_for_the_images_that_name_it(tmp_path: Path) -> None:
    index = _index(tmp_path)
    (step,) = decoder_steps(index)
    assert (step.caller, step.line, step.callee, step.rule) == (LOAD, 12, DECODE, RULE)
    assert step.caller_self == frozenset({"PIL.MspImagePlugin.MspImageFile"})
    registry_edges(index)

    def through(caller: str, line: int) -> VerifiedPath | object:
        steps = [Step(caller, line), Step(LOAD, 12), Step(DECODE, 10)]
        return verify_path(steps, DECODE, index)

    msp = through("shop.images.msp", 7)
    assert isinstance(msp, VerifiedPath), msp
    assert [h.certain for h in msp.hops] == [True, True, True]
    gif = through("shop.images.gif", 12)
    assert not isinstance(gif, VerifiedPath)  # a GIF decodes with its own decoder
    unknown = through("shop.images.anything", 16)
    assert isinstance(unknown, VerifiedPath), unknown
    assert [h.certain for h in unknown.hops] == [True, False, False]  # image.load(): unknown


def test_the_decoder_step_is_in_the_path_search(tmp_path: Path) -> None:
    index = _index(tmp_path)
    edges = registry_edges(index)
    assert (LOAD, 12, RULE) in {(s.qualname, line, how) for s, line, how in edges[DECODE]}


def test_the_search_weighs_the_decoder_step_as_possible(tmp_path: Path) -> None:
    index = _index(tmp_path)
    edges = registry_edges(index)
    target = index.scope(DECODE)
    assert target is not None
    assert index.shortest_path(target, certain_only=True, extra_callers=edges) is None
    found = index.shortest_path(target, extra_callers=edges)
    assert found is not None
    assert (found[-2][0].qualname, found[-2][2]) == (LOAD, RULE)
