"""Brief §5: AI learning-material generation — summaries, chapters, glossary, flashcards, quizzes."""
import json
import re
from collections import Counter

import pytest

from companion import chapters, chunking, offline, practice
from conftest import ready_lesson, ready_sample
from platform_core import db
from sample_docs import lecture_notes_pdf
from services.learning import store as learning_store
from services.learning.pipeline import sample_segments

LOC = re.compile(r"\[(?:\d+:)?\d{1,2}:\d{2}\]$|\[p\. \d+\]$")


@pytest.fixture(scope="module")
def sample_pack():
    title, segs = sample_segments()
    structure = chunking.analyse(segs, "sample")[1]
    return segs, structure, offline.study_pack(title, segs, structure)


# ---------------------------------------------------------------- 5.1 summaries · 5.2 chapters

def test_summary_levels(sample_pack):
    _segs, _st, pack = sample_pack
    a = pack["analysis"]
    assert 10 <= len(a["executive_summary"].split()) < len(a["summary"].split()) + 40
    assert len(a["detailed_summary"]) >= 3
    assert all(d["concept"] and LOC.search(d["text"]) for d in a["detailed_summary"])   # concept-oriented and cited
    assert all(s["summary"] for s in a["sections"]) and a["key_takeaways"]
    notes = pack["notes_md"]
    assert "## In brief" in notes and "## Detailed summary" in notes and "## Practice" in notes


def test_chapters_follow_the_detected_topics(sample_pack):
    segs, st, pack = sample_pack
    secs = pack["analysis"]["sections"]
    assert [s["id"] for s in secs] == [t["id"] for t in st["sections"]]           # the topic boundaries, not equal parts
    assert [(s["loc"], s["end_loc"]) for s in secs] == [(t["loc"], t["end_loc"]) for t in st["sections"]]
    assert secs[0]["start"] == 0.0 and all(a["end"] <= b["start"] for a, b in zip(secs, secs[1:]))


def test_chapters_link_concepts_questions_and_cards(sample_pack):
    _segs, _st, pack = sample_pack
    a = pack["analysis"]
    ids = {s["id"] for s in a["sections"]}
    assert all(c["chapter_id"] in ids for c in a["concepts"])
    assert sum(len(s["concepts"]) for s in a["sections"]) == len(a["concepts"])   # every concept in exactly one chapter
    overfit = next(c for c in a["concepts"] if c["term"] == "overfitting")
    late = next(s for s in a["sections"] if s["id"] == overfit["chapter_id"])
    assert chapters.seconds(overfit["loc"]) >= late["start"] - 1                  # placed by where it is defined
    assert all(q["chapter_id"] in ids for q in pack["quiz"])
    assert all(c["chapter_id"] in ids for c in pack["flashcards"])


def test_document_chapters_come_from_headings(tmp_path):
    from companion import pdfdoc

    path = tmp_path / "notes.pdf"
    path.write_bytes(lecture_notes_pdf())
    segs, _info = pdfdoc.extract(path)
    st = chunking.analyse(segs, "pdf")[1]
    skel = chapters.skeleton(st, segs)
    assert [c["title"] for c in skel] == ["1 Introduction to the Transport Layer", "2 TCP and UDP Compared",
                                         "3 Flow Control and Congestion Control"]          # H1s; subsections folded in
    assert skel[0]["sections"] == ["s1", "s2"] and "s6" not in skel[2]["sections"]      # references aren't a chapter
    where = chapters.Locator(skel, segs)
    assert where.chapter_of("[p. 2]", "three-way handshake SYN") == "s3"
    assert where.chapter_of("[p. 1]", "multiplexing and demultiplexing") == "s1"


def test_one_title_heading_gives_chapters_at_the_next_level():
    sections = [{"id": "s1", "title": "Operating Systems", "level": 1, "words": 50},
                {"id": "s2", "title": "Processes", "level": 2, "words": 300},
                {"id": "s3", "title": "Threads", "level": 2, "words": 280}]
    assert [s["id"] for s in chapters._choose_sections(sections)] == ["s1", "s2", "s3"]


# ---------------------------------------------------------------- 5.3 glossary

