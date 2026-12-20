"""Provision Windows Embeddable Python for MSVC builds."""

from __future__ import annotations

import urllib.request
import zipfile
from pathlib import Path


class MsvcPythonError(Exception):
    pass


def provision_embeddable_python(build_dir: Path, python_version: str) -> Path:
    """Downloads the official Windows Embeddable Package for Python and disables Isolated Mode."""
    env_dir = build_dir / "windows_env"
    if env_dir.exists() and any(env_dir.iterdir()):
        return env_dir

    env_dir.mkdir(parents=True, exist_ok=True)
    zip_path = build_dir / f"python-{python_version}-embed-amd64.zip"

    url = f"https://www.python.org/ftp/python/{python_version}/python-{python_version}-embed-amd64.zip"
    print(f"[ksproject] Downloading Windows Embeddable Python {python_version}...")

    try:
        urllib.request.urlretrieve(url, zip_path)
        with zipfile.ZipFile(zip_path, "r") as zip_ref:
            zip_ref.extractall(env_dir)
        zip_path.unlink()

        for pth_file in env_dir.glob("*._pth"):
            pth_file.unlink()
            print(f"[ksproject] Deleted {pth_file.name} to disable Isolated Mode.")

    except Exception as e:
        raise MsvcPythonError(f"Failed to provision Python {python_version}: {e}")

    return env_dir
