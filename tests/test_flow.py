"""End-to-end: every stage of the learning flow, through the gateway, across all services."""
from fastapi.testclient import TestClient

from companion import ingest, youtube
from conftest import FakeTrack, connect, gateway_app, minimal_pdf, ready_lesson, ready_sample


def test_requires_login():
    assert TestClient(gateway_app).get("/api/lessons").status_code == 401


def test_register_login_and_duplicate(new_user):
    client = new_user("alice")
    me = client.get("/api/me").json()
    assert me["roles"] == ["learner"] and "lesson:create" in me["permissions"]
    engine = client.get("/api/system/engine").json()
    assert engine["engine"] == "offline" and engine["local_only"] is True
    other = TestClient(gateway_app)
    assert other.post("/api/auth/register", json={"username": me["username"], "password": "secret123"}).status_code == 409
    assert other.post("/api/auth/register", json={"username": "shortpw", "password": "abc"}).status_code == 422
    assert other.post("/api/auth/login", json={"username": me["username"], "password": "wrong-pass"}).status_code == 401
    assert other.post("/api/auth/login", json={"username": me["username"], "password": "secret123"}).status_code == 200
    assert other.get("/api/me").status_code == 200
    other.post("/api/auth/logout")
    assert other.get("/api/me").status_code == 401


def test_sample_lesson_is_analysed_into_a_study_kit(new_user):
    client = new_user()
    lesson = ready_sample(client)
    a = lesson["analysis"]
    terms = {c["term"] for c in a["concepts"]}
    assert {"overfitting", "gradient descent", "supervised learning"} <= terms
    assert a["summary"] and a["topics"] and a["sections"] and a["key_takeaways"]
    assert a["difficulty"] in {"beginner", "intermediate", "advanced"}
    assert all(c["loc"].startswith("[") for c in a["concepts"])        # every concept points back to the lecture
    assert "## Key concepts" in lesson["notes_md"]
    assert len(lesson["quiz"]) >= 6 and len({q["qtype"] for q in lesson["quiz"]}) >= 5   # several question types
    for q in lesson["quiz"]:                                             # options fit the type
        assert len(q["options"]) == {"true_false": 2, "fill_blank": 0, "short_answer": 0}.get(q["qtype"], 4), q
    assert "answer_index" not in lesson["quiz"][0] and "answer_text" not in lesson["quiz"][0]   # graded server-side
    assert lesson["flashcard_count"] >= len(a["concepts"])
    notes = client.get(f"/api/lessons/{lesson['id']}/notes.md")
    assert notes.status_code == 200 and notes.text.startswith("# ")


def test_lesson_moves_through_the_pipeline_stages(new_user):
    from conftest import drain
    client = new_user()
    lid = client.post("/api/lessons/sample").json()["id"]
    assert client.get(f"/api/lessons/{lid}").json()["status"] == "queued"     # nothing runs until a worker does
    drain(limit=1)
    assert client.get(f"/api/lessons/{lid}").json()["status"] == "extracting"
    drain()
    lesson = client.get(f"/api/lessons/{lid}").json()
    assert lesson["status"] == "ready" and lesson["segments"]


def test_chat_with_lecture_cites_timestamps(new_user):
    client = new_user()
    lesson = ready_sample(client)
    r = client.post(f"/api/lessons/{lesson['id']}/chat", json={"message": "What is overfitting?"}).json()
    assert "overfitting" in r["reply"].lower() and "[" in r["reply"]
    history = client.get(f"/api/lessons/{lesson['id']}/chat").json()
    assert [m["role"] for m in history] == ["user", "assistant"]
    client.delete(f"/api/lessons/{lesson['id']}/chat")
    assert client.get(f"/api/lessons/{lesson['id']}/chat").json() == []


