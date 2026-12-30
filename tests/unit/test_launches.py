"""Programs that the project's own Python code starts are use of the package (ADR 0029)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.trees import make_tree
from vexproof.domain import (
    Advisory,
    Candidate,
    Evidence,
    Finding,
    Level,
    Package,
)
from vexproof.evidence.clear import clear_by_module
from vexproof.sources.tree import SourceTree
from vexproof.static.build import run_in_build
from vexproof.static.closure import reachability
from vexproof.static.launches import project_launches
from vexproof.static.levels import level0
from vexproof.static.modules import module_reachability
from vexproof.static.project import scan_project

BLACK = Package(name="black", version="21.4b1")
CLICK = Package(name="click", version="8.0")
LONE = Package(name="lone", version="1.0")  # no script metadata
OTHER = Package(name="other", version="1.0")  # nothing runs it, and no tool uses it


def _trees(tmp_path: Path) -> dict[Package, SourceTree]:
    at = tmp_path / "trees"
    return {
        BLACK: make_tree(
            at,
            BLACK,
            {"black/__init__.py": "import click\n", "black/strings.py": ""},
            scripts={"black": "black"},
        ),
        CLICK: make_tree(at, CLICK, {"click/__init__.py": ""}),
        LONE: make_tree(at, LONE, {"lone/__init__.py": ""}),
        OTHER: make_tree(at, OTHER, {"other/__init__.py": ""}),
    }


def _project(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "project"
    for rel, text in {"app/__init__.py": "", **files}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


def _cleared(root: Path, trees: dict[Package, SourceTree]) -> set[str]:
    reach = reachability(scan_project(root), trees, {})
    built = run_in_build(root, trees)
    return {p.name for p in trees if level0(p, reach, trees, {}, built).cleared}


@pytest.mark.parametrize(
    "code",
    [
        'import subprocess\nsubprocess.run("black .", shell=True)\n',  # the held-out case
        'import subprocess\nsubprocess.check_call(["black", path])\n',
        'import subprocess as sp\nsp.Popen(args=("/venv/bin/black", "."))\n',
        'from subprocess import run as go\ngo(f"cd {path} && black {path}", shell=True)\n',
        'import os\nos.system("black " + path)\n',
        'import os\nos.system("black %s" % path)\n',
        'import os\nos.system("black {}".format(path))\n',
        'import os\nos.execlp("black", "black", path)\n',
        'import os\nos.spawnlp(os.P_WAIT, "black", "black", path)\n',
        'import subprocess, sys\nsubprocess.run([sys.executable, "-m", "black", path])\n',
        'import subprocess, shlex\nsubprocess.run(shlex.split("black ."))\n',
        'import asyncio\nasync def f():\n    await asyncio.create_subprocess_exec("black", p)\n',
        'import subprocess\ncmd = ["black"]\ncmd += extra\nsubprocess.run(cmd)\n',
        'import subprocess\nsubprocess.run(b"black .", shell=True)\n',
        'import subprocess\nsubprocess.run("true" if x else "black .", shell=True)\n',
    ],
)
def test_a_command_in_the_code_is_use_of_its_package(tmp_path: Path, code: str) -> None:
    trees = _trees(tmp_path)
    root = _project(tmp_path, {"app/run.py": code})
    assert project_launches(root).unknown == ()
    # click goes with it: black imports it
    assert _cleared(root, trees) == {"lone", "other"}
    built = run_in_build(root, trees)
    assert built[BLACK].named
    assert built[BLACK].reason.startswith("your code may run `black` (app/run.py:")


def test_the_name_may_stand_in_another_file(tmp_path: Path) -> None:
    root = _project(
        tmp_path,
        {
            "app/settings.py": 'FORMATTER = "black"\n',
            "app/run.py": 'import subprocess\nsubprocess.run(["true"])\n',
        },
    )
    assert "black" not in _cleared(root, _trees(tmp_path))


@pytest.mark.parametrize(
    "code",
    [
        "import subprocess\ndef f(cmd):\n    subprocess.run(cmd)\n",
        "import subprocess\nsubprocess.run()\n",
        "import subprocess\nsubprocess.run([])\n",
        'import subprocess\nsubprocess.run(["sudo", tool])\n',
        'import subprocess, sys\nsubprocess.run([sys.executable, "-m", tool])\n',
        'import os\nos.system(f"cd {path} && {tool}")\n',
        'import os\nos.system("sudo " + tool)\n',
        "import os\nfor tool in tools:\n    os.system(tool)\n",
        "import subprocess\nrunner = subprocess.run\n",
        "import asyncio\nasync def f(a):\n    await asyncio.create_subprocess_exec(*a)\n",
        "async def f(loop):\n    await loop.subprocess_exec(proto, tool)\n",
        "import pexpect\n",
        "from invoke import task\n",
        'import subprocess\nprint "old"\nsubprocess.call(tool)\n',  # Python 2
    ],
)
def test_a_program_the_code_does_not_show_may_be_any_tool(tmp_path: Path, code: str) -> None:
    trees = _trees(tmp_path)
    root = _project(tmp_path, {"app/run.py": code})
    assert project_launches(root).unknown
    # black installs a command and click serves it; the other two could not be the program
    assert _cleared(root, trees) == {"lone", "other"}
    built = run_in_build(root, trees)
    assert "cannot name (app/run.py:" in built[BLACK].reason
    assert not built[BLACK].named


@pytest.mark.parametrize(
    ("rel", "code"),
    [
        ("app/run.py", 'HELP = "run black ."\n'),  # nothing is started
        ("tests/test_run.py", 'import subprocess\nsubprocess.run(["black", "."])\n'),
        ("app/run.py", 'import subprocess\nsubprocess.run(["git", "status"])\n'),
        ("app/run.py", '"""Run black by hand."""\nimport os\nos.system("ls")\n'),
        ("app/run.py", 'import os\nX = "a lone word"\nos.system("ls")\n'),
    ],
)
def test_what_starts_no_tool_costs_no_clear(tmp_path: Path, rel: str, code: str) -> None:
    root = _project(tmp_path, {rel: code})
    assert _cleared(root, _trees(tmp_path)) == {"black", "click", "lone", "other"}


def test_a_package_without_script_metadata_counts_by_its_name(tmp_path: Path) -> None:
    root = _project(tmp_path, {"app/run.py": 'import os\nos.system("lone")\n'})
    assert _cleared(root, _trees(tmp_path)) == {"black", "click", "other"}


def test_use_by_tests_only_does_not_clear_a_tool_the_code_may_run(tmp_path: Path) -> None:
    files = {
        "app/run.py": "import os\nos.system(tool)\n",
        "tests/test_app.py": "import black, click\n",
    }
    cleared = _cleared(_project(tmp_path, files), _trees(tmp_path))
    assert "black" not in cleared
    assert "click" in cleared  # what a tool only uses keeps its clear, as in ADR 0027


def test_a_module_clear_is_refused_for_a_tool_the_code_may_run(tmp_path: Path) -> None:
    """The app imports black, but the command could load a module that the app does not."""
    code = "import black, os\nos.system(tool)\n"
    root = _project(tmp_path, {"app/run.py": code})
    reach = module_reachability(root, _trees(tmp_path), {})
    assert not reach.is_reached("black.strings")
    module = "black.strings"
    candidate = Candidate(qualname=f"{module}.f", module=module, file="f.py", changed_lines=1)
    finding = Finding(
        id="X",
        package=BLACK,
        advisory=Advisory(id="GHSA-x", summary="s"),
        evidence=Evidence(level=Level.L1_SYMBOL, candidates=(candidate,)),
    )
    out = clear_by_module(finding, reach)
    assert out.verdict is None
    assert out.evidence is not None
    assert "cannot name" in out.evidence.notes[-1]


def test_a_file_outside_the_project_is_not_read(tmp_path: Path) -> None:
    root = _project(tmp_path, {})
    (tmp_path / "secret.py").write_text('import os\nos.system("black .")\n')
    (root / "app/run.py").symlink_to(tmp_path / "secret.py")
    assert project_launches(root).texts == ()