def test_glossary_has_first_mention_and_related_concepts(sample_pack):
    segs, _st, pack = sample_pack
    gloss = {g["term"]: g for g in pack["analysis"]["glossary"]}
    model = gloss["model"]
    assert LOC.match(model["first_mention"]) and chapters.seconds(model["first_mention"]) <= chapters.seconds(model["loc"])
    assert model["related"] and all(r in gloss or r in {c["term"] for c in pack["analysis"]["concepts"]} for r in model["related"])
    assert all("chapter_id" in g for g in gloss.values())


# ---------------------------------------------------------------- 5.4 flashcards

def test_flashcards_span_cognitive_levels_with_sources(sample_pack):
    _segs, _st, pack = sample_pack
    cards = pack["flashcards"]
    levels = Counter(c["bloom"] for c in cards)
    assert set(levels) >= {"remember", "understand", "apply", "analyze"} and set(levels) <= set(practice.CARD_BLOOM)
    assert all(LOC.search(c["back"]) for c in cards)                    # every answer traces back to the lecture
    assert all(c["loc"] and c["back"].endswith(c["loc"]) for c in cards)


# ---------------------------------------------------------------- 5.5 quizzes

def test_quiz_types_and_difficulties(sample_pack):
    _segs, _st, pack = sample_pack
    quiz = pack["quiz"]
    types = Counter(q["qtype"] for q in quiz)
    assert set(types) >= {"mcq", "true_false", "fill_blank", "short_answer", "scenario", "conceptual"}
    assert all(q["difficulty"] in practice.DIFFICULTY for q in quiz) and len({q["difficulty"] for q in quiz}) >= 2
    for q in quiz:
        if q["qtype"] in practice.CHOICE:
            assert len(q["options"]) == 4 and 0 <= q["answer_index"] < 4
        elif q["qtype"] == "true_false":
            assert q["options"] == ["True", "False"] and q["answer_index"] in (0, 1)
        else:
            assert q["options"] == [] and q["answer_index"] == -1 and q["answer_text"]
        if q["qtype"] == "fill_blank":
            assert practice.BLANK in q["question"] and q["answer_text"] in q["accept"]


def test_true_false_statements_are_judged_correctly(sample_pack):
    _segs, _st, pack = sample_pack
    concepts = {c["term"]: c for c in pack["analysis"]["concepts"]}
    for q in [q for q in pack["quiz"] if q["qtype"] == "true_false"]:
        statement = re.search(r'"(.*)"', q["question"]).group(1)
        assert (statement == concepts[q["concept"]]["definition"]) == (q["answer_index"] == 0)


def test_application_questions_use_the_materials_examples():
    segs = [{"text": "A cache is a small fast memory that keeps recently used data close to the processor.", "start": 0.0, "page": None},
            {"text": "A register is the fastest storage inside the processor itself.", "start": 5.0, "page": None},
            {"text": "Main memory is the large slower store that holds running programs.", "start": 9.0, "page": None},
            {"text": "Virtual memory is an abstraction that gives each program its own address space.", "start": 13.0, "page": None},
            {"text": "For example, a web browser keeps recent pages in a cache so they open instantly the second time.", "start": 18.0, "page": None}]
    concepts = [{"term": t, "definition": s["text"], "loc": f"[0:{int(s['start']):02d}]", "importance": 3}
                for t, s in zip(["cache", "register", "main memory", "virtual memory"], segs)]
    qs = practice.offline_questions(concepts, offline.build_units(segs), [])
    app = next(q for q in qs if q["qtype"] == "application")
    assert app["concept"] == "cache" and "web browser" in app["question"] and "cache" not in app["question"].lower()
    assert app["options"][app["answer_index"]] == "cache" and app["bloom"] == "apply"


def test_typed_answers_are_graded():
    assert practice.grade_blank("Loss Functions", "loss function", ["loss function", "loss functions"]) == (True, 100)
    assert practice.grade_blank("the loss function.", "loss function", []) == (True, 100)
    ok, score = practice.grade_blank("los function", "loss function", [])
    assert ok and 85 <= score < 100                                     # a near miss in spelling
    assert practice.grade_blank("learning rate", "loss function", []) == (False, 0)
    assert practice.grade_blank("", "loss function", []) == (False, 0)