def test_practice_updates_mastery_and_progress(new_user):
    client = new_user()
    lesson = ready_sample(client)
    lid = lesson["id"]
    q = lesson["quiz"][0]
    wrong = client.post(f"/api/quiz/{q['id']}/attempt", json={"chosen": 0}).json()
    right = client.post(f"/api/quiz/{q['id']}/attempt", json={"chosen": wrong["answer_index"]}).json()
    assert right["correct"] and right["explanation"]

    cards = client.get(f"/api/lessons/{lid}/cards").json()
    assert len(cards["due"]) == cards["total"] > 0
    card = cards["due"][0]
    assert client.post(f"/api/cards/{card['id']}/review", json={"grade": "good"}).json()["interval_days"] == 1
    assert len(client.get(f"/api/lessons/{lid}/cards").json()["due"]) == cards["total"] - 1
    assert client.post(f"/api/cards/{card['id']}/review", json={"grade": "meh"}).status_code == 422

    overfit = next(c for c in lesson["analysis"]["concepts"] if c["term"] == "overfitting")
    good = client.post(f"/api/lessons/{lid}/explain", json={
        "concept": "overfitting",
        "text": "Overfitting happens when a model memorises its training data, noise included, so it "
                "fails to generalise and does badly on new data it has not seen."}).json()
    weak = client.post(f"/api/lessons/{lid}/explain", json={"concept": "overfitting", "text": "It is bad."}).json()
    assert good["score"] > weak["score"] and good["model_answer"] == overfit["definition"]
    assert client.post(f"/api/lessons/{lid}/explain", json={"concept": "quantum", "text": "x"}).status_code == 404

    client.post(f"/api/lessons/{lid}/chat", json={"message": "what is a model?"})
    progress = client.get("/api/progress").json()
    assert progress["quiz_attempts"] == 2 and progress["quiz_accuracy"] == 50.0
    assert progress["explanations"] == 2 and progress["streak"] >= 1
    assert progress["activity"][-1]["count"] >= 6          # 2 answers + 2 explanations + 1 review + 1 chat question
    assert {"explain", "recall"} <= set(progress["cognitive_profile"])
    concept = next(c for c in progress["concepts"] if c["term"] == q["concept"])
    assert concept["quiz"] == 100                          # the corrected (latest) answer counts
    report = client.post("/api/progress/report").json()
    assert report["headline"] and report["recommendations"]


def test_connect_share_collaborate_and_access_control(new_user):
    alice, bob, eve = new_user("alice"), new_user("bob"), new_user("eve")
    bob_id = bob.get("/api/me").json()["id"]
    lid = ready_sample(alice)["id"]
    ready_sample(bob)  # same topics, so bob should be a strong match for alice

    match = next(p for p in alice.get("/api/people").json() if p["id"] == bob_id)
    assert match["match"] > 50 and "gradient descent" in match["shared_topics"]

    assert eve.get(f"/api/lessons/{lid}").status_code == 404                 # not shared with eve
    assert alice.post(f"/api/lessons/{lid}/share", json={"user_id": bob_id}).status_code == 403  # not connected yet
    connect(alice, bob)
    assert alice.post(f"/api/lessons/{lid}/share", json={"user_id": bob_id}).status_code == 200
    assert bob.get(f"/api/lessons/{lid}").status_code == 200
    assert bob.delete(f"/api/lessons/{lid}").status_code == 403             # only the owner may delete

    gid = alice.post("/api/groups", json={"name": "ML Revision", "description": "exam prep"}).json()["id"]
    assert eve.get(f"/api/groups/{gid}/messages").status_code == 403
    assert eve.get(f"/api/groups/{gid}").status_code == 403
    eve.post(f"/api/groups/{gid}/join")
    assert alice.post(f"/api/lessons/{lid}/share", json={"group_id": gid, "note": "chapter 1"}).status_code == 200
    assert eve.get(f"/api/lessons/{lid}").status_code == 200                # via group membership
    assert next(g for g in eve.get("/api/groups").json() if g["id"] == gid)["shared"] == 1

    eve.post(f"/api/groups/{gid}/messages", json={"content": "hi all"})
    eve.post(f"/api/groups/{gid}/messages", json={"content": "/ask what is gradient descent?"})
    msgs = alice.get(f"/api/groups/{gid}/messages").json()
    assert msgs[0]["content"].startswith("📚 shared")                      # the share was announced in the group
    assert msgs[-1]["user_id"] is None and "gradient descent" in msgs[-1]["content"].lower()
    assert [m["content"] for m in alice.get(f"/api/groups/{gid}/messages?after={msgs[-2]['id']}").json()] == [msgs[-1]["content"]]

    q = eve.get(f"/api/lessons/{lid}").json()["quiz"][0]
    eve.post(f"/api/quiz/{q['id']}/attempt", json={"chosen": 0})
    assert len(alice.get(f"/api/groups/{gid}").json()["members"]) == 2
    shared = alice.get(f"/api/groups/{gid}/lessons").json()
    assert shared["lessons"][0]["note"] == "chapter 1"
    assert next(m for m in shared["members"] if m["display_name"].startswith("Eve"))["mastery"] is not None


