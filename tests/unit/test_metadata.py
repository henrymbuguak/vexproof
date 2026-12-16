"""Dependencies are read from metadata and setup files as data, never by running them."""

from __future__ import annotations

import io
import tarfile
import textwrap
import zipfile

import pytest

from vexproof.ingest.metadata import Requires, Unreadable, from_sdist, from_wheel


def sdist(files: dict[str, str], root: str = "pkg-1.0", fmt: str = "tar.gz") -> tuple[bytes, str]:
    buffer = io.BytesIO()
    if fmt == "zip":
        with zipfile.ZipFile(buffer, "w") as archive:
            for name, text in files.items():
                archive.writestr(f"{root}/{name}", text)
    else:
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            for name, text in files.items():
                data = text.encode()
                info = tarfile.TarInfo(f"{root}/{name}")
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue(), f"{root}.{fmt}"


def read(
    files: dict[str, str], fmt: str = "tar.gz", python: tuple[int, int] = (3, 8)
) -> Requires | Unreadable:
    data, name = sdist(files, fmt=fmt)
    return from_sdist(data, name, python)


def test_a_wheels_metadata_gives_requires_dist() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as wheel:
        wheel.writestr("pkg/__init__.py", "")
        wheel.writestr(
            "pkg-1.0.dist-info/METADATA",
            "Metadata-Version: 2.1\nName: pkg\nVersion: 1.0\nRequires-Dist: idna (<3,>=2.5)\n"
            'Requires-Dist: pysocks; extra == "socks"\n',
        )
    found = from_wheel(buffer.getvalue())
    assert found == Requires(("idna (<3,>=2.5)", 'pysocks; extra == "socks"'), "wheel METADATA")


def test_pkg_info_2_2_without_dynamic_requires_dist_is_used() -> None:
    found = read({"PKG-INFO": "Metadata-Version: 2.2\nName: pkg\nRequires-Dist: six\n"})
    assert found == Requires(("six",), "PKG-INFO")


def test_old_pkg_info_is_not_taken_to_mean_no_dependencies() -> None:
    found = read({"PKG-INFO": "Metadata-Version: 1.1\nName: pkg\n"})
    assert isinstance(found, Unreadable)
    assert "before Dynamic" in found.reason


def test_dynamic_requires_dist_falls_through_to_setup_py() -> None:
    found = read(
        {
            "PKG-INFO": "Metadata-Version: 2.2\nName: pkg\nDynamic: Requires-Dist\n",
            "setup.py": "from setuptools import setup\nsetup(install_requires=['six>=1.0'])\n",
        }
    )
    assert found == Requires(("six>=1.0",), "setup.py")


def test_literal_install_requires_and_extras_in_setup_py() -> None:
    found = read(
        {
            "setup.py": textwrap.dedent("""
                from setuptools import setup
                REQUIRES = ["django>=2.2", "pytz"]
                setup(
                    name="pkg",
                    install_requires=REQUIRES,
                    extras_require={
                        "redis": ["redis>=3"], ":python_version<'3.7'": ["dataclasses"],
                    },
                )
            """)
        },
        fmt="zip",
    )
    assert isinstance(found, Requires)
    assert found.requirements == (
        "django>=2.2",
        "pytz",
        "dataclasses; (python_version<'3.7')",
        'redis>=3; extra == "redis"',
    )


def test_a_setup_py_without_install_requires_has_no_dependencies() -> None:
    found = read({"setup.py": "from distutils.core import setup\nsetup(name='pkg')\n"})
    assert found == Requires((), "setup.py")


@pytest.mark.parametrize(
    "setup_py",
    [
        "from setuptools import setup\nsetup(install_requires=open('r.txt').read().split())\n",
        "from setuptools import setup\nREQ = ['a']\nREQ.append(get())\n"
        "setup(install_requires=REQ)\n",
        "from setuptools import setup\nkw = make_kwargs('install_requires')\nsetup(**kw)\n",
        "import setuptools\nsetuptools.setup(install_requires=['a'])\nsetuptools.setup()\n",
        "print 'python 2'\nsetup(install_requires=['a'])\n",
    ],
    ids=["file-not-in-sdist", "unknown-append", "unknown-star-star", "two-calls", "python-2"],
)
def test_a_computed_setup_py_is_unreadable(setup_py: str) -> None:
    assert isinstance(read({"setup.py": setup_py}), Unreadable)


