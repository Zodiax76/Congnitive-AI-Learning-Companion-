r"""Build the fine-tuning dataset for the Companion's local model.

    .venv\Scripts\python -m tools.finetune.build_companion_dataset

Reads finetune/dataset/sources.jsonl (174 CC BY-SA passages) and
qa_authored.jsonl (questions written against them, with cited answers and
graded student responses), and writes companion_{train,valid,test}.jsonl:
one conversation per line, {"task": "chat" | "grade", "messages": [...]}.

THE PROMPTS ARE THE APP'S OWN, NOT COPIES

Each example's system and user messages are captured from the real
companion.ai.answer_question and grade_answer, by intercepting ai._complete
- the one function every model call passes through - so the model is trained
on exactly the text the app will send it, chat history included. A change to
CHAT_PROMPT or the grading prompt is picked up by rebuilding; nothing here can
drift from it.

WHAT THE CHAT EXAMPLES TEACH
- Answer from the numbered sources and cite them as [S1], [S2]: each question
  is placed among distractor passages, at random positions, so the model must
  find the right source rather than learn that it is always [S1].
- Say plainly when the material does not cover the question: each question
  also appears once with its answering passages removed, and the target
  declines in words the app's own decline detector (rag._DECLINED) recognises.
- Follow a conversation: some examples carry an earlier question and answer as
  history, the way the chat service sends it.

WHY THE TEST SET IS A FAIR TEST
Three subjects (Water cycle, Binary search, Inflation) are held out entirely
for testing, and one (Mitosis) for validation, so the test measures answering
from material on a subject never trained on. A few questions from the other
subjects are held out too. Every chat target is resolved with the app's own
rag.resolve before it is written; a target citing a source that is not there,
or not citing every passage it was written from, stops the build.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import random
import re
import sys

os.environ.setdefault("COMPANION_ENGINE", "ollama")   # so the model path, not the offline engine, is taken

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from companion import ai, rag                                       # noqa: E402

DATA = ROOT / "finetune" / "dataset"
TEST_ARTICLES = {"Water cycle", "Binary search", "Inflation"}
VALID_ARTICLES = {"Mitosis"}
CHAT_VARIANTS = {"train": 6, "valid": 2, "test": 2}   # covered variants per question, plus one not-covered
HISTORY_SHARE = 0.2
K = ai.RAG_K

DECLINES = [
    "The material doesn't cover {topic}. The passages I found are about {subjects}, so I can't answer this from "
    "your study material. Try asking with words the lecture uses, or about one of its key concepts.",
    "The material doesn't seem to cover {topic}: the sources here are about {subjects}. If it's in a lesson you "
    "haven't added yet, add it and ask again.",
    # Every decline must match rag._DECLINED, or the app does not treat it as a decline - "isn't covered"
    # failed that check on the first build, which is why the check is in the builder.
    "The material does not cover {topic}: nothing in the sources is about it. They cover {subjects} instead.",
]


def load():
    sources = {r["id"]: r for r in map(json.loads, (DATA / "sources.jsonl").read_text(encoding="utf-8").splitlines()) if r}
    qa = [json.loads(l) for l in (DATA / "qa_authored.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    return sources, qa


def split_of(q: dict, sources: dict) -> str:
    articles = {sources[p]["article"] for p in q["passages"]}
    if articles & TEST_ARTICLES:
        return "test"
    if articles & VALID_ARTICLES:
        return "valid"
    h = int(hashlib.sha256(q["id"].encode()).hexdigest(), 16) % 100
    return "test" if h < 6 else "valid" if h < 10 else "train"


def page_of(pid: str) -> int:
    return int(pid.rsplit("-", 1)[1])


def hit(p: dict) -> dict:
    """A passage shaped like a retrieval hit from the app's own pipeline."""
    page = page_of(p["id"])
    return {"text": p["text"], "title": p["article"], "loc": f"[p. {page}]", "end_loc": f"[p. {page}]",
            "page_number": page, "topic": p["section"], "chunk_id": p["id"], "score": 1.0, "bm25": 1.0}


def capture(call):
    """Run one app call with ai._complete intercepted; return what it would have sent the model."""
    seen: dict = {}

    def fake(engine, system, user, *, schema=None, max_tokens=4096, history=None, **kw):   # task= since phase 17
        seen.update(system=system, user=user, history=list(history or []), schema=schema)
        return {} if schema else "(captured)"

    real = ai._complete
    ai._complete = fake
    try:
        call()
    finally:
        ai._complete = real
    if "system" not in seen:
        raise RuntimeError("the app made no model call - is COMPANION_ENGINE ollama?")
    return seen


def cite(answer: str, numbers: dict[str, int]) -> str:
    return re.sub(r"\[P:([a-z0-9-]+)\]", lambda m: f"[S{numbers[m.group(1)]}]", answer)


