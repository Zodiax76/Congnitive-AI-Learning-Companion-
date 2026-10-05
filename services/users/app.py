"""User service: identity and the social graph.

Owns accounts, sessions, roles, connection requests and study groups. Issues the RS256 access
tokens every other service verifies, and rotates refresh tokens with reuse detection.
"""
import hashlib
import json
import logging
import re
import secrets

from fastapi import Cookie, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from platform_core import audit, auth, config, db, http, security
from platform_core.service import client_ip, create_app

log = logging.getLogger("companion.users")
DB = config.db_path("users")
REFRESH_TTL = 30 * 86400

SCHEMA = audit.SCHEMA + """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT UNIQUE NOT NULL COLLATE NOCASE,
    display_name TEXT NOT NULL,
    bio TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL,
    roles TEXT NOT NULL DEFAULT '["learner"]',
    disabled INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    last_login_at REAL
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    refresh_hash TEXT UNIQUE NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    revoked_at REAL,
    ip TEXT,
    user_agent TEXT
);
CREATE TABLE IF NOT EXISTS retired_refresh (
    refresh_hash TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    retired_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS connection_requests (
    id INTEGER PRIMARY KEY,
    requester_id INTEGER NOT NULL REFERENCES users(id),
    addressee_id INTEGER NOT NULL REFERENCES users(id),
    status TEXT NOT NULL,               -- pending | accepted | rejected
    created_at REAL NOT NULL,
    responded_at REAL,
    UNIQUE (requester_id, addressee_id)
);
CREATE TABLE IF NOT EXISTS study_groups (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    owner_id INTEGER NOT NULL REFERENCES users(id),
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS group_members (
    group_id INTEGER NOT NULL REFERENCES study_groups(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    joined_at REAL NOT NULL,
    PRIMARY KEY (group_id, user_id)
);
"""


def _check_db():
    with db.connect(DB) as conn:
        n = db.one(conn, "SELECT COUNT(*) AS n FROM users")["n"]
    return True, f"{n} users"


db.init(DB, SCHEMA + """
CREATE TABLE IF NOT EXISTS user_blocks (
    blocker_id INTEGER NOT NULL REFERENCES users(id),
    blocked_id INTEGER NOT NULL REFERENCES users(id),
    created_at REAL NOT NULL,
    PRIMARY KEY (blocker_id, blocked_id)
);
CREATE TABLE IF NOT EXISTS tenants (     -- brief section 12: organisations, each with its own users, courses and content
    id INTEGER PRIMARY KEY,
    slug TEXT UNIQUE NOT NULL COLLATE NOCASE,
    name TEXT NOT NULL,
    code_hash TEXT,                       -- SHA-256 of the join code; NULL: nobody can join by code
    created_at REAL NOT NULL
);""", [("users", "institution", "TEXT NOT NULL DEFAULT ''"),          # brief section 10: the profile
        ("users", "course", "TEXT NOT NULL DEFAULT ''"),
        ("users", "interests", "TEXT NOT NULL DEFAULT '[]'"),
        ("users", "profile_visibility", "TEXT NOT NULL DEFAULT 'everyone'"),   # everyone | connections
        ("users", "tenant_id", "INTEGER NOT NULL DEFAULT 1"),                  # brief section 12
        ("study_groups", "tenant_id", "INTEGER NOT NULL DEFAULT 1"),
        ("study_groups", "kind", "TEXT NOT NULL DEFAULT 'group'")])            # group | course
DEFAULT_TENANT = 1
with db.connect(DB) as _conn:
    _conn.execute("INSERT OR IGNORE INTO tenants (id, slug, name, created_at) VALUES (1, 'independent', 'Independent learners', ?)",
                  (db.now(),))
with db.connect(DB) as _conn:   # the brief's states are pending / accepted / rejected / blocked
    _conn.execute("UPDATE connection_requests SET status='rejected' WHERE status='declined'")
security.private_key()  # create the token keys before anyone needs them
app = create_app("users", "Cognitive Companion — user service", {"database": (_check_db, True)})


def record(request: Request | None, action: str, who=None, **kwargs):
    """Audit an action. `who` is the signed-in auth.User or a users row (dict)."""
    if isinstance(who, dict):
        actor_id, actor = who.get("id"), who.get("username")
    else:
        actor_id, actor = getattr(who, "id", None), getattr(who, "username", None)
    audit.record(DB, action, actor_id=actor_id, actor=actor, ip=client_ip(request) if request else None, **kwargs)


def roles_of(row: dict) -> list[str]:
    return db.loads(row["roles"], ["learner"])


def public(row: dict, full: bool = True) -> dict:
    """What anyone may see of a user. The profile fields only when the user shows them to this viewer."""
    out = {"id": row["id"], "username": row["username"], "display_name": row["display_name"]}
    if full:
        out.update(bio=row["bio"], institution=row.get("institution") or "", course=row.get("course") or "",
                   interests=db.loads(row.get("interests"), []))
    return out


def blocked_between(conn, a: int, b: int) -> bool:
    return bool(db.one(conn, "SELECT 1 FROM user_blocks WHERE (blocker_id=? AND blocked_id=?) OR (blocker_id=? AND blocked_id=?)",
                       a, b, b, a))