def test_setup_cfg_install_requires() -> None:
    found = read(
        {
            "setup.cfg": "[options]\ninstall_requires =\n    attrs>=19\n    six\n"
            "[options.extras_require]\ntests = pytest\n",
            "setup.py": "from setuptools import setup\nsetup()\n",
        }
    )
    assert found == Requires(("attrs>=19", "six", 'pytest; extra == "tests"'), "setup.cfg")


def test_static_pyproject_dependencies() -> None:
    found = read(
        {
            "pyproject.toml": '[project]\nname = "pkg"\ndependencies = ["httpx>=0.20"]\n'
            '[project.optional-dependencies]\ncli = ["click"]\n'
        }
    )
    assert found == Requires(("httpx>=0.20", 'click; extra == "cli"'), "pyproject.toml")


def test_pyproject_with_dynamic_dependencies_falls_through() -> None:
    found = read(
        {
            "pyproject.toml": '[project]\nname = "pkg"\ndynamic = ["dependencies"]\n',
            "setup.py": "from setuptools import setup\nsetup(install_requires=['six'])\n",
        }
    )
    assert found == Requires(("six",), "setup.py")


def test_an_sdist_with_nothing_readable_says_why() -> None:
    found = read({"README": "hello"})
    assert isinstance(found, Unreadable)
    data, _ = sdist({"README": "x"})
    assert isinstance(from_sdist(data, "pkg-1.0.rar"), Unreadable)
    assert isinstance(from_sdist(b"not a tarball", "pkg-1.0.tar.gz"), Unreadable)
    assert isinstance(from_wheel(b"not a zip"), Unreadable)


# --- setup scripts that build their arguments (patterns from real sdists) --------------------


def setup_py(
    source: str, python: tuple[int, int] = (3, 8), files: dict[str, str] | None = None
) -> Requires | Unreadable:
    return read({"setup.py": textwrap.dedent(source), **(files or {})}, python=python)


def test_keywords_passed_through_a_literal_dict_with_a_python_2_branch() -> None:
    # django-allauth 0.39.1
    source = """
        import sys
        from setuptools import setup
        test_requirements = []
        IS_PY2 = sys.version_info[0] < 3
        if IS_PY2:
            openid_package = 'python-openid >= 2.2.5'
            test_requirements.append('mock >= 1.0.1')
        else:
            openid_package = 'python3-openid >= 3.0.8'
        version = __import__('allauth').__version__
        METADATA = dict(
            name='django-allauth',
            version=version,
            tests_require=test_requirements,
            install_requires=['Django >= 1.11', openid_package, "requests"],
        )
        if __name__ == '__main__':
            setup(**METADATA)
    """
    found = setup_py(source)
    assert found == Requires(("Django >= 1.11", "python3-openid >= 3.0.8", "requests"), "setup.py")
    assert isinstance(setup_py(source, python=(2, 7)), Requires)
    assert "python-openid >= 2.2.5" in setup_py(source, python=(2, 7)).requirements  # type: ignore[union-attr]


def test_a_list_extended_only_on_old_pythons() -> None:
    # django-leaflet 0.24.0
    source = """
        import sys
        from setuptools import setup
        requires = ['Django']
        if sys.version_info < (2, 7):
            requires += ['ordereddict']
        setup(name='django-leaflet', install_requires=requires,
              extras_require={'docs': ['sphinx']})
    """
    found = setup_py(source)
    assert found == Requires(("Django", 'sphinx; extra == "docs"'), "setup.py")


