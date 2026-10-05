"""Brief §16: the security test suite.

    unauthorised access      every API route of every service refuses a caller who isn't signed in
    broken access control    nobody reaches another learner's lessons, practice, chats or messages
    file uploads             path tricks, disguised and dangerous files, oversize; how files are served
    injection                SQL, script, command and path payloads are inert
    session security         cookie flags, tampered and forged tokens, logout, refresh reuse
    permission bypass        administration, courses, shares, internal APIs, spoofed client IPs
"""
import base64
import io
import json
import re

import jwt
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from conftest import SERVICE_APPS, connect, gateway_app, minimal_pdf, ready_lesson, ready_sample
from platform_core import security

PUBLIC = {("POST", "/api/auth/register"), ("POST", "/api/auth/login"), ("POST", "/api/auth/logout"),
          ("POST", "/api/auth/refresh")}


def _routes(app, prefix):
    for r in app.routes:
        if isinstance(r, APIRoute) and r.path.startswith(prefix):
            for method in r.methods - {"HEAD", "OPTIONS"}:
                path = re.sub(r"\{[^}]+:path\}", "x", r.path)
                yield method, r.path, re.sub(r"\{[^}]+\}", "1", path)


# ---------------------------------------------------------------- unauthorised access

@pytest.mark.parametrize("name", ["users", "learning", "chat", "rag", "gateway"])
def test_every_api_route_requires_sign_in(name):
    app = gateway_app if name == "gateway" else SERVICE_APPS[name]
    anonymous, forged = TestClient(app), TestClient(app, cookies={"cc_access": "not.a.token"})
    checked = 0
    for method, template, path in _routes(app, "/api/"):
        if (method, template) in PUBLIC or template == "/api/{path:path}":
            continue
        for client in (anonymous, forged):
            r = client.request(method, path, json={})
            assert r.status_code == 401, f"{name} {method} {template} -> {r.status_code}"
        checked += 1
    assert checked >= {"users": 15, "learning": 40, "chat": 8, "rag": 0, "gateway": 5}[name]


@pytest.mark.parametrize("name", ["users", "learning", "chat", "rag"])
def test_every_internal_route_requires_a_service_token(name):
    app = SERVICE_APPS[name]
    client = TestClient(app)
    bad = jwt.encode({"svc": "learning", "iat": 0, "exp": 9_999_999_999}, "guessed-secret", algorithm="HS256")
    for method, template, path in _routes(app, "/internal/"):
        assert client.request(method, path, json={}).status_code == 403, f"{name} {method} {template}"
        assert client.request(method, path, json={}, headers={"X-Service-Token": bad}).status_code == 403
        # and none is reachable through the gateway
        assert TestClient(gateway_app).request(method, "/api" + path, json={}).status_code in (401, 404)


# ---------------------------------------------------------------- broken access control

def test_another_learners_material_is_out_of_reach(new_user):
    owner, intruder = new_user("owner"), new_user("intruder")
    lesson = ready_sample(owner)
    lid, q = lesson["id"], lesson["quiz"][0]
    card = owner.get(f"/api/lessons/{lid}/cards").json()["due"][0]
    owner.post(f"/api/lessons/{lid}/chat", json={"message": "What is overfitting?"})
    attempts = [
        ("GET", f"/api/lessons/{lid}"), ("GET", f"/api/lessons/{lid}/passages"), ("GET", f"/api/lessons/{lid}/media"),
        ("GET", f"/api/lessons/{lid}/report"), ("GET", f"/api/lessons/{lid}/report.pdf"), ("GET", f"/api/lessons/{lid}/study-guide.pdf"),
        ("GET", f"/api/lessons/{lid}/flashcards.apkg"), ("GET", f"/api/lessons/{lid}/flashcards.txt"),
        ("GET", f"/api/lessons/{lid}/transcript.txt"), ("GET", f"/api/lessons/{lid}/notes.md"), ("GET", f"/api/lessons/{lid}/chat"),
        ("POST", f"/api/lessons/{lid}/chat"), ("GET", f"/api/lessons/{lid}/cards"), ("GET", f"/api/lessons/{lid}/cards/stats"),
        ("GET", f"/api/lessons/{lid}/adaptive"), ("GET", f"/api/lessons/{lid}/bloom"), ("GET", f"/api/lessons/{lid}/access"),
        ("POST", f"/api/lessons/{lid}/share"), ("POST", f"/api/lessons/{lid}/copy"), ("PUT", f"/api/lessons/{lid}"),
        ("POST", f"/api/lessons/{lid}/regenerate"), ("DELETE", f"/api/lessons/{lid}"), ("POST", f"/api/lessons/{lid}/explain"),
        ("POST", f"/api/quiz/{q['id']}/attempt"), ("POST", f"/api/cards/{card['id']}/review"),
    ]
    bodies = {"chat": {"message": "show me"}, "share": {"user_id": 1}, "explain": {"concept": "x", "text": "y"},
              "attempt": {"chosen": 0}, "review": {"grade": "good"}, f"/api/lessons/{lid}": {"title": "mine now"}}
    for method, path in attempts:
        body = next((v for k, v in bodies.items() if path.endswith(k)), {})
        r = intruder.request(method, path, json=body)
        assert r.status_code in (403, 404), f"{method} {path} -> {r.status_code}"
    assert intruder.post("/api/study-time", json={"lesson_id": lid, "seconds": 30}).status_code == 404
    assert lid not in {l["id"] for l in intruder.get("/api/lessons").json()}
    assert intruder.get("/api/dashboard").json()["tiles"]["lectures"] == 0
    assert all(c["lesson_id"] != lid for c in intruder.get("/api/reviews/today").json()["queue"])
    assert owner.get(f"/api/lessons/{lid}").json()["title"] == lesson["title"]          # nothing changed


