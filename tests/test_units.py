import json

import numpy as np
import pytest

from companion import ai, ingest, learning, offline


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "https://youtu.be/dQw4w9WgXcQ?t=42",
    "https://www.youtube.com/shorts/dQw4w9WgXcQ", "https://www.youtube.com/embed/dQw4w9WgXcQ",
    "https://m.youtube.com/watch?feature=share&v=dQw4w9WgXcQ", "dQw4w9WgXcQ",
])
def test_youtube_id(url):
    assert ingest.youtube_id(url) == "dQw4w9WgXcQ"


def test_youtube_id_rejects_other_urls():
    with pytest.raises(ingest.IngestError):
        ingest.youtube_id("https://example.com/video")


def test_srt_parsing():
    srt = "1\n00:00:02,000 --> 00:00:05,000\nHello <i>world</i>\n\n2\n01:02:03,500 --> 01:02:06,000\nSecond\nline\n"
    assert ingest.subtitle_segments(srt) == [
        {"text": "Hello world", "start": 2, "page": None},
        {"text": "Second line", "start": 3723, "page": None},
    ]


def test_locator_format():
    assert ingest.locator({"start": 3723}) == "[1:02:03]"
    assert ingest.locator({"start": 65, "page": None}) == "[1:05]"
    assert ingest.locator({"start": None, "page": 4}) == "[p. 4]"


def test_units_split_unpunctuated_captions():
    words = " ".join(f"word{i}" for i in range(80))
    units = offline.build_units([{"text": words, "start": 10.0, "page": None}])
    assert len(units) == 3 and all(u["loc"] == "[0:10]" for u in units)


def test_defined_terms_found_from_teaching_phrases():
    units = offline.build_units(offline_segments := [
        {"text": "A hash table is a structure that maps keys to values.", "start": 0, "page": None},
        {"text": "Each slot is called a bucket.", "start": 5, "page": None},
        {"text": "The goal is fast lookups.", "start": 9, "page": None},
    ])
    found = offline.defined_terms(units)
    assert "hash table" in found and "bucket" in found and "goal" not in found
    assert offline_segments  # silence unused warning


def test_bm25_ranks_relevant_chunk_first():
    bm = offline.BM25(["cats purr and sleep", "gradient descent minimises the loss", "dogs bark"])
    assert bm.top("how does gradient descent work", 3) == [1]


def test_sm2_schedule():
    ease, interval, reps = learning.sm2(2.5, 0, 0, 4)
    assert (interval, reps) == (1, 1)
    ease, interval, reps = learning.sm2(ease, interval, reps, 4)
    assert (interval, reps) == (6, 2)
    ease, interval, reps = learning.sm2(ease, interval, reps, 4)
    assert interval == pytest.approx(6 * ease) and reps == 3
    _, interval, reps = learning.sm2(ease, interval, reps, 0)
    assert reps == 0 and interval < 0.01                   # forgotten: back to the start, minutes away
    assert learning.sm2(1.3, 1, 1, 0)[0] == 1.3            # ease never drops below 1.3


def test_render_material_prefixes_locators():
    segs = [{"text": "one", "start": 0, "page": None}, {"text": "two", "start": 3, "page": None},
            {"text": "p1 text", "start": None, "page": 1}, {"text": "p2 text", "start": None, "page": 2}]
    lines = ai.render_material(segs).splitlines()
    assert lines[0] == "[0:00] one two" and lines[1] == "[p. 1] p1 text" and lines[2] == "[p. 2] p2 text"


def test_schemas_are_strict():
    def check(schema):
        if schema.get("type") == "object":
            assert schema["additionalProperties"] is False and set(schema["required"]) == set(schema["properties"])
            for sub in schema["properties"].values():
                check(sub)
        if schema.get("type") == "array":
            check(schema["items"])
    for s in (ai.OUTLINE_SCHEMA, ai.CONCEPTS_SCHEMA, ai.QUIZ_SCHEMA, ai.CARDS_SCHEMA, ai.PART_SCHEMA, ai.EXPLANATION_SCHEMA,
              ai.REPORT_SCHEMA, ai.outline_schema(["t1", "t2"])):
        check(s)


