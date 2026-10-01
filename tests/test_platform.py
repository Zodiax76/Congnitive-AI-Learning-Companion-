"""Phase 2: the enterprise architecture principles, each proven by a test."""
import io
import json
import os
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from conftest import (DATA_DIR, SERVICE_APPS, chat_app, connect, drain, gateway_app, make_client, minimal_pdf,
                      ready_lesson, ready_sample)
from platform_core import audit, auth, crypto, logs, queue, security, storage


# ---------------------------------------------------------------- encryption

def test_text_encryption_round_trip_and_tamper_detection():
    sealed = crypto.encrypt_text("meet at 5 to revise overfitting")
    assert sealed.startswith("enc1:") and "overfitting" not in sealed
    assert crypto.decrypt_text(sealed) == "meet at 5 to revise overfitting"
    assert crypto.encrypt_text("same") != crypto.encrypt_text("same")          # random nonce per value
    assert crypto.decrypt_text("written before encryption") == "written before encryption"
    tampered = sealed[:-4] + ("AAAA" if not sealed.endswith("AAAA") else "BBBB")
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt_text(tampered)


@pytest.mark.parametrize("size", [0, 1, crypto.CHUNK - 1, crypto.CHUNK, crypto.CHUNK + 1, 3 * crypto.CHUNK + 12345])
def test_file_encryption_any_range(size):
    data = os.urandom(size)
    sealed = io.BytesIO()
    crypto.encrypt_file(io.BytesIO(data), sealed, size)
    blob = sealed.getvalue()
    read_at = lambda offset, n: blob[offset:offset + n]
    assert crypto.plaintext_size(read_at) == size
    assert b"".join(crypto.decrypt_range(read_at, 0, max(size - 1, 0))) == data
    for start, end in ((0, 0), (size // 3, size // 2), (max(size - 5, 0), size - 1)):
        if size and start <= end:
            assert b"".join(crypto.decrypt_range(read_at, start, end)) == data[start:end + 1]
    if size > 100:   # flipping one ciphertext byte is detected
        corrupt = bytearray(blob)
        corrupt[crypto.HEADER.size + 50] ^= 1
        with pytest.raises(crypto.DecryptionError):
            b"".join(crypto.decrypt_range(lambda o, n: bytes(corrupt[o:o + n]), 0, size - 1))


def test_s3_object_storage_is_encrypted(tmp_path):
    from moto import mock_aws
    with mock_aws():
        store = storage.EncryptedFiles(storage.S3Store("test-bucket", None, "k", "s"))
        source = tmp_path / "lecture.mp3"
        payload = b"ID3" + os.urandom(3_000_000)
        source.write_bytes(payload)
        store.save("lessons/a.mp3", source)
        raw = store.backend.s3.get_object(Bucket="test-bucket", Key="lessons/a.mp3")["Body"].read()
        assert payload[:1000] not in raw and raw.startswith(crypto.MAGIC)      # the bucket only holds ciphertext
        assert store.size("lessons/a.mp3") == len(payload)
        assert b"".join(store.read_range("lessons/a.mp3", 1_048_570, 1_048_590)) == payload[1_048_570:1_048_591]
        with store.decrypted_copy("lessons/a.mp3", suffix=".mp3") as plain:
            assert plain.read_bytes() == payload
        assert not plain.exists()                                              # the plaintext copy is removed
        store.delete("lessons/a.mp3")
        assert not store.exists("lessons/a.mp3")


def test_messages_and_uploads_are_encrypted_at_rest(new_user):
    alice, bob = new_user("alice"), new_user("bob")
    _a, b_id = connect(alice, bob)
    alice.post(f"/api/messages/{b_id}", json={"content": "the secret password is tangerine"})
    raw = sqlite3.connect(DATA_DIR / "chat.db").execute("SELECT body FROM direct_messages ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert raw.startswith("enc1:") and "tangerine" not in raw
    assert bob.get(f"/api/messages/{_a}").json()["messages"][-1]["body"] == "the secret password is tangerine"

    pdf = minimal_pdf(["Entropy is a measure of disorder in a system."])
    lesson = ready_lesson(alice, alice.post("/api/lessons/upload", files={"file": ("thermo.pdf", pdf, "application/pdf")}))
    on_disk = b"".join(p.read_bytes() for p in (DATA_DIR / "objects").rglob("*") if p.is_file())
    assert b"Entropy is a measure" not in on_disk and crypto.MAGIC in on_disk
    part = alice.get(f"/api/lessons/{lesson['id']}/media", headers={"Range": "bytes=0-7"})
    assert part.status_code == 206 and part.content == pdf[:8] and part.headers["content-range"] == f"bytes 0-7/{len(pdf)}"
    assert alice.get(f"/api/lessons/{lesson['id']}/media", headers={"Range": "bytes=99999-"}).status_code == 416


# ---------------------------------------------------------------- audit

def test_audit_chain_detects_tampering(tmp_path):
    path = tmp_path / "audit.db"
    from platform_core import db
    db.init(path, audit.SCHEMA)
    for i in range(5):
        audit.record(path, "test.event", actor_id=1, actor="alice", details={"n": i})
    assert audit.verify(path) == {"ok": True, "entries": 5, "broken_at": None}
    con = sqlite3.connect(path)
    con.execute("UPDATE audit_log SET details='{\"n\": 99}' WHERE id=3")
    con.commit()
    con.close()
    result = audit.verify(path)
    assert result["ok"] is False and result["broken_at"] == 3


def test_security_events_are_audited(new_user, admin):
    client = new_user("audited")
    username = client.get("/api/me").json()["username"]
    TestClient(gateway_app).post("/api/auth/login", json={"username": username, "password": "wrong-password"})
    lid = ready_sample(client)["id"]
    client.delete(f"/api/lessons/{lid}")
    trail = admin.get("/api/admin/audit?limit=500").json()
    actions = {(e["action"], e["actor"]) for e in trail["entries"]}
    assert ("user.register", username) in actions and ("lesson.delete", username) in actions
    failed = [e for e in trail["entries"] if e["action"] == "auth.login_failed" and e["details"].get("username") == username]
    assert failed and "wrong-password" not in json.dumps(failed)              # passwords never reach the log
    assert all(v["ok"] for v in trail["integrity"].values())


# ---------------------------------------------------------------- tokens, sessions, RBAC

def test_passwords_and_tokens():
    stored = security.hash_password("correct horse")
    assert stored.startswith("pbkdf2_sha256$600000$") and security.verify_password("correct horse", stored)
    assert not security.verify_password("wrong", stored)
    old = "pbkdf2_sha256$200000$00$" + "ab" * 32
    assert security.needs_rehash(old) and not security.needs_rehash(stored)
    token = security.issue_access_token({"id": 7, "username": "x", "display_name": "X"}, ["learner"], "sid")
    assert security.verify_access_token(token)["sub"] == "7"
    import jwt
    forged = jwt.encode({"sub": "1", "roles": ["admin"], "aud": "companion", "iss": "companion-users",
                         "exp": time.time() + 60}, "guess", algorithm="HS256")
    with pytest.raises(jwt.InvalidTokenError):
        security.verify_access_token(forged)                                    # only RS256 from the users service
    assert security.verify_service_token(security.issue_service_token("learning")) == "learning"


def test_internal_endpoints_reject_outsiders():
    for name, app in SERVICE_APPS.items():
        client = TestClient(app)
        assert client.get("/internal/stats").status_code == 403, name
    assert TestClient(gateway_app).get("/api/internal/stats").status_code == 404   # not routable from outside


def test_role_based_access(admin, new_user):
    learner = new_user("learner")
    assert admin.get("/api/me").json()["roles"] == ["admin"]                       # first account on the install
    assert learner.get("/api/admin/users").status_code == 403
    assert learner.get("/api/admin/status").status_code == 403
    assert learner.get("/api/admin/audit").status_code == 403
    assert learner.get("/api/admin/queue").status_code == 403
    uid = learner.get("/api/me").json()["id"]
    assert admin.put(f"/api/admin/users/{uid}/roles", json={"roles": ["instructor"]}).json()["roles"] == ["instructor"]
    learner.post("/api/auth/refresh")                                              # new token carries the new role
    me = learner.get("/api/me").json()
    assert me["roles"] == ["instructor"] and "group:moderate" in me["permissions"] and "admin:users" not in me["permissions"]
    admin_id = admin.get("/api/me").json()["id"]
    assert admin.put(f"/api/admin/users/{admin_id}/roles", json={"roles": ["learner"]}).status_code == 400  # keep one admin
    assert auth.permissions_for(["admin"]) >= auth.permissions_for(["instructor"]) >= auth.permissions_for(["learner"])


def test_disabled_accounts_are_signed_out(admin, new_user):
    user = new_user("disabled")
    me = user.get("/api/me").json()
    assert admin.put(f"/api/admin/users/{me['id']}/disabled", json={"disabled": True}).status_code == 200
    assert user.post("/api/auth/refresh").status_code == 401                        # sessions revoked
    assert TestClient(gateway_app).post("/api/auth/login", json={"username": me["username"], "password": "secret123"}).status_code == 403
    admin.put(f"/api/admin/users/{me['id']}/disabled", json={"disabled": False})


def test_refresh_tokens_rotate_and_reuse_revokes_the_session(new_user):
    client = new_user("rotator")
    first = client.cookies.get("cc_refresh")
    assert client.post("/api/auth/refresh").status_code == 200
    second = client.cookies.get("cc_refresh")
    assert second and second != first                                               # rotated
    thief = TestClient(gateway_app)
    thief.cookies.set("cc_refresh", first, path="/api/auth")
    assert thief.post("/api/auth/refresh").status_code == 401                        # the old token is spent...
    assert client.post("/api/auth/refresh").status_code == 401                       # ...and its reuse killed the session


def test_expired_access_token_is_rejected(monkeypatch, new_user):
    client = new_user("expiry")
    me = client.get("/api/me").json()
    monkeypatch.setattr(security, "ACCESS_TTL", -60)
    expired = security.issue_access_token({"id": me["id"], "username": me["username"], "display_name": "x"}, ["learner"], "sid")
    r = TestClient(gateway_app).get("/api/me", headers={"Authorization": f"Bearer {expired}"})
    assert r.status_code == 401 and r.headers.get("x-token-expired") == "1"     # tells the browser to refresh


# ---------------------------------------------------------------- queue

def test_queue_retries_with_backoff_then_dead_letters(monkeypatch):
    jid = queue.enqueue("test.flaky", {"n": 1}, max_attempts=2)
    job = queue.claim(["test.flaky"])
    assert job["id"] == jid and job["attempts"] == 1 and queue.claim(["test.flaky"]) is None   # leased: invisible
    assert queue.fail(jid, "boom") == "queued"
    assert queue.claim(["test.flaky"]) is None                                       # waiting out the backoff
    monkeypatch.setattr(queue.db, "now", lambda: time.time() + 3600)
    job = queue.claim(["test.flaky"])
    assert job["attempts"] == 2
    assert queue.fail(jid, "boom again") == "dead"
    assert any(j["id"] == jid for j in queue.recent("dead"))
    assert queue.retry_dead(jid) and queue.claim(["test.flaky"])["id"] == jid


def test_queue_reclaims_jobs_from_crashed_workers(monkeypatch):
    jid = queue.enqueue("test.crash", {})
    assert queue.claim(["test.crash"], lease=60, owner="worker-that-dies")["id"] == jid
    assert queue.claim(["test.crash"], owner="worker-2") is None
    monkeypatch.setattr(queue.db, "now", lambda: time.time() + 61)                    # the lease runs out
    again = queue.claim(["test.crash"], owner="worker-2")
    assert again["id"] == jid and again["locked_by"] == "worker-2" and again["attempts"] == 2
    queue.complete(jid)


def test_queue_dedupes_pending_work():
    first = queue.enqueue("test.dedupe", {}, dedupe_key="lesson:42")
    assert first and queue.enqueue("test.dedupe", {}, dedupe_key="lesson:42") is None
    queue.complete(queue.claim(["test.dedupe"])["id"])
    assert queue.enqueue("test.dedupe", {}, dedupe_key="lesson:42")                  # allowed again once finished


def test_admin_can_retry_a_dead_pipeline_job(admin, new_user, monkeypatch):
    from companion import ingest, youtube
    client = new_user("deadjob")

    def broken(vid, progress, known=None):
        raise ingest.IngestError("captions service exploded")
    monkeypatch.setattr(youtube, "ingest", broken)
    lesson = ready_lesson(client, client.post("/api/lessons/youtube", json={"url": "dQw4w9WgXcQ"}))
    assert lesson["status"] == "failed" and "exploded" in lesson["status_detail"]
    dead = [j for j in admin.get("/api/admin/queue?status=dead").json()["jobs"] if j["payload"].get("lesson_id") == lesson["id"]]
    assert dead and "exploded" in dead[0]["last_error"]
    monkeypatch.setattr(youtube, "ingest", lambda vid, progress, known=None: (
        [{"text": "Recursion is a function calling itself.", "start": 0.0, "page": None}] * 3, {"transcript_source": "captions"}))
    assert admin.post(f"/api/admin/queue/{dead[0]['id']}/retry").status_code == 200
    drain()
    assert client.get(f"/api/lessons/{lesson['id']}").json()["status"] == "ready"


# ---------------------------------------------------------------- gateway, logging, monitoring

def test_gateway_security_headers_and_unknown_routes():
    client = TestClient(gateway_app)
    page = client.get("/")
    assert page.status_code == 200 and "<title>" in page.text
    csp = page.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "frame-src 'self' https://www.youtube.com" in csp
    assert page.headers["x-content-type-options"] == "nosniff" and page.headers["x-frame-options"] == "SAMEORIGIN"
    assert client.get("/api/nothing-here").status_code == 404


def test_rate_limiter():
    from services.gateway.app import TokenBucket
    bucket = TokenBucket(3, 60)
    assert [bucket.allow("ip")[0] for _ in range(4)] == [True, True, True, False]
    assert bucket.allow("other-ip")[0]
    allowed, wait = bucket.allow("ip")
    assert not allowed and 0 < wait <= 20


def test_one_request_id_is_traced_across_services(new_user):
    client = new_user("tracer")
    r = client.get("/api/lessons", headers={"X-Request-ID": "trace-me-123"})
    assert r.headers["x-request-id"] == "trace-me-123"
    services = {e["service"] for e in logs.read_logs(request_id="trace-me-123")}
    assert {"gateway", "learning", "users"} <= services                       # gateway -> learning -> users (groups)


def test_health_readiness_metrics_and_admin_status(admin):
    for name, app in SERVICE_APPS.items():
        client = TestClient(app)
        assert client.get("/health").json()["status"] == "ok"
        ready = client.get("/ready")
        assert ready.status_code == 200, (name, ready.json())
        assert "companion_http_requests_total" in client.get("/metrics").text
    status = admin.get("/api/admin/status").json()
    assert all(s["up"] for s in status["services"].values())
    assert status["services"]["learning"]["checks"]["local_model"]["ok"] is False  # no model in tests: degraded, not down
    assert "counts" in status["queue"]
    logs_seen = admin.get("/api/admin/logs?limit=20").json()
    assert logs_seen and {"ts", "service", "request_id", "msg"} <= set(logs_seen[0])


# ---------------------------------------------------------------- live events

def test_websocket_pushes_private_message_events(new_user):
    alice, bob = new_user("alice"), new_user("bob")
    a_id, b_id = connect(alice, bob)
    with TestClient(chat_app) as live:
        with live.websocket_connect("/ws", headers={"Authorization": f"Bearer {bob.cookies.get('cc_access')}"}) as ws:
            assert ws.receive_json()["type"] == "hello"
            alice.post(f"/api/messages/{b_id}", json={"content": "are you there?"})
            event = ws.receive_json()
            assert event == {"type": "dm", "from": a_id}
            ws.send_text("ping")
            assert ws.receive_json() == {"type": "pong"}


def test_websocket_requires_a_valid_token():
    from starlette.websockets import WebSocketDisconnect
    with TestClient(chat_app) as live:
        with pytest.raises(WebSocketDisconnect):
            with live.websocket_connect("/ws", headers={"Authorization": "Bearer not-a-token"}) as ws:
                ws.receive_json()


# ---------------------------------------------------------------- model abstraction

def test_model_layer_drives_the_study_kit(fake_llm, new_user):
    """Swapping the model is configuration: install a provider and the pipeline uses it."""
    from conftest import FakeLLM  # noqa: F401
    seen = []

    def respond(messages, schema=None, max_tokens=4096):
        seen.append(bool(schema))
        raise RuntimeError("model crashed")       # and a failing model falls back to the offline engine

    fake_llm(respond, name="tiny-test-model:1b")
    client = new_user("modeluser")
    assert client.get("/api/system/engine").json()["model"] == "tiny-test-model:1b"
    lesson = ready_sample(client)
    assert seen and lesson["engine"] == "offline" and lesson["provenance"]["engine"] == "offline"


def test_vector_store_is_created_once_under_concurrent_first_use():
    """Regression: a readiness check and an index request arriving together each opened embedded
    Qdrant, and the second failed because Qdrant allows one client per folder."""
    from concurrent.futures import ThreadPoolExecutor
    from platform_core import vectors
    vectors.reset()
    with ThreadPoolExecutor(16) as pool:
        stores = list(pool.map(lambda _: vectors.store(), range(32)))
    assert len({id(s) for s in stores}) == 1


def test_old_cached_pages_keep_working_and_the_client_is_revalidated(new_user):
    """Regression: a browser with the Phase 1 page cached called /api/login and got "Unknown API path"."""
    client = new_user("legacy_browser")
    username = client.get("/api/me").json()["username"]
    old_tab = TestClient(gateway_app)
    assert old_tab.post("/api/login", json={"username": username, "password": "secret123"}).status_code == 200
    assert old_tab.get("/api/me").status_code == 200
    assert TestClient(gateway_app).get("/app.js").headers["cache-control"] == "no-cache"


def test_gateway_never_shares_one_users_session_with_another():
    """Regression (critical): the gateway's shared upstream client stored the Set-Cookie of a sign-in
    and replayed it for every later visitor, signing strangers in as that user."""
    victim = make_client("victim_account")
    assert victim.get("/api/me").status_code == 200
    stranger = TestClient(gateway_app)                     # a different browser: no cookies at all
    assert stranger.get("/api/me").status_code == 401
    assert stranger.post("/api/auth/refresh").status_code == 401
    from platform_core import http
    assert all(len(c.cookies.jar) == 0 for c in http._async.values())
