r"""Dataset v2 for the Companion's model: v1 (explain chat and grading) plus Socratic tutoring and chat quizzes.

    .venv\Scripts\python -m tools.finetune.build_companion_dataset_v2

Phase 17's Hook API routes a chat message by intent. v1 trained the "explain" call and grading. v2 adds the
other two calls the pipeline makes, captured the same way: through the real companion.ai.answer_question, with
ai._complete intercepted.
- **socratic**: mode="socratic", so the system message is SOCRATIC_PROMPT plus the sources. The target is a
  hand-written turn (socratic_authored.jsonl): at most three sentences, the idea cited, ONE guiding question,
  the answer withheld. When the passages are removed, the target says the material doesn't cover it, in words
  rag._DECLINED recognises.
- **quiz**: mode="quiz", so the system message is CHAT_QUIZ_PROMPT plus the sources, with CHAT_QUIZ_SCHEMA. The target is
  a hand-written set of three questions (quiz_authored.jsonl). It must pass the app's own practice.repair_questions
  with nothing dropped or corrected, and every explanation must cite one of its passages.

The splits are v1's: Water cycle, Binary search and Inflation are tested and Mitosis validated, and those
subjects never reach training, not even as a distractor. Passages are read through load(), which applies REDACTIONS.
Writes companion2_{train,valid,test}.jsonl and leaves v1's files untouched.
"""
from __future__ import annotations

import json
import random
import re

from companion import ai, practice, rag
from tools.finetune import build_companion_dataset as v1

DATA = v1.DATA
SOCRATIC_VARIANTS = {"train": 2, "valid": 1, "test": 1}
QUIZ_VARIANTS = {"train": 2, "valid": 1, "test": 1}
QUIZ_KEYS = list(ai.CHAT_QUIZ_SCHEMA["properties"]["quiz"]["items"]["properties"])
# Text removed from a passage before v2 uses it. sources.jsonl stays exactly as captured from Wikipedia (so v1 still
# rebuilds byte-identical); this is vandalism in the captured revision, not a fact (finetune/dataset/SOURCES.md).
REDACTIONS = {"working-memory-3": " It was renamed the awareness buffer in 2026."}


def load():
    """v1.load() with REDACTIONS applied, so neither v1's part of v2 nor the new tasks see the removed text."""
    sources, qa = V1_LOAD()
    for pid, text in REDACTIONS.items():
        assert sources[pid]["text"].count(text) == 1, f"{pid}: the text to remove isn't there once"
        sources[pid] = {**sources[pid], "text": sources[pid]["text"].replace(text, "")}
    return sources, qa


V1_LOAD = v1.load


def load_jsonl(name: str) -> list[dict]:
    path = DATA / name
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()] if path.exists() else []


def article_split(article: str) -> str:
    return "test" if article in v1.TEST_ARTICLES else "valid" if article in v1.VALID_ARTICLES else "train"


def ranked_hits(gold: list[dict], sources: dict, rng: random.Random, split: str, k: int, covered: bool):
    """Gold passages among distractors (or distractors only), shuffled, as the app's retrieval would hand them over."""
    gold_articles = {p["article"] for p in gold}
    others = [p for p in sources.values() if p["article"] not in gold_articles and v1.allowed(split, p["article"])]
    if covered:
        same = [p for p in sources.values() if p["article"] in gold_articles and p["id"] not in {g["id"] for g in gold}]
        pool = rng.sample(same, min(len(same), rng.randint(0, 2))) + rng.sample(others, k)
        ranked = gold + pool[:max(0, k - len(gold))]
        rng.shuffle(ranked)
    else:
        ranked = rng.sample(others, rng.randint(3, k))
    return ranked, [v1.hit(p) for p in ranked], {p["id"]: i + 1 for i, p in enumerate(ranked)}


