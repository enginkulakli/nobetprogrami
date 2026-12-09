"""Backend uygulama sürüm ve derleme bilgisi."""
from __future__ import annotations

import os
import subprocess
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT_DIR / "VERSION"
API_VERSION = "2"
ENGINE_NAME = "ortools-cpsat"


def _read_semver() -> str:
    if VERSION_FILE.exists():
        text = VERSION_FILE.read_text(encoding="utf-8").strip()
        if text:
            return text
    return os.environ.get("APP_VERSION", "2.0.0")


def _detect_commit() -> str:
    env_commit = (
        os.environ.get("APP_COMMIT")
        or os.environ.get("RENDER_GIT_COMMIT")
        or os.environ.get("GIT_COMMIT")
    )
    if env_commit:
        return env_commit.strip()[:7]
    try:
        out = subprocess.check_output(
            ["git", "-C", str(ROOT_DIR), "rev-parse", "--short=7", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        ).strip()
        if out:
            return out
    except Exception:
        pass
    return "local"


def _detect_build_date() -> str:
    env_date = os.environ.get("APP_BUILD_DATE")
    if env_date:
        return env_date.strip()
    now = datetime.now(timezone.utc)
    return now.strftime("%d.%m.%Y")


@lru_cache(maxsize=1)
def get_version_info() -> dict:
    semver = _read_semver()
    commit = _detect_commit()
    build_date = _detect_build_date()
    return {
        "version": semver,
        "display": f"v{semver} | Derleme: {build_date} | Commit: {commit}",
        "commit": commit,
        "build_date": build_date,
        "api_version": API_VERSION,
        "engine": ENGINE_NAME,
    }
