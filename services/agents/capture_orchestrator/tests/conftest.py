"""Shared pytest fixtures for andaaz_orchestrator tests."""

from __future__ import annotations

import os
from typing import Any

import pytest
from andaaz_orchestrator_helpers import FIXTURE_NAMES, load_fixture, offline_settings

from andaaz_catalog import CatalogStore
from andaaz_common.config import Settings, get_settings

_ENV_PREFIXES = ("ANDAAZ_", "JEV_")


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep every test independent of the developer's shell (Astra, Jev keys, AWS profile)."""
    for key in list(os.environ):
        if key.startswith(_ENV_PREFIXES):
            monkeypatch.delenv(key, raising=False)
    get_settings.cache_clear()


@pytest.fixture(scope="session")
def catalog() -> CatalogStore:
    return CatalogStore()


@pytest.fixture(scope="session")
def settings() -> Settings:
    return offline_settings()


@pytest.fixture(scope="session")
def fixtures() -> dict[str, dict[str, Any]]:
    return {name: load_fixture(name) for name in FIXTURE_NAMES}
