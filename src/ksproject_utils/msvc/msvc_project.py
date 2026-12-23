"""High-level Windows MSVC project orchestrator.

Single entrypoint used by both CLI and GUI: instantiate with a project path,
then call `build()` or `run()`.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import os
import shutil
import subprocess
import sys
import tomllib
from os import environ
from pathlib import Path

import toml
from ksp_bootstraps.bootstrap import BootstrapProtocol
from ksp_bootstraps.bootstraps import get_bootstrap
from ksp_bootstraps.tools import resolve_module_name

from ..pyproject_toml import KivySchoolData, PyProjectToml
from ..tools import get_uv
from .cpython_windows import provision_embeddable_python

_INSTALLER_IGNORE_NAMES = {
    ".git",
    ".venv",
    "project_dist",
    ".kivyschool",
    "__pycache__",
    "tests",
    ".pytest_cache",
    ".mypy_cache",
}


class MsvcProjectError(Exception):
    pass


class MsvcProjectDelegate:
    working_dir: Path
    build_dir: Path
    data: KivySchoolData.WindowsData

    def __init__(
        self,
        working_dir: Path,
        build_dir: Path,
        data: KivySchoolData.WindowsData,
    ) -> None:
        self.working_dir = working_dir
        self.build_dir = build_dir
        self.data = data

    @property
    def py_version(self) -> str:
        return self.data.python_version or "3.13.5"

    def install_cpython(self) -> Path:
        return provision_embeddable_python(self.build_dir, self.py_version)


class MsvcProject:
    bootstrap: BootstrapProtocol
    delegate: MsvcProjectDelegate
    pyproject: PyProjectToml

    def __init__(self, project_path: Path = Path.cwd()) -> None:
        self.project_path = Path(project_path).resolve()
        if not (self.project_path / "pyproject.toml").is_file():
            raise MsvcProjectError(f"No pyproject.toml found at {self.project_path}")

        self.pyproject = PyProjectToml(str(self.project_path / "pyproject.toml"))

        kivy_school = self.pyproject.tool.kivy_school
        if kivy_school is None or kivy_school.windows is None:
            raise MsvcProjectError(
                "[tool.kivy-school.windows] section is missing in pyproject.toml"
            )

        self.windows_data = kivy_school.windows
        self.delegate = MsvcProjectDelegate(
            self.project_path,
            self.build_dir,
            self.windows_data,
        )
        self.bootstrap = get_bootstrap(
            name=kivy_school.bootstrap,
            pyproject=self.pyproject,
            delegate=self.delegate,
        )

    @property
    def build_dir(self) -> Path:
        return self.project_path / "project_dist" / "windows"

    @property
    def app_name(self) -> str:
        kivy_school = self.pyproject.tool.kivy_school
        if kivy_school is not None and getattr(kivy_school, "app_name", None):
            return str(kivy_school.app_name)
        return self.pyproject.project.name

    def platform_pre_build_script(self) -> None:
        script = self.windows_data.pre_build
        env = {**environ}

        if script:
            cur = Path.cwd()
            env["WHEELHOUSE"] = f"{cur / 'wheelhouse'}"
            match script.suffix:
                case ".py":
                    uv = get_uv()
                    if uv is None:
                        raise MsvcProjectError(
                            "`uv` not found in PATH; install uv to run Python pre-build scripts"
                        )
                    subprocess.run(
                        [uv, "run", str(script.absolute())], check=True, env=env
                    )
                case _:
                    subprocess.run([str(script.absolute())], check=True, env=env)

    def install_to_embedded_env(self) -> Path:
        """Downloads embeddable Python and installs the project and deps into it via uv --prefix."""
        env_dir = self.delegate.install_cpython()

        uv = get_uv()
        if uv is None:
            raise MsvcProjectError(
                "`uv` not found in PATH; install uv to install Windows dependencies"
            )

        print("[ksproject] Installing dependencies into embedded environment...")
        subprocess.check_call(
            [
                uv,
                "pip",
                "install",
                str(self.project_path),
                "--prefix",
                str(env_dir),
            ]
        )
        return env_dir

    def generate(self, fmt: str = "standalone", variant: str = "release") -> None:
        """Write MSVC files, modify the python env, and optionally zip payload."""
        self.bootstrap.generate(platform="windows", fmt=fmt, variant=variant)

    def _find_msvc_vcvars(self) -> Path:
        """Locate vcvars64.bat via vswhere.exe."""
        vswhere = (
            Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"))
            / "Microsoft Visual Studio/Installer/vswhere.exe"
        )
        if not vswhere.exists():
            raise MsvcProjectError(
                "Visual Studio Installer not found. Please install MSVC Build Tools."
            )

        result = subprocess.run(
            [str(vswhere), "-latest", "-property", "installationPath"],
            capture_output=True,
            text=True,
            check=True,
        )
        vs_path = Path(result.stdout.strip())
        vcvars = vs_path / "VC/Auxiliary/Build/vcvars64.bat"

        if not vcvars.exists():
            raise MsvcProjectError(
                f"vcvars64.bat not found at {vcvars}. Ensure C++ workloads are installed."
            )
        return vcvars

    def _app_metadata(self) -> tuple[str, str, str]:
        """Return ``(version, publisher, description)`` for VERSIONINFO resources."""
        project_data = getattr(self.pyproject, "data", {}).get("project", {})
        version = str(project_data.get("version") or "1.0.0")
        authors = project_data.get("authors") or []
        author_name = (
            str(authors[0].get("name", ""))
            if authors and isinstance(authors[0], dict)
            else ""
        )
        publisher = str(self.windows_data.publisher or author_name)
        description = str(project_data.get("description") or self.app_name)
        return version, publisher, description

    def _find_signtool(self) -> Path | None:
        """Locate Windows SDK ``signtool.exe`` on PATH or under Windows Kits."""
        found = shutil.which("signtool.exe") or shutil.which("signtool")
        if found:
            return Path(found)
        for env_var in ("ProgramFiles(x86)", "ProgramFiles"):
            root = os.environ.get(env_var)
            if not root:
                continue
            kits_bin = Path(root) / "Windows Kits" / "10" / "bin"
            if not kits_bin.is_dir():
                continue
            candidates = sorted(
                kits_bin.glob("*/x64/signtool.exe"),
                reverse=True,
            )
            if candidates:
                return candidates[0]
        return None

    def _sign_executable(self, exe_path: Path) -> bool:
        """Sign ``exe_path`` with Authenticode via ``signtool.exe`` if configured.

        Checks ``[tool.kivy-school.windows]`` signing keys first, then falls back
        to ``KSP_SIGN_CERT_FILE`` / ``KSP_SIGN_THUMBPRINT`` / ``KSP_SIGN_SUBJECT_NAME``.
        Returns ``True`` if signed, ``False`` if signing is not configured.
        """
        cert_file: Path | None = self.windows_data.sign_cert_file
        thumbprint: str | None = self.windows_data.sign_cert_thumbprint
        subject_name: str | None = self.windows_data.sign_subject_name

        if not (cert_file or thumbprint or subject_name):
            env_cert = os.environ.get("KSP_SIGN_CERT_FILE")
            cert_file = Path(env_cert) if env_cert else None
            thumbprint = os.environ.get("KSP_SIGN_THUMBPRINT") or None
            subject_name = os.environ.get("KSP_SIGN_SUBJECT_NAME") or None

        if not (cert_file or thumbprint or subject_name):
            return False

        signtool = self._find_signtool()
        if signtool is None:
            raise MsvcProjectError(
                "Code signing is configured, but signtool.exe was not found. "
                "Install the Windows 10/11 SDK or add signtool.exe to PATH."
            )

        timestamp_url = (
            os.environ.get("KSP_SIGN_TIMESTAMP_URL")
            or self.windows_data.sign_timestamp_url
            or "http://timestamp.digicert.com"
        )
        cmd = [
            str(signtool),
            "sign",
            "/fd",
            "SHA256",
            "/tr",
            timestamp_url,
            "/td",
            "SHA256",
            "/d",
            self.app_name,
        ]
        log_cmd = list(cmd)

        if cert_file is not None:
            resolved_cert = (
                cert_file if cert_file.is_absolute() else self.project_path / cert_file
            )
            if not resolved_cert.is_file():
                raise MsvcProjectError(f"Signing certificate not found: {resolved_cert}")
            cmd.extend(["/f", str(resolved_cert)])
            log_cmd.extend(["/f", str(resolved_cert)])
            pw_env = self.windows_data.sign_password_env
            if pw_env and os.environ.get(pw_env):
                cmd.extend(["/p", os.environ[pw_env]])
                log_cmd.extend(["/p", "***"])
        elif thumbprint:
            cmd.extend(["/sha1", thumbprint])
            log_cmd.extend(["/sha1", thumbprint])
        elif subject_name:
            cmd.extend(["/n", subject_name])
            log_cmd.extend(["/n", subject_name])

        cmd.append(str(exe_path))
        log_cmd.append(str(exe_path))

        print(f"[ksproject] Signing {exe_path.name}: {' '.join(log_cmd)}")
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()
            raise MsvcProjectError(
                f"signtool failed for {exe_path.name} (exit {result.returncode}): {detail}"
            )
        return True

    def msvc_assemble(
        self,
        fmt: str = "standalone",
        variant: str = "release",
        clean: bool = False,
        sign: bool = True,
    ) -> Path:
        """Locates the local Visual Studio compiler, grabs host Python headers, and links the executable."""
        import sysconfig
        import time

        start_time = time.time()
        vcvars = self._find_msvc_vcvars()

        python_include = Path(sysconfig.get_path("include"))
        python_base = Path(
            sysconfig.get_config_var("installed_base") or sys.base_prefix
        )
        python_libs = python_base / "libs"

        if not python_include.exists() or not python_libs.exists():
            raise MsvcProjectError(
                f"Cannot find host Python headers at {python_include}. Ensure Python was installed with 'Download debugging symbols' and 'Download debug binaries' checked."
            )

        app_name = self.app_name
        output_exe = f"{app_name}.exe"

        require_admin = getattr(self.windows_data, "require_admin", False)
        manifest_flag = (
            "/MANIFESTUAC:\"level='requireAdministrator' uiAccess='false'\""
            if require_admin
            else ""
        )

        subsystem = "WINDOWS" if variant == "release" else "CONSOLE"

        format_macro = (
            "/D KSP_FORMAT_DIRECTORY"
            if fmt in ("directory", "payload")
            else "/D KSP_FORMAT_STANDALONE"
        )

        py_ver = self.delegate.py_version
        py_dll_ver = py_ver.replace(".", "")[:3]

        cmd = f"""call "{vcvars}" && cd /d "{self.build_dir}" && rc.exe resources.rc && cl.exe main.c resources.res {format_macro} /I"{python_include}" /link /LIBPATH:"{python_libs}" python{py_dll_ver}.lib python3.lib user32.lib delayimp.lib /DELAYLOAD:python{py_dll_ver}.dll /DELAYLOAD:python3.dll /SUBSYSTEM:{subsystem} {manifest_flag} /OUT:"{output_exe}" """

        print(f"\nBuild with: {cmd.strip()}\n")
        use_shell = sys.platform == "win32"
        compile_result = subprocess.run(cmd, shell=use_shell, env=os.environ.copy())

        if compile_result.returncode != 0:
            raise MsvcProjectError(
                f"MSVC compilation failed with code {compile_result.returncode}"
            )

        exe_path = self.build_dir / output_exe
        if not exe_path.exists():
            raise MsvcProjectError(f"Expected executable not found at {exe_path}")

        if sign:
            self._sign_executable(exe_path)

        elapsed_seconds = time.time() - start_time
        mins, secs = divmod(elapsed_seconds, 60)

        if mins > 0:
            time_str = f"{int(mins)}m {secs:.1f}s"
        else:
            time_str = f"{secs:.1f}s"

        print(f"\nBUILD SUCCESSFUL in {time_str}")

        return exe_path

    def build(
        self, fmt: str = "standalone", variant: str = "release", clean: bool = False
    ) -> Path:
        """Run full pipeline: pre-build -> pip install -> generate -> msvc compile."""
        self.platform_pre_build_script()
        self.install_to_embedded_env()
        self.generate(fmt, variant)
        return self.msvc_assemble(fmt, variant, clean=clean)

    def _resolve_installer_dir(self, installer_path: Path | None = None) -> Path | None:
        """Locate a local CarbonInstaller directory, or return None to install from PyPI."""
        candidates: list[Path] = []
        if installer_path is not None:
            resolved = Path(installer_path).expanduser().resolve()
            if not (
                (resolved / "pyproject.toml").is_file()
                and (resolved / "src" / "carboninstaller").is_dir()
            ):
                raise MsvcProjectError(
                    f"Invalid CarbonInstaller path: {resolved} "
                    "(expected pyproject.toml and src/carboninstaller/)."
                )
            return resolved
        if self.windows_data.installer_path is not None:
            cfg_path = self.windows_data.installer_path
            if not cfg_path.is_absolute():
                cfg_path = self.project_path / cfg_path
            candidates.append(cfg_path)
        env_path = os.environ.get("CARBONINSTALLER_PATH")
        if env_path:
            candidates.append(Path(env_path))

        # Sibling checkout next to the ksproject repository root (e.g. kivyschool/CarbonInstaller).
        repo_parents = Path(__file__).resolve().parents
        if len(repo_parents) > 4:
            candidates.append(repo_parents[4] / "CarbonInstaller")

        for candidate in candidates:
            resolved = candidate.expanduser().resolve()
            if (resolved / "pyproject.toml").is_file() and (
                resolved / "src" / "carboninstaller"
            ).is_dir():
                return resolved

        return None

    def _stamp_installer_pyproject(self, pyproject_path: Path, data: dict) -> None:
        """Apply user app metadata onto the staged CarbonInstaller pyproject.toml."""
        version, publisher, _description = self._app_metadata()
        proj_cfg = data.setdefault("project", {})
        proj_cfg["version"] = version
        proj_cfg["description"] = f"{self.app_name} Setup"
        if publisher:
            proj_cfg["authors"] = [{"name": publisher}]

        ks_cfg = data.setdefault("tool", {}).setdefault("kivy-school", {})
        ks_cfg["app_name"] = f"{self.app_name}-setup"
        ks_cfg.setdefault("bootstrap", "kivy")

        win_cfg = ks_cfg.setdefault("windows", {})
        win_cfg["python_version"] = self.delegate.py_version
        win_cfg["require_admin"] = True
        win_cfg["byte_compile_python"] = bool(self.windows_data.byte_compile_python)
        if publisher:
            win_cfg["publisher"] = publisher

        icon_ico = self.build_dir / "icon.ico"
        if icon_ico.is_file():
            win_cfg["icon"] = str(icon_ico.resolve())

        with pyproject_path.open("w", encoding="utf-8") as f:
            toml.dump(data, f)

    def _stage_installed_installer_project(self, clean: bool = False) -> Path:
        """Copy the venv-installed carboninstaller package into project_dist/windows/installer_build."""
        spec = importlib.util.find_spec("carboninstaller")
        if spec is None or not spec.submodule_search_locations:
            raise MsvcProjectError(
                "carboninstaller is not installed in the current environment. "
                "Install it in the venv (e.g. 'uv pip install carboninstaller') "
                "or pass --installer-path."
            )

        pkg_src = Path(next(iter(spec.submodule_search_locations))).resolve()
        staging_dir = self.build_dir / "installer_build"
        if clean and staging_dir.exists():
            shutil.rmtree(staging_dir)
        staging_dir.mkdir(parents=True, exist_ok=True)

        pkg_dest = staging_dir / "src" / "carboninstaller"
        if pkg_dest.exists():
            shutil.rmtree(pkg_dest)
        pkg_dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(
            pkg_src,
            pkg_dest,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"),
        )

        version = "0.1.0"
        deps: list[str] = []
        try:
            dist = importlib.metadata.distribution("carboninstaller")
            version = dist.version
            for req in dist.requires or []:
                marker = req.split(";", 1)[1] if ";" in req else ""
                if "extra" in marker and "==" in marker:
                    continue
                deps.append(req)
        except importlib.metadata.PackageNotFoundError:
            pass

        pyproject_path = staging_dir / "pyproject.toml"
        data = {
            "project": {
                "name": "carboninstaller",
                "version": version,
                "requires-python": ">=3.13",
                "dependencies": deps,
            },
            "build-system": {
                "requires": ["uv_build>=0.11.14,<0.12.0"],
                "build-backend": "uv_build",
            },
        }
        self._stamp_installer_pyproject(pyproject_path, data)
        return staging_dir

    def _stage_installer_project(
        self, installer_src: Path, clean: bool = False
    ) -> Path:
        """Copy CarbonInstaller into project_dist/windows/installer_build and stamp app metadata."""
        staging_dir = self.build_dir / "installer_build"
        if clean and staging_dir.exists():
            shutil.rmtree(staging_dir)
        staging_dir.mkdir(parents=True, exist_ok=True)

        for entry in installer_src.iterdir():
            if entry.name in _INSTALLER_IGNORE_NAMES:
                continue
            dest = staging_dir / entry.name
            if dest.exists():
                if dest.is_dir():
                    shutil.rmtree(dest)
                else:
                    dest.unlink()
            if entry.is_dir():
                shutil.copytree(
                    entry,
                    dest,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"),
                )
            else:
                shutil.copy2(entry, dest)

        pyproject_path = staging_dir / "pyproject.toml"
        data = toml.load(pyproject_path)
        self._stamp_installer_pyproject(pyproject_path, data)
        return staging_dir

    def _inject_installer_payload(
        self, installer_project: "MsvcProject", payload_dir: Path
    ) -> Path:
        """Copy payload.zip, metadata.toml, and companion assets into the staged CarbonInstaller env."""
        pkg_name = resolve_module_name(installer_project.pyproject.project.name)
        data_dir = (
            installer_project.build_dir
            / "windows_env"
            / "Lib"
            / "site-packages"
            / pkg_name
            / "data"
        )
        if data_dir.exists():
            shutil.rmtree(data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)

        payload_zip = payload_dir / "payload.zip"
        metadata_toml = payload_dir / "metadata.toml"
        shutil.copy2(payload_zip, data_dir / "payload.zip")
        shutil.copy2(metadata_toml, data_dir / "metadata.toml")

        for optional_name in (f"{self.app_name}.exe", "icon.ico", "uninstall.exe"):
            src = payload_dir / optional_name
            if src.is_file():
                shutil.copy2(src, data_dir / src.name)

        meta_raw: dict = {}
        meta_installer: dict = {}
        try:
            with metadata_toml.open("rb") as f:
                meta_raw = tomllib.load(f)
            inst_raw = meta_raw.get("installer")
            if isinstance(inst_raw, dict):
                meta_installer = inst_raw
        except Exception:
            pass

        doc_groups = (
            (
                "license_file",
                str(meta_installer.get("license_file") or "LICENSE.txt"),
                ("LICENSE.txt", "LICENSE", "LICENSE.md", "LICENSE.rst"),
            ),
            (
                "privacy_file",
                str(meta_installer.get("privacy_file") or ""),
                (
                    "PRIVACY.txt",
                    "PRIVACY",
                    "PRIVACY.md",
                    "PRIVACY.rst",
                    "PRIVACY_POLICY.txt",
                    "PRIVACY_POLICY.md",
                    "PRIVACY_POLICY",
                ),
            ),
            (
                "terms_file",
                str(meta_installer.get("terms_file") or ""),
                (
                    "TERMS.txt",
                    "TERMS",
                    "TERMS.md",
                    "TERMS.rst",
                    "TERMS_OF_SERVICE.txt",
                    "TERMS_OF_SERVICE.md",
                    "TERMS_OF_SERVICE",
                    "EULA.txt",
                    "EULA",
                    "EULA.md",
                ),
            ),
        )
        meta_updated = False
        for meta_key, configured_rel, defaults in doc_groups:
            candidates = [configured_rel, *defaults]
            found_doc: Path | None = None
            for base in (payload_dir, self.project_path):
                for doc_name in dict.fromkeys(candidates):
                    if not doc_name:
                        continue
                    doc_path = Path(doc_name)
                    candidate = doc_path if doc_path.is_absolute() else base / doc_path
                    if candidate.is_file():
                        found_doc = candidate
                        break
                if found_doc is not None:
                    break
            if found_doc is not None:
                shutil.copy2(found_doc, data_dir / found_doc.name)
                print(f"[ksproject] Bundled {found_doc.name} into installer data.")
                if meta_raw and meta_installer.get(meta_key) != found_doc.name:
                    meta_installer[meta_key] = found_doc.name
                    meta_updated = True

        if meta_updated:
            meta_raw["installer"] = meta_installer
            with (data_dir / "metadata.toml").open("w", encoding="utf-8") as f:
                toml.dump(meta_raw, f)

        return data_dir

    def assemble_uninstaller(
        self, icon_path: Path | None = None, require_admin: bool = True
    ) -> Path:
        """Compile a standalone Win32 uninstall.exe into project_dist/windows/uninstall.exe."""
        from ksp_bootstraps.bootstraps.kivy.msvc_build_files import MsvcBuildFiles

        vcvars = self._find_msvc_vcvars()
        uninst_dir = self.build_dir / "uninstaller_build"
        if uninst_dir.exists():
            shutil.rmtree(uninst_dir)
        uninst_dir.mkdir(parents=True, exist_ok=True)

        version, publisher, _description = self._app_metadata()
        uninst_version_info = {
            "company_name": publisher,
            "file_description": f"{self.app_name} Uninstaller",
            "file_version": version,
            "internal_name": "uninstall",
            "legal_copyright": f"Copyright (c) {publisher}" if publisher else "",
            "original_filename": "uninstall.exe",
            "product_name": self.app_name,
            "product_version": version,
        }
        MsvcBuildFiles.write_uninstall_c(uninst_dir, self.app_name)
        MsvcBuildFiles.write_resources_rc(
            uninst_dir,
            payload_path=None,
            icon_path=icon_path,
            require_admin=require_admin,
            version_info=uninst_version_info,
        )

        manifest_flag = (
            "/MANIFESTUAC:\"level='requireAdministrator' uiAccess='false'\""
            if require_admin
            else ""
        )
        cmd = (
            f'call "{vcvars}" && cd /d "{uninst_dir}" && rc.exe resources.rc '
            f'&& cl.exe /O2 /W3 uninstall.c resources.res /link user32.lib advapi32.lib '
            f'shell32.lib /SUBSYSTEM:WINDOWS {manifest_flag} /OUT:"uninstall.exe"'
        )
        print(f"\n[ksproject] Building uninstall.exe: {cmd}\n")
        use_shell = sys.platform == "win32"
        compile_result = subprocess.run(cmd, shell=use_shell, env=os.environ.copy())
        if compile_result.returncode != 0:
            raise MsvcProjectError(
                f"Uninstaller compilation failed with code {compile_result.returncode}"
            )

        built = uninst_dir / "uninstall.exe"
        if not built.is_file():
            raise MsvcProjectError(f"Expected uninstaller not found at {built}")

        output = self.build_dir / "uninstall.exe"
        shutil.copy2(built, output)
        shutil.rmtree(uninst_dir, ignore_errors=True)
        self._sign_executable(output)
        return output

    def build_installer(
        self,
        variant: str = "release",
        installer_path: Path | None = None,
        clean: bool = False,
    ) -> Path:
        """Package payload.zip and metadata.toml into project_dist/windows/installer/<variant>/<app_name>-setup.exe."""
        payload_zip = self.build_dir / "payload.zip"
        metadata_toml = self.build_dir / "metadata.toml"
        if not payload_zip.is_file() or not metadata_toml.is_file():
            raise MsvcProjectError(
                "Missing payload.zip or metadata.toml in project_dist/windows. "
                "Run 'ksproject windows build --format payload' first."
            )

        installer_src = self._resolve_installer_dir(installer_path)
        if installer_src is not None:
            print(f"[ksproject] Staging CarbonInstaller from {installer_src}...")
            staging_dir = self._stage_installer_project(installer_src, clean=clean)
        else:
            print("[ksproject] Staging installed carboninstaller from venv...")
            staging_dir = self._stage_installed_installer_project(clean=clean)

        icon_ico = self.build_dir / "icon.ico"
        self.assemble_uninstaller(
            icon_path=icon_ico if icon_ico.is_file() else None,
            require_admin=True,
        )

        installer_project = MsvcProject(staging_dir)
        installer_project.platform_pre_build_script()
        installer_project.install_to_embedded_env()

        self._inject_installer_payload(installer_project, self.build_dir)
        installer_project.generate(fmt="standalone", variant=variant)
        built_exe = installer_project.msvc_assemble(
            fmt="standalone", variant=variant, clean=clean, sign=False
        )

        output_dir = self.build_dir / "installer" / variant
        output_dir.mkdir(parents=True, exist_ok=True)
        output_exe = output_dir / built_exe.name
        shutil.copy2(built_exe, output_exe)
        self._sign_executable(output_exe)
        shutil.rmtree(staging_dir, ignore_errors=True)
        return output_exe

    def run(self) -> None:
        """Executes the newly compiled Windows binary."""
        exe_path = self.build_dir / f"{self.app_name}.exe"
        if not exe_path.exists():
            raise MsvcProjectError("No executable found. Run build first.")

        subprocess.run([str(exe_path)], check=True)