SEGS = [{"text": "Recursion is when a function calls itself to solve smaller subproblems.", "start": 0.0, "page": None},
        {"text": "A base case is the condition that stops the recursion.", "start": 6.0, "page": None},
        {"text": "Without a base case the call stack overflows.", "start": 11.0, "page": None}]

FAKE = {
    "outline": {"executive_summary": "Recursion lets a function solve a problem by solving smaller copies of it.",
                "summary": "Recursion solves problems by self-reference.", "topics": ["Recursion"], "prerequisites": [],
                "detailed_summary": [{"concept": "recursion", "text": "Recursion is when a function calls itself on a "
                                      "smaller subproblem until a base case stops it [0:00]"},
                                     {"concept": "base case", "text": "The base case is the condition that ends the "
                                      "chain of calls; without it the call stack overflows [0:06]"}],
                "difficulty": "beginner", "difficulty_reason": "r", "study_minutes": 10,
                "key_takeaways": ["Every recursion needs a base case [99:99]"],           # invented locator
                "chapters": [{"id": "c1", "title": "Intro", "summary": "s", "points": ["A function calls itself [0:00]"]}]},
    "concepts": {"concepts": [{"term": "recursion", "definition": "A function calling itself.", "loc": "[0:00]", "importance": 9},
                              {"term": "base case", "definition": "The condition that stops recursion.", "loc": "[5:55]", "importance": 4},
                              {"term": "call stack", "definition": "Where calls wait.", "loc": "[0:11]", "importance": 3},
                              {"term": "subproblem", "definition": "A smaller version of the problem.", "loc": "[0:00]", "importance": 2}],
                 "glossary": [{"term": "stack overflow", "definition": "Running out of stack.", "loc": "[0:11]"}],
                 "relations": [{"source": "base case", "relation": "part of", "target": "recursion"},
                               {"source": "recursion", "relation": "causes", "target": "unknown thing"}]},
    "quiz": {"quiz": [
        {"concept": "recursion", "qtype": "mcq", "bloom": "apply", "difficulty": "medium", "question": "q?",
         "options": ["a", "b", "c", "d"], "answer": "B", "explanation": "because [0:00]"},
        {"concept": "recursion", "qtype": "mcq", "bloom": "remember", "difficulty": "easy", "question": "bad",
         "options": ["a", "b"], "answer": "A", "explanation": "e"},
        # Labelled options and a wrong letter: the explanation clearly describes option C.
        {"concept": "base case", "qtype": "conceptual", "bloom": "understand", "difficulty": "medium",
         "question": "What stops a recursion?",
         "options": ["A) The call stack growing", "B) A loop counter", "C) A base case condition that stops the calls",
                     "D) The compiler"], "answer": "D",
         "explanation": "A base case is the condition that stops the recursive calls [0:06]"},
        {"concept": "base case", "qtype": "true_false", "bloom": "understand", "difficulty": "easy",
         "question": "A base case starts the recursion.", "options": ["True", "False"], "answer": "False",
         "explanation": "The base case stops it [0:06]"},
        {"concept": "call stack", "qtype": "fill_blank", "bloom": "remember", "difficulty": "easy",
         "question": "Without a base case the _____ overflows.", "options": [], "answer": "call stack",
         "explanation": "The call stack overflows [0:11]"},
        {"concept": "recursion", "qtype": "fill_blank", "bloom": "remember", "difficulty": "easy",
         "question": "A _____ is a kind of loop.", "options": [], "answer": "monad",          # not in the material
         "explanation": "x [0:00]"},
        {"concept": "recursion", "qtype": "short_answer", "bloom": "understand", "difficulty": "hard",
         "question": "Why does recursion need a base case?", "options": [],
         "answer": "Without a base case the calls never stop and the call stack overflows.", "explanation": "[0:11]"}]},
    "cards": {"cards": [
        {"concept": "recursion", "bloom": "remember", "front": "What is recursion?", "back": "A function calling itself [0:00]"},
        {"concept": "base case", "bloom": "understand", "front": "Why is a base case needed?", "back": "It stops the calls [9:99]"},
        {"concept": "call stack", "bloom": "apply", "front": "What happens to a function with no base case?",
         "back": "The call stack overflows [0:11]"},
        {"concept": "recursion", "bloom": "analyze", "front": "How do recursion and the call stack relate?",
         "back": "Each call waits on the stack [0:11]"},
        {"concept": "recursion", "bloom": "remember", "front": "What is recursion?", "back": "duplicate front"}]},
}


