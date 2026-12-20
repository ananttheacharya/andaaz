"""Artifact storage: local filesystem for dev/eval, S3 for production."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from pydantic import BaseModel

from .config import FORBIDDEN_AWS_PROFILES, Settings
from .models import RecipeGraph

if TYPE_CHECKING:
    from botocore.client import BaseClient


def cache_key(sha256: str, witness: str, version: str = "1") -> str:
    """Content-addressed cache key for a witness output."""
    return f"cache/{sha256}/{witness}_v{version}.json"


def _json_default(obj: Any) -> Any:
    if isinstance(obj, RecipeGraph):
        return obj.to_json_dict()
    if isinstance(obj, BaseModel):
        return obj.model_dump(mode="json", by_alias=True)
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, set | frozenset):
        return sorted(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def _dumps(data: Any) -> bytes:
    return json.dumps(data, ensure_ascii=False, indent=2, default=_json_default).encode("utf-8")


def _validate_key(key: str) -> PurePosixPath:
    """Reject keys that are empty, absolute, contain ``..``, backslashes or NUL bytes."""
    if not key or "\x00" in key or "\\" in key:
        raise ValueError(f"invalid storage key: {key!r}")
    path = PurePosixPath(key)
    if path.is_absolute() or any(part in ("..", "") for part in key.split("/")):
        raise ValueError(f"invalid storage key: {key!r}")
    return path


@runtime_checkable
class StorageBackend(Protocol):
    def put_json(self, key: str, data: Any) -> str: ...

    def get_json(self, key: str) -> Any: ...

    def put_file(self, key: str, local_path: Path | str) -> str: ...

    def get_file(self, key: str, dest_path: Path | str) -> Path: ...

    def exists(self, key: str) -> bool: ...

    def uri_for(self, key: str) -> str: ...

    def cache_key(self, sha256: str, witness: str, version: str = "1") -> str: ...


class LocalStorage:
    """Filesystem backend. Every key resolves strictly inside ``root``."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        _validate_key(key)
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root) or path == self.root:
            raise ValueError(f"storage key escapes root: {key!r}")
        return path

    def _atomic_write(self, path: Path, writer: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as handle:
                writer(handle)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, path)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp_name)
            raise

    def put_json(self, key: str, data: Any) -> str:
        payload = _dumps(data)
        path = self._path(key)
        self._atomic_write(path, lambda handle: handle.write(payload))
        return self.uri_for(key)

    def get_json(self, key: str) -> Any:
        path = self._path(key)
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise FileNotFoundError(f"no such key: {key}") from None

    def put_file(self, key: str, local_path: Path | str) -> str:
        source = Path(local_path)
        if not source.is_file():
            raise FileNotFoundError(f"not a file: {source}")

        def copy(handle: Any) -> None:
            with source.open("rb") as src:
                shutil.copyfileobj(src, handle)

        self._atomic_write(self._path(key), copy)
        return self.uri_for(key)

    def get_file(self, key: str, dest_path: Path | str) -> Path:
        source = self._path(key)
        if not source.is_file():
            raise FileNotFoundError(f"no such key: {key}")
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
        return dest

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def uri_for(self, key: str) -> str:
        return self._path(key).as_uri()

    def cache_key(self, sha256: str, witness: str, version: str = "1") -> str:
        return cache_key(sha256, witness, version)


_MISSING_CODES = {"404", "NoSuchKey", "NotFound"}


class S3Storage:
    """S3 backend. The boto3 session/client is created on first use."""

    def __init__(
        self,
        bucket: str,
        region: str = "us-east-1",
        profile: str | None = None,
        *,
        client: BaseClient | Any | None = None,
    ) -> None:
        if not bucket:
            raise ValueError("S3Storage requires a bucket name")
        if profile and profile.strip().lower() in FORBIDDEN_AWS_PROFILES:
            raise ValueError(f"AWS profile {profile!r} must never be used by Andaaz")
        self.bucket = bucket
        self.region = region
        self.profile = profile
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3

            known = boto3.Session().available_profiles
            profile = self.profile if self.profile in known else None  # else env keys / role
            session = boto3.Session(profile_name=profile, region_name=self.region)
            self._client = session.client("s3")
        return self._client

    @staticmethod
    def _key(key: str) -> str:
        _validate_key(key)
        return key

    @staticmethod
    def _error_code(err: Exception) -> str:
        response = getattr(err, "response", None) or {}
        return str(response.get("Error", {}).get("Code", ""))

    def put_json(self, key: str, data: Any) -> str:
        self.client.put_object(
            Bucket=self.bucket,
            Key=self._key(key),
            Body=_dumps(data),
            ContentType="application/json",
        )
        return self.uri_for(key)

    def get_json(self, key: str) -> Any:
        from botocore.exceptions import ClientError

        try:
            body = self.client.get_object(Bucket=self.bucket, Key=self._key(key))["Body"].read()
        except ClientError as err:
            if self._error_code(err) in _MISSING_CODES:
                raise FileNotFoundError(f"no such key: {key}") from None
            raise
        return json.loads(body.decode("utf-8"))

    def put_file(self, key: str, local_path: Path | str) -> str:
        source = Path(local_path)
        if not source.is_file():
            raise FileNotFoundError(f"not a file: {source}")
        self.client.upload_file(str(source), self.bucket, self._key(key))
        return self.uri_for(key)

    def get_file(self, key: str, dest_path: Path | str) -> Path:
        from botocore.exceptions import ClientError

        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.client.download_file(self.bucket, self._key(key), str(dest))
        except ClientError as err:
            if self._error_code(err) in _MISSING_CODES:
                raise FileNotFoundError(f"no such key: {key}") from None
            raise
        return dest

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.client.head_object(Bucket=self.bucket, Key=self._key(key))
        except ClientError as err:
            if self._error_code(err) in _MISSING_CODES:
                return False
            raise
        return True

    def uri_for(self, key: str) -> str:
        return f"s3://{self.bucket}/{self._key(key)}"

    def cache_key(self, sha256: str, witness: str, version: str = "1") -> str:
        return cache_key(sha256, witness, version)


def make_storage(settings: Settings) -> StorageBackend:
    """Build the backend selected by ``settings.storage_backend``."""
    if settings.storage_backend == "s3":
        if not settings.media_bucket:
            raise ValueError("ANDAAZ_MEDIA_BUCKET is required when ANDAAZ_STORAGE_BACKEND=s3")
        return S3Storage(settings.media_bucket, settings.aws_region, settings.aws_profile)
    return LocalStorage(settings.local_storage_dir)
