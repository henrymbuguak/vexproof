# Phase 2: guarded hops, framework notes and version drift, tuning set (23 December 2026)

A tuning run on the six tuning projects after the last three Phase 2 changes:

- #96: a guarded hop's condition, and the uncertain call's line and code, now appear on the hop
  in the path review, and the PDF save's append branch (`mode="r+b"`) is guarded. In the
  previous run (`phase2-pillow-thumbnail-rules.md`) the reviewer accepted three djangogirls
  PDF-parsing paths through `PdfParser.__init__` → `read_pdf_info`, naming the wrong hop as the
  uncertain one.
- #98: the Django notes move out of `trace_path.v6` into `prompts/frameworks/django.md`. A
  Django project gets exactly the text v6 was recorded with, so no recording changed.
- #99: version-drift mapping (`static/drift.py`). A function the fix changed but the installed
  version lacks is mapped onto the installed function of the same module whose body is similar
  above 0.6 and better than any other by 0.15. No model is asked, and a mapped function never
  decides a clear.

`develop` after #99, trace_path.v6, the same snapshot, models and setup as the earlier runs.
`cache` mode: only requests with no recording went live: the 16 PDF-parsing reviews #96
changed, and the 7 symbol picks #99 changed, with the path reviews that followed from them.

## Result

All six projects, against the previous run (#93 to #95, 23 December):

| | before | after |
|---|---|---|
| clears / groups, contradicted | 35 / 23, 0 | 35 / 23, 0 |
| reachable verdicts labelled reachable | 138 | 138 |
| false alarms | 50 | 47 (3 gone, 0 new) |
| open alerts labelled reachable | 102 | 102 |
| picked misses | 28 | 28 |
| live model calls | 106 | 71 |
| cost | $0.60 | $0.29 |

## Guarded hops (#96)

The reviewer rejected all 16 PDF-parsing paths, on four projects. The three djangogirls false
alarms of the previous run (GHSA-mrfp, GHSA-p4wg, GHSA-r73j) are gone. The fourth new false
alarm of that run, GHSA-9v9v (`WmfHandler.load`, Windows builds of Pillow only), stays; the
reviewer accepted it knowing the platform condition.

## Version drift (#99)

Seven functions were mapped, each a rename between the installed version and the fix:

| projects | advisory | pre-fix function → installed function | picked |
|---|---|---|---|
| babybuddy, djangogirls, healthchecks, netbox | urllib3 GHSA-2xpw | `BaseHTTPResponse._decode` → `HTTPResponse._decode` | babybuddy, djangogirls |
| djangogirls | pyasn1 GHSA-8ppf | `ObjectIdentifierPayloadDecoder.valueDecoder` → `ObjectIdentifierDecoder.valueDecoder` | yes |
| djangogirls | pyasn1 GHSA-fm9c | `ConstructedPayloadDecoderBase._decodeComponentsSchemaless` → `UniversalConstructedTypeDecoder._decodeComponents` | yes |
| djangogirls | pyasn1 GHSA-mm57 | `RealPayloadDecoder.valueDecoder` → `RealDecoder.valueDecoder` | yes |

The symbol pick chose the mapped function in five of the seven. No verdict changed: urllib3
GHSA-2xpw stays reachable where it was, and the pyasn1 targets found no path. As expected, no
open labelled-reachable alert on the tuning set was missing for want of a mapping (35 have a
non-Python fix, 21 no fix commit, 12 change module-level code only). 208 unclear matches were
left unmapped, with notes.

## Acceptance

Unchanged from the previous run and met: no labelled-reachable advisory unraised, no clear
contradicted, every chain written by the verifier, and 28 picked misses, half of the 56 of 18
December. Every item of the Phase 2 checklist is done.

## Cost

Taken from each scan's usage block, which counts prompt-cache tokens.

| project | live calls | cost |
|---|---|---|
| djangogirls | 36 | $0.123 |
| justdjango | 12 | $0.061 |
| babybuddy | 9 | $0.047 |
| netbox | 8 | $0.031 |
| healthchecks | 6 | $0.028 |
| shop | 0 | $0.000 |
| total | 71 | $0.29 |