def blocked_by_me(conn, me: int) -> set[int]:
    return {r["blocked_id"] for r in db.all_(conn, "SELECT blocked_id FROM user_blocks WHERE blocker_id=?", me)}


def blocking_me(conn, me: int) -> set[int]:
    return {r["blocker_id"] for r in db.all_(conn, "SELECT blocker_id FROM user_blocks WHERE blocked_id=?", me)}


# ================================================================ auth

class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(default="", max_length=60)
    org_code: str = Field(default="", max_length=64)       # joins an organisation; empty: independent learner


def code_hash(code: str) -> str:
    return hashlib.sha256(code.strip().upper().encode()).hexdigest()


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=32)
    password: str = Field(min_length=1, max_length=128)


def _set_cookies(response: Response, access: str, refresh: str):
    secure = config.tls_enabled()
    response.set_cookie("cc_access", access, httponly=True, samesite="lax", secure=secure, max_age=security.ACCESS_TTL, path="/")
    response.set_cookie("cc_refresh", refresh, httponly=True, samesite="strict", secure=secure, max_age=REFRESH_TTL,
                        path="/api/auth")


def _start_session(conn, user: dict, request: Request, response: Response) -> dict:
    sid = secrets.token_hex(16)
    refresh, refresh_hash = security.new_refresh_token()
    db.insert(conn, """INSERT INTO sessions (id, user_id, refresh_hash, created_at, expires_at, ip, user_agent)
                       VALUES (?,?,?,?,?,?,?)""", sid, user["id"], refresh_hash, db.now(), db.now() + REFRESH_TTL,
              client_ip(request), request.headers.get("user-agent", "")[:200])
    conn.execute("UPDATE users SET last_login_at=? WHERE id=?", (db.now(), user["id"]))
    access = security.issue_access_token(user, roles_of(user), sid)
    _set_cookies(response, access, refresh)
    return {"ok": True, "roles": roles_of(user)}


@app.post("/api/auth/register")
def register(body: Credentials, request: Request, response: Response):
    password_hash = security.hash_password(body.password)   # ~0.5 s of CPU: not inside the write transaction
    with db.connect(DB, immediate=True) as conn:
        if db.one(conn, "SELECT id FROM users WHERE username = ?", body.username):
            raise HTTPException(409, "That username is taken")
        tenant = DEFAULT_TENANT
        if body.org_code.strip():
            row = db.one(conn, "SELECT id FROM tenants WHERE code_hash=?", code_hash(body.org_code))
            if not row:
                raise HTTPException(400, "No organisation uses that code")
            tenant = row["id"]
        first = db.one(conn, "SELECT COUNT(*) AS n FROM users")["n"] == 0
        # The first account on a new installation administers it.
        roles = ["admin"] if first else ["learner"]
        uid = db.insert(conn, """INSERT INTO users (username, display_name, password_hash, roles, created_at, tenant_id)
                                 VALUES (?,?,?,?,?,?)""", body.username, body.display_name.strip() or body.username,
                        password_hash, json.dumps(roles), db.now(), tenant)
        user = db.one(conn, "SELECT * FROM users WHERE id=?", uid)
        result = _start_session(conn, user, request, response)
    record(request, "user.register", user, target_type="user", target_id=uid, details={"roles": roles, "tenant": tenant})
    return result


@app.post("/api/auth/login")
def login(body: LoginIn, request: Request, response: Response):
    with db.connect(DB) as conn:
        user = db.one(conn, "SELECT * FROM users WHERE username = ?", body.username)
        if not user or not security.verify_password(body.password, user["password_hash"]):
            record(request, "auth.login_failed", details={"username": body.username[:32]})
            raise HTTPException(401, "Wrong username or password")
        if user["disabled"]:
            record(request, "auth.login_refused_disabled", user)
            raise HTTPException(403, "This account has been disabled")
        if security.needs_rehash(user["password_hash"]):
            conn.execute("UPDATE users SET password_hash=? WHERE id=?", (security.hash_password(body.password), user["id"]))
        result = _start_session(conn, user, request, response)
    record(request, "auth.login", user)
    return result


@app.post("/api/auth/refresh")
def refresh(request: Request, response: Response, cc_refresh: str | None = Cookie(default=None)):
    """Swap a refresh token for a new access token and a new refresh token (rotation).
    Presenting a refresh token that was already rotated means it leaked: its session is revoked."""
    if not cc_refresh:
        raise HTTPException(401, "Please sign in")
    presented = security.hash_refresh_token(cc_refresh)
    reused_by = None
    with db.connect(DB, immediate=True) as conn:
        session = db.one(conn, "SELECT * FROM sessions WHERE refresh_hash=?", presented)
        if session is None:
            retired = db.one(conn, "SELECT session_id FROM retired_refresh WHERE refresh_hash=?", presented)
            if retired:
                conn.execute("UPDATE sessions SET revoked_at=? WHERE id=? AND revoked_at IS NULL", (db.now(), retired["session_id"]))
                reused_by = db.one(conn, "SELECT user_id FROM sessions WHERE id=?", retired["session_id"])
        user = db.one(conn, "SELECT * FROM users WHERE id=?", session["user_id"]) if session else None
        valid = bool(session and user and not user["disabled"] and not session["revoked_at"]
                     and session["expires_at"] > db.now())
        if valid:
            new_refresh, new_hash = security.new_refresh_token()
            conn.execute("INSERT INTO retired_refresh (refresh_hash, session_id, retired_at) VALUES (?,?,?)",
                         (presented, session["id"], db.now()))
            conn.execute("UPDATE sessions SET refresh_hash=? WHERE id=?", (new_hash, session["id"]))
            _set_cookies(response, security.issue_access_token(user, roles_of(user), session["id"]), new_refresh)
            return {"ok": True}
    if reused_by:
        record(request, "auth.refresh_reuse_detected", {"id": reused_by["user_id"], "username": None},
               details={"action": "session revoked"})
    response.delete_cookie("cc_access", path="/")
    response.delete_cookie("cc_refresh", path="/api/auth")
    raise HTTPException(401, "Please sign in again")