def located(answer: str) -> str:
    """An earlier reply as the chat history stores it: citations already resolved to locators."""
    return re.sub(r"\[P:([a-z0-9-]+)\]", lambda m: f"[p. {page_of(m.group(1))}]", answer)


# Which subjects a split's distractor passages may come from. A held-out subject must not appear in
# training even as a distractor - the first build put a Mitosis passage (validation) into a training context.
def allowed(split: str, article: str) -> bool:
    if split == "train":
        return article not in TEST_ARTICLES | VALID_ARTICLES
    if split == "valid":
        return article not in TEST_ARTICLES
    return True


def chat_example(q, sources, rng, covered: bool, split: str, history_q=None) -> dict:
    gold = [sources[p] for p in q["passages"]]
    gold_articles = {p["article"] for p in gold}
    others = [p for p in sources.values() if p["article"] not in gold_articles and allowed(split, p["article"])]
    same = [p for p in sources.values() if p["article"] in gold_articles and p["id"] not in q["passages"]]
    if covered:
        pool = rng.sample(same, min(len(same), rng.randint(0, 2))) + rng.sample(others, K)
        distractors = pool[:K - len(gold)]
        ranked = gold + distractors
        rng.shuffle(ranked)
    else:
        ranked = rng.sample(others, rng.randint(3, K))
    hits = [hit(p) for p in ranked]
    numbers = {p["id"]: i + 1 for i, p in enumerate(ranked)}

    history = []
    if history_q is not None:
        history = [{"role": "user", "content": history_q["question"]},
                   {"role": "assistant", "content": located(history_q["answer"])}]

    seen = capture(lambda: ai.answer_question(q["question"], [], history, retrieve=lambda question, k, lexical_query=None: hits))

    if covered:
        target = cite(q["answer"], numbers)
        _, numbered = rag.build_context(hits)
        _, used, invalid = rag.resolve(target, numbered)
        cited_ids = {s["chunk_id"] for s in used}
        assert invalid == 0 and cited_ids == set(q["passages"]), (q["id"], target, cited_ids)
    else:
        subjects = sorted({p["article"] for p in ranked})
        joined = ", ".join(subjects[:-1]) + (" and " if len(subjects) > 1 else "") + subjects[-1]
        target = rng.choice(DECLINES).format(topic=q["topic"], subjects=joined)
        assert rag._DECLINED.search(target), target
        assert not rag.CITE.search(target), target

    messages = [{"role": "system", "content": seen["system"]}, *seen["history"],
                {"role": "user", "content": seen["user"]}, {"role": "assistant", "content": target}]
    return {"task": "chat", "covered": covered, "question_id": q["id"], "messages": messages}


def grade_example(q, g) -> dict:
    seen = capture(lambda: ai.grade_answer(q["question"], q["model_answer"], g["response"]))
    target = {"score": g["score"], "strengths": g["strengths"], "gaps": g["gaps"],
              "feedback": g["feedback"], "model_answer": q["model_answer"]}
    assert set(target) == set(ai.EXPLANATION_SCHEMA["properties"]), target
    return {"task": "grade", "question_id": q["id"], "messages": [
        {"role": "system", "content": seen["system"]}, {"role": "user", "content": seen["user"]},
        {"role": "assistant", "content": json.dumps(target, ensure_ascii=False)}]}


def build(seed: int = 7) -> dict[str, list[dict]]:
    sources, qa = load()
    rng = random.Random(seed)
    by_split: dict[str, list[dict]] = {"train": [], "valid": [], "test": []}
    for q in qa:
        by_split[split_of(q, sources)].append(q)
    out: dict[str, list[dict]] = {s: [] for s in by_split}
    for split, questions in by_split.items():
        same_article = {}
        for q in questions:
            same_article.setdefault(sources[q["passages"][0]]["article"], []).append(q)
        for q in questions:
            for _ in range(CHAT_VARIANTS[split]):
                peers = [x for x in same_article[sources[q["passages"][0]]["article"]] if x["id"] != q["id"]]
                prior = rng.choice(peers) if peers and rng.random() < HISTORY_SHARE else None
                out[split].append(chat_example(q, sources, rng, covered=True, split=split, history_q=prior))
            out[split].append(chat_example(q, sources, rng, covered=False, split=split))
            for g in q["grades"]:
                out[split].append(grade_example(q, g))
        rng.shuffle(out[split])
    return out


def main() -> int:
    splits = build()
    for name, rows in splits.items():
        path = DATA / f"companion_{name}.jsonl"
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        chat = sum(r["task"] == "chat" for r in rows)
        declined = sum(r["task"] == "chat" and not r["covered"] for r in rows)
        print(f"{path.name:24s} {len(rows):5d}  chat {chat} (of which not covered {declined})  "
              f"grade {len(rows) - chat}  questions {len({r['question_id'] for r in rows})}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
