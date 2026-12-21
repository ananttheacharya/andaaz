"""Cognito sign-in for the API.

With ``ANDAAZ_COGNITO_POOL_ID`` (e.g. ``ap-southeast-2_AbC123``) and ``ANDAAZ_COGNITO_CLIENT_ID`` set,
every request except the open paths below must carry ``Authorization: Bearer <Cognito ID or access
token>``. Tokens are checked against the pool's published keys (RS256), issuer, expiry, ``token_use``
and the app client. Without the variables the API stays open, as for local development.
"""

from __future__ import annotations

import os
from typing import Any

import jwt
from fastapi import Request
from fastapi.responses import JSONResponse

# Health checks, and media the app plays by URL (names are unguessable content hashes).
OPEN_PREFIXES = ("/health", "/assets/", "/r/", "/avatars/")  # /r/<token>: the shared-recipe page, read-only; /avatars/<random>.jpg: profile photos


class CognitoVerifier:
    def __init__(self, pool_id: str, client_id: str) -> None:
        self.pool_id, self.client_id = pool_id, client_id
        region = pool_id.split("_", 1)[0]
        self.issuer = f"https://cognito-idp.{region}.amazonaws.com/{pool_id}"
        self._jwks = jwt.PyJWKClient(f"{self.issuer}/.well-known/jwks.json", cache_keys=True)

    def verify(self, token: str) -> dict[str, Any]:
        key = self._jwks.get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=["RS256"], issuer=self.issuer, options={"verify_aud": False})
        use = claims.get("token_use")
        client = claims.get("aud") if use == "id" else claims.get("client_id")
        if use not in ("id", "access") or client != self.client_id:
            raise jwt.InvalidTokenError("token is not for this app")
        return claims


def verifier_from_env() -> CognitoVerifier | None:
    pool, client = os.environ.get("ANDAAZ_COGNITO_POOL_ID", ""), os.environ.get("ANDAAZ_COGNITO_CLIENT_ID", "")
    if bool(pool) != bool(client):  # half set is a mistake: never fall back to no sign-in
        raise RuntimeError("set both ANDAAZ_COGNITO_POOL_ID and ANDAAZ_COGNITO_CLIENT_ID, or neither")
    return CognitoVerifier(pool, client) if pool and client else None


def install(app: Any, verifier: CognitoVerifier | None) -> None:
    """Add the check as middleware; the signed-in user's claims land on ``request.state.user``."""

    @app.middleware("http")
    async def cognito(request: Request, call_next: Any) -> Any:
        request.state.user = None
        if verifier is None or request.url.path.startswith(OPEN_PREFIXES):
            return await call_next(request)
        header = request.headers.get("authorization", "")
        if not header.lower().startswith("bearer "):
            return JSONResponse({"detail": "sign in first"}, status_code=401)
        try:
            request.state.user = verifier.verify(header[7:].strip())
        except Exception as err:  # expired, wrong pool, bad signature, keys unreachable
            return JSONResponse({"detail": f"invalid token: {type(err).__name__}"}, status_code=401)
        return await call_next(request)
