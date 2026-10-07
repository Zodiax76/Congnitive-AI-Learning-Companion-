"""Brief section 10: what a share covers and allows, copying, connection states, blocking, profiles,
and lesson references in private messages."""
from conftest import connect, drain, minimal_pdf, ready_lesson, ready_sample


def _id(client) -> int:
    return client.get("/api/me").json()["id"]


def _share(owner, lid, to_id, **body):
    return owner.post(f"/api/lessons/{lid}/share", json={"user_id": to_id, **body})


def test_a_share_covers_only_the_items_it_names(new_user):
    owner, rahul = new_user("owner"), new_user("rahul")
    lesson = ready_sample(owner)
    lid = lesson["id"]
    connect(owner, rahul)
    # The brief's example: view, quiz and flashcards; no edit, reshare or download.
    assert _share(owner, lid, _id(rahul), perms=["view", "interact"], items=["quiz", "flashcards"]).status_code == 200

    seen = rahul.get(f"/api/lessons/{lid}").json()
    assert seen["access"] == "view" and seen["perms"] == ["view", "interact"] and seen["items"] == ["flashcards", "quiz"]
    assert seen["quiz"] and seen["flashcard_count"] > 0
    assert seen["segments"] == [] and seen["notes_md"] == "" and "summary" not in seen["analysis"]
    assert "relations" not in seen["analysis"] and seen["analysis"]["difficulty"]      # the basics still show

    assert rahul.get(f"/api/lessons/{lid}/passages").status_code == 403                 # the lecture isn't shared
    assert rahul.get(f"/api/lessons/{lid}/media").status_code == 403
    assert rahul.get(f"/api/lessons/{lid}/report").status_code == 403
    assert rahul.get(f"/api/lessons/{lid}/flashcards.apkg").status_code == 403          # no download
    assert rahul.post(f"/api/lessons/{lid}/chat", json={"message": "What is overfitting?"}).status_code == 403
    q = seen["quiz"][0]
    assert rahul.post(f"/api/quiz/{q['id']}/attempt", json={"chosen": 0}).status_code == 200
    assert rahul.get(f"/api/lessons/{lid}/cards").status_code == 200
    assert rahul.post(f"/api/lessons/{lid}/share", json={"user_id": _id(owner)}).status_code == 403   # no reshare
    assert rahul.put(f"/api/lessons/{lid}", json={"title": "Mine now"}).status_code == 403            # no edit

    # Without interact, the quiz can be read but not taken.
    share_id = owner.get(f"/api/lessons/{lid}/access").json()["grants"][0]["id"]
    assert owner.put(f"/api/shares/{share_id}", json={"perms": ["view"], "items": ["quiz"]}).status_code == 200
    assert rahul.get(f"/api/lessons/{lid}").json()["quiz"]
    assert rahul.post(f"/api/quiz/{q['id']}/attempt", json={"chosen": 0}).status_code == 403
    assert rahul.get(f"/api/lessons/{lid}/cards").status_code == 403


def test_a_level_still_means_what_it_did(new_user):
    owner, friend = new_user("owner"), new_user("friend")
    lid = ready_sample(owner)["id"]
    connect(owner, friend)
    assert _share(owner, lid, _id(friend), permission="view").status_code == 200
    seen = friend.get(f"/api/lessons/{lid}").json()
    assert seen["perms"] == ["view", "interact", "download"] and len(seen["items"]) == 7
    assert friend.get(f"/api/lessons/{lid}/report.pdf").status_code == 200
    assert friend.post(f"/api/lessons/{lid}/chat", json={"message": "What is overfitting?"}).status_code == 200


def test_nobody_passes_on_more_than_they_hold(new_user):
    owner, middle, last = new_user("owner"), new_user("middle"), new_user("last")
    lid = ready_sample(owner)["id"]
    connect(owner, middle), connect(middle, last)
    _share(owner, lid, _id(middle), perms=["view", "interact", "reshare"], items=["quiz", "summary"])

    too_much = _share(middle, lid, _id(last), perms=["view"], items=["quiz", "lecture"])
    assert too_much.status_code == 403 and "lecture" in too_much.json()["detail"]
    assert _share(middle, lid, _id(last), perms=["view", "download"], items=["quiz"]).status_code == 403
    assert _share(middle, lid, _id(last), perms=["view", "interact"], items=["quiz"]).status_code == 200
    assert last.get(f"/api/lessons/{lid}").json()["items"] == ["quiz"]

    # The owner narrows the middle share: what was passed on narrows with it.
    share_id = next(g["id"] for g in owner.get(f"/api/lessons/{lid}/access").json()["grants"] if g["to_user_id"] == _id(middle))
    owner.put(f"/api/shares/{share_id}", json={"perms": ["view", "reshare"], "items": ["summary"]})
    assert last.get(f"/api/lessons/{lid}").status_code == 404                # the quiz was all they had
    middle_sees = middle.get(f"/api/lessons/{lid}/access").json()
    assert [g["items"] for g in middle_sees["grants"]] == [["quiz"]] and middle_sees["your_items"] == ["summary"]

    assert _share(owner, lid, _id(middle), perms=["fly"]).status_code == 422
    assert _share(owner, lid, _id(middle), items=[]).status_code == 422


