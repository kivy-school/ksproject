"""Provision Windows Embeddable Python for MSVC builds."""

from __future__ import annotations

import shutil
import urllib.request
import zipfile
from pathlib import Path


class MsvcPythonError(Exception):
    pass


def embeddable_python_cache_root() -> Path:
    """Return the global cache directory for Windows Embeddable Python archives."""
    return Path.home() / ".kivyschool" / "python-embed"


def _download_archive(url: str, dst: Path) -> None:
    """Download ``url`` to ``dst`` atomically via a ``.part`` sidecar."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")
    try:
        with urllib.request.urlopen(url) as resp, tmp.open("wb") as out:
            shutil.copyfileobj(resp, out)
        if not zipfile.is_zipfile(tmp):
            raise MsvcPythonError(f"Downloaded file from {url} is not a valid zip archive.")
        tmp.replace(dst)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def provision_embeddable_python(
    build_dir: Path,
    python_version: str,
    cache_dir: Path | None = None,
) -> Path:
    """Provision the Windows Embeddable Package for Python using a global cache.

    Downloads ``python-<version>-embed-amd64.zip`` once into
    ``~/.kivyschool/python-embed`` (or ``cache_dir`` when supplied), extracts a
    fresh copy into ``<build_dir>/windows_env``, and removes ``*._pth`` files to
    disable Isolated Mode.
    """
    env_dir = build_dir / "windows_env"
    if env_dir.exists() and any(env_dir.iterdir()):
        return env_dir

    zip_name = f"python-{python_version}-embed-amd64.zip"
    resolved_cache = cache_dir if cache_dir is not None else embeddable_python_cache_root()
    zip_path = resolved_cache / zip_name
    url = f"https://www.python.org/ftp/python/{python_version}/{zip_name}"

    try:
        if zip_path.is_file() and zipfile.is_zipfile(zip_path):
            print(
                f"[ksproject] Using cached Windows Embeddable Python {python_version} "
                f"from {zip_path}"
            )
        else:
            if zip_path.is_file():
                print(
                    f"[ksproject] Cached archive {zip_path} is invalid; re-downloading..."
                )
                zip_path.unlink(missing_ok=True)
            print(
                f"[ksproject] Downloading Windows Embeddable Python {python_version} "
                f"to {zip_path}..."
            )
            _download_archive(url, zip_path)

        env_dir.mkdir(parents=True, exist_ok=True)
        try:
            with zipfile.ZipFile(zip_path, "r") as zip_ref:
                zip_ref.extractall(env_dir)
        except Exception:
            shutil.rmtree(env_dir, ignore_errors=True)
            raise

        for pth_file in env_dir.glob("*._pth"):
            pth_file.unlink()
            print(f"[ksproject] Deleted {pth_file.name} to disable Isolated Mode.")

    except MsvcPythonError:
        raise
    except Exception as e:
        raise MsvcPythonError(f"Failed to provision Python {python_version}: {e}")

    return env_dir
