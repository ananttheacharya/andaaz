"""Content-hash witness cache and standard skipped/failed envelopes."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from andaaz_capture.preprocess import PreprocessResult
from andaaz_common import StorageBackend, WitnessEnvelope

from ._context import WitnessContext

_LOG = logging.getLogger(__name__)


def cache_version(base: str, *parts: Any) -> str:
    """``base`` plus a short hash of the options that change a witness's output (languages...)."""
    material = "|".join(str(p) for p in parts if p not in (None, "", [], ()))
    if not material:
        return base
    return f"{base}-{hashlib.sha1(material.encode('utf-8')).hexdigest()[:8]}"  # noqa: S324


def load_cached(
    storage: StorageBackend, sha256: str, witness: str, version: str
) -> WitnessEnvelope | None:
    key = storage.cache_key(sha256, witness, version)
    try:
        if not storage.exists(key):
            return None
        return WitnessEnvelope.model_validate(storage.get_json(key))
    except (FileNotFoundError, ValidationError, ValueError) as err:
        _LOG.warning("ignoring unreadable cache entry %s: %s", key, err)
        return None
    except Exception as err:  # storage outage must not fail the witness
        _LOG.warning("cache read failed for %s: %s", key, err)
        return None


def save_cached(
    storage: StorageBackend, sha256: str, witness: str, version: str, env: WitnessEnvelope
) -> str | None:
    key = storage.cache_key(sha256, witness, version)
    try:
        return storage.put_json(key, env.model_dump(mode="json"))
    except Exception as err:
        _LOG.warning("cache write failed for %s: %s", key, err)
        return None


def skipped_envelope(
    witness: str, capture_id: str, reason: str, version: str = "1", *, model_id: str = ""
) -> WitnessEnvelope:
    return WitnessEnvelope(
        witness=witness,
        witness_version=version,
        capture_id=capture_id,
        model_id=model_id,
        status="skipped",
        skip_reason=reason,
    )


def failed_envelope(
    witness: str, capture_id: str, reason: str, version: str = "1", *, model_id: str = ""
) -> WitnessEnvelope:
    return WitnessEnvelope(
        witness=witness,
        witness_version=version,
        capture_id=capture_id,
        model_id=model_id,
        status="failed",
        skip_reason=reason,
    )


def cached_run(
    ctx: WitnessContext,
    prep: PreprocessResult,
    witness: str,
    version: str,
    producer: Callable[[], WitnessEnvelope],
) -> WitnessEnvelope:
    """Return the cached envelope for ``(sha256, witness, version)`` or run ``producer`` once."""
    hit = load_cached(ctx.storage, prep.sha256, witness, version)
    if hit is not None and hit.status == "done":
        return hit.model_copy(update={"capture_id": prep.capture_id})
    env = producer()
    if env.status == "done":
        save_cached(ctx.storage, prep.sha256, witness, version, env)
    return env


def store_raw(ctx: WitnessContext, prep: PreprocessResult, witness: str, raw: Any) -> str | None:
    """Persist the raw provider response next to the envelope; best effort."""
    try:
        return ctx.storage.put_json(f"captures/{prep.capture_id}/witness/{witness}.raw.json", raw)
    except Exception as err:
        _LOG.warning("could not store raw output for %s: %s", witness, err)
        return None