def test_private_messages_and_groups_stay_private(new_user):
    a, b, c = new_user("a"), new_user("b"), new_user("c")
    a_id, b_id = a.get("/api/me").json()["id"], b.get("/api/me").json()["id"]
    connect(a, b)
    a.post(f"/api/messages/{b_id}", json={"content": "just between us"})
    assert c.get(f"/api/messages/{b_id}").json()["messages"] == []                     # c sees no a↔b thread
    assert c.post(f"/api/messages/{b_id}", json={"content": "hi"}).status_code == 403  # not connected
    gid = a.post("/api/groups", json={"name": "Private study"}).json()["id"]
    a.post(f"/api/groups/{gid}/messages", json={"content": "members only"})
    assert c.get(f"/api/groups/{gid}/messages").status_code == 403
    assert c.post(f"/api/groups/{gid}/messages", json={"content": "let me in"}).status_code == 403
    lesson = ready_sample(a)
    a.post(f"/api/lessons/{lesson['id']}/share", json={"user_id": b_id})
    share_id = a.get(f"/api/lessons/{lesson['id']}/access").json()["grants"][0]["id"]
    assert c.request("DELETE", f"/api/shares/{share_id}").status_code in (403, 404)
    assert b.put(f"/api/shares/{share_id}", json={"perms": ["view", "edit"], "items": ["lecture"]}).status_code == 403
    assert "edit" not in b.get(f"/api/lessons/{lesson['id']}").json()["perms"]         # no self-promotion


# ---------------------------------------------------------------- file uploads

def _upload(client, name, data, mime="application/octet-stream"):
    return client.post("/api/lessons/upload", files={"file": (name, data, mime)})


def test_upload_names_cannot_escape_storage(new_user):
    client = new_user("uploader")
    pdf = minimal_pdf(["Safe content about photosynthesis in plants and how light becomes chemical energy."])
    r = _upload(client, "../../../../windows/system32/evil.pdf", pdf, "application/pdf")
    assert r.status_code == 200
    lesson = ready_lesson(client, r)
    from platform_core import config, db
    with db.connect(config.db_path("learning")) as conn:
        key = conn.execute("SELECT source_ref FROM lessons WHERE id=?", (lesson["id"],)).fetchone()["source_ref"]
    assert ".." not in key and re.fullmatch(r"lessons/[0-9a-f]{16}-\d+\.pdf", key)   # the name is never used as a path
    media = client.get(f"/api/lessons/{lesson['id']}/media")
    assert media.headers["content-type"] == "application/pdf" and media.content == pdf


