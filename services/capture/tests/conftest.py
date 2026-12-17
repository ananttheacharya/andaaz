from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from andaaz_capture_helpers import make_scene_video, make_video

from andaaz_common import LocalStorage, Settings, get_settings

_ENV_PREFIXES = ("ANDAAZ_", "JEV_")
_ENV_NAMES = {"AWS_PROFILE", "AWS_REGION"}


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every test independent of the developer's shell and .env."""
    for key in list(os.environ):
        if key.startswith(_ENV_PREFIXES) or key in _ENV_NAMES:
            monkeypatch.delenv(key, raising=False)
    get_settings.cache_clear()


@pytest.fixture(scope="session", autouse=True)
def _require_media_tools() -> None:
    missing = [t for t in ("ffmpeg", "ffprobe") if shutil.which(t) is None]
    if missing:
        pytest.skip(f"missing tools: {missing}")


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)


@pytest.fixture
def s3_settings() -> Settings:
    """S3 mode (the storage object in tests is a LocalStorage stand-in)."""
    return Settings(_env_file=None, storage_backend="s3", media_bucket="test-bucket")


@pytest.fixture
def storage(tmp_path: Path) -> LocalStorage:
    return LocalStorage(tmp_path / "store")


@pytest.fixture(scope="session")
def media_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("media")


@pytest.fixture(scope="session")
def landscape_clip(media_dir: Path) -> Path:
    return make_video(media_dir / "land.mp4", width=320, height=180, duration=2.0)


@pytest.fixture(scope="session")
def long_clip(media_dir: Path) -> Path:
    """130 s of tiny video so the Nova windowing (50 s / 5 s overlap) has real media to cut."""
    return make_video(media_dir / "long.mp4", width=96, height=96, duration=130.0, fps=2, noise=False)


@pytest.fixture(scope="session")
def scene_clip(media_dir: Path) -> Path:
    return make_scene_video(media_dir / "scene.mp4", duration=6.0)
