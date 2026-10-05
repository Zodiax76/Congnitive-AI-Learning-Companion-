"""Brief §7: Bloom's taxonomy classification and adaptive learning."""
import pytest

from companion import adaptive, bloom


# ---------------------------------------------------------------- classification

@pytest.mark.parametrize("question, level", [
    # The brief's own examples, one per level.
    ("What is OSPF?", "remember"),
    ("Explain why OSPF is considered a link-state protocol.", "understand"),
    ("Configure an OSPF network for the given topology.", "apply"),
    ("Identify why the following OSPF adjacency is failing.", "analyze"),
    ("Compare OSPF and RIP for this network design.", "evaluate"),
    ("Design a routing architecture for the given enterprise network.", "create"),
    # And the boundaries between them.
    ("Compare TCP and UDP.", "analyze"),
    ("What is the difference between bias and variance?", "analyze"),
    ("Which would be the better choice here, TCP or UDP?", "evaluate"),
    ("How would you design a cache for this system?", "create"),
    ("The plan is to split the data. What is a test set?", "remember"),
    ('Which term completes the definition? "A _____ is a function"', "remember"),
    ("In this situation from the material, which concept fills the gap?", "apply"),
])
def test_classifier(question, level):
    assert bloom.classify(question)["level"] == level


def test_reconcile_keeps_close_labels_and_corrects_far_ones():
    assert bloom.reconcile("understand", "What is overfitting?") == ("understand", False)        # one step: model stands
    assert bloom.reconcile("remember", "Design an experiment that detects overfitting.") == ("create", True)
    assert bloom.reconcile("nonsense", "Explain gradient descent.") == ("understand", True)


# ---------------------------------------------------------------- adaptive practice

def q(i, concept, level):
    return {"id": i, "concept": concept, "bloom": level}


def a(qid, correct, t):
    return {"question_id": qid, "correct": correct, "created_at": t}


QUESTIONS = [q(1, "overfitting", "remember"), q(2, "overfitting", "remember"), q(3, "overfitting", "apply"),
             q(4, "overfitting", "evaluate"), q(5, "bias", "remember"), q(6, "bias", "understand")]


def test_ladder_states():
    lad = adaptive.ladder(QUESTIONS, [a(1, True, 1), a(2, True, 2), a(3, False, 3), a(5, True, 4)])
    assert lad["overfitting"]["remember"]["state"] == "mastered"
    assert lad["overfitting"]["apply"]["state"] == "learning"
    assert lad["overfitting"]["evaluate"]["state"] == "new" and lad["overfitting"]["understand"]["state"] == "none"
    assert lad["bias"]["remember"]["state"] == "learning"              # one right answer is not yet two in a row
    assert adaptive.current_level(lad["overfitting"]) == "apply"


def test_starts_at_the_bottom_and_climbs():
    first, reason = adaptive.next_question(QUESTIONS, [], {"overfitting": 5, "bias": 3})
    assert first["bloom"] == "remember" and first["concept"] == "overfitting"   # the more important concept first
    assert "starting at the remember level" in reason
    attempts = [a(1, True, 1), a(2, True, 2)]
    nxt, reason = adaptive.next_question(QUESTIONS, attempts, {"overfitting": 5, "bias": 5}, last_question_id=2)
    assert nxt["concept"] == "bias"                                     # not the concept just practised
    attempts.append(a(5, True, 3))
    attempts.append(a(5, True, 4))
    nxt, reason = adaptive.next_question(QUESTIONS, attempts, {"overfitting": 5, "bias": 5}, last_question_id=5)
    assert nxt["id"] == 3 and reason == "You've mastered recalling overfitting; now apply it."


def test_wrong_answers_come_back_and_mastery_ends_the_session():
    qs = [q(1, "x", "remember"), q(2, "x", "remember")]
    nxt, _ = adaptive.next_question(qs, [a(1, False, 1), a(2, True, 2)], last_question_id=2)
    assert nxt["id"] == 1                                               # the one got wrong
    done, reason = adaptive.next_question(qs, [a(1, True, 3), a(2, True, 4)])
    assert done is None and "mastered every level" in reason
    assert adaptive.next_question([], [])[0] is None


# ---------------------------------------------------------------- generation covers all six levels

