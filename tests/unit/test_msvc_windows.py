"""Unit tests for Windows / MSVC integration via ksp-bootstraps."""

from __future__ import annotations

from pathlib import Path

import pytest

from ksp_bootstraps.bootstrap import MsvcProjectDelegate as MsvcDelegateProtocol
from ksproject import KSProjectCLI
from ksproject_utils.msvc.msvc_project import MsvcProject, MsvcProjectError
from ksproject_utils.pyproject_init import PyProjectInitKeys
from ksproject_utils.pyproject_toml import KivySchoolData, PyProjectToml

_KSP_BOOTSTRAPS_DEV = (
    "[dependency-groups]\n"
    'dev = ["ksp-bootstraps @ git+https://github.com/kivy-school/ksp-bootstraps@master"]\n\n'
)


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
        + _KSP_BOOTSTRAPS_DEV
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

    args = cli.parser.parse_args(["windows", "installer"])
    assert args.command == "installer"
    assert args.variant == "release"
    assert args.installer_path is None
    assert args.clean is False

    args = cli.parser.parse_args(
        [
            "windows",
            "installer",
            "debug",
            "--installer-path",
            "C:/tools/CarbonInstaller",
            "--clean",
        ]
    )
    assert args.variant == "debug"
    assert args.installer_path == Path("C:/tools/CarbonInstaller")
    assert args.clean is True

    args = cli.parser.parse_args(["windows", "run"])
    assert args.subsystem == "windows"
    assert args.command == "run"


def _make_fake_carbon_installer(root: Path) -> Path:
    inst = root / "CarbonInstaller"
    pkg = inst / "src" / "carboninstaller"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "__main__.py").write_text("", encoding="utf-8")
    (inst / ".venv").mkdir()
    (inst / "pyproject.toml").write_text(
        '[project]\nname = "carboninstaller"\nversion = "0.1.0"\n\n'
        + _KSP_BOOTSTRAPS_DEV
        + '[tool.kivy-school]\napp_name = "CarbonInstaller"\nbootstrap = "kivy"\n\n'
        '[tool.kivy-school.windows]\npython_version = "3.13.5"\n',
        encoding="utf-8",
    )
    return inst


def test_build_installer_requires_payload(tmp_path: Path) -> None:
    _write_windows_project(tmp_path)
    project = MsvcProject(tmp_path)
    with pytest.raises(MsvcProjectError, match="build --format payload"):
        project.build_installer()


def test_resolve_installer_dir_env_and_explicit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    _write_windows_project(app_dir)
    fake_inst = _make_fake_carbon_installer(tmp_path)

    project = MsvcProject(app_dir)
    assert project._resolve_installer_dir(fake_inst) == fake_inst.resolve()

    monkeypatch.setenv("CARBONINSTALLER_PATH", str(fake_inst))
    assert project._resolve_installer_dir() == fake_inst.resolve()


