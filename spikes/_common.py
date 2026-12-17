"""Shared helpers for the AWS / Jev spike scripts (``python spikes/sN_*.py --help``).

Spikes are *live* checks: they spend real (small) money on the bharat-builds AWS account, so every
script supports ``--dry-run`` to print the request it would send. GPT-6.3 Astra is never called.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

from andaaz_common import REPO_ROOT, BedrockClient, CostLedger, Settings, get_settings

T = TypeVar("T")

SAMPLE_VIDEO = REPO_ROOT / "eval" / "data" / "videos" / "cc_dosa_crispy.webm"
EXIT_CONFIG = 2


def die(message: str, code: int = EXIT_CONFIG) -> None:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(code)


def load_settings() -> Settings:
    """Settings from the environment/.env; refuses to run if Astra was switched on."""
    settings = get_settings()
    if settings.enable_astra:
        die("ANDAAZ_ENABLE_ASTRA=true: GPT-6.3 Astra is on hold, spikes refuse to run with it enabled")
    return settings


def make_bedrock(settings: Settings) -> tuple[BedrockClient, CostLedger]:
    ledger = CostLedger(None)
    return BedrockClient(settings, ledger), ledger


def banner(title: str, settings: Settings | None = None) -> None:
    print(f"\n== {title} ==")
    if settings is not None:
        print(
            f"profile={settings.aws_profile} region={settings.aws_region} "
            f"storage={settings.storage_backend} astra={'ON' if settings.enable_astra else 'off'}"
        )


def timed[T](fn: Callable[[], T]) -> tuple[T, float]:
    started = time.perf_counter()
    result = fn()
    return result, time.perf_counter() - started


def resolve_video(arg: str | None) -> Path:
    path = Path(arg).expanduser() if arg else SAMPLE_VIDEO
    if not path.is_file():
        die(f"video not found: {path} (pass --video PATH; sample clips live in eval/data/videos)")
    return path


def require_s3(settings: Settings, what: str) -> None:
    if settings.storage_backend != "s3" or not settings.media_bucket:
        die(f"{what} needs S3: set ANDAAZ_STORAGE_BACKEND=s3 and ANDAAZ_MEDIA_BUCKET=<bucket>")


def percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(q / 100 * (len(ordered) - 1))))
    return ordered[index]


def explain_aws_error(err: BaseException) -> str:
    """One actionable line for the usual first-run failures."""
    name = type(err).__name__
    text = str(err)
    if name in {"NoCredentialsError", "ProfileNotFound", "NoRegionError"}:
        return f"{name}: configure the AWS profile (AWS_PROFILE=bharat-builds, region us-east-1)"
    for code, hint in (
        ("AccessDeniedException", "request model access in the Bedrock console (and Marketplace subscription)"),
        ("ResourceNotFoundException", "the model id is not available in this region/account"),
        ("ValidationException", "the request shape was rejected; compare the body with the model docs"),
        ("ThrottlingException", "throttled; retry later or lower concurrency"),
    ):
        if code in text:
            return f"{code}: {hint}\n  {text[:300]}"
    return f"{name}: {text[:400]}"


def run_spike(main: Callable[[], int]) -> None:
    """Run ``main`` and turn AWS/runtime failures into a short message and a non-zero exit."""
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except Exception as err:
        print(f"\nFAILED: {explain_aws_error(err)}", file=sys.stderr)
        raise SystemExit(1) from err


def print_ledger(ledger: CostLedger) -> None:
    summary = ledger.summary()
    print(
        f"\nledger: {summary['calls']} calls, ${summary['cost_usd']:.4f}, "
        f"{summary['input_tokens']} in / {summary['output_tokens']} out tokens, "
        f"avg {summary['avg_latency_ms']:.0f} ms, astra calls: {summary['astra_calls']}"
    )


def print_json_sample(title: str, payload: Any, limit: int = 1500) -> None:
    import json

    text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    print(f"{title}:\n{text[:limit]}{' ...' if len(text) > limit else ''}")
