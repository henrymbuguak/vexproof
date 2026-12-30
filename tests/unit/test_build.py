"""Packages that a build or CI command runs: not in the app's closure, and never cleared."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.trees import make_tree
from vexproof.domain import Advisory, Candidate, Evidence, Finding, Level, Package, Verdict
from vexproof.evidence.clear import clear_by_module
from vexproof.sources.tree import SourceTree
from vexproof.static.build import build_commands, run_in_build
from vexproof.static.closure import reachability
from vexproof.static.levels import level0
from vexproof.static.modules import module_reachability
from vexproof.static.project import scan_project

PIP = Package(name="pip", version="23.0")
BLACK = Package(name="black", version="22.0")
CLICK = Package(name="click", version="8.0")
LONE = Package(name="lone", version="1.0")  # an sdist: no script metadata


def _trees(tmp_path: Path) -> dict[Package, SourceTree]:
    at = tmp_path / "trees"
    return {
        PIP: make_tree(
            at,
            PIP,
            {
                "pip/__init__.py": "",
                "pip/main.py": "import importlib\nimportlib.import_module(x)\n",
            },
            scripts={"pip": "pip.main", "pip3": "pip.main"},
        ),
        BLACK: make_tree(
            at, BLACK, {"black/__init__.py": "import click\n"}, scripts={"black": "black"}
        ),
        CLICK: make_tree(at, CLICK, {"click/__init__.py": "", "click/shell.py": ""}),
        LONE: make_tree(at, LONE, {"lone/__init__.py": ""}),
    }


def _project(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "project"
    for rel, text in {"app/__init__.py": "", **files}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


@pytest.mark.parametrize(
    ("rel", "text"),
    [
        ("Dockerfile", "FROM python\nRUN pip install -r requirements.txt\n"),
        ("Dockerfile", "RUN --mount=type=cache,target=/c apt-get update && \\\n  pip3 install x\n"),
        ("Dockerfile", "RUN set -x && \\\n# why\n  /venv/bin/pip3.11 install x\n"),
        ("Dockerfile", 'ONBUILD RUN ["pip", "install", "x"]\n'),
        ("docker/app.Dockerfile", "run <<EOF\nset -e\npip install x\nEOF\nCMD app\n"),
        (
            ".github/workflows/ci.yml",
            "jobs:\n t:\n  steps:\n  - run: |\n     python -m pip install x\n",
        ),
        (".circleci/config.yml", "jobs:\n b:\n  steps:\n  - run: {name: x, command: pip check}\n"),
        (".gitlab-ci.yml", "t:\n  script:\n  - !reference [.s, script]\n  - pip install x;true\n"),
        (".travis.yml", "install: pip install x\n"),
        (".travis.yml", "install: [pip install x\n"),  # broken YAML: every line is read
        (".github/scripts/setup.sh", "PIP_X=1 pip install x\n"),
        (".circleci/pack", "#!/bin/bash\npip install x\n"),  # no ending: the first line says so
    ],
)
def test_a_build_command_names_its_tool(tmp_path: Path, rel: str, text: str) -> None:
    root = _project(tmp_path, {rel: text})
    built = run_in_build(root, _trees(tmp_path))
    assert set(built) == {PIP}
    assert built[PIP].named
    assert built[PIP].reason.endswith(f"runs in {rel}")


def test_words_that_run_nothing(tmp_path: Path) -> None:
    root = _project(
        tmp_path,
        {
            "Dockerfile": "# RUN pip check\nRUN apt-get install black lone && ls ~/.cache/pip\n"
            "COPY pip black /\n",
            ".github/workflows/ci.yml": "name: pip\njobs:\n t:\n  steps:\n  - name: Run black\n"
            "    uses: x/black@v1\n    with: {path: ~/.cache/pip}\n  - run: echo about lone\n",
            "tests/Dockerfile": "RUN pip check\n",
            "docs/ci.yml": "run: pip check\n",
            ".github/CODEOWNERS": "pip check\n",
            ".github/notes.md": "pip check\n",
        },
    )
    assert run_in_build(root, _trees(tmp_path)) == {}


def test_a_package_without_script_metadata_counts_where_a_command_starts(tmp_path: Path) -> None:
    root = _project(tmp_path, {"Dockerfile": "RUN X=1 lone --all\n"})
    assert set(run_in_build(root, _trees(tmp_path))) == {LONE}


def test_a_file_outside_the_project_is_not_read(tmp_path: Path) -> None:
    root = _project(tmp_path, {})
    (tmp_path / "secret.yml").write_text("script: pip check\n")
    (root / ".travis.yml").symlink_to(tmp_path / "secret.yml")
    assert build_commands(root) == []


def test_repeated_aliases_are_read_once(tmp_path: Path) -> None:
    levels = "".join(f"a{n}: &a{n} [*a{n - 1}, *a{n - 1}]\n" for n in range(1, 60))
    root = _project(tmp_path, {".travis.yml": f"a0: &a0 [x]\n{levels}script: *a59\n"})
    assert len(build_commands(root)) <= 2


def _clears(root: Path, trees: dict[Package, SourceTree]) -> dict[str, bool]:
    reach = reachability(scan_project(root), trees, {})
    built = run_in_build(root, trees)
    return {p.name: level0(p, reach, trees, {}, built).cleared for p in trees}


def test_what_the_build_runs_is_not_cleared_and_the_rest_still_is(tmp_path: Path) -> None:
    trees = _trees(tmp_path)
    root = _project(tmp_path, {"Dockerfile": "RUN black app\n"})
    # click too: black imports it, so it runs there
    assert _clears(root, trees) == {"pip": True, "black": False, "click": False, "lone": True}
    reach = reachability(scan_project(root), trees, {})
    [note] = level0(CLICK, reach, trees, {}, run_in_build(root, trees)).notes
    assert note.endswith("not cleared: black can use it, and `black` runs in Dockerfile")


def test_what_a_tool_declares_counts_though_it_never_imports_it(tmp_path: Path) -> None:
    """pipenv runs virtualenv as a program, which uses filelock (found on babybuddy)."""
    trees = _trees(tmp_path)
    info = trees[PIP].root / "pip-23.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(
        "Name: pip\nRequires-Dist: Lone (>=1)\nRequires-Dist: click ; extra == 'dev'\n"
        "Requires-Dist: ???\n"
    )
    built = run_in_build(_project(tmp_path, {"Dockerfile": "RUN pip check\n"}), trees)
    assert set(built) == {PIP, LONE}
    assert not built[LONE].named


def test_a_clear_for_test_only_use_survives_what_a_tool_imports(tmp_path: Path) -> None:
    root = _project(
        tmp_path, {"Dockerfile": "RUN black app\n", "tests/test_app.py": "import click, black\n"}
    )
    cleared = _clears(root, _trees(tmp_path))
    assert cleared["click"]  # only tests import it, and that is what the clear says
    assert not cleared["black"]  # but a command names this one


def _finding(package: Package, module: str) -> Finding:
    candidate = Candidate(qualname=f"{module}.f", module=module, file="f.py", changed_lines=1)
    return Finding(
        id=f"X-{package.name}",
        package=package,
        advisory=Advisory(id="GHSA-x", summary="s"),
        evidence=Evidence(level=Level.L1_SYMBOL, candidates=(candidate,)),
    )


def test_a_module_level_clear_is_refused_too(tmp_path: Path) -> None:
    trees = _trees(tmp_path)
    root = _project(tmp_path, {"Dockerfile": "RUN pip install x && black app\n"})
    reach = module_reachability(root, trees, {})
    assert reach.blockers == []  # pip's computed imports say nothing about the app
    assert not reach.is_reached("pip.main")
    for package, module in ((PIP, "pip.main"), (CLICK, "click.shell")):
        out = clear_by_module(_finding(package, module), reach)
        assert out.verdict is None
        assert out.evidence is not None
        assert "Dockerfile" in out.evidence.notes[-1]
        # a command may load it, so the note must not say that nothing does
        assert out.evidence.notes[-1].startswith(f"not imported by your code: {module}")
    # code that imports click is judged by module, as before
    (root / "app/__init__.py").write_text("import click\n")
    reach = module_reachability(root, trees, {})
    assert clear_by_module(_finding(CLICK, "click.shell"), reach).verdict is Verdict.NOT_AFFECTED