def test_quiz_attempts_of_every_kind(new_user):
    client = new_user()
    lesson = ready_sample(client)
    by_type = {}
    for q in lesson["quiz"]:
        by_type.setdefault(q["qtype"], q)
    blank = by_type["fill_blank"]
    r = client.post(f"/api/quiz/{blank['id']}/attempt", json={"answer": "  "})
    assert r.status_code == 400
    wrong = client.post(f"/api/quiz/{blank['id']}/attempt", json={"answer": "quantum entanglement"}).json()
    assert not wrong["correct"] and wrong["answer_text"]
    right = client.post(f"/api/quiz/{blank['id']}/attempt", json={"answer": wrong["answer_text"].upper()}).json()
    assert right["correct"] and right["score"] == 100

    short = by_type["short_answer"]
    model_answer = client.post(f"/api/quiz/{short['id']}/attempt", json={"answer": "no idea"}).json()
    assert not model_answer["correct"] and model_answer["feedback"] and model_answer["engine"] == "offline"
    good = client.post(f"/api/quiz/{short['id']}/attempt", json={"answer": model_answer["answer_text"]}).json()
    assert good["correct"] and good["score"] > model_answer["score"]

    tf = by_type["true_false"]
    assert client.post(f"/api/quiz/{tf['id']}/attempt", json={"answer": "true"}).status_code == 400   # choose, don't type
    first = client.post(f"/api/quiz/{tf['id']}/attempt", json={"chosen": 0}).json()
    assert first["correct"] == (first["answer_index"] == 0)

    with db.connect(learning_store.DB) as conn:                         # the learner's own words are encrypted at rest
        stored = db.one(conn, "SELECT response FROM quiz_attempts WHERE question_id=? ORDER BY id DESC", short["id"])
    assert stored["response"].startswith("enc1:")
    progress = client.get("/api/progress").json()
    assert progress["quiz_attempts"] == 5


def test_chapters_report_their_practice_and_cards_filter(new_user):
    client = new_user()
    lesson = ready_sample(client)
    secs = lesson["analysis"]["sections"]
    assert sum(s["question_count"] for s in secs) == len(lesson["quiz"])
    assert sum(s["card_count"] for s in secs) == lesson["flashcard_count"]
    first = secs[0]["id"]
    chapter_cards = client.get(f"/api/lessons/{lesson['id']}/cards?chapter={first}").json()["due"]
    assert len(chapter_cards) == secs[0]["card_count"] and all(c["chapter_id"] == first for c in chapter_cards)
    apply_cards = client.get(f"/api/lessons/{lesson['id']}/cards?bloom=apply").json()["due"]
    assert apply_cards and all(c["bloom"] == "apply" for c in apply_cards)
    assert {q["qtype"] for q in lesson["quiz"]} and all("difficulty" in q and "chapter_id" in q for q in lesson["quiz"])


def test_pdf_lesson_and_report_with_typed_questions(new_user):
    client = new_user()
    lesson = ready_lesson(client, client.post("/api/lessons/upload", files={"file": ("notes.pdf", lecture_notes_pdf(),
                                                                                       "application/pdf")}))
    assert lesson["status"] == "ready", lesson["status_detail"]
    assert [s["title"] for s in lesson["analysis"]["sections"]] == [
        "1 Introduction to the Transport Layer", "2 TCP and UDP Compared", "3 Flow Control and Congestion Control"]
    pdf = client.get(f"/api/lessons/{lesson['id']}/report.pdf")
    assert pdf.status_code == 200 and pdf.content[:5] == b"%PDF-"


