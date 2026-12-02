"""Contraseñas (argon2id), JWT de acceso y secretos opacos (refresh tokens, MQTT)."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import Settings

# argon2id con los parámetros recomendados por RFC 9106 (perfil de baja memoria).
_hasher = PasswordHasher()
# Hash de referencia para igualar el tiempo de respuesta cuando el usuario no existe.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))

JWT_ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    """Verifica en tiempo similar exista o no el usuario."""
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


@dataclass(frozen=True, slots=True)
class AccessToken:
    token: str
    expires_in: int
    jti: str


def create_access_token(settings: Settings, user_id: int) -> AccessToken:
    now = datetime.now(UTC)
    jti = str(uuid.uuid4())
    payload = {
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "sub": str(user_id),
        "iat": int(now.timestamp()),
        "nbf": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=settings.access_token_ttl_s)).timestamp()),
        "jti": jti,
        "typ": "access",
    }
    token = jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm=JWT_ALGORITHM)
    return AccessToken(token=token, expires_in=settings.access_token_ttl_s, jti=jti)


def decode_access_token(settings: Settings, token: str) -> dict[str, Any]:
    """Valida firma, emisor, audiencia, caducidad y tipo. Lanza ``jwt.InvalidTokenError``."""
    claims: dict[str, Any] = jwt.decode(
        token,
        settings.jwt_secret.get_secret_value(),
        algorithms=[JWT_ALGORITHM],
        audience=settings.jwt_audience,
        issuer=settings.jwt_issuer,
        options={"require": ["exp", "iat", "sub", "jti", "iss", "aud"]},
        leeway=5,
    )
    if claims.get("typ") != "access":
        raise jwt.InvalidTokenError("tipo de token no válido")
    return claims


def new_opaque_secret(nbytes: int = 32) -> str:
    """Secreto aleatorio URL-safe (refresh tokens, contraseñas MQTT)."""
    return secrets.token_urlsafe(nbytes)


def sha256(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()
