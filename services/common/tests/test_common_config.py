from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from andaaz_common import REPO_ROOT, Settings, get_settings


def test_repo_root_contains_schema() -> None:
    assert (REPO_ROOT / "schemas" / "recipe_graph.schema.json").is_file()


def test_defaults_match_contract(settings: Settings) -> None:
    assert settings.aws_profile == "bharat-builds"
    assert settings.aws_region == "us-east-1"
    assert settings.storage_backend == "local"
    assert settings.local_storage_dir == Path(".andaaz_cache/storage")
    assert settings.enable_astra is False
    assert settings.model_nova_pro == "us.amazon.nova-2-pro-v1:0"
    assert settings.model_nova_lite == "us.amazon.nova-2-lite-v1:0"
    assert settings.reasoning_model == settings.model_nova_pro
    assert settings.fast_model == settings.model_nova_lite
    assert settings.nova_pro_fallback_to_lite is True
    assert settings.enable_jev is True
    assert settings.jev_timeout_ms == 800
    assert settings.jev_confidence_floor == 0.65
    assert settings.max_input_tokens == 200_000
    assert settings.session_budget_usd == 3.0
    assert settings.capture_budget_usd == 8.0


def test_env_keys_from_env_example_are_read_directly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_PROFILE", "some-profile")
    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    monkeypatch.setenv("ANDAAZ_STORAGE_BACKEND", "s3")
    monkeypatch.setenv("ANDAAZ_ENABLE_ASTRA", "true")
    monkeypatch.setenv("ANDAAZ_NOVA_PRO_FALLBACK_TO_LITE", "false")
    monkeypatch.setenv("JEV_API_KEY", "secret")
    monkeypatch.setenv("JEV_TIMEOUT_MS", "1200")
    monkeypatch.setenv("JEV_CONFIDENCE_FLOOR", "0.8")
    monkeypatch.setenv("ANDAAZ_CAPTURE_BUDGET_USD", "1.5")
    cfg = Settings(_env_file=None)
    assert cfg.aws_profile == "some-profile"
    assert cfg.aws_region == "ap-south-1"
    assert cfg.storage_backend == "s3"
    assert cfg.enable_astra is True
    assert cfg.nova_pro_fallback_to_lite is False
    assert cfg.jev_api_key == "secret"
    assert cfg.jev_timeout_ms == 1200
    assert cfg.jev_confidence_floor == 0.8
    assert cfg.capture_budget_usd == 1.5


def test_dotenv_file_is_loaded_and_unknown_keys_ignored(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text(
        "AWS_PROFILE=bharat-builds\nANDAAZ_MEDIA_BUCKET=my-bucket\nJEV_MODEL=jev-x\n"
        "ANDAAZ_DB_CLUSTER_ARN=arn:db\nSOMETHING_ELSE=1\n"
    )
    cfg = Settings(_env_file=env)
    assert cfg.media_bucket == "my-bucket"
    assert cfg.jev_model == "jev-x"
    assert cfg.db_cluster_arn == "arn:db"


def test_init_kwargs_use_python_field_names() -> None:
    cfg = Settings(_env_file=None, enable_astra=True, max_input_tokens=10)
    assert cfg.enable_astra is True
    assert cfg.max_input_tokens == 10


@pytest.mark.parametrize("profile", ["lear-deploy", "Lear-Deploy", " lear-deploy "])
def test_lear_deploy_profile_is_rejected(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError, match="(?i)lear-deploy"):
        Settings(_env_file=None, aws_profile=profile)
    monkeypatch.setenv("AWS_PROFILE", profile)
    with pytest.raises(ValidationError, match="never be used"):
        Settings(_env_file=None)


def test_lear_deploy_validator_raises_value_error() -> None:
    with pytest.raises(ValueError):
        Settings(_env_file=None, aws_profile="lear-deploy")


def test_invalid_values_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANDAAZ_STORAGE_BACKEND", "ftp")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_settings_are_immutable(settings: Settings) -> None:
    with pytest.raises(ValidationError):
        settings.enable_astra = True  # type: ignore[misc]


def test_get_settings_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    first = get_settings()
    assert get_settings() is first
    monkeypatch.setenv("ANDAAZ_ENABLE_JEV", "false")
    get_settings.cache_clear()
    assert get_settings().enable_jev is False
