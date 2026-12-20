from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

from andaaz_common import (
    LocalStorage,
    RecipeGraph,
    S3Storage,
    Settings,
    StorageBackend,
    cache_key,
    make_storage,
    validate_recipe_graph,
)
from andaaz_common.models import WitnessEnvelope


def test_cache_key_format() -> None:
    assert cache_key("abc123", "w1_pegasus_segments") == "cache/abc123/w1_pegasus_segments_v1.json"
    assert cache_key("abc123", "w4", "3") == "cache/abc123/w4_v3.json"


def test_local_json_round_trip_and_uri(tmp_path: Path) -> None:
    store = LocalStorage(tmp_path / "store")
    assert isinstance(store, StorageBackend)
    uri = store.put_json("cache/abc/w_v1.json", {"नमस्ते": [1, 2], "x": 1.5})
    assert uri == (tmp_path / "store" / "cache" / "abc" / "w_v1.json").resolve().as_uri()
    assert store.uri_for("cache/abc/w_v1.json") == uri
    assert store.get_json("cache/abc/w_v1.json") == {"नमस्ते": [1, 2], "x": 1.5}
    assert store.exists("cache/abc/w_v1.json")
    assert not store.exists("cache/abc/other.json")
    assert store.cache_key("s", "w") == cache_key("s", "w")


def test_local_writes_are_atomic_and_leave_no_temp_files(tmp_path: Path) -> None:
    store = LocalStorage(tmp_path)
    store.put_json("a/b.json", {"v": 1})
    store.put_json("a/b.json", {"v": 2})
    assert store.get_json("a/b.json") == {"v": 2}
    assert sorted(p.name for p in (tmp_path / "a").iterdir()) == ["b.json"]


def test_failed_write_keeps_previous_content(tmp_path: Path) -> None:
    store = LocalStorage(tmp_path)
    store.put_json("k.json", {"v": 1})
    with pytest.raises(TypeError):
        store.put_json("k.json", {"bad": object()})
    assert store.get_json("k.json") == {"v": 1}
    assert [p.name for p in tmp_path.iterdir()] == ["k.json"]


def test_models_are_serialised(tmp_path: Path, chai_graph: RecipeGraph) -> None:
    store = LocalStorage(tmp_path)
    store.put_json("graph.json", chai_graph)
    assert validate_recipe_graph(store.get_json("graph.json")) == []
    store.put_json("env.json", WitnessEnvelope(witness="w", capture_id="c"))
    assert store.get_json("env.json")["witness"] == "w"


@pytest.mark.parametrize(
    "key",
    ["../escape.json", "a/../../escape.json", "/etc/passwd", "", "a//b", "a/", "..", ".", "a\\..\\b", "a\x00b"],
)
def test_local_rejects_path_traversal(tmp_path: Path, key: str) -> None:
    root = tmp_path / "root"
    store = LocalStorage(root)
    with pytest.raises(ValueError):
        store.put_json(key, {})
    with pytest.raises(ValueError):
        store.get_json(key)
    with pytest.raises(ValueError):
        store.exists(key)
    with pytest.raises(ValueError):
        store.uri_for(key)
    assert not (tmp_path / "escape.json").exists()


