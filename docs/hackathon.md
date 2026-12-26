# The hackathon version, `v0.1.0`

This is how vexproof stood at the end of the hackathon, with Muse Spark as its model. These sections
were part of the README until 26 December 2026. For today's version, start at the
[README](../README.md); for today's figures, see [benchmark.md](benchmark.md).

> **Built during the Meta Global AI Developer Hackathon, October 26 – November 4, 2026.**
> Track: Indie Developer · Problem statement: Push the Frontier, with Muse Spark applied to
> vulnerability triage, a hard problem in software. The first commit dates from October 27, 2026, and the commit history
> records every step from there. Muse Spark, Meta's model, does the reading that static analysis
> cannot: it identifies the vulnerable function in each fix commit and judges call-path steps
> that the code alone cannot settle.

To get exactly this version:

```bash
git clone --branch v0.1.0 https://github.com/henrymbuguak/vexproof.git
```

**[▶ Watch the 3-minute demo video](https://www.youtube.com/watch?v=degGH4wwkEk)** ·
**[Read the case study](https://hlab.tech/posts/how-i-built-vexproof-python-vulnerability-reachability/)**

## Results

I checked vexproof against reality. I ran each test project under a scripted workload
(browsing, cart, checkout, admin login, and image uploads) and recorded every module that loaded
and every function that ran. Then I compared the scan with that record.

| Measure | Django shop | [justdjango/django-ecommerce](https://github.com/justdjango/django-ecommerce) | Together |
| --- | --- | --- | --- |
| Alerts from version matching | 94 | 137 | 231 |
| Cleared with evidence | 14 | 16 | 30 |
| Reachable, with a verified call path | 14 | 15 | 29 |
| **Clears contradicted by the running project** | **0 of 14** | **0 of 16** | **0 of 30** |
| **Loaded modules missing from the analysis** | **0 of 470** | **0 of 776** | **0 of 1,246** |
| Reachable paths whose vulnerable function ran | 13 of 14 | 12 of 15 | 25 of 29 |
| Muse Spark picks matching hand-checked answers | 13 of 13 | 9 of 9 | 22 of 22 |
| Estimated model cost of a scan without recorded answers | $0.95 | $3.61 | |

The cost row is an estimate, not a bill. vexproof counts every input and output token the scan
sends to Muse Spark, including answers replayed from its recordings, and prices them at
$1.25 per million input tokens and $4.25 per million output tokens. Those are rates I set in
`VEXPROOF_PRICE_INPUT_PER_M` and `VEXPROOF_PRICE_OUTPUT_PER_M` to approximate a per-token API.
My runs went through Ollama's cloud service, which does not bill per token, so the row shows
what the same tokens would cost on an API at those rates. The shop scan used about 228,000 input
and 156,000 output tokens; multiply by your provider's prices for your own estimate.

Full reports: [eval/results/shop-1aa90f6.md](../eval/results/shop-1aa90f6.md) and
[eval/results/justdjango-260952e.md](../eval/results/justdjango-260952e.md). The Django shop is
[henrymbuguak/Shopping-Cart-Using-Django-2.0-and-Python-3.6](https://github.com/henrymbuguak/Shopping-Cart-Using-Django-2.0-and-Python-3.6)
at commit `1aa90f6`.

### One alert, explained

GHSA-95q3-8gr9-gm8w is a denial-of-service bug in Pillow's ICO decoder. The fix commit changes
two functions. Muse Spark picked `IcoFile.frame` and quoted the advisory. vexproof then found
this path from the shop's admin code, with every step certain (output abridged):

```console
$ uv run vexproof show examples/demo/findings.json GHSA-95q3-8gr9-gm8w
picked: PIL.IcoImagePlugin.IcoFile.frame  (muse-spark-open:cloud / symbol_pick.v1)
  advisory says: "reported size of a contained image is not properly checked for an ICO container"
call path from your code (all hops certain)
    shop.admin  shop/admin.py:20
    django.forms.fields.ImageField.to_python  django/forms/fields.py:626 via django_admin_upload
    PIL.Image.open  PIL/Image.py:2549 via call
    PIL.ImageFile.ImageFile.__init__  PIL/ImageFile.py:102 via pillow_open_registry
    PIL.IcoImagePlugin.IcoImageFile._open  PIL/IcoImagePlugin.py:264 via call
    PIL.IcoImagePlugin.IcoImageFile.load  PIL/IcoImagePlugin.py:267 via call
    PIL.IcoImagePlugin.IcoFile.getimage  PIL/IcoImagePlugin.py:150 via call
    PIL.IcoImagePlugin.IcoFile.frame  PIL/IcoImagePlugin.py:153 via call
  check passed: symbols_in_shortlist
  check passed: symbols_in_installed_code
  check passed: quote_found_in_advisory
  check passed: call_path_verified
```

When the workload uploaded an ICO image through the admin, `IcoFile.frame` ran, which confirms
the path.

### What Muse Spark adds

To measure the model's contribution, compare the shop scan with what the same pipeline would
do without it: follow **every** function the fix changed, and leave every uncertain step
unreviewed. (`--no-model` goes further: it skips call-path search entirely and proves nothing
reachable, which says more about the design than about the model.) I counted these numbers
from [examples/demo/findings.json](../examples/demo/findings.json).

| In the shop scan, Muse Spark… | Alerts | Without the model |
| --- | --- | --- |
| Reviewed an uncertain step, so vexproof could prove the alert reachable | 3 | The alerts stay open for review |
| Picked the one function the advisory is about, out of several the fix changed | 11 | Call paths lead to any changed function, including ones the advisory does not mention |
| Found that **none** of the changed functions matches the advisory | 4 | vexproof follows an unrelated function and may report a path that has nothing to do with the bug |
| Changed a clear | 0 | Clears rest on module loading alone |

Three cases show each job:

- **Proving an open alert reachable: GHSA-5hg3-6c2f-f3wr** (Django open redirect, EPSS 25%, priority
  *fix now*). The path runs from `MIDDLEWARE` in `myshop/settings.py` into `CommonMiddleware`.
  One step goes through Django's middleware dispatch, where the object's type is only known at
  run time. Muse Spark judged that step plausible, explaining that Django calls every class
  listed in `MIDDLEWARE`. The verifier then re-checked every step. Without the model, this alert
  stays in *review*.
- **Choosing among changed functions: GHSA-95q3-8gr9-gm8w.** Pillow's commit `756fff33` fixes ICO, ICNS
  and BLP bugs at once. Muse Spark picked the ICO function and quoted the advisory to justify
  the pick.
- **Rejecting all of them: GHSA-f4w8-cv6p-x6r5.** This BLP advisory points at the same commit.
  Pillow 4.3.0 has no BLP decoder, so the only changed functions it contains are the ICO and
  ICNS ones. Muse Spark answered that no candidate matches. Without it, vexproof would follow `IcoFile.frame` and could report the ICO path above
  as evidence for a BLP bug.

## Evaluation method

The scanner never runs target code, so the check is a separate tool
([ADR 0011](adr/0011-evaluate-by-running-the-project.md)).
The tracing harness in the benchmark dataset, [py-reachability-bench](https://github.com/henrymbuguak/py-reachability-bench) (`harness/`),
runs a project with its exact pinned packages in Docker, drives it with a workload script, and
records every loaded module and every function call. `vexproof eval` compares a scan with that
record:

| Check | Fails the evaluation |
| --- | --- |
| A cleared alert's module loaded at run time | Yes |
| A module loaded at run time is missing from the modules the scan said could load | Yes |
| A reachable alert's vulnerable function ran | No: it confirms the path |
| An open alert's picked function ran | No: it marks a lead that path search missed |
| Function picks against hand-checked answers, and model cost | No: reported |

The recorded observations in `eval/observed/` are the ones the demo shows. The harness
reproduces them: `uv run harness/trace.py workload shop` in the dataset repository.

On `develop`, an import sweep adds a second, workload-independent check
(`uv run harness/trace.py sweep NAME`): it installs a project's exact pins in a container,
then, with the network off, imports every production module and records what loaded. A module
that loads there but is missing from the scan's closure fails the evaluation. Every framework
rule added in Phase 1a was checked this way on the shop, justdjango, healthchecks and babybuddy.
The harness and the workloads moved to the dataset on 1 December 2026, so the people who
write held-out workloads never need vexproof.

The hand-checked answers live in [eval/gold/symbols.yaml](../eval/gold/symbols.yaml): 22 cases,
each with the reason for its answer. The set is small, so read 22 of 22 as "small,
hand-checked and reproducible", not as a general accuracy rate.

I added one label after the model disagreed with the answer key, and that change deserves an
explanation. On October 29, in the commit that created the answer key (`de11066`), I labelled
GHSA-f4w8-cv6p-x6r5 (a bug in
Pillow's BLP decoder) from the shop, which installs Pillow 4.3.0. The answer there is "none":
the shared fix commit `756fff33` changes BLP, ICO and ICNS code, but Pillow 4.3.0 has no BLP
decoder, so no installed function can be the bug. That label is unchanged.

The justdjango project installs Pillow 6.2.2. There, Muse Spark picked
`BLP1Decoder._decode_jpeg_stream`, and the evaluation marked the pick wrong against the old
"none" label. Before changing anything, I checked the facts independently of the model:

- The Pillow 4.3.0 wheel on PyPI contains no `BlpImagePlugin` module; the 6.2.2 wheel does.
- Commit `756fff33` adds the missing size check to `BLP1Decoder._decode_jpeg_stream`, the
  function the advisory describes, and that function exists, unpatched, in 6.2.2.

The right answer depends on the installed version, so each label now names the versions it
holds for: "none" for 4.3.0, `BLP1Decoder._decode_jpeg_stream` for 6.2.2. The change sits in its
own commit, `eed7e29` ("fix(eval): gold answers name the versions they hold for"), so anyone can
review it. Muse Spark's answer on the shop ("none") matched the original label throughout.

The evaluation found real gaps, and I fixed each one with a test. For example, Django loads
migration files such as `0001_initial.py` by name, and the scan had missed them. A scan of a
Flask project exposed a wrong clear for a package whose import name differs from its
distribution name, and vexproof now refuses to clear in that case.

### What was still open

Across both projects, 9 open alerts had a picked function that ran under the workload: paths the search
had not found. Four reachable paths were not exercised by the workloads, so the evaluation could not
confirm them.

## Built during the Meta Global AI Developer Hackathon

### What I built and what I used

**Built during the event (October 26 – November 4, 2026):** everything in this repository. That
covers the scanner, the verifier, the prompts, the web app, the Docker image, the evaluation
tools and workloads, the hand-checked answers, the recorded scans and these docs. The commit
history dates every step, starting on October 27.

**Test subjects, not part of the submission.** The evaluation scans and runs two existing
projects. Neither is copied into this repository; the evaluation scripts (now in the benchmark
dataset) clone each one at a pinned commit into a throwaway directory.

- **The Django shop**,
  [henrymbuguak/Shopping-Cart-Using-Django-2.0-and-Python-3.6](https://github.com/henrymbuguak/Shopping-Cart-Using-Django-2.0-and-Python-3.6),
  is a tutorial project I published in December 2017 and January 2018. I chose it because its
  old, pinned dependencies (Django 2.0, Pillow 4.3.0) carry many known advisories. Nothing in it
  changed for the hackathon.
- **[justdjango/django-ecommerce](https://github.com/justdjango/django-ecommerce)** is a
  third-party project under GPL-3.0. vexproof only scans it, and the evaluation runs it in a
  throwaway environment.

**Used, not built:**

- **Claude models:** Haiku 5.5, Sonnet 5.5 and Opus 5.5 through the Anthropic API, on `develop`.
- **Meta models:** in `v0.1.0`, Muse Spark Open (`muse-spark-open:cloud`), served by Ollama, picked
  the vulnerable function for each alert and reviewed uncertain call-path steps. Every `v0.1.0`
  result comes from it. I did not use the hosted Meta Model API: I could not
  complete its billing setup during the event. The OpenAI-compatible client can target it, but
  that path is untested. The prompts are my own, versioned in `src/vexproof/prompts/`.
- **Third-party libraries:** pydantic, pydantic-settings, httpx, stamina, packaging, cvss,
  PyYAML, typer, rich, structlog, unidiff and openai; FastAPI, Jinja2 and uvicorn for the web
  app. `pyproject.toml` and `uv.lock` list exact versions.
- **External tools:** [Syft](https://github.com/anchore/syft) for SBOMs;
  [Ollama](https://ollama.com) to serve Meta's open-weight models; uv-managed CPython 3.8 to run
  the test projects during evaluation; Ubuntu 24.04 as the Docker base image; axe-core and
  Playwright to test the web app's accessibility.
- **Data sources:** [OSV.dev](https://osv.dev) (including GitHub Security Advisories and the
  PyPA advisory database), [CISA KEV](https://www.cisa.gov/known-exploited-vulnerabilities-catalog),
  [FIRST EPSS](https://www.first.org/epss/), [PyPI](https://pypi.org) (package files, verified by
  SHA-256), and fix commits from the upstream projects' public GitHub repositories.
- **Standards:** [OpenVEX v0.2.0](https://github.com/openvex/spec) and
  [package URLs](https://github.com/package-url/purl-spec).
- **Fonts:** [Atkinson Hyperlegible Next and Mono](https://www.brailleinstitute.org/freefont/)
  by the Braille Institute, under the SIL Open Font License.