def schema_name(schema) -> str:
    """Which request this is, from the schema's shape (the outline schema is built per lesson)."""
    props = set((schema or {}).get("properties", {}))
    for name, key in (("outline", "executive_summary"), ("concepts", "concepts"), ("quiz", "quiz"), ("cards", "cards"),
                      ("part", "terms")):
        if key in props:
            return name
    return "text"


def fake_ollama(calls):
    def _fake(messages, *, schema=None, max_tokens=4096):
        name = schema_name(schema)
        calls.append(name)
        if name == "part":
            return json.dumps({"title": "Part", "summary": "sum", "points": ["p [0:00]"], "terms": []})
        return json.dumps(FAKE[name]) if name in FAKE else "Recursion means a function calls itself [0:00]."
    return _fake


def test_ollama_study_pack_is_used_and_repaired(fake_llm):
    calls = []
    llm = fake_llm(fake_ollama(calls), name="gemma3:4b", version="sha256:abc")
    pack, engine = ai.study_pack("Recursion 101", SEGS)
    a = pack["analysis"]
    assert engine == "ollama" and calls == ["outline", "concepts", "quiz", "cards"]
    allowed = {"[0:00]", "[0:06]", "[0:11]"}
    assert all(c["loc"] in allowed for c in a["concepts"])                  # [5:55] was replaced by a real locator
    assert a["key_takeaways"][0].endswith(("[0:06]", "[0:00]", "[0:11]"))   # [99:99] too
    assert next(c for c in a["concepts"] if c["term"] == "recursion")["importance"] == 5  # clamped to 1-5
    assert {"source": "base case", "target": "recursion", "relation": "part of"} in a["relations"]
    assert all(r["target"] != "unknown thing" for r in a["relations"])     # edges to unknown terms dropped
    assert "stack overflow" in {g["term"] for g in a["glossary"]}
    assert all(q["question"] != "bad" for q in pack["quiz"])                # the malformed question is gone
    model_qs = {q["question"]: q for q in pack["quiz"]}
    tf = model_qs["A base case starts the recursion."]
    assert tf["qtype"] == "true_false" and tf["options"] == ["True", "False"] and tf["answer_index"] == 1
    blank = model_qs["Without a base case the _____ overflows."]
    assert blank["answer_index"] == -1 and blank["answer_text"] == "call stack" and "call stacks" in blank["accept"]
    assert "A _____ is a kind of loop." not in model_qs                      # its answer isn't in the material
    assert model_qs["Why does recursion need a base case?"]["qtype"] == "short_answer"
    assert {q["qtype"] for q in pack["quiz"]} >= {"mcq", "true_false", "fill_blank", "short_answer", "conceptual"}
    assert all(q["difficulty"] in ("easy", "medium", "hard", "expert") for q in pack["quiz"])
    cards = pack["flashcards"]
    assert len([c for c in cards if c["front"] == "What is recursion?"]) == 1   # the duplicate was dropped
    assert next(c for c in cards if c["front"] == "Why is a base case needed?")["back"].endswith(("[0:06]", "[0:00]", "[0:11]"))
    assert {c["bloom"] for c in cards} >= {"remember", "understand", "apply", "analyze"}
    assert a["executive_summary"].startswith("Recursion lets") and a["detailed_summary"][0]["concept"] == "recursion"
    assert a["sections"][0]["title"] == "Intro" and a["sections"][0]["id"] == "c1"
    base = next(q for q in pack["quiz"] if q["question"] == "What stops a recursion?")
    assert "The call stack growing" in base["options"]                      # "A) " labels stripped
    assert base["options"][base["answer_index"]] == "A base case condition that stops the calls"  # wrong letter corrected
    repairs = pack["provenance"]["repairs"]
    assert repairs["answers_corrected"] == 1 and repairs["questions_dropped"] == 2 and repairs["locators_replaced"] >= 2
    prov = pack["provenance"]
    assert prov["model"] == llm.name and prov["model_digest"] == "sha256:abc" and prov["options"]["seed"] == 42
    assert len(prov["input_sha256"]) == 64


