"""Phase 1 requirements: discovery, connections, private chat, permissioned sharing, reports and exports."""
import io
import zipfile

from conftest import connect, minimal_pdf


def ready_sample(client) -> dict:
    lesson_id = client.post("/api/lessons/sample").json()["id"]
    lesson = client.get(f"/api/lessons/{lesson_id}").json()
    assert lesson["status"] == "ready", lesson["status_detail"]
    return lesson


def test_username_discovery(new_user):
    alice, bob = new_user("alice"), new_user("bob")
    bob_me = bob.get("/api/me").json()
    found = alice.get("/api/users/search", params={"q": "@" + bob_me["username"]}).json()
    assert found[0]["id"] == bob_me["id"] and found[0]["status"] == "none"
    assert alice.get("/api/users/search", params={"q": "b"}).status_code == 400          # too short
    assert alice.get("/api/users/search", params={"q": "%"}).status_code == 400
    assert alice.get("/api/users/search", params={"q": "%_"}).json() == []                # LIKE wildcards are escaped
    exact = alice.get(f"/api/users/by-username/{bob_me['username'].upper()}").json()      # case-insensitive
    assert exact["id"] == bob_me["id"]
    assert alice.get("/api/users/by-username/nobody_here_123").status_code == 404


def test_connection_requests(new_user):
    alice, bob, carol = new_user("alice"), new_user("bob"), new_user("carol")
    a_id, b_id, c_id = (c.get("/api/me").json()["id"] for c in (alice, bob, carol))

    assert alice.post(f"/api/people/{b_id}/connect").json()["status"] == "outgoing"
    assert bob.get("/api/messages/unread").json()["requests"] == 1
    incoming = bob.get("/api/connections").json()["incoming"]
    assert [r["id"] for r in incoming] == [a_id]
    assert alice.post(f"/api/connections/{incoming[0]['request_id']}/accept").status_code == 404  # only bob may answer
    bob.post(f"/api/connections/{incoming[0]['request_id']}/decline")
    assert alice.get("/api/connections").json()["outgoing"] == []
    assert next(p for p in alice.get("/api/people").json() if p["id"] == b_id)["status"] == "none"

    # Asking someone who already asked you connects you both at once.
    carol.post(f"/api/people/{a_id}/connect")
    assert alice.post(f"/api/people/{c_id}/connect").json()["status"] == "connected"
    assert [p["id"] for p in carol.get("/api/connections").json()["connected"]] == [a_id]
    alice.delete(f"/api/people/{c_id}/connect")
    assert carol.get("/api/connections").json()["connected"] == []


def test_private_messages(new_user):
    alice, bob, eve = new_user("alice"), new_user("bob"), new_user("eve")
    a_id, b_id = alice.get("/api/me").json()["id"], bob.get("/api/me").json()["id"]
    assert alice.post(f"/api/messages/{b_id}", json={"content": "hi"}).status_code == 403  # not connected
    connect(alice, bob)
    alice.post(f"/api/messages/{b_id}", json={"content": "Did you finish the quiz?"})
    alice.post(f"/api/messages/{b_id}", json={"content": "It's hard!"})
    assert bob.get("/api/messages/unread").json()["messages"] == 2
    convo = bob.get("/api/messages").json()
    assert convo[0]["peer_id"] == a_id and convo[0]["unread"] == 2 and convo[0]["last_body"] == "It's hard!"
    thread = bob.get(f"/api/messages/{a_id}").json()
    assert [m["body"] for m in thread["messages"]] == ["Did you finish the quiz?", "It's hard!"] and thread["can_send"]
    assert bob.get("/api/messages/unread").json()["messages"] == 0                        # opening marks them read
    last = thread["messages"][-1]["id"]
    bob.post(f"/api/messages/{a_id}", json={"content": "Yes, 7/10"})
    assert [m["body"] for m in alice.get(f"/api/messages/{b_id}?after={last}").json()["messages"]] == ["Yes, 7/10"]
    # A third person sees none of it.
    assert eve.get("/api/messages").json() == []
    assert eve.get(f"/api/messages/{a_id}").json()["messages"] == []


