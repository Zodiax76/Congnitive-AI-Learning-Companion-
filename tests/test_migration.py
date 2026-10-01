"""A Phase 1 installation migrates to the Phase 2 services with nothing lost."""
import hashlib
import json
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from conftest import DATA_DIR, drain, gateway_app, minimal_pdf

FIXTURE = Path(__file__).parent / "fixtures" / "phase1_schema.sql"


def _phase1_install(data: Path) -> bytes:
    """Write a small Phase 1 database the way the POC did, including an uploaded PDF."""
    con = sqlite3.connect(data / "companion.db")
    con.executescript(FIXTURE.read_text(encoding="utf-8"))
    salt = "00" * 16
    pw = hashlib.pbkdf2_hmac("sha256", b"oldpass1", bytes.fromhex(salt), 200_000).hex()
    con.executemany("INSERT INTO users (id, username, display_name, bio, password_hash, salt, created_at) VALUES (?,?,?,?,?,?,?)",
                    [(901, "legacy_owner", "Legacy Owner", "", pw, salt, 1.0), (902, "legacy_friend", "Legacy Friend", "", pw, salt, 2.0)])
    analysis = {"concepts": [{"term": "entropy", "definition": "Disorder.", "loc": "[p. 1]", "importance": 5}],
                "topics": ["Entropy"], "sections": [], "glossary": [], "relations": [], "summary": "s", "key_takeaways": []}
    con.execute("""INSERT INTO lessons (id, owner_id, title, source_type, source_ref, status, engine, segments, analysis, notes_md,
                   created_at) VALUES (901, 901, 'Thermodynamics', 'pdf', '901.pdf', 'ready', 'offline', ?, ?, '# T', 3.0)""",
                (json.dumps([{"text": "Entropy is disorder.", "start": None, "page": 1}]), json.dumps(analysis)))
    con.execute("INSERT INTO quiz_questions VALUES (901, 901, 'entropy', 'What?', '[\"a\",\"b\",\"c\",\"d\"]', 1, 'because', 'remember')")
    con.execute("INSERT INTO quiz_attempts VALUES (901, 902, 901, 1, 1, 4.0)")
    con.execute("INSERT INTO connection_requests VALUES (901, 901, 902, 'accepted', 1.0, 2.0)")
    con.execute("INSERT INTO shares (id, lesson_id, from_user_id, to_user_id, note, created_at, permission) VALUES (901, 901, 901, 902, 'read this', 5.0, 'view')")
    con.execute("INSERT INTO conversations VALUES (901, 901, 902, 6.0)")
    con.execute("INSERT INTO direct_messages VALUES (901, 901, 901, 'see you at the library', 6.0, NULL)")
    con.commit()
    con.close()
    pdf = minimal_pdf(["Entropy is disorder."])
    (data / "uploads").mkdir(exist_ok=True)
    (data / "uploads" / "901.pdf").write_bytes(pdf)
    return pdf


def test_phase1_data_migrates():
    from platform_core import config, db as pdb
    from tools import migrate_phase1

    # The Phase 1 rows use ids from 901 up, so they sit alongside the accounts other tests created.
    pdf = _phase1_install(DATA_DIR)
    summary = migrate_phase1.migrate()
    assert "2 users" in summary and "1 lessons" in summary and "1 direct messages" in summary
    assert not (DATA_DIR / "companion.db").exists() and (DATA_DIR / "companion.phase1.db").exists()  # kept as a backup

    owner = TestClient(gateway_app)
    assert owner.post("/api/auth/login", json={"username": "legacy_owner", "password": "oldpass1"}).status_code == 200
    with pdb.connect(config.db_path("users")) as conn:   # the old hash was upgraded on sign-in
        assert pdb.one(conn, "SELECT password_hash FROM users WHERE id=901")["password_hash"].startswith("pbkdf2_sha256$600000$")
    friend = TestClient(gateway_app)
    friend.post("/api/auth/login", json={"username": "legacy_friend", "password": "oldpass1"})
    lesson = friend.get("/api/lessons/901").json()
    assert lesson["title"] == "Thermodynamics" and lesson["access"] == "view"          # share carried over
    assert friend.get("/api/lessons/901/media").content == pdf                         # upload moved into encrypted storage
    assert friend.get("/api/messages/901").json()["messages"][0]["body"] == "see you at the library"
    raw = sqlite3.connect(DATA_DIR / "chat.db").execute("SELECT body FROM direct_messages WHERE id=901").fetchone()[0]
    assert raw.startswith("enc1:")
    assert friend.get("/api/progress").json()["quiz_attempts"] >= 1                    # progress kept
    drain()                                                                            # re-index only...
    assert friend.get("/api/lessons/901").json()["quiz"][0]["question"] == "What?"     # ...the study kit is unchanged
