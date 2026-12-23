from __future__ import annotations

from pathlib import Path

from tests.gitrepo import _git
from tests.trees import make_tree
from vexproof.domain import (
    Advisory,
    Candidate,
    Evidence,
    Finding,
    FixCommit,
    Level,
    Package,
    Verdict,
)
from vexproof.evidence.clear import clear_by_module
from vexproof.sources.git import GitFixFetcher
from vexproof.static.drift import map_function
from vexproof.static.functions import function_spans
from vexproof.static.modules import ModuleReach
from vexproof.static.shortlist import build_shortlist
from vexproof.symbols.select import render_user

HEADER_BODY = """\
    name, _, value = line.partition(":")
    name = name.strip().lower()
    if not name:
        raise ValueError("empty header name")
    return name, value.strip()
"""
# the code of the fix's day: `parse_header` (renamed from `_split_header` since 1.0)
PRE_FIX = f"""\
def parse_header(line):
{HEADER_BODY}

def other(x):
    return x + 1
"""
FIXED = PRE_FIX.replace("    if not name:\n", "    if not name or len(name) > 256:\n")
# the installed 1.0: the same body under its old name
INSTALLED = f"""\
def _split_header(line):
{HEADER_BODY}

def other(x):
    return x + 1


def unrelated(items):
    total = 0
    for item in items:
        total += item
    return total
"""


def _map(pre_fix: str, installed: str, name: str = "parse_header"):  # type: ignore[no-untyped-def]
    spans = function_spans(pre_fix)
    source = next(s for s in spans if s.qualname == name)
    return map_function(source, pre_fix, spans, installed, function_spans(installed))


def test_a_renamed_function_maps_to_the_installed_one_that_holds_its_code() -> None:
    match = _map(PRE_FIX, INSTALLED)
    assert match.target == "_split_header"
    assert match.score == 1.0
    assert "mapped to lib.h._split_header" in match.note("lib.h")


def test_an_unclear_match_is_left_unmapped() -> None:
    twins = INSTALLED + "\n\ndef _split_header_v2(line):\n" + HEADER_BODY
    match = _map(PRE_FIX, twins)
    assert match.target is None  # two installed functions hold the code equally well
    assert match.score == match.runner_up == 1.0
    assert "no installed function clearly holds its code" in match.note("lib.h")


def test_nothing_similar_and_short_bodies_are_left_unmapped() -> None:
    assert _map(PRE_FIX, "def unrelated(items):\n    return sorted(items)[0] + 1\n").target is None
    short = "def tiny(x):\n    return x\n"
    assert _map(short, "def small(x):\n    return x\n", "tiny").target is None


def test_a_function_still_named_in_the_pre_fix_code_is_not_a_rename() -> None:
    pre_fix = PRE_FIX + "\n\ndef _split_header(line):\n    return line\n"
    assert _map(pre_fix, INSTALLED).target is None  # _split_header is itself in the fix's day


PKG = Package(name="headerlib", version="1.0")


def _upstream(root: Path) -> tuple[Path, str]:
    path = root / "example__headerlib"
    path.mkdir(parents=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "t@example.com")
    _git(path, "config", "user.name", "t")
    _git(path, "config", "uploadpack.allowAnySHA1InWant", "true")
    _git(path, "config", "uploadpack.allowFilter", "true")
    (path / "headerlib").mkdir()
    (path / "headerlib/__init__.py").write_text("")
    (path / "headerlib/h.py").write_text(PRE_FIX)
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", "rename")
    (path / "headerlib/h.py").write_text(FIXED)
    _git(path, "commit", "-qam", "fix: cap header names")
    return path, _git(path, "rev-parse", "HEAD")


def test_the_shortlist_offers_the_mapped_function_marked_as_such(tmp_path: Path) -> None:
    _, sha = _upstream(tmp_path / "remote")
    fetcher = GitFixFetcher(
        tmp_path / "cache",
        url_template=f"file://{tmp_path}/remote/{{owner}}__{{repo}}",
        allow_file_protocol=True,
    )
    tree = make_tree(
        tmp_path / "trees", PKG, {"headerlib/__init__.py": "", "headerlib/h.py": INSTALLED}
    )
    advisory = Advisory(
        id="GHSA-h", fix_commits=(FixCommit(owner="example", repo="headerlib", sha=sha),)
    )
    result = build_shortlist(advisory, tree, fetcher)
    assert result.level is Level.L1_SYMBOL
    (candidate,) = result.candidates
    assert candidate.qualname == "headerlib.h._split_header"
    assert candidate.mapped_from == "headerlib.h.parse_header"
    assert "len(name) > 256" in candidate.diff
    assert any("mapped to headerlib.h._split_header" in n for n in result.notes)
    finding = Finding(id="x", package=PKG, advisory=advisory)
    finding = finding.model_copy(
        update={"evidence": Evidence(level=result.level, candidates=(candidate,))}
    )
    assert 'mapped_from="headerlib.h.parse_header"' in render_user(finding)


def _finding(*candidates: Candidate, symbol_model: str = "") -> Finding:
    evidence = Evidence(
        level=Level.L1_SYMBOL,
        candidates=candidates,
        changed_modules=("PIL.ImageMath",),
        symbol_model=symbol_model,
    )
    return Finding(
        id="pillow@9.0.0:GHSA-x",
        package=Package(name="pillow", version="9.0.0"),
        advisory=Advisory(id="GHSA-x"),
        evidence=evidence,
    )


def test_a_mapped_function_never_decides_a_clear(tmp_path: Path) -> None:
    from tests.codebase import build

    reach: ModuleReach = build(tmp_path)[0]
    # ImageColor is loaded and ImageMath is not: a mapped ImageColor function must not block
    mapped = Candidate(
        qualname="PIL.ImageColor.getrgb",
        module="PIL.ImageColor",
        file="PIL/ImageColor.py",
        changed_lines=1,
        mapped_from="PIL.ImageColor.getcolor",
    )
    assert clear_by_module(_finding(mapped), reach).verdict is Verdict.NOT_AFFECTED
    # nor does the model's "none of these" about mapped functions only
    none_match = _finding(mapped, symbol_model="haiku")
    assert clear_by_module(none_match, reach).verdict is Verdict.NOT_AFFECTED
