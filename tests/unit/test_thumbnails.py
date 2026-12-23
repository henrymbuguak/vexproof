from __future__ import annotations

from pathlib import Path

from tests.codebase import LIBRARY, build
from tests.unit.test_pillow_decoders import DECODERS
from vexproof.evidence.paths import Step, VerifiedPath, find_path, registry_edges, verify_path
from vexproof.static.codeindex import CodeIndex
from vexproof.static.thumbnails import RULE, thumbnail_steps

# easy-thumbnails' shape, cut down: the files, engine, generator and the default setting
THUMBNAILS = {
    "easy_thumbnails/__init__.py": "",
    "easy_thumbnails/conf.py": """\
class Settings:
    THUMBNAIL_SOURCE_GENERATORS = (
        'easy_thumbnails.source_generators.pil_image',
    )
""",
    "easy_thumbnails/source_generators.py": """\
from PIL import Image


def pil_image(source, **options):
    image = Image.open(source)
    image.load()
    return image
""",
    "easy_thumbnails/engine.py": """\
from easy_thumbnails import conf


def generate_source_image(source_file, options, generators=None):
    for generator in generators:
        image = generator(source_file, **options)
        if image:
            return image


def save_image(image, destination=None):
    image.save(destination, format="ICO")
    return destination
""",
    "easy_thumbnails/files.py": """\
from easy_thumbnails import engine


class Thumbnailer:
    def __getitem__(self, alias):
        return self.get_thumbnail(alias)

    def get_thumbnail(self, options):
        return self.generate_thumbnail(options)

    def generate_thumbnail(self, options):
        image = engine.generate_source_image(self, options)
        return engine.save_image(image)


class ThumbnailerFieldFile(Thumbnailer):
    pass


def get_thumbnailer(obj):
    return ThumbnailerFieldFile()
""",
}
PROJECT = {
    "shop/__init__.py": "",
    "shop/models.py": """\
from easy_thumbnails.files import get_thumbnailer


class Coach:
    def photo_url(self):
        return get_thumbnailer(self.photo)['coach']
""",
}
GETITEM = "easy_thumbnails.files.Thumbnailer.__getitem__"
GENERATOR = "easy_thumbnails.source_generators.pil_image"
LOAD = "PIL.IcoPlugin.IcoImageFile.load"
SAVE = "PIL.Image.Image.save"


def _index(tmp_path: Path) -> CodeIndex:
    return build(tmp_path, library={**LIBRARY, **THUMBNAILS}, project=PROJECT)[1]


def test_the_steps_easy_thumbnails_takes_with_a_value(tmp_path: Path) -> None:
    index = _index(tmp_path)
    found = {(s.caller, s.line, s.callee) for s in thumbnail_steps(index)}
    assert found == {
        ("shop.models.Coach.photo_url", 6, GETITEM),
        ("easy_thumbnails.engine.generate_source_image", 6, GENERATOR),
        (GENERATOR, 6, LOAD),  # the one registered plugin class, through its own load
        ("easy_thumbnails.engine.save_image", 12, SAVE),
    }


def test_a_thumbnail_reaches_the_plugins_load_and_save_with_every_hop_certain(
    tmp_path: Path,
) -> None:
    index = _index(tmp_path)
    edges = registry_edges(index)
    assert RULE in {how for _, _, how in edges[GETITEM]}
    files = "easy_thumbnails.files.Thumbnailer"
    head = [
        Step("shop.models.Coach.photo_url", 6),
        Step(GETITEM, 6),
        Step(f"{files}.get_thumbnail", 9),
        Step(f"{files}.generate_thumbnail", 12),
    ]
    loaded = verify_path(
        [
            *head,
            Step("easy_thumbnails.engine.generate_source_image", 6),
            Step(GENERATOR, 6),
            Step(LOAD, 25),
        ],
        LOAD,
        index,
    )
    assert isinstance(loaded, VerifiedPath), loaded
    assert all(h.certain for h in loaded.hops)
    head[-1] = Step(f"{files}.generate_thumbnail", 13)
    saved = verify_path(
        [*head, Step("easy_thumbnails.engine.save_image", 12), Step(SAVE, 59)], SAVE, index
    )
    assert isinstance(saved, VerifiedPath), saved
    assert all(h.certain for h in saved.hops)


def test_no_steps_without_easy_thumbnails(tmp_path: Path) -> None:
    assert thumbnail_steps(build(tmp_path)[1]) == []


def test_a_thumbnail_picks_the_image_class_so_its_decoder_step_is_certain(
    tmp_path: Path,
) -> None:
    image_py = LIBRARY["PIL/Image.py"] + (
        "\n\nDECODERS = {}\n\n\ndef register_decoder(name, decoder):\n"
        "    DECODERS[name] = decoder\n\n\ndef _getdecoder(name):\n    return DECODERS[name]()\n"
    )
    msp = DECODERS["PIL/MspImagePlugin.py"] + 'Image.register_open("MSP", MspImageFile)\n'
    library = {
        **LIBRARY,
        **DECODERS,
        **THUMBNAILS,
        "PIL/__init__.py": '_plugins = ["IcoPlugin", "MspImagePlugin"]\n',
        "PIL/Image.py": image_py,
        "PIL/MspImagePlugin.py": msp,
    }
    index = build(tmp_path, library=library, project=PROJECT)[1]
    edges = registry_edges(index)
    target = index.scope("PIL.MspImagePlugin.MspDecoder.decode")
    assert target is not None
    found = find_path(target, index, edges)
    assert found.path is not None, found.rejected
    assert [h.symbol for h in found.path.hops][-3:] == [
        GENERATOR,
        "PIL.ImageFile.ImageFile.load",
        "PIL.MspImagePlugin.MspDecoder.decode",
    ]
    assert all(h.certain for h in found.path.hops)  # the upload can be an MSP image