def test_local_rejects_symlink_escape(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "root"
    store = LocalStorage(root)
    os.symlink(outside, root / "link")
    with pytest.raises(ValueError, match="escapes root"):
        store.put_json("link/stolen.json", {"x": 1})
    assert list(outside.iterdir()) == []


def test_local_missing_key_raises_file_not_found(tmp_path: Path) -> None:
    store = LocalStorage(tmp_path)
    with pytest.raises(FileNotFoundError):
        store.get_json("nope.json")
    with pytest.raises(FileNotFoundError):
        store.get_file("nope.bin", tmp_path / "dest.bin")


def test_local_file_round_trip(tmp_path: Path) -> None:
    source = tmp_path / "clip.bin"
    source.write_bytes(b"\x00\x01binary")
    store = LocalStorage(tmp_path / "store")
    store.put_file("media/clip.bin", source)
    dest = store.get_file("media/clip.bin", tmp_path / "out" / "clip.bin")
    assert dest.read_bytes() == b"\x00\x01binary"
    with pytest.raises(FileNotFoundError):
        store.put_file("media/x.bin", tmp_path / "missing.bin")


def test_make_storage_local_and_s3(tmp_path: Path) -> None:
    local = make_storage(Settings(_env_file=None, local_storage_dir=tmp_path / "s"))
    assert isinstance(local, LocalStorage)
    s3 = make_storage(
        Settings(_env_file=None, storage_backend="s3", media_bucket="bkt", aws_region="ap-south-1")
    )
    assert isinstance(s3, S3Storage)
    assert (s3.bucket, s3.region, s3.profile) == ("bkt", "ap-south-1", "bharat-builds")
    with pytest.raises(ValueError, match="MEDIA_BUCKET"):
        make_storage(Settings(_env_file=None, storage_backend="s3"))


def test_s3_session_is_created_lazily() -> None:
    with patch("boto3.Session") as session:
        store = S3Storage("bkt", "us-east-1", "bharat-builds")
        session.assert_not_called()
        assert store.uri_for("a/b.json") == "s3://bkt/a/b.json"
        session.assert_not_called()
        session.return_value.available_profiles = ["bharat-builds"]
        client = store.client
        session.assert_called_with(profile_name="bharat-builds", region_name="us-east-1")
        assert client is session.return_value.client.return_value
        assert store.client is client


def test_s3_without_that_profile_uses_the_default_credentials() -> None:
    with patch("boto3.Session") as session:
        session.return_value.available_profiles = []
        S3Storage("bkt", "ap-southeast-2", "bharat-builds").client  # noqa: B018
        session.assert_called_with(profile_name=None, region_name="ap-southeast-2")


def test_s3_refuses_lear_deploy_and_empty_bucket() -> None:
    with pytest.raises(ValueError, match="lear-deploy"):
        S3Storage("bkt", profile="lear-deploy")
    with pytest.raises(ValueError):
        S3Storage("")


def test_s3_operations_use_the_client(tmp_path: Path) -> None:
    client = MagicMock()
    store = S3Storage("bkt", client=client)
    uri = store.put_json("k/v.json", {"a": 1})
    assert uri == "s3://bkt/k/v.json"
    kwargs = client.put_object.call_args.kwargs
    assert kwargs["Bucket"] == "bkt" and kwargs["Key"] == "k/v.json"
    assert kwargs["ContentType"] == "application/json"
    assert b'"a": 1' in kwargs["Body"]

    client.get_object.return_value = {"Body": MagicMock(read=lambda: b'{"a": 1}')}
    assert store.get_json("k/v.json") == {"a": 1}

    local = tmp_path / "f.bin"
    local.write_bytes(b"x")
    store.put_file("m/f.bin", local)
    client.upload_file.assert_called_once_with(str(local), "bkt", "m/f.bin")
    store.get_file("m/f.bin", tmp_path / "o" / "f.bin")
    client.download_file.assert_called_once_with("bkt", "m/f.bin", str(tmp_path / "o" / "f.bin"))

    with pytest.raises(ValueError):
        store.put_json("../x", {})


def _client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "m"}}, "op")


def test_s3_exists_and_missing_keys() -> None:
    client = MagicMock()
    store = S3Storage("bkt", client=client)
    assert store.exists("a.json") is True
    client.head_object.side_effect = _client_error("404")
    assert store.exists("a.json") is False
    client.head_object.side_effect = _client_error("AccessDenied")
    with pytest.raises(ClientError):
        store.exists("a.json")

    client.get_object.side_effect = _client_error("NoSuchKey")
    with pytest.raises(FileNotFoundError):
        store.get_json("a.json")
    client.get_object.side_effect = _client_error("AccessDenied")
    with pytest.raises(ClientError):
        store.get_json("a.json")


def test_s3_is_a_storage_backend() -> None:
    store: Any = S3Storage("bkt", client=MagicMock())
    assert isinstance(store, StorageBackend)
