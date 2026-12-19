"""Unit tests for Windows / MSVC integration via ksp-bootstraps."""

from __future__ import annotations

from pathlib import Path

import pytest

from ksp_bootstraps.bootstrap import MsvcProjectDelegate as MsvcDelegateProtocol
from ksproject import KSProjectCLI
from ksproject_utils.msvc.msvc_project import MsvcProject, MsvcProjectError
from ksproject_utils.pyproject_init import PyProjectInitKeys
from ksproject_utils.pyproject_toml import KivySchoolData, PyProjectToml


def _write_windows_project(root: Path, name: str = "demo-win", extra_win: str = "") -> Path:
    keys = PyProjectInitKeys(name)
    header = (
        "[project]\n"
        f'name = "{keys.module_name}"\n'
        'version = "0.2.0"\n'
        'description = "Win test"\n'
        'authors = [{ name = "Dev" }]\n'
        'requires-python = ">=3.13"\n'
        "dependencies = []\n\n"
    )
    pyproject = root / "pyproject.toml"
    pyproject.write_text(header + keys.output() + extra_win, encoding="utf-8")
    return pyproject


def test_windows_init_keys_roundtrip(tmp_path: Path) -> None:
    pyproject = _write_windows_project(tmp_path)
    pp = PyProjectToml(str(pyproject))
    ks = pp.tool.kivy_school
    assert ks is not None
    assert ks.windows is not None
    assert ks.windows.python_version == "3.13.5"
    assert ks.windows.byte_compile_python is True
    assert ks.windows.require_admin is False
    assert ks.windows.include_tkinter is False


def test_windows_data_include_files_parsing() -> None:
    w = KivySchoolData.WindowsData(
        {
            "icon": "assets/app.ico",
            "python_version": "3.13.8",
            "require_admin": True,
            "byte_compile_python": False,
            "include_tkinter": True,
            "include_files": [
                ["data", "a.txt", "b.txt"],
                ["cfg", ["c.toml", "d.toml"]],
            ],
            "pre_build": "scripts/pre.py",
            "post_build": "scripts/post.py",
        }
    )
    assert w.icon == "assets/app.ico"
    assert w.python_version == "3.13.8"
    assert w.require_admin is True
    assert w.byte_compile_python is False
    assert w.include_tkinter is True
    assert w.include_files == [
        ("data", ["a.txt", "b.txt"]),
        ("cfg", ["c.toml", "d.toml"]),
    ]
    assert w.pre_build == Path("scripts/pre.py")
    assert w.post_build == Path("scripts/post.py")


def test_msvc_project_missing_pyproject(tmp_path: Path) -> None:
    with pytest.raises(MsvcProjectError, match="No pyproject.toml"):
        MsvcProject(tmp_path)


def test_msvc_project_missing_windows_section(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\n\n[tool.kivy-school]\napp_name = "demo"\n',
        encoding="utf-8",
    )
    with pytest.raises(MsvcProjectError, match=r"\[tool\.kivy-school\.windows\]"):
        MsvcProject(tmp_path)


def test_msvc_project_delegate_and_generate(tmp_path: Path) -> None:
    _write_windows_project(tmp_path)
    project = MsvcProject(tmp_path)
    assert isinstance(project.delegate, MsvcDelegateProtocol)
    assert project.delegate.py_version == "3.13.5"

    env_dir = project.build_dir / "windows_env"
    pkg_dir = env_dir / "Lib" / "site-packages" / "demo_win"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
    (pkg_dir / "__main__.py").write_text("print('ok')\n", encoding="utf-8")

    project.generate(fmt="standalone", variant="debug")
    assert (project.build_dir / "main.c").is_file()
    assert (project.build_dir / "resources.rc").is_file()
    assert (project.build_dir / "payload.zip").is_file()


def test_cli_parses_windows_commands() -> None:
    cli = KSProjectCLI()
    args = cli.parser.parse_args(["windows", "build"])
    assert args.subsystem == "windows"
    assert args.command == "build"
    assert args.variant == "release"
    assert args.format == "standalone"
    assert args.clean is False

    args = cli.parser.parse_args(
        ["windows", "build", "debug", "--format", "payload", "--clean"]
    )
    assert args.variant == "debug"
    assert args.format == "payload"
    assert args.clean is True

    args = cli.parser.parse_args(["windows", "run"])
    assert args.subsystem == "windows"
    assert args.command == "run"
