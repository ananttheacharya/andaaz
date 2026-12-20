"""Runtime configuration for every Andaaz service.

Values come from the process environment and an optional ``.env`` file (see
``.env.example``). Environment keys are the flat names used there (``AWS_PROFILE``,
``ANDAAZ_*``, ``JEV_*``), so a copied ``.env`` works without any prefix handling.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

SCHEMA_MARKER = Path("schemas") / "recipe_graph.schema.json"
FORBIDDEN_AWS_PROFILES = frozenset({"lear-deploy"})


def _find_repo_root() -> Path:
    """Walk upward until the directory that holds ``schemas/recipe_graph.schema.json``."""
    for start in (Path(__file__).resolve(), Path.cwd().resolve()):
        for parent in (start, *start.parents):
            if (parent / SCHEMA_MARKER).is_file():
                return parent
    return Path.cwd().resolve()


REPO_ROOT: Path = _find_repo_root()


def _env(*names: str, field: str) -> AliasChoices:
    """Accept the documented env keys plus the python field name (for init kwargs)."""
    return AliasChoices(*names, field)


class Settings(BaseSettings):
    """All tunables and feature flags. Immutable after construction."""

    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        populate_by_name=True,
        frozen=True,
    )

    # AWS
    aws_profile: str = Field("bharat-builds", validation_alias=_env("AWS_PROFILE", field="aws_profile"))
    aws_region: str = Field("us-east-1", validation_alias=_env("AWS_REGION", field="aws_region"))

    # Storage
    storage_backend: Literal["local", "s3"] = Field(
        "local", validation_alias=_env("ANDAAZ_STORAGE_BACKEND", field="storage_backend")
    )
    local_storage_dir: Path = Field(
        Path(".andaaz_cache/storage"),
        validation_alias=_env("ANDAAZ_LOCAL_STORAGE_DIR", field="local_storage_dir"),
    )
    media_bucket: str = Field("", validation_alias=_env("ANDAAZ_MEDIA_BUCKET", field="media_bucket"))
    bucket_owner: str = Field("", validation_alias=_env("ANDAAZ_BUCKET_OWNER", field="bucket_owner"))
    ledger_path: Path = Field(
        Path(".andaaz_cache/ledger.sqlite"),
        validation_alias=_env("ANDAAZ_LEDGER_PATH", field="ledger_path"),
    )
    catalog_db_path: Path = Field(
        Path(".andaaz_cache/catalog.sqlite"),
        validation_alias=_env("ANDAAZ_CATALOG_DB_PATH", field="catalog_db_path"),
    )

    # Aurora Data API (optional)
    db_cluster_arn: str = Field("", validation_alias=_env("ANDAAZ_DB_CLUSTER_ARN", field="db_cluster_arn"))
    db_secret_arn: str = Field("", validation_alias=_env("ANDAAZ_DB_SECRET_ARN", field="db_secret_arn"))
    db_name: str = Field("andaaz", validation_alias=_env("ANDAAZ_DB_NAME", field="db_name"))

    # Models
    enable_astra: bool = Field(False, validation_alias=_env("ANDAAZ_ENABLE_ASTRA", field="enable_astra"))
    model_astra: str = Field(
        "us.openai.gpt-6.3-astra", validation_alias=_env("ANDAAZ_MODEL_ASTRA", field="model_astra")
    )
    model_nova_pro: str = Field(
        "us.amazon.nova-2-pro-v1:0",
        validation_alias=_env("ANDAAZ_MODEL_NOVA_PRO", field="model_nova_pro"),
    )
    model_nova_lite: str = Field(
        "us.amazon.nova-2-lite-v1:0",
        validation_alias=_env("ANDAAZ_MODEL_NOVA_LITE", field="model_nova_lite"),
    )
    reasoning_model: str = Field(
        "us.amazon.nova-2-pro-v1:0",
        validation_alias=_env("ANDAAZ_REASONING_MODEL", field="reasoning_model"),
    )
    fast_model: str = Field(
        "us.amazon.nova-2-lite-v1:0", validation_alias=_env("ANDAAZ_FAST_MODEL", field="fast_model")
    )
    nova_pro_fallback_to_lite: bool = Field(
        True,
        validation_alias=_env("ANDAAZ_NOVA_PRO_FALLBACK_TO_LITE", field="nova_pro_fallback_to_lite"),
    )
    # With ANDAAZ_API_NO_BEDROCK=0: enrich with Nova on the fused transcript + W7 evidence only, never
    # video. Bedrock's per-minute quota is tight, so this keeps a recipe to a handful of calls.
    nova_text_only: bool = Field(
        False, validation_alias=_env("ANDAAZ_NOVA_TEXT_ONLY", field="nova_text_only")
    )
    model_embed_text: str = Field(
        "amazon.titan-embed-text-v2:0",
        validation_alias=_env("ANDAAZ_MODEL_EMBED_TEXT", field="model_embed_text"),
    )

    # Optional witnesses
    enable_pegasus: bool = Field(False, validation_alias=_env("ANDAAZ_ENABLE_PEGASUS", field="enable_pegasus"))
    model_pegasus: str = Field(
        "us.twelvelabs.pegasus-1-5-v1:0",
        validation_alias=_env("ANDAAZ_MODEL_PEGASUS", field="model_pegasus"),
    )
    enable_marengo: bool = Field(False, validation_alias=_env("ANDAAZ_ENABLE_MARENGO", field="enable_marengo"))
    model_marengo: str = Field(
        "us.twelvelabs.marengo-embed-3-0-v1:0",
        validation_alias=_env("ANDAAZ_MODEL_MARENGO", field="model_marengo"),
    )
    enable_transcribe: bool = Field(
        True, validation_alias=_env("ANDAAZ_ENABLE_TRANSCRIBE", field="enable_transcribe")
    )
    # Prefix of the vocabularies made by `python -m andaaz_capture.transcribe_vocab --create`; "" = none.
    transcribe_vocabulary: str = Field(
        "", validation_alias=_env("ANDAAZ_TRANSCRIBE_VOCABULARY", field="transcribe_vocabulary")
    )
    # Polly Kajal for recipe lines (GET /recipes/{id}/voice). Off: the app speaks on-device instead.
    enable_polly: bool = Field(False, validation_alias=_env("ANDAAZ_ENABLE_POLLY", field="enable_polly"))
    polly_region: str = Field(
        "ap-southeast-2", validation_alias=_env("ANDAAZ_POLLY_REGION", field="polly_region")
    )
    enable_saaras: bool = Field(False, validation_alias=_env("ANDAAZ_ENABLE_SAARAS", field="enable_saaras"))
    enable_deepgram: bool = Field(
        False, validation_alias=_env("ANDAAZ_ENABLE_DEEPGRAM", field="enable_deepgram")
    )
    sm_saaras_endpoint: str = Field(
        "andaaz-saaras", validation_alias=_env("ANDAAZ_SM_SAARAS_ENDPOINT", field="sm_saaras_endpoint")
    )
    # W4 through Sarvam's own REST API ("api") instead of a Marketplace SageMaker endpoint ("sagemaker").
    saaras_backend: Literal["sagemaker", "api"] = Field(
        "sagemaker", validation_alias=_env("ANDAAZ_SAARAS_BACKEND", field="saaras_backend")
    )
    sarvam_api_url: str = Field(
        "https://api.sarvam.ai/speech-to-text", validation_alias=_env("ANDAAZ_SARVAM_API_URL", field="sarvam_api_url")
    )
    # The key. In a cloud session the network proxy adds the real one, so any placeholder works there.
    sarvam_api_key: str = Field("", validation_alias=_env("SARVAM_API_KEY", field="sarvam_api_key"))
    saaras_model: str = Field("saaras:v3", validation_alias=_env("ANDAAZ_SAARAS_MODEL", field="saaras_model"))
    saaras_mode: str = Field("codemix", validation_alias=_env("ANDAAZ_SAARAS_MODE", field="saaras_mode"))
    # Open-source Whisper on our own SageMaker endpoint (W10): the speech witness when Transcribe is blocked.
    enable_whisper: bool = Field(False, validation_alias=_env("ANDAAZ_ENABLE_WHISPER", field="enable_whisper"))
    sm_whisper_endpoint: str = Field(
        "andaaz-whisper", validation_alias=_env("ANDAAZ_SM_WHISPER_ENDPOINT", field="sm_whisper_endpoint")
    )
    # W11: a speech model on our own GPU server (Colab A100 notebook in tools/colab/), over HTTP.
    enable_gpu_asr: bool = Field(False, validation_alias=_env("ANDAAZ_ENABLE_GPU_ASR", field="enable_gpu_asr"))
    gpu_asr_url: str = Field("", validation_alias=_env("ANDAAZ_GPU_ASR_URL", field="gpu_asr_url"))
    # Names the model in the cache key and the envelope; set it to what the server runs.
    gpu_asr_model: str = Field(
        "Oriserve/Whisper-Hindi2Hinglish-Prime", validation_alias=_env("ANDAAZ_GPU_ASR_MODEL", field="gpu_asr_model")
    )
    # Same values as ANDAAZ_WHISPER_LANGUAGE; "" lets the model pick (right for the Hinglish model).
    gpu_asr_language: str = Field("", validation_alias=_env("ANDAAZ_GPU_ASR_LANGUAGE", field="gpu_asr_language"))
    # "" = Whisper picks (Hinglish usually comes out in English); "hindi" = transcribe as Hindi with word
    # times; "capture" = the capture's first language (hi-IN -> hindi, en -> english).
    whisper_language: str = Field("", validation_alias=_env("ANDAAZ_WHISPER_LANGUAGE", field="whisper_language"))
    sm_deepgram_endpoint: str = Field(
        "andaaz-deepgram",
        validation_alias=_env("ANDAAZ_SM_DEEPGRAM_ENDPOINT", field="sm_deepgram_endpoint"),
    )

    # Geometry worker
    geometry_backend: Literal["local", "http", "sagemaker"] = Field(
        "local", validation_alias=_env("ANDAAZ_GEOMETRY_BACKEND", field="geometry_backend")
    )
    geometry_url: str = Field("", validation_alias=_env("ANDAAZ_GEOMETRY_URL", field="geometry_url"))
    geometry_token: str = Field("", validation_alias=_env("ANDAAZ_GEOMETRY_TOKEN", field="geometry_token"))
    sm_geometry_endpoint: str = Field(
        "andaaz-geometry",
        validation_alias=_env("ANDAAZ_SM_GEOMETRY_ENDPOINT", field="sm_geometry_endpoint"),
    )

    # Jev decision layer
    enable_jev: bool = Field(True, validation_alias=_env("ANDAAZ_ENABLE_JEV", field="enable_jev"))
    jev_api_url: str = Field(
        "https://api.typesafe.ai/v1/systemone",
        validation_alias=_env("JEV_API_URL", "ANDAAZ_JEV_API_URL", field="jev_api_url"),
    )
    jev_api_key: str = Field(
        "", validation_alias=_env("JEV_API_KEY", "ANDAAZ_JEV_API_KEY", field="jev_api_key")
    )
    jev_model: str = Field(
        "jev-latest", validation_alias=_env("JEV_MODEL", "ANDAAZ_JEV_MODEL", field="jev_model")
    )
    jev_timeout_ms: int = Field(
        800,
        gt=0,
        validation_alias=_env("JEV_TIMEOUT_MS", "ANDAAZ_JEV_TIMEOUT_MS", field="jev_timeout_ms"),
    )
    jev_confidence_floor: float = Field(
        0.65,
        ge=0.0,
        le=1.0,
        validation_alias=_env(
            "JEV_CONFIDENCE_FLOOR", "ANDAAZ_JEV_CONFIDENCE_FLOOR", field="jev_confidence_floor"
        ),
    )

    # Guardrails
    max_input_tokens: int = Field(
        200_000, gt=0, validation_alias=_env("ANDAAZ_MAX_INPUT_TOKENS", field="max_input_tokens")
    )
    session_budget_usd: float = Field(
        3.0, ge=0.0, validation_alias=_env("ANDAAZ_SESSION_BUDGET_USD", field="session_budget_usd")
    )
    capture_budget_usd: float = Field(
        8.0, ge=0.0, validation_alias=_env("ANDAAZ_CAPTURE_BUDGET_USD", field="capture_budget_usd")
    )

    @field_validator("aws_profile")
    @classmethod
    def _reject_forbidden_profile(cls, value: str) -> str:
        if value.strip().lower() in FORBIDDEN_AWS_PROFILES:
            raise ValueError(f"AWS profile {value!r} must never be used by Andaaz; use 'bharat-builds'")
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings. Call ``get_settings.cache_clear()`` after changing the environment."""
    return Settings()