def test_long_material_is_condensed_part_by_part(monkeypatch):
    calls = []
    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    monkeypatch.setattr(ai, "_generate", fake_ollama(calls))
    long = [{"text": "Recursion is when a function calls itself. " * 40, "start": float(i * 60), "page": None} for i in range(12)]
    ai.study_pack("Long lecture", long)
    assert calls.count("part") >= 2 and calls[-4:] == ["outline", "concepts", "quiz", "cards"]


def test_very_long_material_is_condensed_until_it_fits(monkeypatch):
    said = []

    def complete(engine, system, user, *, schema=None, max_tokens=4096, history=None, **kw):
        return {"title": "Part", "summary": "notes " * 400, "points": [], "terms": []}

    monkeypatch.setattr(ai, "_complete", complete)
    course = [{"text": "Routers forward packets between networks. " * 50, "start": float(i * 60), "page": None}
              for i in range(200)]   # ~60,000 words, a ten-hour course
    notes = ai._condense("ollama", "CCNA", course, said.append)
    assert len(notes.split()) <= ai.LONG_MATERIAL_WORDS
    assert said[0].startswith("Summarising part 1 of ") and any(m.startswith("Summarising the summaries") for m in said)


def test_model_failure_falls_back_to_offline(monkeypatch):
    def boom(*a, **kw):
        raise ai.AIError("Ollama request failed")

    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    monkeypatch.setattr(ai, "_generate", boom)
    pack, engine = ai.study_pack("Recursion 101", SEGS)
    assert engine == "offline" and pack["analysis"]["concepts"] and pack["provenance"]["engine"] == "offline"
    reply, engine = ai.chat("what is a base case?", [{"title": "R", "segments": SEGS}], [])
    assert engine == "offline" and "base case" in reply.lower()


def test_engine_selection_is_always_local(monkeypatch):
    from platform_core import models
    from platform_core.models import ollama
    monkeypatch.setenv("COMPANION_ENGINE", "auto")
    monkeypatch.setattr(ai, "_llm_available", lambda: False)
    assert ai.engine_name() == "offline"
    monkeypatch.setattr(ai, "_llm_available", lambda: True)
    assert ai.engine_name() == "ollama"
    monkeypatch.setenv("COMPANION_ENGINE", "claude")                      # no cloud engine exists any more
    monkeypatch.setattr(ai, "_llm_available", lambda: False)
    assert ai.engine_name() == "offline" and ai.status()["local_only"] is True
    # The project's model must be installed on the project's Ollama; other projects' models don't count.
    monkeypatch.setattr(ollama, "installed", lambda host: {"llama3.2:3b": "d"})
    assert not ollama.OllamaLLM("http://x", "gemma3:4b").available()
    monkeypatch.setattr(ollama, "installed", lambda host: {"gemma3:4b": "sha256:1"})
    llm = ollama.OllamaLLM("http://x", "gemma3:4b")
    assert llm.available() and llm.version() == "sha256:1"
    assert isinstance(models.llm(), models.LanguageModel)


def test_no_cloud_ai_code_remains():
    """Privacy by construction: no module imports or names a cloud AI SDK."""
    import pathlib
    root = pathlib.Path(ai.__file__).resolve().parents[1]
    for package in ("companion", "platform_core", "services"):
        for source in (root / package).rglob("*.py"):
            text = source.read_text(encoding="utf-8").lower()
            assert "anthropic" not in text and "openai" not in text, source


def test_chat_answers_from_numbered_retrieved_sources(monkeypatch):
    """RAG (brief section 6): the model sees retrieved passages numbered [S1]..; its [S1] becomes the
    passage's own locator, and an invented [S9] is removed and counted."""
    seen = {}

    def capture(messages, *, schema=None, max_tokens=4096):
        seen["system"] = messages[0]["content"]
        return "Recursion is a function calling itself [S1]. It must stop somewhere [S9]."

    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    monkeypatch.setattr(ai, "_generate", capture)
    result = ai.answer_question("what is recursion?", [{"title": "R", "segments": SEGS}], [])
    assert result["engine"] == "ollama" and "<sources>" in seen["system"] and "[S1] (0:00" in seen["system"]
    assert "Recursion is when a function calls itself" in seen["system"]
    assert result["reply"] == "Recursion is a function calling itself [0:00]. It must stop somewhere."
    assert [s["loc"] for s in result["sources"]] == ["[0:00]"] and result["invalid_citations"] == 1
    assert result["covered"] and result["retrieved"] and result["seconds"]["retrieval"] >= 0