def test_copy_makes_your_own_lesson_from_what_was_shared(new_user):
    owner, friend = new_user("owner"), new_user("friend")
    pdf = minimal_pdf(["Photosynthesis is the process plants use to turn light into chemical energy.",
                       "Chlorophyll is the green pigment that absorbs light for photosynthesis."])
    lesson = ready_lesson(owner, owner.post("/api/lessons/upload", files={"file": ("bio.pdf", pdf, "application/pdf")},
                                            data={"title": "Plants"}))
    lid = lesson["id"]
    connect(owner, friend)
    _share(owner, lid, _id(friend), perms=["view", "interact"], items=["lecture", "quiz", "notes"])
    assert friend.post(f"/api/lessons/{lid}/copy").status_code == 403         # copy wasn't granted

    share_id = owner.get(f"/api/lessons/{lid}/access").json()["grants"][0]["id"]
    owner.put(f"/api/shares/{share_id}", json={"perms": ["view", "interact", "copy"], "items": ["lecture", "quiz", "notes"]})
    copy_id = friend.post(f"/api/lessons/{lid}/copy").json()["id"]
    drain()
    copy = friend.get(f"/api/lessons/{copy_id}").json()
    assert copy["mine"] and copy["access"] == "owner" and copy["title"] == "Plants (copy)" and copy["status"] == "ready"
    assert len(copy["quiz"]) == len(lesson["quiz"]) and copy["notes_md"] == lesson["notes_md"]
    assert copy["flashcard_count"] == 0 and "summary" not in copy["analysis"]   # only what was shared came along
    assert friend.get(f"/api/lessons/{copy_id}/passages").json()               # indexed for search and chat
    assert owner.get(f"/api/lessons/{copy_id}").status_code == 404             # the copy is the friend's alone

    owner.delete(f"/api/lessons/{lid}")
    media = friend.get(f"/api/lessons/{copy_id}/media")                        # its own copy of the file
    assert media.status_code == 200 and media.content == pdf


def test_connection_states_rejected_and_blocked(new_user):
    a, b = new_user("asker"), new_user("answerer")
    a_id, b_id = _id(a), _id(b)
    assert a.post(f"/api/people/{b_id}/connect").json()["status"] == "outgoing"
    rid = b.get("/api/connections").json()["incoming"][0]["request_id"]
    assert b.post(f"/api/connections/{rid}/reject").status_code == 200
    assert a.get(f"/api/people/{b_id}").json()["status"] == "rejected"         # the requester sees it was rejected
    assert a.post(f"/api/people/{b_id}/connect").status_code == 409            # and can't keep asking
    assert b.post(f"/api/people/{a_id}/connect").json()["status"] == "outgoing"   # the other way is still open

    c = new_user("sharer")
    connect(c, a)
    lid = ready_sample(c)["id"]
    _share(c, lid, a_id)
    assert a.get(f"/api/lessons/{lid}").status_code == 200
    assert c.post(f"/api/people/{a_id}/block").json()["status"] == "blocked"
    assert c.get(f"/api/people/{a_id}").json()["status"] == "blocked"
    assert a.get(f"/api/people/{_id(c)}").status_code == 404                   # whoever blocked you can't be found
    assert a.get(f"/api/users/by-username/{c.get('/api/me').json()['username']}").status_code == 404
    assert a.post(f"/api/people/{_id(c)}/connect").status_code == 404
    assert a.post(f"/api/messages/{_id(c)}", json={"content": "hi"}).status_code == 403
    assert a.get(f"/api/lessons/{lid}").status_code == 404                     # direct shares are withdrawn
    assert [p["id"] for p in c.get("/api/connections").json()["blocked"]] == [a_id]
    assert c.post(f"/api/people/{a_id}/connect").status_code == 409            # unblock first
    assert c.delete(f"/api/people/{a_id}/block").json()["status"] == "none"
    assert a.get(f"/api/people/{_id(c)}").json()["status"] == "none"