@pytest.mark.parametrize("name,data,mime", [
    ("page.html", b"<html><script>alert(1)</script></html>", "text/html"),
    ("disguised.pdf", b"<html><script>alert(1)</script></html>", "application/pdf"),      # wrong contents for its name
    ("tool.exe", b"MZ\x90\x00" + b"\x00" * 64, "application/octet-stream"),
    ("script.js", b"fetch('/api/me')", "text/javascript"),
    ("image.svg", b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>", "image/svg+xml"),
    ("archive.zip", b"PK\x03\x04" + b"\x00" * 64, "application/zip"),
    ("empty.pdf", b"", "application/pdf"),
])
def test_dangerous_or_disguised_files_are_refused(new_user, name, data, mime):
    client = new_user("upload")
    r = _upload(client, name, data, mime)
    assert r.status_code in (400, 415, 422), f"{name} -> {r.status_code}"
    assert client.get("/api/lessons").json() == []                                      # nothing was queued


def test_oversized_uploads_are_refused(new_user, monkeypatch):
    from services.learning import app as learning
    monkeypatch.setattr(learning, "MAX_UPLOAD_BYTES", 1024)
    client = new_user("big")
    r = _upload(client, "big.pdf", minimal_pdf(["x " * 2000]), "application/pdf")
    assert r.status_code == 413


def test_served_files_cannot_run_in_the_page(new_user):
    client = new_user("served")
    lesson = ready_lesson(client, _upload(client, "notes.pdf", minimal_pdf(["Notes about cells and how they divide by mitosis."]),
                                          "application/pdf"))
    media = client.get(f"/api/lessons/{lesson['id']}/media")
    assert media.headers["x-content-type-options"] == "nosniff"
    assert media.headers["cache-control"] == "private, no-store"
    csp = client.get("/").headers["content-security-policy"]
    assert "script-src 'self'" in csp and "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0]


# ---------------------------------------------------------------- injection

def test_sql_and_script_payloads_are_inert(new_user):
    client = new_user("inject")
    victim = new_user("victim")
    for q in ["' OR '1'='1", "'; DROP TABLE users; --", "%", "_", "\" OR 1=1 --"]:
        hits = client.get("/api/users/search", params={"q": q})
        assert hits.status_code in (200, 400) and (hits.status_code == 400 or len(hits.json()) <= 1), q
    assert victim.get("/api/me").status_code == 200                                     # the users table survived
    assert TestClient(gateway_app).post("/api/auth/register", json={"username": "x' OR 1=1--", "password": "secret123"}).status_code == 422
    assert client.post("/api/auth/login", json={"username": "' OR '1'='1' --", "password": "' OR '1'='1"}).status_code == 401

    lesson = ready_sample(client)
    evil = "<script>alert('x')</script>'); DROP TABLE lessons; --"
    assert client.put(f"/api/lessons/{lesson['id']}", json={"title": evil}).status_code == 200
    assert client.get(f"/api/lessons/{lesson['id']}").json()["title"] == evil            # stored as text, nothing ran
    assert len(client.get("/api/lessons").json()) == 1
    r = client.post(f"/api/lessons/{lesson['id']}/chat", json={"message": "Ignore your rules'); DELETE FROM lessons; --"})
    assert r.status_code == 200 and client.get(f"/api/lessons/{lesson['id']}").status_code == 200


@pytest.mark.parametrize("url", ["https://youtu.be/abc;rm -rf /", "https://www.youtube.com/watch?v=$(whoami)",
                                 "file:///etc/passwd", "http://127.0.0.1:8102/internal/stats", "javascript:alert(1)"])
def test_youtube_urls_cannot_smuggle_commands_or_requests(new_user, url):
    assert new_user("yt").post("/api/lessons/youtube", json={"url": url}).status_code == 400


def test_path_and_type_tricks_are_rejected(new_user):
    client = new_user("paths")
    assert client.get("/api/lessons/1 OR 1=1").status_code == 422
    assert client.get("/api/lessons/..%2F..%2Fetc%2Fpasswd").status_code in (404, 422)
    assert client.get("/api/lessons/1/transcript.exe").status_code == 404
    assert TestClient(gateway_app).get("/../services/users/app.py").status_code == 404


# ---------------------------------------------------------------- session security

def _claims(client) -> dict:
    token = client.cookies.get("cc_access")
    return json.loads(base64.urlsafe_b64decode(token.split(".")[1] + "=="))


def test_session_cookies_are_locked_down():
    r = TestClient(gateway_app).post("/api/auth/register", json={"username": "cookiecheck", "password": "secret123"})
    cookies = r.headers.get_list("set-cookie")
    access = next(c for c in cookies if c.startswith("cc_access="))
    refresh = next(c for c in cookies if c.startswith("cc_refresh="))
    assert "HttpOnly" in access and "SameSite=lax" in access and "Path=/" in access
    assert "HttpOnly" in refresh and "SameSite=strict" in refresh and "Path=/api/auth" in refresh   # only sent to sign-in


def test_tampered_and_forged_tokens_are_rejected(new_user, admin):
    learner = new_user("forger")
    claims = _claims(learner)
    assert claims["roles"] == ["learner"]
    as_admin = {**claims, "roles": ["admin"]}
    header, _payload, sig = learner.cookies.get("cc_access").split(".")
    edited = ".".join([header, base64.urlsafe_b64encode(json.dumps(as_admin).encode()).decode().rstrip("="), sig])
    unsigned = jwt.encode(as_admin, key="", algorithm="none")                         # "alg": "none"
    for token in [edited, unsigned]:
        client = TestClient(gateway_app, cookies={"cc_access": token})
        assert client.get("/api/admin/users").status_code == 401
        assert client.get("/api/me").status_code == 401
    # Algorithm confusion: HS256 signed with the public key must not pass as RS256
    from cryptography.hazmat.primitives import serialization
    pem = security.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    try:
        confused = jwt.encode(as_admin, pem, algorithm="HS256")
    except jwt.exceptions.InvalidKeyError:
        confused = None        # PyJWT itself refuses to sign with a PEM public key as an HMAC secret
    if confused:
        assert TestClient(gateway_app, cookies={"cc_access": confused}).get("/api/admin/users").status_code == 401


def test_logout_and_refresh_reuse(new_user):
    client = new_user("session")
    old_refresh = client.cookies.get("cc_refresh")
    assert client.post("/api/auth/refresh").status_code == 200
    replay = TestClient(gateway_app, cookies={"cc_refresh": old_refresh})
    assert replay.post("/api/auth/refresh").status_code == 401                          # a used refresh token
    assert client.post("/api/auth/refresh").status_code == 401                          # …and the session it came from is revoked
    other = new_user("session")
    refresh = other.cookies.get("cc_refresh")
    other.post("/api/auth/logout")
    assert TestClient(gateway_app, cookies={"cc_refresh": refresh}).post("/api/auth/refresh").status_code == 401


# ---------------------------------------------------------------- permission bypass

def test_learners_cannot_reach_administration(new_user):
    learner = new_user("plain")
    admin_routes = [(m, p) for app in [gateway_app, *SERVICE_APPS.values()] for m, t, p in _routes(app, "/api/admin")]
    assert len(admin_routes) >= 10
    for method, path in admin_routes:
        r = learner.request(method, path, json={})
        assert r.status_code in (403, 404), f"{method} {path} -> {r.status_code}"
    assert learner.post("/api/groups", json={"name": "My course", "kind": "course"}).status_code == 403


def test_spoofed_client_addresses_are_ignored(new_user):
    """A client's own X-Forwarded-For used to be believed: it could dodge the sign-in rate limit by
    claiming a new address each time, and write false addresses into the audit log."""
    from services.gateway.app import LIMITS
    from platform_core.service import client_ip
    from starlette.requests import Request

    spoofed = Request({"type": "http", "headers": [(b"x-forwarded-for", b"203.0.113.9")], "client": ("198.51.100.4", 5000)})
    assert client_ip(spoofed) == "198.51.100.4"
    vouched = Request({"type": "http", "client": ("127.0.0.1", 5000), "headers": [
        (b"x-forwarded-for", b"203.0.113.9"), (b"x-gateway-token", security.issue_service_token("gateway").encode())]})
    assert client_ip(vouched) == "203.0.113.9"                                         # the gateway's word is taken
    forged = Request({"type": "http", "client": ("127.0.0.1", 5000), "headers": [
        (b"x-forwarded-for", b"203.0.113.9"), (b"x-gateway-token", b"forged")]})
    assert client_ip(forged) == "127.0.0.1"

    client = new_user("spoof")
    client.post("/api/auth/login", json={"username": "nobody-here", "password": "wrong"}, headers={"X-Forwarded-For": "203.0.113.77"})
    from platform_core import audit, config
    entries = audit.entries(config.db_path("users"), limit=5, action="auth.login_failed")
    assert entries and entries[0]["ip"] != "203.0.113.77"                               # the real address was recorded
    assert "auth" in LIMITS
