"""Adaptive practice: climb Bloom's taxonomy one concept at a time.

    ladder(questions, attempts) -> {concept: {level: state}}
    next_question(questions, attempts, concepts, last_question_id) -> (question, reason) | (None, reason)

For every concept the learner works up the levels remember → understand → apply → analyze →
evaluate → create. A level is *mastered* when the latest two attempts at it (on any of that
concept's questions at that level) were both correct. A concept's *current level* is the lowest
level, among those with questions, that isn't mastered yet.

Choosing the next question:
1. concept: the one most in need, i.e. lowest progress up its ladder, weighted by importance, and
   never the concept of the question just answered when another is available;
2. level: that concept's current level;
3. question: one never tried, else one answered wrongly, else the one tried longest ago, and never
   the question just answered.
Each choice comes with a reason the learner can read ("You've mastered recalling overfitting;
now apply it").
"""
from .bloom import LEVELS, RANK

VERB = {"remember": "recall", "understand": "explain", "apply": "apply", "analyze": "analyse",
        "evaluate": "judge", "create": "create with"}
DOING = {"remember": "recalling", "understand": "explaining", "apply": "applying", "analyze": "analysing",
         "evaluate": "judging", "create": "creating with"}


def _state(attempts: list[dict]) -> str:
    if not attempts:
        return "new"
    latest = sorted(attempts, key=lambda a: a["created_at"])[-2:]
    if len(latest) == 2 and all(a["correct"] for a in latest):
        return "mastered"
    return "learning"


def ladder(questions: list[dict], attempts: list[dict]) -> dict[str, dict[str, dict]]:
    """{concept: {level: {"state": new | learning | mastered | none, "questions", "attempts", "correct"}}}."""
    by_q = {q["id"]: q for q in questions}
    out: dict[str, dict[str, dict]] = {}
    for q in questions:
        out.setdefault(q["concept"], {lvl: {"state": "none", "questions": 0, "attempts": 0, "correct": 0} for lvl in LEVELS})
        out[q["concept"]][q["bloom"]]["questions"] += 1
    grouped: dict[tuple, list] = {}
    for a in attempts:
        q = by_q.get(a["question_id"])
        if q:
            grouped.setdefault((q["concept"], q["bloom"]), []).append(a)
    for concept, levels in out.items():
        for lvl, cell in levels.items():
            if not cell["questions"]:
                continue
            tries = grouped.get((concept, lvl), [])
            cell.update(state=_state(tries), attempts=len(tries), correct=sum(1 for a in tries if a["correct"]))
    return out


def current_level(levels: dict[str, dict]) -> str | None:
    for lvl in LEVELS:
        if levels[lvl]["questions"] and levels[lvl]["state"] != "mastered":
            return lvl
    return None


def progress(levels: dict[str, dict]) -> float:
    """Share of this concept's levels (those with questions) that are mastered."""
    available = [c for c in levels.values() if c["questions"]]
    return sum(1 for c in available if c["state"] == "mastered") / len(available) if available else 1.0


def next_question(questions: list[dict], attempts: list[dict], importance: dict[str, int] | None = None,
                  last_question_id: int | None = None) -> tuple[dict | None, str]:
    if not questions:
        return None, "This lesson has no quiz questions yet."
    importance = importance or {}
    lad = ladder(questions, attempts)
    by_q = {q["id"]: q for q in questions}
    last = by_q.get(last_question_id)
    open_concepts = [c for c, levels in lad.items() if current_level(levels)]
    if not open_concepts:
        return None, "You've mastered every level this lesson's questions reach. Review your flashcards or try explaining a concept back."

    def need(concept: str) -> tuple:
        levels = lad[concept]
        weight = 1 + (importance.get(concept.lower(), 3) - 3) * 0.15
        just_done = 1 if last and last["concept"] == concept and len(open_concepts) > 1 else 0
        return (just_done, -(1 - progress(levels)) * weight, RANK[current_level(levels)], concept)

    concept = min(open_concepts, key=need)
    level = current_level(lad[concept])
    tried = {}
    for a in attempts:
        tried.setdefault(a["question_id"], []).append(a)
    pool = [q for q in questions if q["concept"] == concept and q["bloom"] == level]
    if len(pool) > 1 and last:
        pool = [q for q in pool if q["id"] != last["id"]] or pool

    def freshness(q):
        history = sorted(tried.get(q["id"], []), key=lambda a: a["created_at"])
        if not history:
            return (0, 0)
        return (1 if not history[-1]["correct"] else 2, history[-1]["created_at"])

    question = min(pool, key=freshness)
    mastered_below = [lvl for lvl in LEVELS[:RANK[level]] if lad[concept][lvl]["state"] == "mastered"]
    if mastered_below:
        reason = f"You've mastered {DOING[mastered_below[-1]]} {concept}; now {VERB[level]} it."
    elif lad[concept][level]["state"] == "learning":
        reason = f"Keep working on {concept}: two correct answers in a row at the {level} level moves you up."
    else:
        reason = f"Next up: {concept}, starting at the {level} level."
    return question, reason
