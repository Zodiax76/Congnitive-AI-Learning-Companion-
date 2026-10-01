"""Learning science: SM-2 spaced repetition and per-concept mastery."""
from platform_core import db

DAY = 86400.0
GRADES = {"again": 0, "hard": 3, "good": 4, "easy": 5}


def sm2(ease: float, interval_days: float, reps: int, grade: int) -> tuple[float, float, int]:
    """Classic SM-2. grade 0-5; below 3 means the card was forgotten."""
    if grade < 3:
        reps, interval_days = 0, 10 / 1440  # see it again in ~10 minutes
    else:
        reps += 1
        interval_days = 1 if reps == 1 else 6 if reps == 2 else interval_days * ease
        if grade == 3:
            interval_days *= 0.8
        elif grade == 5:
            interval_days *= 1.3
    ease = max(1.3, ease + 0.1 - (5 - grade) * (0.08 + (5 - grade) * 0.02))
    return ease, interval_days, reps


# Weights of each kind of evidence in a concept's mastery score.
WEIGHTS = {"quiz": 0.4, "explain": 0.4, "cards": 0.2}


def concept_mastery(conn, user_id: int, lesson_id: int) -> dict[str, dict]:
    """{concept_lower: {"term", "mastery" (0-100 or None), "quiz", "explain", "cards"}} for one lesson."""
    analysis = db.loads(db.one(conn, "SELECT analysis FROM lessons WHERE id=?", lesson_id)["analysis"], {})
    out = {c["term"].lower(): {"term": c["term"], "quiz": None, "explain": None, "cards": None}
           for c in analysis.get("concepts", [])}

    def slot(concept):
        return out.setdefault(concept.lower(), {"term": concept, "quiz": None, "explain": None, "cards": None})

    # Latest attempt per question counts; earlier mistakes that were corrected don't drag mastery down.
    rows = db.all_(conn, """
        SELECT q.concept, a.correct FROM quiz_attempts a JOIN quiz_questions q ON q.id = a.question_id
        WHERE a.user_id=? AND q.lesson_id=? AND a.id IN (
            SELECT MAX(id) FROM quiz_attempts WHERE user_id=? GROUP BY question_id)""",
                   user_id, lesson_id, user_id)
    by_concept: dict[str, list[int]] = {}
    for r in rows:
        by_concept.setdefault(r["concept"], []).append(r["correct"])
    for concept, results in by_concept.items():
        slot(concept)["quiz"] = 100 * sum(results) / len(results)

    for r in db.all_(conn, """
        SELECT e.concept, e.score FROM explanations e WHERE e.user_id=? AND e.lesson_id=? AND e.id IN (
            SELECT MAX(id) FROM explanations WHERE user_id=? AND lesson_id=? GROUP BY concept)""",
                     user_id, lesson_id, user_id, lesson_id):
        slot(r["concept"])["explain"] = r["score"]

    for r in db.all_(conn, """
        SELECT f.concept, AVG(cr.last_grade) AS g FROM card_reviews cr JOIN flashcards f ON f.id = cr.card_id
        WHERE cr.user_id=? AND f.lesson_id=? GROUP BY f.concept""", user_id, lesson_id):
        slot(r["concept"])["cards"] = 100 * r["g"] / 5

    for entry in out.values():
        parts = [(WEIGHTS[k], entry[k]) for k in WEIGHTS if entry[k] is not None]
        total = sum(w for w, _ in parts)
        entry["mastery"] = round(sum(w * v for w, v in parts) / total) if parts else None
    return out


def lesson_mastery(concepts: dict[str, dict]) -> int | None:
    """Average over all concepts; unpractised concepts count as 0 once practice has started."""
    values = [c["mastery"] for c in concepts.values()]
    if not values or all(v is None for v in values):
        return None
    return round(sum(v or 0 for v in values) / len(values))