def test_phase4_database_gets_practice_columns(tmp_path):
    path = tmp_path / "learning.db"
    db.init(path, """CREATE TABLE quiz_questions (id INTEGER PRIMARY KEY, lesson_id INTEGER NOT NULL, concept TEXT NOT NULL,
                     question TEXT NOT NULL, options TEXT NOT NULL, answer_index INTEGER NOT NULL, explanation TEXT NOT NULL,
                     bloom TEXT NOT NULL DEFAULT 'remember');
                     CREATE TABLE flashcards (id INTEGER PRIMARY KEY, lesson_id INTEGER NOT NULL, concept TEXT NOT NULL,
                     front TEXT NOT NULL, back TEXT NOT NULL);
                     CREATE TABLE quiz_attempts (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, question_id INTEGER NOT NULL,
                     chosen INTEGER NOT NULL, correct INTEGER NOT NULL, created_at REAL NOT NULL);
                     INSERT INTO quiz_questions VALUES (1, 1, 'x', 'q?', '["a","b","c","d"]', 2, 'e', 'remember');
                     INSERT INTO flashcards VALUES (1, 1, 'x', 'f', 'b');""")
    db.init(path, learning_store.SCHEMA, learning_store.MIGRATIONS)
    with db.connect(path) as conn:
        q = db.one(conn, "SELECT qtype, difficulty, answer_text, accept FROM quiz_questions WHERE id=1")
        assert (q["qtype"], q["difficulty"], q["answer_text"], json.loads(q["accept"])) == ("mcq", "medium", "", [])
        assert db.one(conn, "SELECT bloom FROM flashcards WHERE id=1")["bloom"] == "remember"


def test_fixes_from_the_real_model_run(monkeypatch):
    """gemma3:4b put card locators before the final full stop ("… [1:08]. [1:13]" after repair), and wrote a
    blank whose answer doubled a word when filled in ("a penalty for model model complexity")."""
    from companion import ai
    from test_units import FAKE, SEGS, fake_ollama, schema_name
    cards = {"cards": [{"concept": "base case", "bloom": "understand", "front": "Why is a base case needed?",
                        "back": "It stops the calls [0:06]."}] + FAKE["cards"]["cards"]}
    quiz = {"quiz": FAKE["quiz"]["quiz"] + [{"concept": "call stack", "qtype": "fill_blank", "bloom": "remember",
            "difficulty": "easy", "question": "Without a base case the _____ stack overflows.", "options": [],
            "answer": "call stack", "explanation": "[0:11]"}]}

    def fake(messages, *, schema=None, max_tokens=4096):
        name = schema_name(schema)
        if name in ("cards", "quiz"):
            import json as _json
            return _json.dumps(cards if name == "cards" else quiz)
        return fake_ollama([])(messages, schema=schema, max_tokens=max_tokens)

    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    monkeypatch.setattr(ai, "_generate", fake)
    pack, _ = ai.study_pack("Recursion 101", SEGS)
    card = next(c for c in pack["flashcards"] if c["front"] == "Why is a base case needed?")
    assert card["back"] == "It stops the calls [0:06]"                         # one locator, not two
    assert all("_____ stack overflows" not in q["question"] for q in pack["quiz"])   # "call stack stack" dropped


def test_conceptual_options_mask_the_term_mid_sentence():
    assert offline._describe("The value we want to predict is called the label or the target.", "label") == \
        "The value we want to predict is called the ____ or the target."
    assert offline._describe("A model is a function with parameters.", "model") == "It is a function with parameters."


def test_options_packed_into_one_string_are_unpacked():
    """Real gemma3:4b output: four options inside one JSON string, separated by typographic quotes. Unpacked,
    the question is sound; when the next key has leaked in, the output was cut off and the question goes."""
    packed = {"concept": "model", "qtype": "mcq", "bloom": "remember", "difficulty": "easy",
              "question": "In machine learning, what is a model?", "answer": "B", "explanation": "x [0:34]",
              "options": ["A) A set of rules written by a developer”, “B) A mathematical function with adjustable "
                          "parameters”, “C) A database of training data”, “D) A user interface"]}
    leaked = {**packed, "question": "Which statement best describes overfitting?",
              "options": ["A) Too simple”, “B) Memorises the training data”, “C) Equal scores”, "
                          "“D) The model is trained on ", "explanation”: "]}
    repairs = {"questions_dropped": 0, "answers_corrected": 0}
    fixed = practice.repair_questions([packed, leaked], "a mathematical function", lambda t: t, repairs)
    assert len(fixed) == 1 and sorted(fixed[0]["options"]) == sorted(
        ["A set of rules written by a developer", "A mathematical function with adjustable parameters",
         "A database of training data", "A user interface"])
    assert fixed[0]["options"][fixed[0]["answer_index"]] == "A mathematical function with adjustable parameters"
    assert repairs["questions_dropped"] == 1