@app.post("/api/auth/logout")
def logout(request: Request, response: Response, cc_refresh: str | None = Cookie(default=None),
           user: auth.User | None = Depends(auth.optional_user)):
    with db.connect(DB) as conn:
        if user:
            conn.execute("UPDATE sessions SET revoked_at=? WHERE id=?", (db.now(), user.session_id))
        if cc_refresh:
            conn.execute("UPDATE sessions SET revoked_at=? WHERE refresh_hash=?", (db.now(), security.hash_refresh_token(cc_refresh)))
    if user:
        record(request, "auth.logout", user)
    response.delete_cookie("cc_access", path="/")
    response.delete_cookie("cc_refresh", path="/api/auth")
    return {"ok": True}


# ================================================================ profile & discovery

@app.get("/api/me")
def me(user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        row = db.one(conn, "SELECT * FROM users WHERE id=?", user.id)
        tenant = db.one(conn, "SELECT id, slug, name FROM tenants WHERE id=?", row["tenant_id"]) if row else None
    if not row or row["disabled"]:
        raise HTTPException(401, "Please sign in")
    return {**public(row), "profile_visibility": row["profile_visibility"], "roles": roles_of(row),
            "permissions": sorted(auth.permissions_for(roles_of(row))), "tenant": tenant}


class Profile(BaseModel):
    display_name: str = Field(min_length=1, max_length=60)
    bio: str = Field(default="", max_length=300)
    institution: str = Field(default="", max_length=120)
    course: str = Field(default="", max_length=120)
    interests: list[str] = Field(default_factory=list, max_length=12)
    profile_visibility: str = Field(default="everyone", pattern="^(everyone|connections)$")


@app.put("/api/me")
def update_me(body: Profile, user: auth.User = Depends(auth.require("profile:edit"))):
    interests = [i.strip()[:40] for i in body.interests if i.strip()]
    with db.connect(DB) as conn:
        conn.execute("""UPDATE users SET display_name=?, bio=?, institution=?, course=?, interests=?, profile_visibility=?
                        WHERE id=?""", (body.display_name, body.bio, body.institution.strip(), body.course.strip(),
                                        json.dumps(interests), body.profile_visibility, user.id))
    return {"ok": True}


def connection_status(conn, me: int, other: int) -> str:
    """The brief's connection states, as seen by `me`:
    none | outgoing (my request is pending) | incoming (theirs is pending) | connected (accepted) |
    rejected (they rejected my request) | blocked (I blocked them).
    Someone who blocked me shows as "none", so nothing gives the block away; they just can't be found."""
    if db.one(conn, "SELECT 1 FROM user_blocks WHERE blocker_id=? AND blocked_id=?", me, other):
        return "blocked"
    if db.one(conn, "SELECT 1 FROM user_blocks WHERE blocker_id=? AND blocked_id=?", other, me):
        return "none"
    row = db.one(conn, """SELECT requester_id, status FROM connection_requests
                          WHERE (requester_id=? AND addressee_id=?) OR (requester_id=? AND addressee_id=?)
                          ORDER BY status = 'accepted' DESC, created_at DESC LIMIT 1""", me, other, other, me)
    if not row:
        return "none"
    if row["status"] == "accepted":
        return "connected"
    if row["status"] == "rejected":
        return "rejected" if row["requester_id"] == me else "none"   # I rejected them: I may still connect
    return "outgoing" if row["requester_id"] == me else "incoming"


def visible_to(row: dict, status: str) -> bool:
    return row.get("profile_visibility", "everyone") == "everyone" or status == "connected"


def _topics(user_ids: list[int]) -> dict[int, dict]:
    """Study topics and lesson counts per user, from the learning service (empty if it's down)."""
    if not user_ids:
        return {}
    try:
        data = http.get_json("learning", "/internal/topics", params={"user_ids": ",".join(map(str, user_ids))})
    except Exception:
        return {}
    return {int(k): v for k, v in data.items()}


def _people(conn, me: int, rows: list[dict]) -> list[dict]:
    topics = _topics([me] + [r["id"] for r in rows])
    mine = set(topics.get(me, {}).get("terms", []))
    out = []
    for r in rows:
        theirs = set(topics.get(r["id"], {}).get("terms", []))
        shared, union = sorted(mine & theirs), mine | theirs
        status = connection_status(conn, me, r["id"])
        out.append({**public(r, visible_to(r, status)), "shared_topics": shared[:8],
                    "match": round(100 * len(shared) / len(union)) if union else 0,
                    "status": status, "connected": status == "connected",
                    "lessons": topics.get(r["id"], {}).get("lessons", 0)})
    return out


@app.get("/api/people/{peer_id}")
def person(peer_id: int, user: auth.User = Depends(auth.current_user)):
    """A person's profile, as this viewer may see it, with the connection state and what you have in common."""
    with db.connect(DB) as conn:
        row = db.one(conn, "SELECT * FROM users WHERE id=? AND disabled=0 AND tenant_id=?", peer_id, user.tenant)
        if not row or peer_id in blocking_me(conn, user.id):
            raise HTTPException(404, "User not found")
        out = _people(conn, user.id, [row])[0]
        mine = _connected_ids(conn, user.id)
        out["mutual_connections"] = len(mine & _connected_ids(conn, peer_id))
        out["profile_hidden"] = not visible_to(row, out["status"])
    return out


def _connected_ids(conn, uid: int) -> set[int]:
    rows = db.all_(conn, """SELECT CASE WHEN requester_id=? THEN addressee_id ELSE requester_id END AS peer
                            FROM connection_requests WHERE status='accepted' AND (requester_id=? OR addressee_id=?)""", uid, uid, uid)
    return {r["peer"] for r in rows}


@app.get("/api/people")
def people(user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        hidden = blocking_me(conn, user.id) | blocked_by_me(conn, user.id)
        rows = [r for r in db.all_(conn, "SELECT * FROM users WHERE id != ? AND disabled = 0 AND tenant_id = ?", user.id, user.tenant)
                if r["id"] not in hidden]
        out = _people(conn, user.id, rows)
    return sorted(out, key=lambda p: (-p["match"], p["display_name"].lower()))


@app.get("/api/users/search")
def search_users(q: str, user: auth.User = Depends(auth.current_user)):
    term = q.strip().lstrip("@")
    if len(term) < 2:
        raise HTTPException(400, "Type at least 2 characters")
    like = "%" + term.replace("%", r"\%").replace("_", r"\_") + "%"
    with db.connect(DB) as conn:
        rows = db.all_(conn, r"""SELECT * FROM users WHERE id != ? AND disabled = 0 AND tenant_id = ? AND
                                (username LIKE ? ESCAPE '\' OR display_name LIKE ? ESCAPE '\')
                                ORDER BY username = ? COLLATE NOCASE DESC, username LIMIT 20""",
                       user.id, user.tenant, like, like, term)
        hidden = blocking_me(conn, user.id)          # whoever blocked me can't be found by me
        return _people(conn, user.id, [r for r in rows if r["id"] not in hidden])


@app.get("/api/users/by-username/{username}")
def user_by_username(username: str, user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        row = db.one(conn, "SELECT * FROM users WHERE username = ? AND disabled = 0 AND tenant_id = ?", username.lstrip("@"), user.tenant)
        if not row or row["id"] in blocking_me(conn, user.id):
            raise HTTPException(404, f"No user called @{username.lstrip('@')}")
        return _people(conn, user.id, [row])[0]


# ================================================================ your own data (brief section 12)

@app.get("/api/me/export")
def export_me(request: Request, user: auth.User = Depends(auth.current_user)):
    """Everything the platform holds about you, from every service, as one JSON file."""
    with db.connect(DB) as conn:
        row = db.one(conn, "SELECT * FROM users WHERE id=?", user.id)
        account = {**public(row), "profile_visibility": row["profile_visibility"], "roles": roles_of(row),
                   "organisation": db.one(conn, "SELECT slug, name FROM tenants WHERE id=?", row["tenant_id"]),
                   "created_at": row["created_at"], "last_login_at": row["last_login_at"]}
        social = {
            "sessions": db.all_(conn, "SELECT created_at, expires_at, revoked_at, ip, user_agent FROM sessions WHERE user_id=? ORDER BY created_at",
                                user.id),
            "connection_requests": db.all_(conn, """SELECT r.status, r.created_at, r.responded_at, r.requester_id = ? AS sent_by_me,
                                                   u.username AS other FROM connection_requests r JOIN users u
                                                   ON u.id = CASE WHEN r.requester_id = ? THEN r.addressee_id ELSE r.requester_id END
                                                   WHERE r.requester_id = ? OR r.addressee_id = ?""", user.id, user.id, user.id, user.id),
            "blocked": db.all_(conn, "SELECT u.username, b.created_at FROM user_blocks b JOIN users u ON u.id = b.blocked_id WHERE b.blocker_id=?",
                               user.id),
            "groups": db.all_(conn, """SELECT g.name, g.kind, g.owner_id = ? AS owner, m.joined_at FROM group_members m
                                      JOIN study_groups g ON g.id = m.group_id WHERE m.user_id=?""", user.id, user.id),
        }
    out = {"exported_at": db.now(), "account": account, **social}
    for service in ("learning", "chat"):
        try:
            out[service] = http.get_json(service, f"/internal/users/{user.id}/export", timeout=60)
        except Exception as exc:
            raise HTTPException(503, f"The {service} service couldn't be reached; try again shortly") from exc
    record(request, "user.export", user, target_type="user", target_id=user.id)
    return JSONResponse(out, headers={"Content-Disposition": f'attachment; filename="companion-{user.username}.json"'})


class ConfirmIn(BaseModel):
    password: str = Field(min_length=1, max_length=128)


@app.delete("/api/me")
def delete_me(body: ConfirmIn, request: Request, response: Response, user: auth.User = Depends(auth.current_user)):
    """Delete your account and everything you own or wrote, in every service. The other services go
    first: if one can't be reached, nothing is deleted here and you can try again."""
    with db.connect(DB) as conn:
        row = db.one(conn, "SELECT * FROM users WHERE id=?", user.id)
        if not row or not security.verify_password(body.password, row["password_hash"]):
            raise HTTPException(403, "Wrong password")
        if "admin" in roles_of(row):
            admins = [r for r in db.all_(conn, "SELECT roles FROM users WHERE disabled=0") if "admin" in roles_of(r)]
            if len(admins) <= 1:
                raise HTTPException(400, "You're the only administrator: make someone else an administrator first")
        owned_groups = [r["id"] for r in db.all_(conn, "SELECT id FROM study_groups WHERE owner_id=?", user.id)]
    removed = {}
    try:
        removed["learning"] = http.post_json("learning", f"/internal/users/{user.id}/delete", {"group_ids": owned_groups}, timeout=300)
        removed["chat"] = http.post_json("chat", f"/internal/users/{user.id}/delete", timeout=60)
    except Exception as exc:
        raise HTTPException(503, "Not every service could be reached, so nothing more was deleted; try again shortly") from exc
    with db.connect(DB, immediate=True) as conn:
        sessions = [r["id"] for r in db.all_(conn, "SELECT id FROM sessions WHERE user_id=?", user.id)]
        if sessions:
            conn.execute(f"DELETE FROM retired_refresh WHERE session_id IN ({db.placeholders(sessions)})", sessions)
        if owned_groups:
            conn.execute(f"DELETE FROM group_members WHERE group_id IN ({db.placeholders(owned_groups)})", owned_groups)
            conn.execute(f"DELETE FROM study_groups WHERE id IN ({db.placeholders(owned_groups)})", owned_groups)
        for sql in ("DELETE FROM sessions WHERE user_id=?", "DELETE FROM group_members WHERE user_id=?",
                    "DELETE FROM connection_requests WHERE requester_id=?1 OR addressee_id=?1",
                    "DELETE FROM user_blocks WHERE blocker_id=?1 OR blocked_id=?1", "DELETE FROM users WHERE id=?"):
            conn.execute(sql, (user.id,))
    # The audit log keeps the security events about this account (who, what, when; never content): its
    # hash chain can't be edited, and the record of e.g. sign-ins is kept for security.
    record(request, "user.deleted", user, target_type="user", target_id=user.id,
           details={k: v for part in removed.values() for k, v in part.items()})
    response.delete_cookie("cc_access", path="/")
    response.delete_cookie("cc_refresh", path="/api/auth")
    return {"ok": True, "removed": removed}


# ================================================================ connections

@app.post("/api/people/{peer_id}/connect")
def request_connection(peer_id: int, request: Request, user: auth.User = Depends(auth.current_user)):
    if peer_id == user.id:
        raise HTTPException(400, "You can't connect with yourself")
    with db.connect(DB) as conn:
        if not db.one(conn, "SELECT id FROM users WHERE id=? AND disabled=0 AND tenant_id=?", peer_id, user.tenant) \
                or peer_id in blocking_me(conn, user.id):
            raise HTTPException(404, "User not found")
        status = connection_status(conn, user.id, peer_id)
        if status == "blocked":
            raise HTTPException(409, "Unblock this person first")
        if status == "rejected":
            raise HTTPException(409, "They declined your request; they can still connect with you")
        if status == "incoming":
            conn.execute("UPDATE connection_requests SET status='accepted', responded_at=? WHERE requester_id=? AND addressee_id=?",
                         (db.now(), peer_id, user.id))
            result = "connected"
        elif status == "none":
            conn.execute("DELETE FROM connection_requests WHERE requester_id=? AND addressee_id=?", (user.id, peer_id))
            db.insert(conn, "INSERT INTO connection_requests (requester_id, addressee_id, status, created_at) VALUES (?,?, 'pending', ?)",
                      user.id, peer_id, db.now())
            result = "outgoing"
        else:
            return {"status": status}
    record(request, f"connection.{'accepted' if result == 'connected' else 'requested'}", user, target_type="user", target_id=peer_id)
    http.notify("chat", "/internal/events", {"user_ids": [peer_id], "event": {"type": "connection", "status": result}})
    return {"status": result}


@app.delete("/api/people/{peer_id}/connect")
def remove_connection(peer_id: int, request: Request, user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        conn.execute("""DELETE FROM connection_requests WHERE (requester_id=? AND addressee_id=?)
                        OR (requester_id=? AND addressee_id=?)""", (user.id, peer_id, peer_id, user.id))
    record(request, "connection.removed", user, target_type="user", target_id=peer_id)
    return {"ok": True}


@app.get("/api/connections")
def my_connections(user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        rows = db.all_(conn, """
            SELECT r.id, r.status, r.requester_id, r.created_at, u.id AS peer_id, u.username, u.display_name
            FROM connection_requests r JOIN users u
              ON u.id = CASE WHEN r.requester_id = ? THEN r.addressee_id ELSE r.requester_id END
            WHERE (r.requester_id = ? OR r.addressee_id = ?) AND r.status != 'rejected'
            ORDER BY r.created_at DESC""", user.id, user.id, user.id)
        hidden = blocking_me(conn, user.id) | blocked_by_me(conn, user.id)
        blocked = db.all_(conn, """SELECT u.id, u.username, u.display_name, b.created_at FROM user_blocks b
                                   JOIN users u ON u.id = b.blocked_id WHERE b.blocker_id = ? ORDER BY b.created_at DESC""", user.id)
    out = {"connected": [], "incoming": [], "outgoing": [],
           "blocked": [{"id": b["id"], "username": b["username"], "display_name": b["display_name"], "since": b["created_at"]}
                       for b in blocked]}
    for r in rows:
        if r["peer_id"] in hidden:
            continue
        kind = "connected" if r["status"] == "accepted" else "outgoing" if r["requester_id"] == user.id else "incoming"
        out[kind].append({"request_id": r["id"], "id": r["peer_id"], "username": r["username"],
                          "display_name": r["display_name"], "since": r["created_at"]})
    return out


@app.post("/api/people/{peer_id}/block")
def block(peer_id: int, request: Request, user: auth.User = Depends(auth.current_user)):
    """Blocked: they can't find you, request a connection, message you or share with you. Any connection ends."""
    if peer_id == user.id:
        raise HTTPException(400, "You can't block yourself")
    with db.connect(DB) as conn:
        if not db.one(conn, "SELECT id FROM users WHERE id=?", peer_id):
            raise HTTPException(404, "User not found")
        conn.execute("INSERT OR IGNORE INTO user_blocks (blocker_id, blocked_id, created_at) VALUES (?,?,?)",
                     (user.id, peer_id, db.now()))
        conn.execute("""DELETE FROM connection_requests WHERE (requester_id=? AND addressee_id=?)
                        OR (requester_id=? AND addressee_id=?)""", (user.id, peer_id, peer_id, user.id))
    record(request, "connection.blocked", user, target_type="user", target_id=peer_id)
    http.notify("learning", "/internal/blocked", {"blocker_id": user.id, "blocked_id": peer_id})   # withdraw direct shares
    return {"status": "blocked"}


@app.delete("/api/people/{peer_id}/block")
def unblock(peer_id: int, request: Request, user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        conn.execute("DELETE FROM user_blocks WHERE blocker_id=? AND blocked_id=?", (user.id, peer_id))
    record(request, "connection.unblocked", user, target_type="user", target_id=peer_id)
    return {"status": "none"}


@app.post("/api/connections/{request_id}/{decision}")
def answer_request(request_id: int, decision: str, request: Request, user: auth.User = Depends(auth.current_user)):
    decision = {"decline": "reject"}.get(decision, decision)   # "decline" kept for older clients
    if decision not in ("accept", "reject"):
        raise HTTPException(404, "Use accept or reject")
    with db.connect(DB) as conn:
        req = db.one(conn, "SELECT * FROM connection_requests WHERE id=?", request_id)
        if not req or req["addressee_id"] != user.id or req["status"] != "pending":
            raise HTTPException(404, "No pending request")
        conn.execute("UPDATE connection_requests SET status=?, responded_at=? WHERE id=?",
                     ("accepted" if decision == "accept" else "rejected", db.now(), request_id))
    record(request, f"connection.{decision}ed", user, target_type="user", target_id=req["requester_id"])
    http.notify("chat", "/internal/events", {"user_ids": [req["requester_id"]], "event": {"type": "connection", "status": decision}})
    return {"ok": True}


@app.get("/api/requests/count")
def pending_requests(user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        n = db.one(conn, "SELECT COUNT(*) AS n FROM connection_requests WHERE addressee_id=? AND status='pending'", user.id)["n"]
    return {"requests": n}


# ================================================================ study groups

class GroupIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=300)
    kind: str = Field(default="group", pattern="^(group|course)$")     # a course is created by an instructor


def _require_group(conn, group_id: int, tenant: int | None = None) -> dict:
    group = db.one(conn, "SELECT * FROM study_groups WHERE id=?", group_id)
    if not group or (tenant is not None and group["tenant_id"] != tenant):
        raise HTTPException(404, "Group not found")
    return group


@app.get("/api/groups")
def list_groups(user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        groups = db.all_(conn, """
            SELECT g.id, g.name, g.description, g.created_at, g.owner_id, g.kind,
                   (SELECT COUNT(*) FROM group_members m WHERE m.group_id = g.id) AS members,
                   EXISTS(SELECT 1 FROM group_members m WHERE m.group_id = g.id AND m.user_id = ?) AS joined
            FROM study_groups g WHERE g.tenant_id = ? ORDER BY g.kind = 'course' DESC, joined DESC, g.created_at DESC""",
                        user.id, user.tenant)
    try:
        shared = http.get_json("learning", "/internal/groups/share-counts",
                               params={"ids": ",".join(str(g["id"]) for g in groups)}) if groups else {}
    except Exception:
        shared = {}
    for g in groups:
        g["shared"] = shared.get(str(g["id"]), 0)
    return groups


@app.post("/api/groups")
def create_group(body: GroupIn, request: Request, user: auth.User = Depends(auth.require("group:create"))):
    if body.kind == "course" and not user.can("course:create"):
        raise HTTPException(403, "Only instructors can create courses")
    with db.connect(DB) as conn:
        gid = db.insert(conn, "INSERT INTO study_groups (name, description, owner_id, created_at, tenant_id, kind) VALUES (?,?,?,?,?,?)",
                        body.name.strip(), body.description.strip(), user.id, db.now(), user.tenant, body.kind)
        db.insert(conn, "INSERT INTO group_members (group_id, user_id, joined_at) VALUES (?,?,?)", gid, user.id, db.now())
    record(request, "group.create", user, target_type="group", target_id=gid, details={"kind": body.kind})
    return {"id": gid}


@app.post("/api/groups/{group_id}/join")
def join_group(group_id: int, request: Request, user: auth.User = Depends(auth.require("group:join"))):
    with db.connect(DB) as conn:
        _require_group(conn, group_id, user.tenant)
        conn.execute("INSERT OR IGNORE INTO group_members (group_id, user_id, joined_at) VALUES (?,?,?)",
                     (group_id, user.id, db.now()))
    record(request, "group.join", user, target_type="group", target_id=group_id)
    return {"ok": True}


@app.post("/api/groups/{group_id}/leave")
def leave_group(group_id: int, request: Request, user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        conn.execute("DELETE FROM group_members WHERE group_id=? AND user_id=?", (group_id, user.id))
    record(request, "group.leave", user, target_type="group", target_id=group_id)
    return {"ok": True}


@app.get("/api/groups/{group_id}")
def get_group(group_id: int, user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        group = _require_group(conn, group_id, user.tenant)
        if not db.one(conn, "SELECT 1 AS x FROM group_members WHERE group_id=? AND user_id=?", group_id, user.id):
            raise HTTPException(403, "Join the group first")
        members = db.all_(conn, """SELECT u.id, u.display_name, u.username FROM group_members m
                                   JOIN users u ON u.id = m.user_id WHERE m.group_id=? ORDER BY m.joined_at""", group_id)
    return {"id": group["id"], "name": group["name"], "description": group["description"], "owner_id": group["owner_id"],
            "kind": group["kind"], "members": members}


# ================================================================ administration (RBAC: admin)

@app.get("/api/admin/users")
def admin_users(user: auth.User = Depends(auth.require("admin:users"))):
    with db.connect(DB) as conn:
        rows = db.all_(conn, "SELECT id, username, display_name, roles, disabled, created_at, last_login_at, tenant_id FROM users ORDER BY id")
    for r in rows:
        r["roles"] = db.loads(r["roles"], ["learner"])
    return rows


class RolesIn(BaseModel):
    roles: list[str] = Field(min_length=1, max_length=3)


@app.put("/api/admin/users/{user_id}/roles")
def set_roles(user_id: int, body: RolesIn, request: Request, admin: auth.User = Depends(auth.require("admin:users"))):
    roles = [r for r in body.roles if r in auth.ROLES]
    if not roles:
        raise HTTPException(400, f"Roles must be some of {', '.join(auth.ROLES)}")
    with db.connect(DB, immediate=True) as conn:
        target = db.one(conn, "SELECT * FROM users WHERE id=?", user_id)
        if not target:
            raise HTTPException(404, "User not found")
        if "admin" in roles_of(target) and "admin" not in roles:
            admins = [r for r in db.all_(conn, "SELECT roles FROM users WHERE disabled=0") if "admin" in roles_of(r)]
            if len(admins) <= 1:
                raise HTTPException(400, "Keep at least one administrator")
        conn.execute("UPDATE users SET roles=? WHERE id=?", (json.dumps(roles), user_id))
    record(request, "admin.roles_changed", admin, target_type="user", target_id=user_id,
           details={"from": roles_of(target), "to": roles})
    return {"ok": True, "roles": roles}


class TenantIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    slug: str = Field(min_length=2, max_length=40, pattern=r"^[a-z0-9-]+$")


def _new_code() -> str:
    return "-".join(secrets.token_hex(2).upper() for _ in range(3))     # e.g. 4F2A-91C0-7B3E


@app.get("/api/admin/tenants")
def admin_tenants(user: auth.User = Depends(auth.require("admin:users"))):
    with db.connect(DB) as conn:
        return db.all_(conn, """SELECT t.id, t.slug, t.name, t.created_at, t.code_hash IS NOT NULL AS joinable,
                                  (SELECT COUNT(*) FROM users u WHERE u.tenant_id = t.id) AS users,
                                  (SELECT COUNT(*) FROM study_groups g WHERE g.tenant_id = t.id AND g.kind = 'course') AS courses
                                FROM tenants t ORDER BY t.id""")


@app.post("/api/admin/tenants")
def create_tenant(body: TenantIn, request: Request, admin: auth.User = Depends(auth.require("admin:users"))):
    """A new organisation and its join code. The code is shown once; only its hash is kept."""
    code = _new_code()
    with db.connect(DB) as conn:
        if db.one(conn, "SELECT id FROM tenants WHERE slug=?", body.slug):
            raise HTTPException(409, "That short name is taken")
        tid = db.insert(conn, "INSERT INTO tenants (slug, name, code_hash, created_at) VALUES (?,?,?,?)",
                        body.slug, body.name.strip(), code_hash(code), db.now())
    record(request, "admin.tenant_created", admin, target_type="tenant", target_id=tid, details={"slug": body.slug})
    return {"id": tid, "code": code}


@app.post("/api/admin/tenants/{tenant_id}/code")
def new_tenant_code(tenant_id: int, request: Request, admin: auth.User = Depends(auth.require("admin:users"))):
    code = _new_code()
    with db.connect(DB) as conn:
        if not conn.execute("UPDATE tenants SET code_hash=? WHERE id=?", (code_hash(code), tenant_id)).rowcount:
            raise HTTPException(404, "Organisation not found")
    record(request, "admin.tenant_code_rotated", admin, target_type="tenant", target_id=tenant_id)
    return {"code": code}


class MoveIn(BaseModel):
    tenant_id: int


@app.put("/api/admin/users/{user_id}/tenant")
def move_user(user_id: int, body: MoveIn, request: Request, admin: auth.User = Depends(auth.require("admin:users"))):
    """Move an account to another organisation. It leaves its groups and connections there; its own
    lessons move with it, and shares across the boundary stop working."""
    with db.connect(DB) as conn:
        target = db.one(conn, "SELECT * FROM users WHERE id=?", user_id)
        if not target or not db.one(conn, "SELECT id FROM tenants WHERE id=?", body.tenant_id):
            raise HTTPException(404, "User or organisation not found")
        conn.execute("UPDATE users SET tenant_id=? WHERE id=?", (body.tenant_id, user_id))
        conn.execute("DELETE FROM group_members WHERE user_id=? AND group_id IN (SELECT id FROM study_groups WHERE tenant_id != ?)",
                     (user_id, body.tenant_id))
        conn.execute("DELETE FROM connection_requests WHERE requester_id=? OR addressee_id=?", (user_id, user_id))
        conn.execute("UPDATE sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL", (db.now(), user_id))   # new token, new tenant
    http.notify("learning", "/internal/tenant-moved", {"user_id": user_id, "tenant_id": body.tenant_id})
    record(request, "admin.user_moved", admin, target_type="user", target_id=user_id,
           details={"from": target["tenant_id"], "to": body.tenant_id})
    return {"ok": True}


class DisabledIn(BaseModel):
    disabled: bool


@app.put("/api/admin/users/{user_id}/disabled")
def set_disabled(user_id: int, body: DisabledIn, request: Request, admin: auth.User = Depends(auth.require("admin:users"))):
    if user_id == admin.id:
        raise HTTPException(400, "You can't disable your own account")
    with db.connect(DB) as conn:
        if not db.one(conn, "SELECT id FROM users WHERE id=?", user_id):
            raise HTTPException(404, "User not found")
        conn.execute("UPDATE users SET disabled=? WHERE id=?", (int(body.disabled), user_id))
        if body.disabled:  # sign them out everywhere; their access token lapses within 15 minutes
            conn.execute("UPDATE sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL", (db.now(), user_id))
    record(request, "admin.user_disabled" if body.disabled else "admin.user_enabled", admin, target_type="user", target_id=user_id)
    return {"ok": True}


# ================================================================ internal (other services only)

internal = Depends(auth.require_service)


@app.get("/internal/users", dependencies=[internal])
def internal_users(ids: str):
    wanted = [int(i) for i in ids.split(",") if i.strip().isdigit()]
    if not wanted:
        return []
    with db.connect(DB) as conn:
        rows = db.all_(conn, f"SELECT * FROM users WHERE id IN ({db.placeholders(wanted)})", *wanted)
    return [{**public(r), "tenant_id": r["tenant_id"]} for r in rows]


@app.get("/internal/connected", dependencies=[internal])
def internal_connected(a: int, b: int):
    with db.connect(DB) as conn:
        tenants = {r["tenant_id"] for r in db.all_(conn, "SELECT tenant_id FROM users WHERE id IN (?, ?)", a, b)}
        return {"connected": connection_status(conn, a, b) == "connected" and not blocked_between(conn, a, b) and len(tenants) == 1,
                "blocked": blocked_between(conn, a, b)}


@app.get("/internal/users/{user_id}/groups", dependencies=[internal])
def internal_user_groups(user_id: int):
    with db.connect(DB) as conn:
        return [r["group_id"] for r in db.all_(conn, "SELECT group_id FROM group_members WHERE user_id=?", user_id)]


@app.get("/internal/groups/{group_id}/members", dependencies=[internal])
def internal_group_members(group_id: int):
    with db.connect(DB) as conn:
        _require_group(conn, group_id)
        return db.all_(conn, """SELECT u.id, u.display_name, u.username FROM group_members m
                                JOIN users u ON u.id = m.user_id WHERE m.group_id=? ORDER BY m.joined_at""", group_id)


@app.get("/internal/audit", dependencies=[internal])
def internal_audit(limit: int = 100, action: str | None = None):
    return audit.entries(DB, limit=min(limit, 1000), action=action)


@app.get("/internal/audit/verify", dependencies=[internal])
def internal_audit_verify():
    return audit.verify(DB)


@app.get("/internal/stats", dependencies=[internal])
def internal_stats():
    with db.connect(DB) as conn:
        return {"users": db.one(conn, "SELECT COUNT(*) AS n FROM users")["n"],
                "active_sessions": db.one(conn, "SELECT COUNT(*) AS n FROM sessions WHERE revoked_at IS NULL AND expires_at > ?", db.now())["n"],
                "groups": db.one(conn, "SELECT COUNT(*) AS n FROM study_groups")["n"]}