def test_pdf_and_subtitle_uploads(new_user):
    client = new_user()
    pdf = minimal_pdf(["Photosynthesis is the process plants use to turn light into chemical energy.",
                       "Chlorophyll is the green pigment that absorbs light for photosynthesis."])
    lesson = ready_lesson(client, client.post("/api/lessons/upload", files={"file": ("biology.pdf", pdf, "application/pdf")},
                                              data={"title": "Plants"}))
    assert lesson["status"] == "ready", lesson["status_detail"]
    assert lesson["title"] == "Plants" and [s["page"] for s in lesson["segments"]] == [1, 2]
    assert "[p. 1]" in lesson["notes_md"] or "[p. 2]" in lesson["notes_md"]
    media = client.get(f"/api/lessons/{lesson['id']}/media")
    assert media.status_code == 200 and media.content == pdf                 # decrypted on the way out

    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:04.000\nA stack is a last in first out structure.\n\n" \
          "00:01:05.500 --> 00:01:09.000\nA queue is a first in first out structure.\n"
    lesson = ready_lesson(client, client.post("/api/lessons/upload", files={"file": ("ds.vtt", vtt.encode(), "text/vtt")}))
    assert [s["start"] for s in lesson["segments"]] == [1, 65]

    assert client.post("/api/lessons/upload", files={"file": ("x.exe", b"MZ", "application/octet-stream")}).status_code == 400
    empty = client.post("/api/lessons/upload", files={"file": ("empty.txt", b"", "text/plain")})
    assert empty.status_code == 400 and "empty" in empty.json()["detail"]     # refused at upload, nothing queued


def test_youtube_uses_captions(new_user, monkeypatch):
    client = new_user()
    monkeypatch.setattr(youtube, "_oembed", lambda vid: {"title": "Binary Search Explained", "author_name": "CS Lectures"})
    monkeypatch.setattr(youtube, "_caption_tracks", lambda vid: [FakeTrack([
        ("Binary search is an algorithm that finds an item in a sorted list by halving the search space.", 0.0, 6.0),
        ("Each comparison discards half of the remaining elements, so it runs in logarithmic time.", 12.5, 5.0),
        ("A sorted list is required because binary search relies on ordering.", 30.0, 4.0)])])
    assert client.post("/api/lessons/youtube", json={"url": "not a url"}).status_code == 400
    lesson = ready_lesson(client, client.post("/api/lessons/youtube", json={"url": "https://youtu.be/dQw4w9WgXcQ?t=3"}))
    assert lesson["status"] == "ready" and lesson["source_ref"] == "dQw4w9WgXcQ"
    assert lesson["title"] == "Binary Search Explained"
    assert any(c["term"] == "binary search" for c in lesson["analysis"]["concepts"])
    meta = lesson["source_meta"]
    assert meta["transcript_source"] == "captions" and meta["channel"] == "CS Lectures"
    assert lesson["segments"][1] == {"text": "Each comparison discards half of the remaining elements, so it runs in logarithmic time.",
                                     "start": 12.5, "end": 17.5, "page": None}


def test_youtube_without_captions_or_audio_fails_cleanly(new_user, monkeypatch):
    client = new_user()
    monkeypatch.setattr(youtube, "_oembed", lambda vid: {"title": "No captions"})
    monkeypatch.setattr(youtube, "_caption_tracks", lambda vid: [])      # the video has no caption tracks
    lesson = ready_lesson(client, client.post("/api/lessons/youtube", json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"}))
    assert lesson["status"] == "failed"
    assert "has no captions" in lesson["status_detail"] and "could not download the audio" in lesson["status_detail"]
