"""Learning analytics for the personal dashboard (brief §11).

    learning time · topic completion · quiz accuracy · question difficulty · flashcard retention ·
    weak concepts · revision frequency · cognitive-level performance · learning consistency

Pure functions over rows the learning service reads, so each number can be tested on its own.

Definitions (they are what the dashboard's numbers mean):
    study time          time a lesson or the review page was open, visible and in use (input in the
                        last two minutes, or media playing), reported by the browser every 30 s and
                        capped by the server to the time that actually passed
    topic completed     a chapter whose key concepts are all at 80% mastery or more
    quiz accuracy       share of answers that were right (every answer; the trend uses the same)
    by difficulty/level the learner's latest answer to each question, so a corrected mistake counts
                        as learnt
    retention           remembered share of scheduled flashcard reviews (see srs.py)
    weak concept        mastery under 60%
    consistency         days with any study in the last 30; streak = consecutive days up to today
"""
import time
from datetime import date

DAY = 86400.0
COMPLETE = 80       # mastery at which a concept counts as learnt
WEAK = 60           # below this a concept is weak


def day_of(t: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(t))


def last_days(n: int, now: float | None = None) -> list[str]:
    now = now or time.time()
    return [day_of(now - i * DAY) for i in range(n - 1, -1, -1)]


def week_of(t: float) -> str:
    """ISO week, e.g. 2026-W40."""
    year, week, _ = date.fromtimestamp(t).isocalendar()
    return f"{year}-W{week:02d}"


def learning_time(rows: list[dict], days: list[str]) -> list[dict]:
    """rows: study_time rows {day, seconds}. Minutes per day."""
    per = {d: 0.0 for d in days}
    for r in rows:
        if r["day"] in per:
            per[r["day"]] += r["seconds"]
    return [{"day": d, "minutes": round(per[d] / 60, 1)} for d in days]


def consistency(active: set[str], days: list[str]) -> dict:
    """active: days with any study. days: the window, oldest first, ending today."""
    flags = [d in active for d in days]
    streak = 0
    for f in reversed(flags):
        if not f:
            break
        streak += 1
    longest = run = 0
    for f in flags:
        run = run + 1 if f else 0
        longest = max(longest, run)
    n = sum(flags)
    return {"active_days": n, "window_days": len(days), "streak": streak, "longest_streak": longest,
            "score": round(100 * n / len(days)) if days else 0, "days": [{"day": d, "active": f} for d, f in zip(days, flags)]}


def topic_completion(sections: list[dict], mastery: dict[str, dict]) -> dict:
    """Chapters whose key concepts are all learnt. mastery: concept_mastery() for the lesson."""
    total = done = 0
    topics = []
    for s in sections:
        terms = [t.lower() for t in s.get("concepts") or []]
        if not terms:
            continue
        values = [(mastery.get(t) or {}).get("mastery") for t in terms]
        complete = all(v is not None and v >= COMPLETE for v in values)
        total += 1
        done += complete
        topics.append({"title": s.get("title", ""), "completed": complete,
                       "learnt": sum(1 for v in values if v is not None and v >= COMPLETE), "concepts": len(terms)})
    return {"completed": done, "total": total, "topics": topics}


def accuracy_by(rows: list[dict], key: str, order: list[str]) -> list[dict]:
    """rows: latest answer per question {key, correct}. Accuracy per value of key, in the given order."""
    groups: dict[str, list[int]] = {}
    for r in rows:
        groups.setdefault(r[key], []).append(r["correct"])
    return [{key: k, "answered": len(groups[k]), "accuracy": round(100 * sum(groups[k]) / len(groups[k]))}
            for k in order if k in groups]


def weekly_accuracy(rows: list[dict], weeks: int = 8, now: float | None = None) -> list[dict]:
    """rows: every answer {created_at, correct}. The last few weeks, oldest first."""
    now = now or time.time()
    labels = []
    for i in range(weeks - 1, -1, -1):
        w = week_of(now - i * 7 * DAY)
        if w not in labels:
            labels.append(w)
    groups: dict[str, list[int]] = {w: [] for w in labels}
    for r in rows:
        w = week_of(r["created_at"])
        if w in groups:
            groups[w].append(r["correct"])
    return [{"week": w, "answered": len(v), "accuracy": round(100 * sum(v) / len(v)) if v else None} for w, v in groups.items()]