def socratic_example(item: dict, q: dict, sources: dict, rng: random.Random, covered: bool, split: str) -> dict:
    gold = [sources[p] for p in q["passages"]]
    ranked, hits, numbers = ranked_hits(gold, sources, rng, split, v1.K, covered)
    seen = v1.capture(lambda: ai.answer_question(item["learner"], [], [], mode="socratic",
                                                 retrieve=lambda question, k, lexical_query=None: hits))
    if covered:
        target = v1.cite(item["tutor"], numbers)
        _, numbered = rag.build_context(hits)
        _, used, invalid = rag.resolve(target, numbered)
        assert invalid == 0 and {s["chunk_id"] for s in used} <= set(q["passages"]), (item["id"], target)
    else:
        subjects = sorted({p["article"] for p in ranked})
        joined = ", ".join(subjects[:-1]) + (" and " if len(subjects) > 1 else "") + subjects[-1]
        target = rng.choice(v1.DECLINES).format(topic=q["topic"], subjects=joined)
        assert rag._DECLINED.search(target), target
    assert seen["system"].startswith(ai.SOCRATIC_PROMPT), "not the Socratic prompt"
    # reveal: the words that would give the answer away; score_companion checks a reply withholds them.
    return {"task": "socratic", "covered": covered, "question_id": q["id"], "reveal": item["reveal"], "messages": [
        {"role": "system", "content": seen["system"]}, *seen["history"],
        {"role": "user", "content": seen["user"]}, {"role": "assistant", "content": target}]}


def quiz_example(item: dict, sources: dict, rng: random.Random, split: str) -> dict:
    gold = [sources[p] for p in item["passages"]]
    ranked, hits, numbers = ranked_hits(gold, sources, rng, split, rng.randint(len(gold) + 1, v1.K), True)
    seen = v1.capture(lambda: ai.answer_question(item["request"], [], [], mode="quiz",
                                                 retrieve=lambda question, k, lexical_query=None: hits))
    assert seen["system"].startswith(ai.CHAT_QUIZ_PROMPT) and seen["schema"] == ai.CHAT_QUIZ_SCHEMA, "not the quiz call"
    quiz = [{k: (v1.cite(q[k], numbers) if k == "explanation" else q[k]) for k in QUIZ_KEYS} for q in item["quiz"]]
    for q in quiz:
        m = re.search(r"\[S(\d+)\]\.?$", q["explanation"].strip())
        assert m and ranked[int(m.group(1)) - 1]["id"] in item["passages"], (item["id"], q["explanation"])
    # The app's repair_quiz_schema hook, on the target as the model would write it: nothing dropped or corrected.
    repairs = {"questions_dropped": 0, "answers_corrected": 0}
    _, numbered = rag.build_context(hits)
    kept = practice.repair_questions([dict(q) for q in quiz], "\n".join(h["text"] for h in hits), lambda t: t, repairs)
    assert len(kept) == 3 and not repairs["answers_corrected"], (item["id"], repairs)
    return {"task": "quiz", "covered": True, "question_id": item["id"], "messages": [
        {"role": "system", "content": seen["system"]}, {"role": "user", "content": seen["user"]},
        {"role": "assistant", "content": json.dumps({"quiz": quiz}, ensure_ascii=False)}]}


def build(seed: int = 7) -> dict[str, list[dict]]:
    v1.load = load                             # v1.build reads its passages through v1.load
    try:
        out = v1.build(seed)                   # v1's examples (its own random stream), on the redacted passages
    finally:
        v1.load = V1_LOAD
    sources, qa = load()
    qa_by_id = {q["id"]: q for q in qa}
    rng = random.Random(seed + 1)
    for item in load_jsonl("socratic_authored.jsonl"):
        q = qa_by_id[item["question_id"]]
        split = v1.split_of(q, sources)
        for _ in range(SOCRATIC_VARIANTS[split]):
            out[split].append(socratic_example(item, q, sources, rng, True, split))
        if split != "train" or rng.random() < 0.35:
            out[split].append(socratic_example(item, q, sources, rng, False, split))
    for item in load_jsonl("quiz_authored.jsonl"):
        split = article_split(sources[item["passages"][0]]["article"])
        for _ in range(QUIZ_VARIANTS[split]):
            out[split].append(quiz_example(item, sources, rng, split))
    for rows in out.values():
        rng.shuffle(rows)
    return out


def main() -> int:
    for name, rows in build().items():
        path = DATA / f"companion2_{name}.jsonl"
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        counts = {t: sum(r["task"] == t for r in rows) for t in ("chat", "grade", "socratic", "quiz")}
        print(f"{path.name:26s} {len(rows):5d}  {counts}  not covered "
              f"{sum(not r['covered'] for r in rows if r['task'] in ('chat', 'socratic'))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
