# Phase 2: Pillow decoders and easy-thumbnails, tuning set (23 December 2026)

A tuning run on the six tuning projects after three PRs aimed at the Pillow picked misses, the
largest group left after `phase2-file-save-setter-rules.md`:

- #93, `pillow_decoder_registry`: `ImageFile.load` decodes each tile with the class a plugin
  registered with `register_decoder`. The step from `load`'s `decoder.decode(...)` to that
  decoder's `decode` holds only when `self` is an image class of the same plugin that names the
  decoder (`MspImageFile` for "MSP"); `self` unknown leaves it possible, another image class
  rejects it. The path search weighs such a step as possible: taken as certain, it drew
  unrelated targets onto GIF-to-MSP candidates in the $0 replay before merge.
- #94, `easy_thumbnails_pipeline`: `get_thumbnailer(model.photo)["alias"]` opens, loads and
  saves the source with Pillow. The rule adds the four steps where a value hides the callee:
  the subscript on `get_thumbnailer(...)`, the source generators named in settings, the `load`
  of whatever `Image.open` returned (each registered class), and the `save` of the processed
  image. The same PR adds guarded library calls (`static/guards.py`): `PdfParser.__init__`
  parses an existing PDF only `if buf:`, so that hop is possible, with the condition as a note.
  Without it, the $0 replay before merge had four certain false alarms.
- #95: a rule step can say that the input picks which class `self` is (`self_picked`):
  `Image.open` builds the class that matches the upload, so a decoder step that needs one of
  them is certain on the thumbnail route. `find_path` now also tries the routes that settle
  `self` when a verified path is possible only for want of it.

`develop` after #95, trace_path.v6, the same snapshot, models and setup as the earlier runs.
`cache` mode: every answer already recorded was replayed, and only the 28 path reviews the
three PRs changed went live.

## Result

All six projects, against the previous run (#90 and #91, 23 December):

| | before | after |
|---|---|---|
| clears / groups, contradicted | 35 / 23, 0 | 35 / 23, 0 |
| reachable verdicts labelled reachable | 130 | 138 (8 gained, 0 lost) |
| false alarms | 46 | 50 (4 new, 0 gone) |
| open alerts labelled reachable | 110 | 102 |
| picked misses | 36 | 28 |
| live model calls | 92 path-review turns | 106 path-review turns |
| cost | $0.57 | $0.60 |

Every change is on djangogirls. False alarms per project: shop 2, justdjango 9, healthchecks
6, babybuddy 10, netbox 13 (all unchanged); djangogirls 6 to 10.

## Gained

All eight on djangogirls, from `Coach.photo_url` (`get_thumbnailer(self.photo)['coach']`)
through easy-thumbnails, every hop certain. djangogirls sets `THUMBNAIL_PRESERVE_EXTENSIONS =
True`, so a thumbnail is saved in its source's format.

| rule | finding | how |
|---|---|---|
| #94, #95, #93 | GHSA-gg2r (`MspDecoder.decode`) | `pil_image` loads the MSP image the upload makes; `load` decodes with the MSP decoder |
| #94, #95, #93 | GHSA-f4w8, GHSA-hjfx (`BLP1Decoder._decode_jpeg_stream`) | the same, for BLP |
| #94 | GHSA-vx6w, GHSA-w889 (`EpsImagePlugin.Ghostscript`) | `pil_image` → `EpsImageFile.load` |
| #94 | GHSA-fj7v (`TgaImagePlugin._save`) | `save_image` → `Image.save` → the TGA save handler |
| #94 | GHSA-xvh5 (`TiffImagePlugin._save`) | the same, TIFF |
| #94 | GHSA-jg86 (`PdfParser.next_object_id`) | the same, PDF, on the write path |

## New false alarms

All four on djangogirls, each on a path with one hop the reviewer judged plausible:

- GHSA-mrfp, GHSA-p4wg (`PdfParser.linearize_page_tree`) and GHSA-r73j
  (`PdfParser.read_prev_trailer`): the path saves the thumbnail as a PDF, and the guarded hop
  `PdfParser.__init__` → `read_pdf_info` parses it. The reviewer named the wrong hop as the
  uncertain one ("the only POSSIBLE hop is read_pdf_info -> self.linearize_page_tree") and
  wrote that it "did not check the guard in PdfParser.__init__". The path view puts each hop's
  outgoing call on its row, so the code beside a POSSIBLE row is the next call, not the
  uncertain one, and the guard's condition was only one of the route notes. The path also
  went through the append branch of the PDF save (`mode="r+b"`), which runs only with
  `append=True`.
- GHSA-9v9v (`WmfHandler.load`): `pil_image` loads a WMF image through `StubImageFile.load`.
  The reviewer noted that `WmfHandler` exists only where Pillow's native `drawwmf` does, which
  is normally a Windows build, and accepted it as platform-dependent.

#96 shows a guarded hop's condition, and the calling line's code, on the hop itself, and
guards the append branch of the PDF save. Only requests whose path has a guarded hop change:
its $0 replay leaves every other recording valid, and exactly 16 PDF-parsing reviews on
babybuddy, djangogirls, justdjango and netbox would go live.

## Acceptance

The picked misses fell from 36 to 28: half of the 56 picked misses of 18 December, which meets
the target. The other three criteria hold: every labelled-reachable advisory is raised, no
clear is contradicted (35 in 23 groups), and every chain is written by the verifier.

The remaining picked misses: Django template filters (dictsort, intcomma,
truncatechars_html) 7, Django form, file and validator internals 8, jinja2 filters and
compiler on netbox 4, Pillow on babybuddy (template thumbnails only) 4, gunicorn 2, requests
1, sqlparse 1, and one ICNS target on djangogirls.

## Cost

Taken from each scan's usage block, which counts prompt-cache tokens.

| project | live calls | cost |
|---|---|---|
| justdjango | 46 | $0.255 |
| babybuddy | 24 | $0.132 |
| djangogirls | 11 | $0.091 |
| netbox | 21 | $0.088 |
| shop | 4 | $0.033 |
| healthchecks | 0 | $0.000 |
| total | 106 | $0.60 |