def test_hybrid_search_finds_paraphrases():
    """Through the RAG service: indexing stores vectors; a paraphrase with no shared keyword is found by meaning."""
    from fastapi.testclient import TestClient
    from platform_core import models, security
    from services.rag.app import app as rag_app
    vocab = ["function", "itself", "stops", "condition", "overflow", "stack"]

    class ToyEmbedder(models.Embedder):
        name = "toy"

        def available(self):
            return True

        def embed(self, texts):
            # A toy semantic space where "halt" and "stops" mean the same thing.
            rows = [[t.lower().replace("halt", "stops").count(w) for w in vocab] for t in texts]
            m = np.asarray(rows, dtype=np.float32) + 1e-3
            return m / np.linalg.norm(m, axis=1, keepdims=True)

    rag = TestClient(rag_app)
    headers = {"X-Service-Token": security.issue_service_token("test")}
    assert rag.post("/internal/search", json={"question": "x", "sources": []}).status_code == 403   # services only
    keyword_only = rag.post("/internal/search", headers=headers, json={
        "question": "what makes it halt?", "sources": [{"title": "R", "segments": SEGS}], "k": 1}).json()
    assert keyword_only == {"hits": [], "mode": "keywords"}      # "halt" never appears: wording alone finds nothing
    models.use("embedder", ToyEmbedder())
    try:
        for lesson_id, segs in ((90001, SEGS[1:2]), (90002, SEGS[2:3])):
            assert rag.post("/internal/index", headers=headers, json={"lesson_id": lesson_id, "segments": segs}).json()["indexed"] == 1
        found = rag.post("/internal/search", headers=headers, json={
            "question": "what makes it halt?", "k": 1,
            "sources": [{"lesson_id": 90001, "title": "A"}, {"lesson_id": 90002, "title": "B"}]}).json()
        assert found["mode"] == "hybrid" and "stops" in found["hits"][0]["text"]   # by meaning: no shared keyword
        rag.post("/internal/index/90001/delete", headers=headers)
        after = rag.post("/internal/search", headers=headers, json={
            "question": "what makes it halt?", "k": 5, "sources": [{"lesson_id": 90001, "title": "A"}]}).json()
        assert after["hits"] == []
    finally:
        models.reset()


def test_exports():
    import io
    import zipfile
    from companion import exports
    srt = exports.transcript_srt(SEGS)
    assert srt.startswith("1\n00:00:00,000 --> 00:00:06,000\nRecursion")
    assert exports.transcript_txt(SEGS).splitlines()[1] == "[0:06] A base case is the condition that stops the recursion."
    notes = exports.anki_notes("Recursion", [{"id": 1, "concept": "recursion", "front": "What is <recursion>?", "back": "Self-call"}],
                               {}, {"title": "Recursion", "url": ""})
    deck = exports.anki_deck(7, "Recursion", notes)
    assert "collection.anki2" in zipfile.ZipFile(io.BytesIO(deck)).namelist()
    pack, _ = ai.study_pack("Recursion 101", SEGS)
    report = {"meta": {"title": "Recursion 101 — naïve café", "source_type": "text", "source": "x", "length": "3 lines",
                       "reader": "Priya"}, "analysis": pack["analysis"], "provenance": pack["provenance"],
              "quiz": pack["quiz"], "learner": None}
    assert exports.report_pdf(report)[:5] == b"%PDF-"


