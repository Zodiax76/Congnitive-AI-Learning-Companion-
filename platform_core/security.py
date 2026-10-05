"""Passwords, keys and tokens.

- Passwords: PBKDF2-SHA256, 600,000 iterations (OWASP 2023), self-describing hash strings so older
  hashes (the POC used 200,000) still verify and are upgraded on the next sign-in.
- User access tokens: RS256 JWTs, 15 minutes. Only the users service holds the private key; every
  other service verifies with the public key, so no service has to trust the gateway blindly.
- Service tokens: short-lived HS256 JWTs signed with an internal secret, required on /internal/*
  endpoints so only our own services can call them.
"""
import base64
import hashlib
import hmac
import os
import secrets
import time
from pathlib import Path

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from . import config

PBKDF2_ITERATIONS = 600_000
ACCESS_TTL = 15 * 60
SERVICE_TTL = 120
ISSUER, AUDIENCE = "companion-users", "companion"


# ---------------------------------------------------------------- passwords

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _algo, iterations, salt, digest = stored.split("$")
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate.hex(), digest)


def needs_rehash(stored: str) -> bool:
    try:
        return int(stored.split("$")[1]) < PBKDF2_ITERATIONS
    except (IndexError, ValueError):
        return True


# ---------------------------------------------------------------- key files

def _create_once(path: Path, make: bytes) -> bytes:
    """Write a secret exactly once even when several services start together."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        for _ in range(50):  # another process is writing it right now
            data = path.read_bytes()
            if data:
                return data
            time.sleep(0.05)
        raise
    with os.fdopen(fd, "wb") as f:
        f.write(make)
    return make


def secret_bytes(name: str, env_var: str, size: int = 32) -> bytes:
    """A symmetric secret from the environment (base64) or a key file created on first use."""
    from_env = config.env(env_var)
    if from_env:
        return base64.b64decode(from_env)
    raw = _create_once(config.key_dir() / f"{name}.key", base64.b64encode(secrets.token_bytes(size)))
    return base64.b64decode(raw)


_private_key = None
_public_key = None


def private_key():
    """The token-signing key. Only the users service calls this."""
    global _private_key
    if _private_key is None:
        path = config.key_dir() / "jwt_private.pem"
        if not path.exists():
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption())
            _create_once(path, pem)
            public = key.public_key().public_bytes(serialization.Encoding.PEM,
                                                   serialization.PublicFormat.SubjectPublicKeyInfo)
            _create_once(config.key_dir() / "jwt_public.pem", public)
        _private_key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    return _private_key


def public_key():
    """The verification key. Waits briefly if the users service is still creating it."""
    global _public_key
    if _public_key is None:
        path = config.key_dir() / "jwt_public.pem"
        for _ in range(100):
            if path.exists() and path.stat().st_size:
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("token public key not found: start the users service first")
        _public_key = serialization.load_pem_public_key(path.read_bytes())
    return _public_key


def reset_key_cache():
    global _private_key, _public_key
    _private_key = _public_key = None


# ---------------------------------------------------------------- tokens

def issue_access_token(user: dict, roles: list[str], session_id: str) -> str:
    now = int(time.time())
    claims = {"sub": str(user["id"]), "username": user["username"], "name": user["display_name"], "roles": roles,
              "tenant": user.get("tenant_id") or 1,   # brief section 12: the organisation the account belongs to
              "sid": session_id, "iat": now, "exp": now + ACCESS_TTL, "iss": ISSUER, "aud": AUDIENCE}
    return jwt.encode(claims, private_key(), algorithm="RS256")


def verify_access_token(token: str) -> dict:
    """Claims of a valid token; raises jwt.InvalidTokenError otherwise."""
    return jwt.decode(token, public_key(), algorithms=["RS256"], audience=AUDIENCE, issuer=ISSUER)


def new_refresh_token() -> tuple[str, str]:
    """(token for the cookie, SHA-256 to store). Only the hash is kept server-side."""
    token = secrets.token_urlsafe(48)
    return token, hashlib.sha256(token.encode()).hexdigest()


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_service_token(caller: str) -> str:
    now = int(time.time())
    return jwt.encode({"svc": caller, "iat": now, "exp": now + SERVICE_TTL}, secret_bytes("internal", "COMPANION_INTERNAL_KEY"),
                      algorithm="HS256")


def verify_service_token(token: str) -> str:
    claims = jwt.decode(token, secret_bytes("internal", "COMPANION_INTERNAL_KEY"), algorithms=["HS256"])
    return claims["svc"]
