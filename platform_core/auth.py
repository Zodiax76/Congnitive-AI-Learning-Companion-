"""Authentication and role-based access control for FastAPI services.

Users present the access token in the `cc_access` cookie (browser) or an `Authorization: Bearer`
header (API clients). Services verify it themselves with the public key.
"""
from dataclasses import dataclass, field

import jwt
from fastapi import Cookie, Header, HTTPException, Request

from . import logs, security

ROLES = ("learner", "instructor", "admin")

# What each role may do. Roles accumulate: an admin can do everything an instructor can, and so on.
PERMISSIONS = {
    "learner": {"lesson:create", "lesson:study", "group:create", "group:join", "chat:use", "message:send", "profile:edit"},
    "instructor": {"group:moderate", "analytics:group", "course:create"},
    "admin": {"admin:users", "admin:audit", "admin:system"},
}


def permissions_for(roles: list[str]) -> set[str]:
    """Roles are ordered: holding one grants it and every role below it."""
    known = [r for r in roles if r in ROLES] or ["learner"]
    top = max(ROLES.index(r) for r in known)
    return set().union(*(PERMISSIONS[r] for r in ROLES[: top + 1]))


@dataclass
class User:
    id: int
    username: str
    name: str
    roles: list[str]
    session_id: str
    token: str
    permissions: set[str] = field(default_factory=set)
    tenant: int = 1          # the organisation (brief section 12); 1 is "Independent learners"

    def can(self, permission: str) -> bool:
        return permission in self.permissions


def _token_from(request: Request, cc_access: str | None, authorization: str | None) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return cc_access


def current_user(request: Request, cc_access: str | None = Cookie(default=None),
                 authorization: str | None = Header(default=None)) -> User:
    token = _token_from(request, cc_access, authorization)
    if not token:
        raise HTTPException(401, "Please sign in")
    try:
        claims = security.verify_access_token(token)
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, "Session expired", headers={"X-Token-Expired": "1"})
    except jwt.InvalidTokenError:
        raise HTTPException(401, "Please sign in")
    roles = [r for r in claims.get("roles", []) if r in ROLES] or ["learner"]
    user = User(id=int(claims["sub"]), username=claims["username"], name=claims.get("name", claims["username"]),
                roles=roles, session_id=claims.get("sid", ""), token=token, permissions=permissions_for(roles),
                tenant=int(claims.get("tenant", 1)))
    logs.user_id_var.set(user.id)
    return user


def optional_user(request: Request, cc_access: str | None = Cookie(default=None),
                  authorization: str | None = Header(default=None)) -> User | None:
    try:
        return current_user(request, cc_access, authorization)
    except HTTPException:
        return None


def require(permission: str):
    """Dependency factory: the signed-in user must hold `permission`."""
    def dependency(request: Request, cc_access: str | None = Cookie(default=None),
                   authorization: str | None = Header(default=None)) -> User:
        user = current_user(request, cc_access, authorization)
        if not user.can(permission):
            raise HTTPException(403, f"This needs the {permission} permission")
        return user
    return dependency


def require_service(x_service_token: str | None = Header(default=None)) -> str:
    """Dependency for /internal/* endpoints: only our own services may call them."""
    if not x_service_token:
        raise HTTPException(403, "Internal endpoint")
    try:
        return security.verify_service_token(x_service_token)
    except jwt.InvalidTokenError:
        raise HTTPException(403, "Invalid service token")
