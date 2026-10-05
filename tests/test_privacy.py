"""Brief §12: security and privacy: encryption of lecture data, the privacy model, local-only AI,
tenant isolation, and the learner's own data (export and deletion)."""
import sqlite3

from conftest import ready_sample
from platform_core import config, crypto


def _raw(service: str, sql: str, *args):
    con = sqlite3.connect(config.db_path(service))
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def test_lecture_text_and_study_kit_are_encrypted_at_rest(new_user):
    client = new_user("sealed")
    lesson = ready_sample(client)
    segments, analysis, notes = _raw("learning", "SELECT segments, analysis, notes_md FROM lessons WHERE id=?", lesson["id"])[0]
    for value in (segments, analysis, notes):
        assert value.startswith(crypto.PREFIX)
    assert "overfitting" not in (segments + analysis + notes).lower()          # nothing readable on disk
    assert "overfitting" in crypto.decrypt_text(analysis, "lecture").lower()  # under its own key
    assert lesson["analysis"]["concepts"] and lesson["segments"]               # and the API reads it as before


# ---------------------------------------------------------------- the privacy model

def test_every_stored_table_is_classified(new_user):
    """Run the platform through its features, then check that every table in every database is in the
    privacy inventory: nothing new can be stored without a class."""
    from conftest import connect
    from platform_core import privacy

    a, b = new_user("inv"), new_user("inv")
    lesson = ready_sample(a)
    connect(a, b)
    b_id = b.get("/api/me").json()["id"]
    a.post(f"/api/lessons/{lesson['id']}/share", json={"user_id": b_id})
    a.post(f"/api/messages/{b_id}", json={"content": "hello"})
    a.post(f"/api/lessons/{lesson['id']}/chat", json={"message": "What is overfitting?"})
    listed = privacy.tables_by_store()
    for service in ("users", "learning", "chat", "queue"):
        path = config.db_path(service)
        tables = {r[0] for r in _raw(service, "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        known = listed.get(path.name, set()) | listed["<service>.db"]
        assert tables <= known, f"{path.name}: unclassified {sorted(tables - known)}"
    assert {t["class"] for t in privacy.INVENTORY} == set(privacy.CLASSES)    # all six of the brief's classes are used

    model = a.get("/api/system/privacy").json()
    assert set(model["classes"]) == {"user", "lecture", "generated", "shared", "system", "audit"}
    assert model["all_local"] and [s["stage"] for s in model["ai"]][-1] == "Language model"


def test_ai_processing_must_be_local(monkeypatch):
    from platform_core import privacy
    from platform_core.models import ModelError, ollama

    for url in ("http://127.0.0.1:11435", "http://localhost:11434", "http://ollama:11434", "http://10.0.0.5:11434",
                "http://192.168.1.20:11434", "http://[::1]:11434", None):
        assert privacy.is_local(url), url
    for url in ("https://api.example.com", "http://8.8.8.8:11434", "http://ollama.example.org:11434"):
        assert not privacy.is_local(url), url

    remote = ollama.OllamaLLM("https://api.example.com", "gemma3:4b")
    assert ollama.installed("https://api.example.com") == {} and not remote.available()   # falls back to offline
    try:
        remote.chat([{"role": "user", "content": "lecture text"}])
        raise AssertionError("a remote host was called")
    except ModelError as exc:
        assert "not local" in str(exc)
    monkeypatch.setenv("COMPANION_OLLAMA_HOST", "https://api.example.com")
    assert not next(s for s in privacy.ai_locations() if s["stage"] == "Language model")["local"]
    monkeypatch.setenv("COMPANION_ALLOW_REMOTE_AI", "1")
    assert ollama.permitted("https://api.example.com")                         # only when explicitly intended


# ---------------------------------------------------------------- tenant isolation

def _register(username: str, code: str = ""):
    from fastapi.testclient import TestClient
    from conftest import gateway_app
    client = TestClient(gateway_app)
    r = client.post("/api/auth/register", json={"username": username, "password": "secret123", "org_code": code})
    return client, r


def test_organisations_keep_their_users_courses_and_content_apart(admin, new_user):
    import os
    from conftest import connect
    from platform_core import db
    suffix = os.urandom(3).hex()
    uni_a = admin.post("/api/admin/tenants", json={"name": "University A", "slug": f"uni-a-{suffix}"}).json()
    uni_b = admin.post("/api/admin/tenants", json={"name": "University B", "slug": f"uni-b-{suffix}"}).json()
    assert new_user("x").post("/api/admin/tenants", json={"name": "Mine", "slug": f"mine-{suffix}"}).status_code == 403
    assert _register(f"nobody_{suffix}", "WRONG-CODE")[1].status_code == 400

    a1, _ = _register(f"alice_{suffix}", uni_a["code"].lower())                # codes aren't case-sensitive
    a2, _ = _register(f"arjun_{suffix}", uni_a["code"])
    b1, _ = _register(f"bella_{suffix}", uni_b["code"])
    me = a1.get("/api/me").json()
    assert me["tenant"]["name"] == "University A"
    b1_id, a2_id = b1.get("/api/me").json()["id"], a2.get("/api/me").json()["id"]

    # Users: B's learners can't be found, viewed or asked to connect from A
    assert {p["id"] for p in a1.get("/api/people").json()} == {a2_id}
    assert a1.get(f"/api/users/search?q=bella_{suffix}").json() == []
    assert a1.get(f"/api/users/by-username/bella_{suffix}").status_code == 404
    assert a1.get(f"/api/people/{b1_id}").status_code == 404
    assert a1.post(f"/api/people/{b1_id}/connect").status_code == 404

    # Courses: an instructor's course is listed and joinable only inside its organisation
    assert a1.post("/api/groups", json={"name": "Networks 101", "kind": "course"}).status_code == 403   # learners can't
    admin.put(f"/api/admin/users/{me['id']}/roles", json={"roles": ["instructor"]})
    a1.post("/api/auth/refresh")                                               # a fresh token with the new role
    course = a1.post("/api/groups", json={"name": "Networks 101", "kind": "course"}).json()["id"]
    assert [g["kind"] for g in a2.get("/api/groups").json() if g["id"] == course] == ["course"]
    assert all(g["id"] != course for g in b1.get("/api/groups").json())
    assert b1.post(f"/api/groups/{course}/join").status_code == 404
    assert b1.get(f"/api/groups/{course}").status_code == 404

    # Content: shared within A, invisible to B even if a share row were to point there
    lesson = ready_sample(a1)
    connect(a1, a2)
    a2.post(f"/api/groups/{course}/join")
    assert a1.post(f"/api/lessons/{lesson['id']}/share", json={"group_id": course}).status_code == 200
    assert a2.get(f"/api/lessons/{lesson['id']}").status_code == 200
    assert b1.get(f"/api/lessons/{lesson['id']}").status_code == 404
    with db.connect(config.db_path("learning")) as conn:                       # a share forged across the boundary
        conn.execute("INSERT INTO shares (lesson_id, from_user_id, to_user_id, permission, created_at) VALUES (?,?,?,?,?)",
                     (lesson["id"], me["id"], b1_id, "view", 0))
    assert b1.get(f"/api/lessons/{lesson['id']}").status_code == 404           # still refused
    assert lesson["id"] not in {l["id"] for l in b1.get("/api/lessons").json()}

    # An administrator moves Arjun to University B: his sessions end, and A's course is no longer his
    assert admin.put(f"/api/admin/users/{a2_id}/tenant", json={"tenant_id": uni_b["id"]}).status_code == 200
    tenants = {t["id"]: t for t in admin.get("/api/admin/tenants").json()}
    assert tenants[uni_a["id"]]["users"] == 1 and tenants[uni_a["id"]]["courses"] == 1 and tenants[uni_b["id"]]["users"] == 2
    assert a2.post("/api/auth/refresh").status_code == 401
    assert admin.post(f"/api/admin/tenants/{uni_a['id']}/code").json()["code"] != uni_a["code"]
    assert _register(f"late_{suffix}", uni_a["code"])[1].status_code == 400     # the old code stops working


# ---------------------------------------------------------------- your own data

def test_export_contains_everything_readable(new_user):
    from conftest import connect
    a, b = new_user("exp"), new_user("exp")
    lesson = ready_sample(a)
    connect(a, b)
    b_id = b.get("/api/me").json()["id"]
    a.post(f"/api/messages/{b_id}", json={"content": "see the third concept", "ref": {"lesson_id": lesson["id"]}})
    a.post(f"/api/lessons/{lesson['id']}/chat", json={"message": "What is overfitting?"})
    q = lesson["quiz"][0]
    a.post(f"/api/quiz/{q['id']}/attempt", json={"chosen": 0})
    a.post(f"/api/lessons/{lesson['id']}/explain", json={"concept": "overfitting", "text": "memorising the training data"})

    r = a.get("/api/me/export")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    data = r.json()
    assert data["account"]["username"] == a.get("/api/me").json()["username"] and data["sessions"]
    mine = data["learning"]["lessons"][0]
    assert mine["title"] == lesson["title"] and mine["transcript"] and mine["study_kit"]["concepts"] and mine["quiz"]
    assert data["learning"]["quiz_answers"][0]["question"] == q["question"]
    assert data["learning"]["explanations"][0]["text"] == "memorising the training data"    # decrypted for you
    assert data["chat"]["lecture_chats"][0]["content"] == "What is overfitting?"
    dm = data["chat"]["private_messages"][0]
    assert dm["body"] == "see the third concept" and dm["sent_by_me"] and dm["reference"]["lesson_id"] == lesson["id"]
    assert "enc1:" not in r.text and "password" not in r.text


def test_deleting_an_account_erases_it_everywhere(new_user):
    from conftest import connect
    a, b = new_user("gone"), new_user("stays")
    a_me, b_id = a.get("/api/me").json(), b.get("/api/me").json()["id"]
    lesson = ready_sample(a)
    theirs = ready_sample(b)
    connect(a, b)
    gid = a.post("/api/groups", json={"name": "Leaving group"}).json()["id"]
    a.post(f"/api/lessons/{lesson['id']}/share", json={"user_id": b_id})
    b.post(f"/api/lessons/{theirs['id']}/share", json={"user_id": a_me["id"]})
    b.post(f"/api/groups/{gid}/join")
    b.post(f"/api/lessons/{theirs['id']}/share", json={"group_id": gid})
    a.post(f"/api/messages/{b_id}", json={"content": "bye"})
    b.post(f"/api/messages/{a_me['id']}", json={"content": "see you"})
    a.post(f"/api/lessons/{lesson['id']}/chat", json={"message": "What is overfitting?"})
    q = theirs["quiz"][0]
    a.post(f"/api/quiz/{q['id']}/attempt", json={"chosen": 0})               # progress on someone else's lesson
    a.post("/api/study-time", json={"lesson_id": theirs["id"], "seconds": 30})

    assert a.request("DELETE", "/api/me", json={"password": "wrong-one"}).status_code == 403
    r = a.request("DELETE", "/api/me", json={"password": "secret123"})
    assert r.status_code == 200, r.text
    assert r.json()["removed"]["learning"]["lessons"] == 1
    assert r.json()["removed"]["chat"]["private_messages"] == 2           # "bye", and the share announcement

    assert a.get("/api/me").status_code == 401                                 # signed out, and the account is gone
    assert b.get(f"/api/people/{a_me['id']}").status_code == 404
    assert b.get(f"/api/lessons/{lesson['id']}").status_code == 404            # their lesson went with them
    assert b.get(f"/api/groups/{gid}").status_code == 404                      # and the group they owned
    assert b.get(f"/api/lessons/{theirs['id']}").status_code == 200            # b's own lesson stays
    for table, column in [("quiz_attempts", "user_id"), ("study_time", "user_id"), ("lessons", "owner_id")]:
        assert _raw("learning", f"SELECT COUNT(*) FROM {table} WHERE {column}=?", a_me["id"])[0][0] == 0
    assert _raw("learning", "SELECT COUNT(*) FROM shares WHERE from_user_id=? OR to_user_id=? OR group_id=?",
                a_me["id"], a_me["id"], gid)[0][0] == 0
    assert _raw("chat", "SELECT COUNT(*) FROM direct_messages WHERE sender_id=?", a_me["id"])[0][0] == 0
    assert _raw("chat", "SELECT COUNT(*) FROM lesson_chat WHERE user_id=?", a_me["id"])[0][0] == 0
    assert _raw("chat", "SELECT COUNT(*) FROM direct_messages WHERE sender_id=?", b_id)[0][0] == 2   # b keeps what b wrote
    assert _raw("users", "SELECT action FROM audit_log WHERE action='user.deleted' AND actor_id=?", a_me["id"])


def test_the_only_administrator_cannot_delete_their_account(admin):
    r = admin.request("DELETE", "/api/me", json={"password": "secret123"})
    assert r.status_code == 400 and "only administrator" in r.json()["detail"]