def test_setup_called_from_a_helper_with_and_without_extensions() -> None:
    # wrapt 1.12.1 and multidict 5.0.2: no install_requires in any call
    source = """
        import os
        from setuptools import setup, Extension
        setup_kwargs = dict(name='wrapt', long_description=open('README.rst').read())
        def run_setup(with_extensions):
            setup_kwargs_tmp = dict(setup_kwargs)
            if with_extensions:
                setup_kwargs_tmp['ext_modules'] = [Extension("wrapt._wrappers", ["x.c"])]
            setup(**setup_kwargs_tmp)
        try:
            run_setup(with_extensions=True)
        except Exception:
            run_setup(with_extensions=False)
    """
    assert setup_py(source) == Requires((), "setup.py")


def test_requirements_read_from_a_file_in_the_sdist() -> None:
    # retrying 1.3.3
    source = """
        from setuptools import setup
        settings = dict()
        with open('requirements.txt') as file_requirements:
            requirements = file_requirements.read().splitlines()
        settings.update(name='retrying', install_requires=requirements)
        setup(**settings)
    """
    found = setup_py(source, files={"requirements.txt": "six>=1.7.0\n# a comment\n"})
    assert found == Requires(("six>=1.7.0",), "setup.py")


def test_a_modules_own_function_named_setup_is_followed() -> None:
    # rjsmin 1.1.0
    source = """
        from distutils import core as _core
        package = dict(name='rjsmin', install_requires=[])
        def do_setup(cext):
            kwargs = {}
            if cext:
                kwargs['ext_modules'] = ['x']
            _core.setup(name=package['name'], install_requires=package['install_requires'],
                        **kwargs)
        def setup():
            do_setup(True)
        setup()
    """
    assert setup_py(source) == Requires((), "setup.py")


def test_setup_calls_that_disagree_are_unreadable() -> None:
    source = """
        from setuptools import setup
        try:
            import cython
            setup(install_requires=['a'])
        except ImportError:
            setup(install_requires=['b'])
    """
    found = setup_py(source)
    assert isinstance(found, Unreadable)
    assert "different requirements" in found.reason


def test_a_name_bound_differently_in_an_unknown_branch_is_unknown() -> None:
    source = """
        import os
        from setuptools import setup
        if os.environ.get('X'):
            dep = 'a'
        else:
            dep = 'b'
        setup(install_requires=[dep])
    """
    assert isinstance(setup_py(source), Unreadable)


def test_a_loop_makes_what_it_binds_unknown() -> None:
    source = """
        from setuptools import setup
        reqs = []
        for line in open('requirements.txt'):
            reqs = reqs + [line]
        setup(install_requires=reqs)
    """
    assert isinstance(setup_py(source, files={"requirements.txt": "a\n"}), Unreadable)


def test_pip_options_in_a_read_requirements_file_are_unreadable() -> None:
    source = """
        from setuptools import setup
        setup(install_requires=open('requirements.txt').read().splitlines())
    """
    assert isinstance(setup_py(source, files={"requirements.txt": "-r base.txt\n"}), Unreadable)


def test_an_sdist_without_a_root_folder() -> None:
    # uWSGI 2.0.19.1 puts its files at the top of the archive
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, text in {
            "setup.py": "from setuptools import setup\nsetup(name='uWSGI')\n",
            "core/x.c": "",
        }.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    assert from_sdist(buffer.getvalue(), "uWSGI-2.0.19.1.tar.gz") == Requires((), "setup.py")


def test_a_setup_script_that_names_no_requirements_anywhere_has_none() -> None:
    # rcssmin 1.0.6: setup.py hands over to a bundled _setup package that reads package.cfg
    files = {
        "setup.py": "from _setup import run\ndef setup():\n    return run()\nsetup()\n",
        "package.cfg": "[package]\nname = rcssmin\n",
    }
    assert read(files) == Requires((), "no install_requires in the sdist")


def test_a_requirement_named_anywhere_in_the_sdist_keeps_it_unreadable() -> None:
    data, name = sdist(
        {
            "setup.py": "from _setup import run\nrun()\n",
            "_setup/config.py": "KWARGS = {'install_requires': ['six']}\n",
        }
    )
    assert isinstance(from_sdist(data, name), Unreadable)