def test_profile_fields_and_who_sees_them(new_user):
    me, friend, stranger = new_user("profiled"), new_user("friend"), new_user("stranger")
    body = {"display_name": "Dhruv P", "bio": "Revising networks", "institution": "Example University", "course": "MSc IT",
            "interests": ["networking", " machine learning ", ""], "profile_visibility": "connections"}
    assert me.put("/api/me", json=body).status_code == 200
    mine = me.get("/api/me").json()
    assert mine["interests"] == ["networking", "machine learning"] and mine["course"] == "MSc IT"
    assert mine["profile_visibility"] == "connections"
    connect(friend, me)

    hidden = stranger.get(f"/api/people/{mine['id']}").json()
    assert hidden["profile_hidden"] and hidden["display_name"] == "Dhruv P" and "bio" not in hidden
    shown = friend.get(f"/api/people/{mine['id']}").json()
    assert not shown["profile_hidden"] and shown["institution"] == "Example University" and shown["status"] == "connected"
    assert me.put("/api/me", json={**body, "profile_visibility": "nobody"}).status_code == 422


def test_messages_can_point_at_a_moment_in_a_lesson(new_user):
    a, b = new_user("teacher"), new_user("student")
    lesson = ready_sample(a)
    lid, b_id = lesson["id"], _id(b)
    connect(a, b)

    third = lesson["analysis"]["concepts"][2]
    r = a.post(f"/api/messages/{b_id}", json={"content": "Can you explain the third concept from the lecture?",
                                              "ref": {"lesson_id": lid}})
    assert r.status_code == 200
    a.post(f"/api/messages/{b_id}", json={"content": "", "ref": {"lesson_id": lid, "loc": "1:05"}})
    first, second = b.get(f"/api/messages/{_id(a)}").json()["messages"]
    assert first["ref"]["concept"] == third["term"] and first["ref"]["loc"] == third["loc"]
    assert first["ref"]["title"] == lesson["title"] and first["ref"]["available"] is False   # not shared with b yet
    assert second["ref"]["loc"] == "[1:05]" and second["ref"]["kind"] == "timestamp" and second["body"] == ""
    assert "lesson reference" in b.get("/api/messages").json()[0]["last_body"]

    _share(a, lid, b_id, items=["summary"])
    refs = [m["ref"] for m in b.get(f"/api/messages/{_id(a)}").json()["messages"] if m["ref"]]   # the share's announcement has none
    assert len(refs) == 2 and all(r["available"] for r in refs)

    preview = a.get(f"/api/messages/reference?lesson_id={lid}&loc=p.%203").json()
    assert preview["loc"] == "[p. 3]" and preview["kind"] == "page"
    assert a.post(f"/api/messages/{b_id}", json={"ref": {"lesson_id": lid, "loc": "soon"}}).status_code == 422
    assert a.post(f"/api/messages/{b_id}", json={"ref": {"lesson_id": lid, "concept": "astrology"}}).status_code == 422
    assert a.post(f"/api/messages/{b_id}", json={"content": "  "}).status_code == 422

    other = new_user("outsider")
    hidden_lid = ready_sample(other)["id"]
    assert a.post(f"/api/messages/{b_id}", json={"ref": {"lesson_id": hidden_lid}}).status_code == 404   # only what you can open


def test_the_sender_sees_whether_a_reference_can_be_opened_and_can_share_it(new_user):
    """A reference points at a lesson; it doesn't share it. The sender now sees that the other person can't
    open it yet (the case a learner reported: "it shows it is private"), and sharing makes it open for them."""
    a, b = new_user("sender"), new_user("receiver")
    lid = ready_sample(a)["id"]
    connect(a, b)
    b_id, a_id = b.get("/api/me").json()["id"], a.get("/api/me").json()["id"]
    assert a.get(f"/api/messages/reference?lesson_id={lid}&peer_id={b_id}").json()["peer_can_open"] is False
    a.post(f"/api/messages/{b_id}", json={"content": "look at this", "ref": {"lesson_id": lid, "loc": "1:23"}})
    mine = a.get(f"/api/messages/{b_id}").json()["messages"][-1]["ref"]
    assert mine["available"] is True and mine["peer_can_open"] is False
    theirs = b.get(f"/api/messages/{a_id}").json()["messages"][-1]["ref"]
    assert theirs["available"] is False and theirs["peer_can_open"] is True

    assert a.post(f"/api/lessons/{lid}/share", json={"user_id": b_id, "permission": "view"}).status_code == 200   # the card's button
    ref = [m for m in a.get(f"/api/messages/{b_id}").json()["messages"] if m["ref"]][-1]["ref"]
    assert ref["peer_can_open"] is True
    assert all(m["ref"]["available"] for m in b.get(f"/api/messages/{a_id}").json()["messages"] if m["ref"])
    assert a.get(f"/api/messages/reference?lesson_id={lid}&peer_id={b_id}").json()["peer_can_open"] is True