def test_permission_levels(new_user):
    owner, viewer, sharer, editor, outsider = (new_user(n) for n in ("owner", "viewer", "sharer", "editor", "outsider"))
    lesson = ready_sample(owner)
    lid = lesson["id"]
    ids = {}
    for name, client in (("viewer", viewer), ("sharer", sharer), ("editor", editor)):
        ids[name] = connect(owner, client)[1]
    connect(sharer, outsider)
    out_id = outsider.get("/api/me").json()["id"]

    owner.post(f"/api/lessons/{lid}/share", json={"user_id": ids["viewer"], "permission": "view"})
    owner.post(f"/api/lessons/{lid}/share", json={"user_id": ids["sharer"], "permission": "reshare"})
    owner.post(f"/api/lessons/{lid}/share", json={"user_id": ids["editor"], "permission": "edit"})
    assert viewer.get(f"/api/lessons/{lid}").json()["access"] == "view"

    # view: study only
    assert viewer.post(f"/api/lessons/{lid}/share", json={"user_id": ids["sharer"]}).status_code == 403
    assert viewer.put(f"/api/lessons/{lid}", json={"title": "x"}).status_code == 403
    assert viewer.post(f"/api/lessons/{lid}/regenerate").status_code == 403
    assert viewer.get(f"/api/lessons/{lid}/report.pdf").status_code == 200               # exports are part of studying

    # reshare: can pass on view/reshare, never more than they hold
    assert sharer.post(f"/api/lessons/{lid}/share", json={"user_id": out_id, "permission": "edit"}).status_code == 403
    assert sharer.post(f"/api/lessons/{lid}/share", json={"user_id": out_id, "permission": "view"}).status_code == 200
    assert outsider.get(f"/api/lessons/{lid}").json()["access"] == "view"
    assert "shared “Introduction" in outsider.get(f"/api/messages/{ids['sharer']}").json()["messages"][0]["body"]

    # edit: rename and regenerate, but not delete
    assert editor.put(f"/api/lessons/{lid}", json={"title": "ML basics"}).status_code == 200
    assert editor.post(f"/api/lessons/{lid}/regenerate").status_code == 200
    assert editor.delete(f"/api/lessons/{lid}").status_code == 403

    # manage access: owner sees every grant, a resharer sees only their own
    grants = owner.get(f"/api/lessons/{lid}/access").json()["grants"]
    assert len(grants) == 4
    assert [g["to_user_id"] for g in sharer.get(f"/api/lessons/{lid}/access").json()["grants"]] == [out_id]
    viewer_grant = next(g for g in grants if g["to_user_id"] == ids["viewer"])
    assert sharer.put(f"/api/shares/{viewer_grant['id']}", json={"permission": "edit"}).status_code == 403
    assert owner.put(f"/api/shares/{viewer_grant['id']}", json={"permission": "reshare"}).status_code == 200
    assert viewer.get(f"/api/lessons/{lid}").json()["access"] == "reshare"
    owner.delete(f"/api/shares/{viewer_grant['id']}")
    assert viewer.get(f"/api/lessons/{lid}").status_code == 404                           # revoked


