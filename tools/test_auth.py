"""Cognito sign-in on the API, with a local RSA key standing in for the user pool's keys."""

from __future__ import annotations

import importlib
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

POOL, CLIENT = "ap-southeast-2_TestPool", "client123"
ISSUER = f"https://cognito-idp.ap-southeast-2.amazonaws.com/{POOL}"


@pytest.fixture()
def keys():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private, private.public_key()


@pytest.fixture()
def client(tmp_path, monkeypatch, keys):
    monkeypatch.setenv("ANDAAZ_API_DIR", str(tmp_path / "api"))
    monkeypatch.setenv("ANDAAZ_API_MOCK", "1")
    monkeypatch.setenv("ANDAAZ_COGNITO_POOL_ID", POOL)
    monkeypatch.setenv("ANDAAZ_COGNITO_CLIENT_ID", CLIENT)
    import tools.api

    api = importlib.reload(tools.api)

    class FakeKey:
        key = keys[1]

    monkeypatch.setattr(api.AUTH._jwks, "get_signing_key_from_jwt", lambda token: FakeKey())
    return TestClient(api.app)


def _token(private, **claims) -> str:
    body = {"iss": ISSUER, "sub": "u-1", "token_use": "access", "client_id": CLIENT, "username": "mom",
            "exp": int(time.time()) + 600, **claims}
    return jwt.encode(body, private, algorithm="RS256")


def test_health_and_assets_are_open_the_rest_needs_a_token(client) -> None:
    assert client.get("/health").json()["auth"] is True
    assert client.get("/recipes").status_code == 401
    assert client.get("/assets/x/voice/0123456789abcdef.mp3").status_code != 401


def test_valid_access_token_signs_in(client, keys) -> None:
    headers = {"Authorization": f"Bearer {_token(keys[0])}"}
    user = client.get("/me", headers=headers).json()["user"]
    assert (user["sub"], user["username"], user["email"]) == ("u-1", "mom", None)
    assert client.get("/recipes", headers=headers).status_code == 200
    client.post("/captures", json={"capture_id": "c9"}, headers=headers)
    import tools.api

    assert tools.api._record("c9")["created_by"] == "u-1"


@pytest.mark.parametrize("claims", [
    {"exp": int(time.time()) - 10},       # expired
    {"client_id": "someone-else"},        # another app's token
    {"iss": "https://evil.example/pool"},  # another issuer
    {"token_use": "refresh"},
])
def test_bad_tokens_are_refused(client, keys, claims) -> None:
    assert client.get("/recipes", headers={"Authorization": f"Bearer {_token(keys[0], **claims)}"}).status_code == 401


def test_id_tokens_check_the_audience(client, keys) -> None:
    good = _token(keys[0], token_use="id", aud=CLIENT, client_id=None, email="m@example.com")
    assert client.get("/me", headers={"Authorization": f"Bearer {good}"}).json()["user"]["email"] == "m@example.com"
    bad = _token(keys[0], token_use="id", aud="other", client_id=None)
    assert client.get("/me", headers={"Authorization": f"Bearer {bad}"}).status_code == 401


def test_no_pool_means_open(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ANDAAZ_API_DIR", str(tmp_path / "api"))
    monkeypatch.delenv("ANDAAZ_COGNITO_POOL_ID", raising=False)
    import tools.api

    c = TestClient(importlib.reload(tools.api).app)
    assert c.get("/recipes").status_code == 200 and c.get("/me").json() == {"user": None}


@pytest.mark.parametrize("pool,client_id", [("ap-southeast-2_abc", ""), ("", "client123")])
def test_half_set_config_refuses_to_start(monkeypatch, pool, client_id) -> None:
    from tools.auth import verifier_from_env

    monkeypatch.setenv("ANDAAZ_COGNITO_POOL_ID", pool)
    monkeypatch.setenv("ANDAAZ_COGNITO_CLIENT_ID", client_id)
    with pytest.raises(RuntimeError, match="both"):
        verifier_from_env()