def test_build_installer_stages_injects_and_copies_setup_exe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import zipfile

    app_dir = tmp_path / "app"
    app_dir.mkdir()
    _write_windows_project(
        app_dir,
        name="My-App",
        extra_win='require_admin = true\n',
    )
    (app_dir / "LICENSE.txt").write_text("MIT\n", encoding="utf-8")
    (app_dir / "PRIVACY.md").write_text("No tracking\n", encoding="utf-8")
    (app_dir / "TERMS").write_text("Be nice\n", encoding="utf-8")
    fake_inst = _make_fake_carbon_installer(tmp_path)

    project = MsvcProject(app_dir)
    project.build_dir.mkdir(parents=True)
    with zipfile.ZipFile(project.build_dir / "payload.zip", "w") as zf:
        zf.writestr("Lib/site-packages/my_app/__main__.py", "print('hi')\n")
    (project.build_dir / "metadata.toml").write_text(
        '[app]\nname = "My-App"\nversion = "0.2.0"\nentrypoint = "my_app"\n\n'
        '[installer]\ninstall_dir = "%PROGRAMFILES%\\\\my_app"\nextract_dir = "env"\nlicense_file = "LICENSE.txt"\n',
        encoding="utf-8",
    )
    (project.build_dir / "My-App.exe").write_bytes(b"APP-EXE")
    (project.build_dir / "icon.ico").write_bytes(b"ICON")

    def fake_install_env(self: MsvcProject) -> Path:
        env_dir = self.build_dir / "windows_env"
        pkg_dir = env_dir / "Lib" / "site-packages" / "carboninstaller"
        pkg_dir.mkdir(parents=True, exist_ok=True)
        (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
        (pkg_dir / "__main__.py").write_text("", encoding="utf-8")
        return env_dir

    def fake_assemble(
        self: MsvcProject,
        fmt: str = "standalone",
        variant: str = "release",
        clean: bool = False,
        sign: bool = True,
    ) -> Path:
        assert fmt == "standalone"
        assert variant == "debug"
        assert sign is False
        assert self.pyproject.project.name == "carboninstaller"
        assert self.pyproject.data["project"]["version"] == "0.2.0"
        assert self.pyproject.data["project"]["description"] == "My-App Setup"
        assert self.pyproject.data["project"]["authors"] == [{"name": "Dev"}]
        assert self.app_name == "My-App-setup"
        assert self.windows_data.require_admin is True

        staging = project.build_dir / "installer_build"
        assert not (staging / ".venv").exists()
        data_dir = (
            self.build_dir
            / "windows_env"
            / "Lib"
            / "site-packages"
            / "carboninstaller"
            / "data"
        )
        assert (data_dir / "payload.zip").is_file()
        assert (data_dir / "metadata.toml").is_file()
        assert (data_dir / "My-App.exe").is_file()
        assert (data_dir / "icon.ico").is_file()
        assert (data_dir / "LICENSE.txt").is_file()
        assert (data_dir / "PRIVACY.md").is_file()
        assert (data_dir / "TERMS").is_file()
        assert (data_dir / "uninstall.exe").is_file()

        with zipfile.ZipFile(self.build_dir / "payload.zip") as zf:
            names = set(zf.namelist())
        assert "Lib/site-packages/carboninstaller/data/payload.zip" in names
        assert "Lib/site-packages/carboninstaller/data/metadata.toml" in names
        assert "Lib/site-packages/carboninstaller/data/My-App.exe" in names
        assert "Lib/site-packages/carboninstaller/data/LICENSE.txt" in names
        assert "Lib/site-packages/carboninstaller/data/PRIVACY.md" in names
        assert "Lib/site-packages/carboninstaller/data/TERMS" in names
        assert "Lib/site-packages/carboninstaller/data/icon.ico" in names
        assert "Lib/site-packages/carboninstaller/data/uninstall.exe" in names

        staged_meta = (data_dir / "metadata.toml").read_text(encoding="utf-8")
        assert 'license_file = "LICENSE.txt"' in staged_meta
        assert 'privacy_file = "PRIVACY.md"' in staged_meta
        assert 'terms_file = "TERMS"' in staged_meta

        exe = self.build_dir / f"{self.app_name}.exe"
        exe.write_bytes(b"SETUP-EXE")
        return exe

    def fake_uninstaller(
        self: MsvcProject, icon_path: Path | None = None, require_admin: bool = True
    ) -> Path:
        assert icon_path == project.build_dir / "icon.ico"
        assert require_admin is True
        exe = self.build_dir / "uninstall.exe"
        exe.write_bytes(b"UNINST-EXE")
        return exe

    monkeypatch.setattr(MsvcProject, "assemble_uninstaller", fake_uninstaller)
    monkeypatch.setattr(MsvcProject, "install_to_embedded_env", fake_install_env)
    monkeypatch.setattr(MsvcProject, "msvc_assemble", fake_assemble)

    output = project.build_installer(variant="debug", installer_path=fake_inst)
    assert output == project.build_dir / "installer" / "debug" / "My-App-setup.exe"
    assert output.read_bytes() == b"SETUP-EXE"
    assert not (project.build_dir / "installer_build").exists()

    # Confirm the original CarbonInstaller checkout was not modified
    assert not (fake_inst / "src" / "carboninstaller" / "data").exists()
    assert 'app_name = "CarbonInstaller"' in (fake_inst / "pyproject.toml").read_text(
        encoding="utf-8"
    )


def test_build_installer_venv_mode_outputs_to_release_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib.metadata
    import importlib.util
    import zipfile
    from types import SimpleNamespace

    app_dir = tmp_path / "app"
    app_dir.mkdir()
    _write_windows_project(app_dir, name="MyApp")

    fake_pkg = tmp_path / "site_packages" / "carboninstaller"
    fake_pkg.mkdir(parents=True)
    (fake_pkg / "__init__.py").write_text("", encoding="utf-8")
    (fake_pkg / "app.py").write_text("# installer\n", encoding="utf-8")

    project = MsvcProject(app_dir)
    project.build_dir.mkdir(parents=True)
    with zipfile.ZipFile(project.build_dir / "payload.zip", "w") as zf:
        zf.writestr("Lib/site-packages/myapp/__main__.py", "print('hi')\n")
    (project.build_dir / "metadata.toml").write_text(
        '[app]\nname = "MyApp"\nversion = "1.0.0"\nentrypoint = "myapp"\n\n'
        '[installer]\ninstall_dir = "%LOCALAPPDATA%\\\\Programs\\\\myapp"\nextract_dir = "env"\n',
        encoding="utf-8",
    )

    monkeypatch.setattr(MsvcProject, "_resolve_installer_dir", lambda self, _p=None: None)
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name: SimpleNamespace(submodule_search_locations=[str(fake_pkg)])
        if name == "carboninstaller"
        else None,
    )
    monkeypatch.setattr(
        importlib.metadata,
        "distribution",
        lambda name: SimpleNamespace(
            version="0.1.0",
            requires=["kivy==2.3.2", "carbonkivy", "pytest; extra == 'dev'"],
        ),
    )

    def fake_install_env(self: MsvcProject) -> Path:
        env_dir = self.build_dir / "windows_env"
        pkg_dir = env_dir / "Lib" / "site-packages" / "carboninstaller"
        pkg_dir.mkdir(parents=True, exist_ok=True)
        (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
        (pkg_dir / "__main__.py").write_text("", encoding="utf-8")
        return env_dir

    def fake_assemble(
        self: MsvcProject,
        fmt: str = "standalone",
        variant: str = "release",
        clean: bool = False,
        sign: bool = True,
    ) -> Path:
        assert variant == "release"
        assert sign is False
        assert self.windows_data.require_admin is True
        staging = project.build_dir / "installer_build"
        assert (staging / "src" / "carboninstaller" / "app.py").is_file()
        staged_toml = (staging / "pyproject.toml").read_text(encoding="utf-8")
        assert 'kivy==2.3.2' in staged_toml
        assert 'carbonkivy' in staged_toml
        assert "pytest" not in staged_toml
        exe = self.build_dir / f"{self.app_name}.exe"
        exe.write_bytes(b"SETUP-RELEASE-EXE")
        return exe

    def fake_uninstaller(
        self: MsvcProject, icon_path: Path | None = None, require_admin: bool = True
    ) -> Path:
        exe = self.build_dir / "uninstall.exe"
        exe.write_bytes(b"UNINST-EXE")
        return exe

    monkeypatch.setattr(MsvcProject, "assemble_uninstaller", fake_uninstaller)
    monkeypatch.setattr(MsvcProject, "install_to_embedded_env", fake_install_env)
    monkeypatch.setattr(MsvcProject, "msvc_assemble", fake_assemble)

    output = project.build_installer()
    assert output == project.build_dir / "installer" / "release" / "MyApp-setup.exe"
    assert output.read_bytes() == b"SETUP-RELEASE-EXE"
    assert not (project.build_dir / "installer_build").exists()


def test_build_installer_raises_when_carboninstaller_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib.util

    app_dir = tmp_path / "app"
    app_dir.mkdir()
    _write_windows_project(app_dir, name="MyApp")
    project = MsvcProject(app_dir)
    project.build_dir.mkdir(parents=True)
    (project.build_dir / "payload.zip").write_bytes(b"zip")
    (project.build_dir / "metadata.toml").write_text('[app]\nname = "MyApp"\n', encoding="utf-8")

    monkeypatch.setattr(MsvcProject, "_resolve_installer_dir", lambda self, _p=None: None)
    monkeypatch.setattr(importlib.util, "find_spec", lambda _name: None)

    with pytest.raises(MsvcProjectError, match="not installed"):
        project.build_installer()


def _make_embed_zip_bytes() -> bytes:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("python.exe", b"MZ")
        zf.writestr("python313._pth", "python313.zip\n.\n")
    return buf.getvalue()


def test_provision_embeddable_python_caches_and_reuses_zip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io
    import urllib.request

    from ksproject_utils.msvc.cpython_windows import (
        embeddable_python_cache_root,
        provision_embeddable_python,
    )

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    payload = _make_embed_zip_bytes()
    calls: list[str] = []

    def fake_urlopen(url: str):
        calls.append(url)
        return io.BytesIO(payload)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    build_1 = tmp_path / "build1"
    env_1 = provision_embeddable_python(build_1, "3.13.5")
    cached_zip = embeddable_python_cache_root() / "python-3.13.5-embed-amd64.zip"
    assert cached_zip == fake_home / ".kivyschool" / "python-embed" / "python-3.13.5-embed-amd64.zip"
    assert cached_zip.is_file()
    assert len(calls) == 1
    assert (env_1 / "python.exe").is_file()
    assert not (env_1 / "python313._pth").exists()

    # Second project / installer staging reuses the cached zip with zero network calls.
    build_2 = tmp_path / "build2"
    env_2 = provision_embeddable_python(build_2, "3.13.5")
    assert len(calls) == 1
    assert (env_2 / "python.exe").is_file()
    assert not (env_2 / "python313._pth").exists()

    # Existing populated windows_env short-circuits completely.
    env_2_again = provision_embeddable_python(build_2, "3.13.5")
    assert env_2_again == env_2
    assert len(calls) == 1


def test_provision_embeddable_python_redownloads_corrupt_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io
    import urllib.request

    from ksproject_utils.msvc.cpython_windows import provision_embeddable_python

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    cached_zip = cache_dir / "python-3.13.5-embed-amd64.zip"
    cached_zip.write_bytes(b"not a zip")

    payload = _make_embed_zip_bytes()
    calls: list[str] = []

    def fake_urlopen(url: str):
        calls.append(url)
        return io.BytesIO(payload)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    env_dir = provision_embeddable_python(tmp_path / "build", "3.13.5", cache_dir=cache_dir)
    assert len(calls) == 1
    assert (env_dir / "python.exe").is_file()
    assert cached_zip.read_bytes() == payload


def test_provision_embeddable_python_cleans_part_file_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io
    import urllib.request

    from ksproject_utils.msvc.cpython_windows import (
        MsvcPythonError,
        provision_embeddable_python,
    )

    cache_dir = tmp_path / "cache"
    build_dir = tmp_path / "build"

    monkeypatch.setattr(urllib.request, "urlopen", lambda _url: io.BytesIO(b"<html>404</html>"))

    with pytest.raises(MsvcPythonError, match="not a valid zip"):
        provision_embeddable_python(build_dir, "3.13.5", cache_dir=cache_dir)

    assert not (cache_dir / "python-3.13.5-embed-amd64.zip").exists()
    assert not (cache_dir / "python-3.13.5-embed-amd64.zip.part").exists()
    assert not (build_dir / "windows_env").exists()


def test_windows_data_signing_fields_parsing() -> None:
    w = KivySchoolData.WindowsData(
        {
            "publisher": "Acme Corp",
            "sign_cert_thumbprint": "ABCDEF1234",
            "sign_cert_file": "certs/code.pfx",
            "sign_subject_name": "Acme Corp",
            "sign_timestamp_url": "http://timestamp.sectigo.com",
            "sign_password_env": "PFX_PASS",
        }
    )
    assert w.publisher == "Acme Corp"
    assert w.sign_cert_thumbprint == "ABCDEF1234"
    assert w.sign_cert_file == Path("certs/code.pfx")
    assert w.sign_subject_name == "Acme Corp"
    assert w.sign_timestamp_url == "http://timestamp.sectigo.com"
    assert w.sign_password_env == "PFX_PASS"


def test_sign_executable_skips_when_unconfigured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_windows_project(tmp_path)
    project = MsvcProject(tmp_path)
    exe = tmp_path / "app.exe"
    exe.write_bytes(b"MZ")
    for var in (
        "KSP_SIGN_CERT_FILE",
        "KSP_SIGN_THUMBPRINT",
        "KSP_SIGN_SUBJECT_NAME",
    ):
        monkeypatch.delenv(var, raising=False)
    assert project._sign_executable(exe) is False


def test_sign_executable_invokes_signtool_with_thumbprint_and_env_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess
    from types import SimpleNamespace

    _write_windows_project(tmp_path, name="SignApp")
    project = MsvcProject(tmp_path)
    exe = tmp_path / "SignApp.exe"
    exe.write_bytes(b"MZ")
    fake_signtool = tmp_path / "signtool.exe"
    fake_signtool.write_bytes(b"ST")

    captured: list[list[str]] = []

    def fake_run(cmd, capture_output=False, text=False):
        captured.append(list(cmd))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setenv("KSP_SIGN_THUMBPRINT", "DEADBEEF")
    monkeypatch.setattr(MsvcProject, "_find_signtool", lambda self: fake_signtool)
    monkeypatch.setattr(subprocess, "run", fake_run)

    assert project._sign_executable(exe) is True
    assert captured == [
        [
            str(fake_signtool),
            "sign",
            "/fd",
            "SHA256",
            "/tr",
            "http://timestamp.digicert.com",
            "/td",
            "SHA256",
            "/d",
            "SignApp",
            "/sha1",
            "DEADBEEF",
            str(exe),
        ]
    ]


def test_sign_executable_pfx_redacts_password_and_missing_signtool_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import subprocess
    from types import SimpleNamespace

    _write_windows_project(
        tmp_path,
        name="PfxApp",
        extra_win='sign_cert_file = "cert.pfx"\nsign_password_env = "TEST_PFX_PW"\n',
    )
    (tmp_path / "cert.pfx").write_bytes(b"PFX")
    project = MsvcProject(tmp_path)
    exe = tmp_path / "PfxApp.exe"
    exe.write_bytes(b"MZ")

    monkeypatch.setenv("TEST_PFX_PW", "super-secret-pw")
    monkeypatch.setattr(MsvcProject, "_find_signtool", lambda self: None)
    with pytest.raises(MsvcProjectError, match="signtool.exe"):
        project._sign_executable(exe)

    fake_signtool = tmp_path / "signtool.exe"
    fake_signtool.write_bytes(b"ST")
    captured: list[list[str]] = []

    def fake_run(cmd, capture_output=False, text=False):
        captured.append(list(cmd))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(MsvcProject, "_find_signtool", lambda self: fake_signtool)
    monkeypatch.setattr(subprocess, "run", fake_run)

    assert project._sign_executable(exe) is True
    assert "/p" in captured[0]
    assert "super-secret-pw" in captured[0]
    out = capsys.readouterr().out
    assert "super-secret-pw" not in out
    assert "***" in out


def test_stamp_installer_does_not_copy_signing_keys(tmp_path: Path) -> None:
    _write_windows_project(
        tmp_path,
        name="StampedApp",
        extra_win='publisher = "Acme LLC"\nsign_cert_thumbprint = "ABCDEF"\n',
    )
    project = MsvcProject(tmp_path)
    staged_toml = tmp_path / "staged.toml"
    data = {"project": {"name": "carboninstaller"}}
    project._stamp_installer_pyproject(staged_toml, data)
    written = staged_toml.read_text(encoding="utf-8")
    assert 'name = "carboninstaller"' in written
    assert 'version = "0.2.0"' in written
    assert 'description = "StampedApp Setup"' in written
    assert 'publisher = "Acme LLC"' in written
    assert "sign_cert_thumbprint" not in written