"""Brief §8: SM-2 spaced repetition — card states, review statistics, retention, forecast."""
from companion import learning, srs

NOW = 1_000_000.0
DAY = srs.DAY


def review(interval, due_in_days, reps=1):
    return {"interval_days": interval, "due_at": NOW + due_in_days * DAY, "reviewed_at": NOW - DAY, "reps": reps}


def test_card_states():
    assert srs.state(None) == "new"
    assert srs.state(review(10 / 1440, 0)) == "learning"           # forgotten, back in ten minutes
    assert srs.state(review(1, 1)) == "young"
    assert srs.state(review(20.9, 3)) == "young"
    assert srs.state(review(21, 5)) == "mastered"


def test_sm2_schedule():
    ease, interval, reps = learning.sm2(2.5, 0, 0, 4)               # good
    assert (interval, reps) == (1, 1)
    ease, interval, reps = learning.sm2(ease, interval, reps, 4)
    assert (interval, reps) == (6, 2)
    ease, interval, reps = learning.sm2(ease, interval, reps, 5)     # easy: longer, and easier from now on
    assert interval > 6 * 2.5 and ease > 2.5
    _, interval, reps = learning.sm2(ease, interval, reps, 0)       # again: back to the start
    assert reps == 0 and interval < 0.01


def test_dashboard_numbers():
    cards = [{"id": i} for i in range(1, 7)]
    reviews = {1: review(10 / 1440, -0.01), 2: review(3, -1), 3: review(25, 4), 4: review(30, 0.5), 5: review(2, 2)}
    log = [  # interval_before >= 1 means the card was past learning: a scheduled review
        {"card_id": 2, "grade": 4, "interval_before": 1, "reviewed_at": NOW - 2 * DAY},
        {"card_id": 3, "grade": 5, "interval_before": 20, "reviewed_at": NOW - 3 * DAY},
        {"card_id": 4, "grade": 0, "interval_before": 12, "reviewed_at": NOW - 4 * DAY},
        {"card_id": 1, "grade": 0, "interval_before": 0, "reviewed_at": NOW - DAY},     # a learning step
        {"card_id": 5, "grade": 4, "interval_before": 0, "reviewed_at": NOW - 40 * DAY},  # outside the 30-day window
    ]
    s = srs.stats(cards, reviews, log, now=NOW)
    assert (s["new"], s["learning"], s["young"], s["mastered"]) == (1, 1, 2, 2)
    assert s["due"] == 3 and s["due_reviews"] == 2                  # card 6 is new; cards 1 and 2 are overdue
    assert (s["reviews"], s["remembered"], s["forgotten"]) == (4, 2, 2)
    assert s["success_rate"] == 50 and s["scheduled_reviews"] == 3 and s["retention"] == 67
    assert s["forecast"][0] == 3 and sum(s["forecast"]) == 5          # today: 2 overdue + card 4 later today


def test_no_reviews_yet():
    s = srs.stats([{"id": 1}], {}, [], now=NOW)
    assert s["due"] == 1 and s["new"] == 1 and s["retention"] is None and s["success_rate"] is None


# ---------------------------------------------------------------- through the API

def test_reviews_are_counted_and_logged(new_user):
    from conftest import ready_sample
    from platform_core import db
    from services.learning import store

    client = new_user()
    lesson = ready_sample(client)
    card = client.get(f"/api/lessons/{lesson['id']}/cards").json()["due"][0]
    assert client.post(f"/api/cards/{card['id']}/review", json={"grade": "again"}).json()["state"] == "learning"
    assert client.post(f"/api/cards/{card['id']}/review", json={"grade": "good"}).json()["state"] == "young"
    me = client.get("/api/me").json()["id"]
    with db.connect(store.DB) as conn:
        row = db.one(conn, "SELECT reviews, successes, failures, first_reviewed_at FROM card_reviews WHERE user_id=? AND card_id=?",
                     me, card["id"])
        log = db.all_(conn, "SELECT grade, interval_before, interval_after FROM review_log WHERE user_id=? AND card_id=? ORDER BY id",
                      me, card["id"])
    assert (row["reviews"], row["successes"], row["failures"]) == (2, 1, 1) and row["first_reviewed_at"]
    assert [l["grade"] for l in log] == [0, 4] and log[0]["interval_before"] is None and log[1]["interval_after"] == 1

    stats = client.get(f"/api/lessons/{lesson['id']}/cards/stats").json()
    assert stats["young"] == 1 and stats["new"] == stats["cards"] - 1 and stats["reviews"] == 2
    assert stats["success_rate"] == 50 and stats["retention"] is None     # no scheduled review yet


def test_todays_review_spans_lessons(new_user):
    from conftest import ready_sample

    client = new_user()
    a, b = ready_sample(client), ready_sample(client)
    today = client.get("/api/reviews/today").json()
    assert today["lessons"] == 2 and today["cards"] == a["flashcard_count"] + b["flashcard_count"]
    assert today["due"] == today["new"] == today["cards"] and len(today["queue"]) == min(50, today["cards"])
    assert {c["lesson_id"] for c in client.get("/api/reviews/today?limit=200").json()["queue"]} == {a["id"], b["id"]}
    first = today["queue"][0]
    client.post(f"/api/cards/{first['id']}/review", json={"grade": "easy"})
    after = client.get("/api/reviews/today").json()
    assert after["due"] == today["due"] - 1 and after["young"] == 1 and after["queue"][0]["lesson_title"]


def test_phase5_database_gets_review_columns(tmp_path):
    from platform_core import db
    from services.learning import store

    path = tmp_path / "learning.db"
    db.init(path, """CREATE TABLE card_reviews (user_id INTEGER NOT NULL, card_id INTEGER NOT NULL, ease REAL NOT NULL,
                     interval_days REAL NOT NULL, reps INTEGER NOT NULL, last_grade INTEGER NOT NULL, due_at REAL NOT NULL,
                     reviewed_at REAL, PRIMARY KEY (user_id, card_id));
                     INSERT INTO card_reviews VALUES (1, 1, 2.5, 6, 2, 4, 0, 0);""")
    db.init(path, store.SCHEMA, store.MIGRATIONS)
    with db.connect(path) as conn:
        assert db.one(conn, "SELECT reviews, successes, failures FROM card_reviews")["reviews"] == 0
        assert db.one(conn, "SELECT COUNT(*) AS n FROM review_log")["n"] == 0
