"""Brief §11: the personal learning dashboard and its analytics."""
from companion import analytics
from conftest import ready_sample

NOW = 1_790_000_000.0          # a fixed moment, so day and week labels are stable
DAY = analytics.DAY


def test_consistency_counts_active_days_and_streaks():
    days = analytics.last_days(10, NOW)
    active = {days[0], days[1], days[2], days[5], days[8], days[9]}
    c = analytics.consistency(active, days)
    assert {k: v for k, v in c.items() if k != "days"} == {"active_days": 6, "window_days": 10, "streak": 2, "longest_streak": 3,
                                                           "score": 60}
    assert [x["active"] for x in c["days"]][:4] == [True, True, True, False] and c["days"][-1]["day"] == days[-1]
    assert analytics.consistency(set(), days)["streak"] == 0


def test_topic_completion_needs_every_concept_learnt():
    sections = [{"title": "Basics", "concepts": ["model", "feature"]}, {"title": "Training", "concepts": ["loss"]},
                {"title": "Intro", "concepts": []}]
    mastery = {"model": {"mastery": 90}, "feature": {"mastery": 80}, "loss": {"mastery": 79}}
    t = analytics.topic_completion(sections, mastery)
    assert (t["completed"], t["total"]) == (1, 2)                     # a chapter without concepts isn't a topic
    assert [x["completed"] for x in t["topics"]] == [True, False]
    assert analytics.topic_completion(sections, {"model": {"mastery": 95}})["completed"] == 0   # unpractised = not learnt


def test_accuracy_by_difficulty_and_trend():
    latest = [{"difficulty": "easy", "correct": 1}, {"difficulty": "easy", "correct": 1},
              {"difficulty": "hard", "correct": 0}, {"difficulty": "hard", "correct": 1}]
    assert analytics.accuracy_by(latest, "difficulty", ["easy", "medium", "hard"]) == [
        {"difficulty": "easy", "answered": 2, "accuracy": 100}, {"difficulty": "hard", "answered": 2, "accuracy": 50}]
    answers = [{"created_at": NOW, "correct": 1}, {"created_at": NOW, "correct": 0}, {"created_at": NOW - 14 * DAY, "correct": 1}]
    weeks = analytics.weekly_accuracy(answers, weeks=4, now=NOW)
    assert len(weeks) == 4 and weeks[-1]["accuracy"] == 50 and weeks[-3]["accuracy"] == 100 and weeks[0]["accuracy"] is None


def test_retention_and_revision_frequency():
    log = [{"card_id": 1, "grade": 4, "interval_before": 6, "reviewed_at": NOW},
           {"card_id": 1, "grade": 1, "interval_before": 15, "reviewed_at": NOW - DAY},
           {"card_id": 2, "grade": 4, "interval_before": 0, "reviewed_at": NOW - DAY},      # a learning step: not retention
           {"card_id": 3, "grade": 5, "interval_before": 3, "reviewed_at": NOW - 40 * DAY}]  # outside the window
    week = analytics.weekly_retention(log, weeks=1, now=NOW)[-1]
    assert week["reviews"] in (1, 2)                                   # the day before may fall in last week
    r = analytics.revision_frequency(log, analytics.last_days(30, NOW))
    assert r == {"reviews": 3, "review_days": 2, "window_days": 30, "per_review_day": 1.5, "cards_reviewed": 2,
                 "reviews_per_card": 1.5}


def test_weak_concepts_and_what_to_revise():
    concepts = [{"term": "Loss", "lesson": "ML", "lesson_id": 1, "mastery": 30, "quiz": 50, "explain": 10, "cards": None},
                {"term": "Model", "lesson": "ML", "lesson_id": 1, "mastery": 55, "quiz": 55, "explain": None, "cards": None},
                {"term": "Data", "lesson": "ML", "lesson_id": 1, "mastery": 90, "quiz": 90, "explain": None, "cards": None}]
    weak = analytics.weak_concepts(concepts, {(1, "loss"): NOW - 3 * DAY}, NOW)
    assert [w["term"] for w in weak] == ["Loss", "Model"]
    assert weak[0]["weakest"] == "explanation" and weak[0]["days_since"] == 3 and weak[1]["days_since"] is None
    recs = analytics.recommendations(4, weak, [{"term": "Data", "lesson_id": 1, "days_since": 9}],
                                     [{"id": 2, "title": "Networks"}], [{"bloom": "analyze", "answered": 5, "accuracy": 40}])
    assert [r["kind"] for r in recs] == ["review", "weak", "weak", "stale", "level", "start"]
    assert "4 due flashcards" in recs[0]["text"] and "explaining it back" in recs[1]["text"]
    assert recs[1]["href"] == "#/lesson/1/adaptive" and recs[-1]["href"] == "#/lesson/2/quiz"
    assert analytics.recommendations(0, [], [], [], []) == []