def test_prompt_echoes_are_replaced(monkeypatch):
    """A small model sometimes returns the instructions as content ("A paragraph of 4-6 sentences")."""
    echo = {"executive_summary": "2-3 sentences", "summary": "A paragraph of 4-6 sentences", "topics": ["Recursion"],
            "prerequisites": [], "detailed_summary": [], "difficulty": "beginner", "difficulty_reason": "r", "study_minutes": 10,
            "key_takeaways": ["3-6 key points a student must remember [0:00]"],
            "chapters": [{"id": "c1", "title": "Chapter title", "summary": "one sentence", "points": ["p"]}]}

    def fake(messages, *, schema=None, max_tokens=4096):
        if schema_name(schema) == "outline":
            return json.dumps(echo)
        return fake_ollama([])(messages, schema=schema, max_tokens=max_tokens)

    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    monkeypatch.setattr(ai, "_generate", fake)
    pack, engine = ai.study_pack("Recursion 101", SEGS)
    a = pack["analysis"]
    assert engine == "ollama"
    assert "paragraph of 4-6" not in a["summary"] and "Recursion" in a["summary"]
    assert all(s["title"] != "Chapter title" for s in a["sections"])
    assert not any("key points a student" in k for k in a["key_takeaways"])
    repairs = pack["provenance"]["repairs"]
    assert repairs["echoes_removed"] >= 2 and {"summary", "key_points"} <= set(repairs["topped_up"])
    assert "chapters: 1 of 1" in repairs["topped_up"]


def test_answer_positions_are_shuffled_reproducibly(monkeypatch):
    """A model that always puts the answer at B must not produce a quiz you can pass by always picking B."""
    quiz = {"quiz": [{"concept": "recursion", "qtype": "mcq", "bloom": "remember", "difficulty": "easy",
                      "question": f"Question number {n}?",
                      "options": [f"wrong {n} one", f"right answer {n}", f"wrong {n} two", f"wrong {n} three"],
                      "answer": "B", "explanation": f"The right answer {n} is correct [0:00]"} for n in range(8)]}

    def fake(messages, *, schema=None, max_tokens=4096):
        if schema_name(schema) == "quiz":
            return json.dumps(quiz)
        return fake_ollama([])(messages, schema=schema, max_tokens=max_tokens)

    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    monkeypatch.setattr(ai, "_generate", fake)
    first, _ = ai.study_pack("Recursion 101", SEGS)
    model_qs = [q for q in first["quiz"] if q["question"].startswith("Question number")]
    assert all(q["options"][q["answer_index"]].startswith("right answer") for q in model_qs)
    assert len({q["answer_index"] for q in model_qs}) >= 3                  # answers spread over positions
    again, _ = ai.study_pack("Recursion 101", SEGS)
    assert [q["options"] for q in again["quiz"]] == [q["options"] for q in first["quiz"]]  # reproducible


def test_one_failed_model_call_keeps_the_rest(monkeypatch):
    """The outline loops and is aborted (as gemma3 did, "token repeat limit reached"); the model's concepts,
    quiz and cards are still used, and the outline comes from the offline engine."""
    def fake(messages, *, schema=None, max_tokens=4096):
        if schema_name(schema) == "outline":
            raise ai.AIError("Ollama request failed: prediction aborted, token repeat limit reached")
        return fake_ollama([])(messages, schema=schema, max_tokens=max_tokens)

    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    monkeypatch.setattr(ai, "_generate", fake)
    pack, engine = ai.study_pack("Recursion 101", SEGS)
    repairs = pack["provenance"]["repairs"]
    assert engine == "ollama" and "repeat limit" in repairs["model_failures"]["outline"]
    assert any(q["question"] == "What stops a recursion?" for q in pack["quiz"])      # the model's quiz survived
    assert pack["analysis"]["summary"] and pack["analysis"]["sections"]               # outline filled in offline


def test_points_with_leading_or_listed_locators_are_fixed(monkeypatch):
    outline = dict(FAKE["outline"], key_takeaways=["[0:06] A base case stops the recursion",
                                                   "Every call adds a stack frame [0:00, 0:06, 0:11]"])

    def fake(messages, *, schema=None, max_tokens=4096):
        if schema_name(schema) == "outline":
            return json.dumps(outline)
        return fake_ollama([])(messages, schema=schema, max_tokens=max_tokens)

    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    monkeypatch.setattr(ai, "_generate", fake)
    pack, _ = ai.study_pack("Recursion 101", SEGS)
    first, second = pack["analysis"]["key_takeaways"]
    assert first == "A base case stops the recursion [0:06]"
    assert "," not in second and second.endswith(("[0:00]", "[0:06]", "[0:11]")) and second.count("[") == 1
