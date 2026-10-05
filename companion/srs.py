"""Spaced repetition (brief §8): SM-2 scheduling, card states and retention statistics.

    Card → review → the learner's rating → ease factor → interval → next review date

Scheduling is SM-2 (learning.sm2) with two common refinements: a forgotten card comes back in 10
minutes rather than tomorrow, and "hard" / "easy" shorten / lengthen the interval by 0.8× / 1.3×.
Every review is logged (review_log), so retention can be measured honestly over time.

Card states, by the card's current interval (the convention Anki uses):
    new        never reviewed
    learning   reviewed, but not yet past its first steps (interval under one day)
    young      interval of 1–20 days
    mastered   interval of 21 days or more ("mature")

Retention:
    retention      share of *scheduled* reviews, i.e. of cards that were already past learning, that
                   were remembered (rated hard, good or easy). This is what spaced repetition aims to
                   keep high.
    success_rate   share of all reviews remembered, first-time learning steps included.
"""
import time

DAY = 86400.0
MATURE_DAYS = 21
REMEMBERED = 3          # SM-2: a grade of 3 or more means the card was recalled


def state(review: dict | None) -> str:
    if not review or not review.get("reviewed_at"):
        return "new"
    interval = review.get("interval_days") or 0
    if interval < 1:
        return "learning"
    return "mastered" if interval >= MATURE_DAYS else "young"


def stats(cards: list[dict], reviews: dict[int, dict], log: list[dict], now: float | None = None,
          window_days: int = 30) -> dict:
    """Dashboard numbers for a set of cards.

    cards: [{"id", ...}]; reviews: {card_id: card_reviews row}; log: review_log rows for these cards."""
    now = now or time.time()
    counts = {"new": 0, "learning": 0, "young": 0, "mastered": 0}
    due = 0
    for c in cards:
        r = reviews.get(c["id"])
        counts[state(r)] += 1
        if r is None or (r.get("due_at") or 0) <= now:
            due += 1
    recent = [entry for entry in log if entry["reviewed_at"] >= now - window_days * DAY]
    scheduled = [entry for entry in recent if (entry.get("interval_before") or 0) >= 1]
    remembered = lambda rows: sum(1 for e in rows if e["grade"] >= REMEMBERED)  # noqa: E731
    forecast = []
    for d in range(7):
        start, end = now + d * DAY, now + (d + 1) * DAY
        forecast.append(sum(1 for r in reviews.values() if r.get("due_at") and (start if d else 0) < r["due_at"] <= end))
    return {
        "cards": len(cards), "due": due, "due_reviews": due - counts["new"], **counts,
        "reviews": len(recent), "remembered": remembered(recent), "forgotten": len(recent) - remembered(recent),
        "success_rate": round(100 * remembered(recent) / len(recent)) if recent else None,
        "retention": round(100 * remembered(scheduled) / len(scheduled)) if scheduled else None,
        "scheduled_reviews": len(scheduled), "forecast": forecast, "window_days": window_days,
    }