def test_learning_time_by_day():
    days = analytics.last_days(3, NOW)
    rows = [{"day": days[2], "seconds": 90}, {"day": days[2], "seconds": 30}, {"day": "1999-01-01", "seconds": 600}]
    assert analytics.learning_time(rows, days) == [{"day": days[0], "minutes": 0.0}, {"day": days[1], "minutes": 0.0},
                                                   {"day": days[2], "minutes": 2.0}]


def test_dashboard_end_to_end(new_user, monkeypatch):
    client = new_user("dash")
    empty = client.get("/api/dashboard").json()
    assert empty["tiles"]["lectures"] == 0 and empty["tiles"]["quiz_accuracy"] is None and empty["recommended"] == []

    lesson = ready_sample(client)
    lid = lesson["id"]
    fresh = client.get("/api/dashboard").json()
    assert fresh["tiles"]["reviews_due"] == lesson["flashcard_count"]
    assert [r["kind"] for r in fresh["recommended"]] == ["review", "start"]     # nothing practised yet

    # Study time: the first beat counts, a second straight after credits only the time that passed
    assert client.post("/api/study-time", json={"lesson_id": lid, "seconds": 30}).json()["credited"] == 30
    assert client.post("/api/study-time", json={"lesson_id": lid, "seconds": 30}).json()["credited"] < 5
    assert client.post("/api/study-time", json={"seconds": 500}).status_code == 422
    assert client.post("/api/study-time", json={"lesson_id": 99999, "seconds": 30}).status_code == 404

    questions = [q for q in lesson["quiz"] if q["options"]][:4]
    for i, q in enumerate(questions):                                  # two right, two wrong
        r = client.post(f"/api/quiz/{q['id']}/attempt", json={"chosen": 0}).json()
        if (i < 2) != r["correct"]:
            client.post(f"/api/quiz/{q['id']}/attempt", json={"chosen": r["answer_index"] if i < 2 else (r["answer_index"] + 1) % len(q["options"])})
    card = client.get(f"/api/lessons/{lid}/cards").json()["due"][0]
    client.post(f"/api/cards/{card['id']}/review", json={"grade": "good"})

    d = client.get("/api/dashboard").json()
    t = d["tiles"]
    assert t["lectures"] == 1 and t["study_hours"] == 0.0 and t["topics_total"] > 0   # 30 s rounds to 0.0 h and t["topics_completed"] == 0
    assert t["quiz_answers"] >= 4 and 0 < t["quiz_accuracy"] < 100
    assert t["reviews_due"] == lesson["flashcard_count"] - 1
    assert d["recent_lectures"][0]["id"] == lid and d["recent_lectures"][0]["last_active"]
    assert d["recent_quizzes"][0]["title"] == lesson["title"] and d["recent_quizzes"][0]["answered"] == t["quiz_answers"]
    assert len(d["upcoming_reviews"]["forecast"]) == 7 and sum(f["count"] for f in d["upcoming_reviews"]["forecast"]) >= 1
    assert d["learning_progress"][0]["mastery"] is not None
    assert d["weak_concepts"] and all(w["mastery"] < 60 for w in d["weak_concepts"])
    assert d["recommended"][0]["kind"] == "review" and any(r["kind"] == "weak" for r in d["recommended"])
    a = d["analytics"]
    assert sum(x["minutes"] for x in a["learning_time"]) > 0 and len(a["learning_time"]) == 30
    assert sum(x["answered"] for x in a["difficulty"]) == len(questions)          # latest answer per question
    assert a["revision"]["reviews"] == 1 and a["retention"]["states"]["young"] == 1
    assert sum(x["answered"] for x in a["cognitive"]) == len(questions)
    assert a["consistency"]["active_days"] == 1 and a["consistency"]["streak"] == 1

    client.delete(f"/api/lessons/{lid}")                                # deleting a lesson removes its study data
    gone = client.get("/api/dashboard").json()
    assert gone["tiles"]["lectures"] == 0 and gone["analytics"]["revision"]["reviews"] == 0