def test_offline_quiz_reaches_every_level():
    from companion import chunking, offline
    from services.learning.pipeline import sample_segments

    title, segs = sample_segments()
    quiz = offline.study_pack(title, segs, chunking.analyse(segs, "sample")[1])["quiz"]
    assert {q["bloom"] for q in quiz} == set(bloom.LEVELS)
    evaluate = next(q for q in quiz if q["bloom"] == "evaluate")
    assert "learning rate" in evaluate["question"] and "too large" in evaluate["answer_text"]   # the stated trade-off
    create = next(q for q in quiz if q["bloom"] == "create")
    assert create["qtype"] == "short_answer" and create["question"].startswith("Design")
    assert all(q["difficulty"] == "expert" for q in (evaluate, create))


def test_model_labels_are_checked_against_the_wording():
    from companion import practice

    repairs = {"questions_dropped": 0, "answers_corrected": 0}
    raw = [{"concept": "x", "qtype": "short_answer", "bloom": "remember", "difficulty": "hard",
            "question": "Design an experiment that shows overfitting in practice.", "options": [],
            "answer": "Train a large model on little data and compare training and test error.", "explanation": "e"},
           {"concept": "x", "qtype": "short_answer", "bloom": "understand", "difficulty": "easy",
            "question": "What is overfitting?", "options": [], "answer": "Memorising the training data instead of learning.",
            "explanation": "e"}]
    fixed = practice.repair_questions(raw, "overfitting memorising", lambda t: t, repairs)
    assert [q["bloom"] for q in fixed] == ["create", "understand"] and repairs["bloom_relabelled"] == 1


def test_adaptive_practice_through_the_api(new_user):
    from conftest import ready_sample
    from platform_core import db
    from services.learning import store

    client = new_user()
    lesson = ready_sample(client)
    first = client.get(f"/api/lessons/{lesson['id']}/adaptive").json()
    q1 = first["question"]
    assert q1["bloom"] == "remember" and first["reason"] and "answer_index" not in q1 and not first["done"]
    assert first["levels"] == bloom.LEVELS and all(set(r["levels"]) == set(bloom.LEVELS) for r in first["ladder"])
    with db.connect(store.DB) as conn:                    # a learner who always knows the answer
        answers = {r["id"]: r for r in db.all_(conn, "SELECT id, answer_index, answer_text FROM quiz_questions WHERE lesson_id=?",
                                               lesson["id"])}
    seen, nxt = [], first
    for _ in range(40):
        q = nxt["question"]
        if q is None:
            break
        key = answers[q["id"]]
        body = {"answer": key["answer_text"]} if q["qtype"] in ("fill_blank", "short_answer") else {"chosen": key["answer_index"]}
        assert client.post(f"/api/quiz/{q['id']}/attempt", json=body).json()["correct"]
        seen.append((q["concept"], q["bloom"], q["id"]))
        nxt = client.get(f"/api/lessons/{lesson['id']}/adaptive?last={q['id']}").json()
    levels_seen = [lvl for _, lvl, _ in seen]
    assert levels_seen[0] == "remember" and len(set(levels_seen)) >= 3         # it climbed
    assert any(r["progress"] > 0 and "mastered" in r["levels"].values() for r in nxt["ladder"])
    profile = client.get(f"/api/lessons/{lesson['id']}/bloom").json()
    assert [p["level"] for p in profile] == bloom.LEVELS
    assert sum(p["answered"] for p in profile) == len({qid for _, _, qid in seen})   # each answered question counted once
    assert all(p["questions"] for p in profile)                          # every level has questions
    assert all(p["accuracy"] in (None, 100) for p in profile)            # this learner never got one wrong


def test_model_kits_are_topped_up_to_all_six_levels(monkeypatch):
    """Levels the model left out are filled from the offline engine, wherever the material allows one."""
    import json
    from companion import ai, chunking, offline
    from services.learning.pipeline import sample_segments
    from test_units import FAKE, fake_ollama, schema_name

    title, segs = sample_segments()
    only_low = {"quiz": [q for q in FAKE["quiz"]["quiz"] if q["bloom"] in ("remember", "understand")]}

    def fake(messages, *, schema=None, max_tokens=4096):
        if schema_name(schema) == "quiz":
            return json.dumps(only_low)
        return fake_ollama([])(messages, schema=schema, max_tokens=max_tokens)

    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    monkeypatch.setattr(ai, "_generate", fake)
    pack, engine = ai.study_pack(title, segs, chunking.analyse(segs, "sample")[1])
    assert engine == "ollama" and {q["bloom"] for q in pack["quiz"]} == set(bloom.LEVELS)
    topped = next(t for t in pack["provenance"]["repairs"]["topped_up"] if t.startswith("Bloom levels:"))
    assert "evaluate" in topped and "create" in topped
