"""Shared runtime context handed to every witness."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

import httpx

from andaaz_catalog import CatalogStore
from andaaz_common import BedrockClient, CostLedger, Settings, StorageBackend

T = TypeVar("T")
R = TypeVar("R")


@dataclass
class WitnessContext:
    """Everything a witness may need. ``clients`` caches (or lets tests inject) boto3 clients."""

    settings: Settings
    storage: StorageBackend
    bedrock: BedrockClient | None = None
    catalog: CatalogStore | None = None
    ledger: CostLedger | None = None
    languages: list[str] | None = None
    transcript_override: str | None = None
    video_s3_uri: str | None = None
    audio_s3_uri: str | None = None
    work_dir: Path = field(default_factory=lambda: Path("."))
    http_client: httpx.Client | None = None
    clients: dict[str, Any] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def uses_s3(self) -> bool:
        return self.settings.storage_backend == "s3"

    def client(self, service: str) -> Any:
        """boto3 client for ``service`` on the configured profile/region (created once)."""
        with self._lock:
            if service not in self.clients:
                import boto3

                # The profile is optional: with no such profile, use the default chain (env keys, role).
                profile = self.settings.aws_profile
                known = boto3.Session().available_profiles
                session = boto3.Session(
                    profile_name=profile if profile in known else None, region_name=self.settings.aws_region
                )
                self.clients[service] = session.client(service)
            return self.clients[service]


def map_parallel[T, R](fn: Callable[[T], R], items: Iterable[T], *, max_workers: int = 4) -> list[R]:
    """Ordered parallel map; the first exception is re-raised."""
    values = list(items)
    if len(values) <= 1:
        return [fn(v) for v in values]
    with ThreadPoolExecutor(max_workers=min(max_workers, len(values))) as pool:
        return list(pool.map(fn, values))