def weekly_retention(log: list[dict], weeks: int = 8, now: float | None = None) -> list[dict]:
    """Remembered share of scheduled reviews per week (review_log rows)."""
    now = now or time.time()
    labels = []
    for i in range(weeks - 1, -1, -1):
        w = week_of(now - i * 7 * DAY)
        if w not in labels:
            labels.append(w)
    groups: dict[str, list[bool]] = {w: [] for w in labels}
    for e in log:
        w = week_of(e["reviewed_at"])
        if w in groups and (e.get("interval_before") or 0) >= 1:
            groups[w].append(e["grade"] >= 3)
    return [{"week": w, "reviews": len(v), "retention": round(100 * sum(v) / len(v)) if v else None} for w, v in groups.items()]


def revision_frequency(log: list[dict], days: list[str]) -> dict:
    """How often the learner revises: flashcard reviews over the window."""
    window = set(days)
    recent = [e for e in log if day_of(e["reviewed_at"]) in window]
    review_days = {day_of(e["reviewed_at"]) for e in recent}
    cards = {e["card_id"] for e in recent if "card_id" in e}
    return {"reviews": len(recent), "review_days": len(review_days), "window_days": len(days),
            "per_review_day": round(len(recent) / len(review_days), 1) if review_days else 0,
            "cards_reviewed": len(cards), "reviews_per_card": round(len(recent) / len(cards), 1) if cards else 0}


def weak_concepts(concepts: list[dict], last_practised: dict[tuple[int, str], float], now: float | None = None,
                  limit: int = 8) -> list[dict]:
    """concepts: [{term, lesson, lesson_id, mastery, quiz, explain, cards}] with mastery set."""
    now = now or time.time()
    out = []
    for c in sorted((c for c in concepts if c["mastery"] is not None and c["mastery"] < WEAK), key=lambda c: c["mastery"]):
        parts = {"quiz": c.get("quiz"), "explanation": c.get("explain"), "flashcards": c.get("cards")}
        worst = min((k for k, v in parts.items() if v is not None), key=lambda k: parts[k], default=None)
        seen = last_practised.get((c["lesson_id"], c["term"].lower()))
        out.append({**c, "weakest": worst, "days_since": int((now - seen) // DAY) if seen else None})
    return out[:limit]


def recommendations(due: int, weak: list[dict], stale: list[dict], untouched: list[dict], levels: list[dict],
                    limit: int = 6) -> list[dict]:
    """What to revise next, most useful first. Each item: {kind, text, href}."""
    out = []
    if due:
        out.append({"kind": "review", "text": f"Review {due} due flashcard{'s' if due != 1 else ''} before they slip",
                    "href": "#/review"})
    for c in weak[:3]:
        how = {"quiz": "its questions", "explanation": "explaining it back", "flashcards": "its flashcards"}.get(c["weakest"], "practice")
        out.append({"kind": "weak", "text": f"Revise “{c['term']}” ({c['mastery']}%): weakest in {how}",
                    "href": f"#/lesson/{c['lesson_id']}/adaptive"})
    for c in stale[:2]:
        out.append({"kind": "stale", "text": f"Refresh “{c['term']}”: last practised {c['days_since']} days ago",
                    "href": f"#/lesson/{c['lesson_id']}/adaptive"})
    weakest_level = min((lv for lv in levels if lv["answered"] >= 3 and lv["accuracy"] < WEAK),
                        key=lambda lv: lv["accuracy"], default=None)
    if weakest_level:
        out.append({"kind": "level", "text": f"Practise {weakest_level['bloom']}-level questions "
                    f"({weakest_level['accuracy']}% so far): Adaptive practice climbs to them", "href": None})
    for lesson in untouched[:2]:
        out.append({"kind": "start", "text": f"Start practising “{lesson['title']}”", "href": f"#/lesson/{lesson['id']}/quiz"})
    return out[:limit]