def test_another_build_backend_keeps_it_unreadable() -> None:
    files = {
        "setup.py": "from _setup import run\nrun()\n",
        "pyproject.toml": '[tool.poetry.dependencies]\nrequests = "^2"\n',
    }
    assert isinstance(read(files), Unreadable)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (
            "from sys import version_info\nR = ['a'] if 0 else ['a']\n"
            "if version_info[:2] >= (3, 6):\n    R = R + ['b']\nsetup(install_requires=R)",
            ["a", "b"],
        ),
        (
            "import sys as _s\nR = ['a']\n"
            "if _s.version_info.major == 2 or not True:\n    R += ['py2']\n"
            "setup(install_requires=R)",
            ["a"],
        ),
        (
            "import sys\nif sys.version_info.minor >= 8 and sys.version_info[0] == 3:\n"
            "    R = ['new']\nelse:\n    R = ['old']\nsetup(install_requires=R)",
            ["new"],
        ),
        ("R, X = ['a'], 1\nR.extend(['b', 'c'])\nsetup(install_requires=R)", ["a", "b", "c"]),
        (
            "base = {'install_requires': ['a']}\nkw = {**base, 'name': 'x'}\nkw2 = kw.copy()\n"
            "setup(**kw2)",
            ["a"],
        ),
        ("kw = dict(name='x')\nkw.update({'install_requires': ['a']})\nsetup(**kw)", ["a"]),
        ("kw = dict(name='x')\nkw.update(install_requires=('a',))\nsetup(**kw)", ["a"]),
        ("kw = {'deps': ['a']}\nsetup(install_requires=list(kw.get('deps', [])))", ["a"]),
        (
            "R = ['a']\ndel X\nassert R\nsetup(install_requires=R, extras_require={'x': 'b\\nc'})",
            ["a", 'b; extra == "x"', 'c; extra == "x"'],
        ),
        ("R: list = ['a']\nsetup(install_requires=R)", ["a"]),
        ("R = 'a\\nb # comment'.split('\\n')\nsetup(install_requires=R)", ["a", "b"]),
        ("R = [' a '.strip()]\nsetup(install_requires=R)", ["a"]),
        ("with open('reqs.txt') as f:\n    R = f.readlines()\nsetup(install_requires=R)", ["six"]),
        (
            "import io\nR = io.open('./reqs.txt').read().splitlines()\nsetup(install_requires=R)",
            ["six"],
        ),
    ],
)
def test_setup_scripts_that_build_their_requirements(body: str, expected: list[str]) -> None:
    source = "from setuptools import setup\n" + body + "\n"
    found = read({"setup.py": source, "reqs.txt": "six\n"})
    assert isinstance(found, Requires), found
    assert list(found.requirements) == expected


@pytest.mark.parametrize(
    "body",
    [
        "R = ['a']\nR.sort()\nsetup(install_requires=R)",
        "R = ['a']\nR[0] = get()\nsetup(install_requires=R)",
        "kw = {}\nkw[name()] = ['a']\nsetup(install_requires=['x'], **kw)",
        "kw = dict(name='x')\nkw.update(other)\nsetup(install_requires=['a'], **kw)",
        "R = [*base]\nsetup(install_requires=R)",
        "R = ['a']\nwhile cond():\n    R = R + ['b']\nsetup(install_requires=R)",
        "R = ['a']\nif get():\n    R.append('b')\nsetup(install_requires=R)",
        "setup(install_requires=[1, 2])",
        "setup(install_requires=['a'], extras_require=make())",
        "setup(*args, install_requires=['a'])",
        "import sys\nif sys.version_info > 'x':\n    pass\n"
        "setup(install_requires=open(name).read())",
        "R = ['a'] + other\nsetup(install_requires=R)",
        "R = ['a']\nR += other\nsetup(install_requires=R)",
        "class C:\n    pass\nsetup(install_requires=C)",
    ],
)
def test_setup_scripts_whose_requirements_cannot_be_known(body: str) -> None:
    source = "from setuptools import setup\n" + body + "\n"
    found = read({"setup.py": source})
    assert isinstance(found, Unreadable), found
