from __future__ import annotations

import copy
import json
import os
from typing import Any

import pytest

from andaaz_common import REPO_ROOT, CostLedger, Settings, get_settings

EXAMPLE_PATH = REPO_ROOT / "schemas" / "examples" / "recipe_graph.chai.example.json"
_ENV_PREFIXES = ("ANDAAZ_", "JEV_")
_ENV_NAMES = {"AWS_PROFILE", "AWS_REGION"}


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every test independent of the developer's shell and .env."""
    for key in list(os.environ):
        if key.startswith(_ENV_PREFIXES) or key in _ENV_NAMES:
            monkeypatch.delenv(key, raising=False)
    get_settings.cache_clear()


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)


@pytest.fixture
def ledger() -> CostLedger:
    return CostLedger(":memory:")


@pytest.fixture(scope="session")
def _chai_text() -> str:
    return EXAMPLE_PATH.read_text(encoding="utf-8")


@pytest.fixture
def chai_example(_chai_text: str) -> dict[str, Any]:
    return json.loads(_chai_text)


@pytest.fixture
def chai_graph(chai_example: dict[str, Any]) -> Any:
    from andaaz_common import RecipeGraph

    return RecipeGraph.model_validate(copy.deepcopy(chai_example))
