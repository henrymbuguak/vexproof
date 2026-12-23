# Phase 2: file saves and property setters, tuning set (23 December 2026)

A tuning run on the six tuning projects after two more rules aimed at the picked misses, the
second with a fix to #86:

- #90, `django_file_save`: a project model with a `models.FileField(...)` or
  `models.ImageField(...)` attribute is saved from the admin (registered, admin mounted) or
  from a project ModelForm (`BaseModelForm.save`'s `self.instance.save()`, only when `self` is
  that form). From there `_save_table`'s `f.pre_save` (only when `self` is such a model), the
  field's file (`attr_class`) and its storage lead to `Storage.save`. Where the rule knows the
  receiver (`file.save`, `self.storage.save`), no name-only match leaves that line.
- #91, property setters: the index records attribute assignments, and `self.name = name`
  runs `UploadedFile._set_name` when the class of `self` has that property. The same PR pins
  `self` in the server entry route to the handler `get_wsgi_application()` builds: without it,
  `WSGIHandler.__call__`'s `self.get_response` counted `django.test`'s `FSFilesHandler` as a
  certain next step, which gave two certain false alarms in the $0 replay before merge.

`develop` at `64509be`, trace_path.v6, the same snapshot, models and setup as the earlier
runs. As in the previous run (`phase2-request-validator-rules.md`), `cache` mode: every answer
already recorded was replayed, and only the 31 path reviews the two PRs changed went live.

## Result

All six projects, against the previous run (#86 to #88, 23 December):

| | before | after |
|---|---|---|
| clears / groups, contradicted | 35 / 23, 0 | 35 / 23, 0 |
| reachable verdicts labelled reachable | 127 | 130 (4 gained, 1 lost) |
| false alarms | 45 | 46 (1 new, 0 gone) |
| open alerts labelled reachable | 113 | 110 |
| picked misses | 39 | 36 |
| live model calls | 125 path-review turns | 92 path-review turns |
| cost | $0.74 | $0.57 |

Per project, confirmed reachable / false alarms: shop 15/2 = 15/2; justdjango 20/9 to 23/9;
healthchecks 15/6 = 15/6; babybuddy 24/9 to 23/10; djangogirls 20/6 = 20/6; netbox 22/13 =
22/13.

## Gained

| rule | finding | how |
|---|---|---|
| #90 | justdjango GHSA-jrh2 (`Storage.save`) | all hops certain: the admin saves `Item`, which has an `ImageField` |
| #90 | justdjango GHSA-m6gj (`FileSystemStorage._save`) | all hops certain, the same route one step further |
| #91 | justdjango GHSA-rxjp (`UploadedFile._set_name`) | model-reviewed hops: the admin's changelist reads `request.FILES`, the upload handler builds the file, and `File.__init__`'s `self.name = name` runs the setter |
| #91 | netbox GHSA-8x94 (`FileResponse.set_headers`) | all hops certain: netbox's URL config mounts `django.views.static.serve`, which builds a `FileResponse`; setting `streaming_content` runs `FileResponse._set_streaming_content` |

## Lost and new false alarm

- babybuddy GHSA-r3xc (`FileInput.value_from_datadict`): the path review stopped at its
  12-turn budget on a new candidate. This is a model judgment; no rule rejected it.
- babybuddy GHSA-pq67 (urllib3 `PoolManager.__init__`), labelled not reachable: #90 makes
  `Storage.save` reachable from `Child.save`. From there the reviewer accepted a long chain
  through the S3 storage backend (`S3Boto3Storage.exists` → `connection` → boto3 and botocore
  sessions → `URLLib3Session`). A candidate follow-up: treat a storage backend as reachable
  only when the project's settings name it.

The handler fix in #91 did not change a verdict of the previous run. There, only justdjango
GHSA-6cw3 went through a handler subclass (`StaticFilesHandler`), on reviewed hops. It stays
reachable without that step.

## Acceptance

The picked misses fell from 39 to 36. The target is half of the 56 picked misses of 18 December
(28 or fewer), so 8 more need to move. `phase2-request-validator-rules.md` said "half of 48", corrected
is corrected here. The largest remaining group is the Pillow plugins (13).

## Cost

Taken from each scan's usage block, which counts prompt-cache tokens.

| project | live calls | cost |
|---|---|---|
| babybuddy | 44 | $0.264 |
| netbox | 14 | $0.102 |
| djangogirls | 6 | $0.071 |
| shop | 11 | $0.056 |
| justdjango | 6 | $0.039 |
| healthchecks | 11 | $0.036 |
| total | 92 | $0.57 |