def test_reports_and_exports(new_user):
    client = new_user()
    lesson = ready_sample(client)
    lid, a = lesson["id"], lesson["analysis"]
    assert all(ch.get("end_loc") and ch.get("summary") for ch in a["sections"])          # chapter detection
    assert len(a["glossary"]) >= len(a["concepts"]) and a["glossary"] == sorted(a["glossary"], key=lambda g: g["term"].lower())
    terms = {g["term"] for g in a["glossary"]}
    assert a["relations"] and all(r["source"] in terms and r["target"] in terms for r in a["relations"])
    assert {q["bloom"] for q in lesson["quiz"]} >= {"remember", "understand", "analyze"}
    assert lesson["provenance"]["engine"] == "offline" and len(lesson["provenance"]["input_sha256"]) == 64

    q = lesson["quiz"][0]
    client.post(f"/api/quiz/{q['id']}/attempt", json={"chosen": 0})
    report = client.get(f"/api/lessons/{lid}/report").json()
    assert report["learner"]["quiz_answers"] == 1 and report["meta"]["length"].endswith("words")
    assert "## Glossary" in lesson["notes_md"] and "## Concept map" in lesson["notes_md"] and "## Chapters" in lesson["notes_md"]

    pdf = client.get(f"/api/lessons/{lid}/report.pdf")
    assert pdf.status_code == 200 and pdf.content[:5] == b"%PDF-" and len(pdf.content) > 5000
    apkg = client.get(f"/api/lessons/{lid}/flashcards.apkg")
    assert "collection.anki2" in zipfile.ZipFile(io.BytesIO(apkg.content)).namelist()
    srt = client.get(f"/api/lessons/{lid}/transcript.srt").text
    assert srt.startswith("1\n00:00:00,000 --> ")
    assert client.get(f"/api/lessons/{lid}/transcript.txt").text.startswith("[0:00] ")
    assert client.get(f"/api/lessons/{lid}/transcript.doc").status_code == 404


def test_upload_is_fingerprinted_and_pdf_has_no_srt(new_user):
    import hashlib
    client = new_user()
    pdf = minimal_pdf(["Entropy is a measure of disorder in a system."])
    lid = client.post("/api/lessons/upload", files={"file": ("thermo.pdf", pdf, "application/pdf")}).json()["id"]
    lesson = client.get(f"/api/lessons/{lid}").json()
    assert lesson["source_sha256"] == hashlib.sha256(pdf).hexdigest()
    assert client.get(f"/api/lessons/{lid}/transcript.srt").status_code == 400


def test_access_passed_on_is_withdrawn_with_the_grantor(new_user):
    owner, bob, carol, dave = (new_user(n) for n in ("owner", "bob", "carol", "dave"))
    lid = ready_sample(owner)["id"]
    bob_id = connect(owner, bob)[1]
    carol_id = connect(bob, carol)[1]
    owner.post(f"/api/lessons/{lid}/share", json={"user_id": bob_id, "permission": "reshare"})
    bob.post(f"/api/lessons/{lid}/share", json={"user_id": carol_id, "permission": "reshare"})
    assert carol.get(f"/api/lessons/{lid}").json()["access"] == "reshare"

    grant = next(g for g in owner.get(f"/api/lessons/{lid}/access").json()["grants"] if g["to_user_id"] == bob_id)
    owner.put(f"/api/shares/{grant['id']}", json={"permission": "view"})      # Bob can no longer pass it on
    assert carol.get(f"/api/lessons/{lid}").status_code == 404
    assert all(l["id"] != lid for l in carol.get("/api/lessons").json())
    owner.put(f"/api/shares/{grant['id']}", json={"permission": "reshare"})
    assert carol.get(f"/api/lessons/{lid}").status_code == 200
    owner.delete(f"/api/shares/{grant['id']}")                               # revoking Bob revokes Carol too
    assert bob.get(f"/api/lessons/{lid}").status_code == 404 and carol.get(f"/api/lessons/{lid}").status_code == 404

    # Leaving the group you got it through works the same way.
    gid = owner.post("/api/groups", json={"name": "Revision group"}).json()["id"]
    bob.post(f"/api/groups/{gid}/join")
    owner.post(f"/api/lessons/{lid}/share", json={"group_id": gid, "permission": "reshare"})
    dave_id = connect(bob, dave)[1]
    bob.post(f"/api/lessons/{lid}/share", json={"user_id": dave_id, "permission": "view"})
    assert dave.get(f"/api/lessons/{lid}").status_code == 200
    bob.post(f"/api/groups/{gid}/leave")
    assert dave.get(f"/api/lessons/{lid}").status_code == 404
