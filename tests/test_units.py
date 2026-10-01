import json

import numpy as np
import pytest

from app import ai, ingest, learning, offline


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
    for s in (ai.OUTLINE_SCHEMA, ai.CONCEPTS_SCHEMA, ai.QUIZ_SCHEMA, ai.PART_SCHEMA, ai.EXPLANATION_SCHEMA, ai.REPORT_SCHEMA):
        check(s)


SEGS = [{"text": "Recursion is when a function calls itself to solve smaller subproblems.", "start": 0.0, "page": None},
        {"text": "A base case is the condition that stops the recursion.", "start": 6.0, "page": None},
        {"text": "Without a base case the call stack overflows.", "start": 11.0, "page": None}]

FAKE = {
    "outline": {"summary": "Recursion solves problems by self-reference.", "topics": ["Recursion"], "prerequisites": [],
                "difficulty": "beginner", "difficulty_reason": "r", "study_minutes": 10,
                "key_takeaways": ["Every recursion needs a base case [99:99]"],           # invented locator
                "sections": [{"title": "Intro", "loc": "[0:00]", "end_loc": "[0:11]", "summary": "s",
                              "points": ["A function calls itself [0:00]"]}]},
    "concepts": {"concepts": [{"term": "recursion", "definition": "A function calling itself.", "loc": "[0:00]", "importance": 9},
                              {"term": "base case", "definition": "The condition that stops recursion.", "loc": "[5:55]", "importance": 4},
                              {"term": "call stack", "definition": "Where calls wait.", "loc": "[0:11]", "importance": 3},
                              {"term": "subproblem", "definition": "A smaller version of the problem.", "loc": "[0:00]", "importance": 2}],
                 "glossary": [{"term": "stack overflow", "definition": "Running out of stack.", "loc": "[0:11]"}],
                 "relations": [{"source": "base case", "relation": "part of", "target": "recursion"},
                               {"source": "recursion", "relation": "causes", "target": "unknown thing"}]},
    "quiz": {"quiz": [
        {"concept": "recursion", "bloom": "apply", "question": "q?", "options": ["a", "b", "c", "d"], "answer": "B",
         "explanation": "because [0:00]"},
        {"concept": "recursion", "bloom": "remember", "question": "bad", "options": ["a", "b"], "answer": "A",
         "explanation": "e"},
        # Labelled options and a wrong letter: the explanation clearly describes option C.
        {"concept": "base case", "bloom": "understand", "question": "What stops a recursion?",
         "options": ["A) The call stack growing", "B) A loop counter", "C) A base case condition that stops the calls",
                     "D) The compiler"], "answer": "D",
         "explanation": "A base case is the condition that stops the recursive calls [0:06]"}]},
}


def fake_ollama(calls):
    def _fake(messages, *, schema=None, max_tokens=4096):
        name = {id(ai.OUTLINE_SCHEMA): "outline", id(ai.CONCEPTS_SCHEMA): "concepts", id(ai.QUIZ_SCHEMA): "quiz",
                id(ai.PART_SCHEMA): "part"}.get(id(schema), "text")
        calls.append(name)
        if name == "part":
            return json.dumps({"title": "Part", "summary": "sum", "points": ["p [0:00]"], "terms": []})
        return json.dumps(FAKE[name]) if name in FAKE else "Recursion means a function calls itself [0:00]."
    return _fake


def test_ollama_study_pack_is_used_and_repaired(monkeypatch):
    calls = []
    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    monkeypatch.setattr(ai, "_ollama", fake_ollama(calls))
    monkeypatch.setattr(ai, "_ollama_models", lambda: {ai.LLM_MODEL: "sha256:abc"})
    pack, engine = ai.study_pack("Recursion 101", SEGS)
    a = pack["analysis"]
    assert engine == "ollama" and calls == ["outline", "concepts", "quiz"]
    allowed = {"[0:00]", "[0:06]", "[0:11]"}
    assert all(c["loc"] in allowed for c in a["concepts"])                  # [5:55] was replaced by a real locator
    assert a["key_takeaways"][0].endswith(("[0:06]", "[0:00]", "[0:11]"))   # [99:99] too
    assert next(c for c in a["concepts"] if c["term"] == "recursion")["importance"] == 5  # clamped to 1-5
    assert {"source": "base case", "target": "recursion", "relation": "part of"} in a["relations"]
    assert all(r["target"] != "unknown thing" for r in a["relations"])     # edges to unknown terms dropped
    assert "stack overflow" in {g["term"] for g in a["glossary"]}
    assert all(len(q["options"]) == 4 for q in pack["quiz"])                # the malformed question is gone
    base = next(q for q in pack["quiz"] if q["question"] == "What stops a recursion?")
    assert "The call stack growing" in base["options"]                      # "A) " labels stripped
    assert base["options"][base["answer_index"]] == "A base case condition that stops the calls"  # wrong letter corrected
    repairs = pack["provenance"]["repairs"]
    assert repairs["answers_corrected"] == 1 and repairs["questions_dropped"] == 1 and repairs["locators_replaced"] >= 2
    prov = pack["provenance"]
    assert prov["model"] == ai.LLM_MODEL and prov["model_digest"] == "sha256:abc" and prov["options"]["seed"] == ai.SEED
    assert len(prov["input_sha256"]) == 64


def test_long_material_is_condensed_part_by_part(monkeypatch):
    calls = []
    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    monkeypatch.setattr(ai, "_ollama", fake_ollama(calls))
    long = [{"text": "Recursion is when a function calls itself. " * 40, "start": float(i * 60), "page": None} for i in range(12)]
    ai.study_pack("Long lecture", long)
    assert calls.count("part") >= 2 and calls[-3:] == ["outline", "concepts", "quiz"]


def test_model_failure_falls_back_to_offline(monkeypatch):
    def boom(*a, **kw):
        raise ai.AIError("Ollama request failed")

    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    monkeypatch.setattr(ai, "_ollama", boom)
    pack, engine = ai.study_pack("Recursion 101", SEGS)
    assert engine == "offline" and pack["analysis"]["concepts"] and pack["provenance"]["engine"] == "offline"
    reply, engine = ai.chat("what is a base case?", [{"title": "R", "segments": SEGS}], [])
    assert engine == "offline" and "base case" in reply.lower()


def test_engine_selection_is_always_local(monkeypatch):
    monkeypatch.setenv("COMPANION_ENGINE", "auto")
    monkeypatch.setattr(ai, "_ollama_models", lambda: {})
    assert ai.engine_name() == "offline"
    monkeypatch.setattr(ai, "_ollama_models", lambda: {ai.LLM_MODEL: "d"})
    assert ai.engine_name() == "ollama"
    monkeypatch.setattr(ai, "_ollama_models", lambda: {"llama3.2:3b": "d"})  # other projects' models don't count
    assert ai.engine_name() == "offline"
    monkeypatch.setenv("COMPANION_ENGINE", "claude")                      # no cloud engine exists any more
    assert ai.engine_name() == "offline" and ai.status()["local_only"] is True


def test_no_cloud_ai_code_remains():
    """Privacy by construction: no module imports or names a cloud AI SDK."""
    import pathlib
    app_dir = pathlib.Path(ai.__file__).parent
    for source in app_dir.glob("*.py"):
        text = source.read_text(encoding="utf-8").lower()
        assert "anthropic" not in text and "openai" not in text, source.name


def test_chat_sends_whole_small_material_to_the_model(monkeypatch):
    seen = {}

    def capture(messages, *, schema=None, max_tokens=4096):
        seen["system"] = messages[0]["content"]
        return "Recursion is a function calling itself [0:00]."

    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    monkeypatch.setattr(ai, "_ollama", capture)
    reply, engine = ai.chat("what is recursion?", [{"title": "R", "segments": SEGS}], [])
    assert engine == "ollama" and "[0:00] Recursion is when" in seen["system"] and "base case" in seen["system"]


def test_hybrid_search_finds_paraphrases(monkeypatch):
    from app import rag
    vocab = ["function", "itself", "stops", "condition", "overflow", "stack"]

    def fake_embed(texts):
        # A toy semantic space where "halt" and "stops" mean the same thing.
        rows = [[t.lower().replace("halt", "stops").count(w) for w in vocab] for t in texts]
        m = np.asarray(rows, dtype=np.float32) + 1e-3
        return m / np.linalg.norm(m, axis=1, keepdims=True)

    monkeypatch.setattr(rag, "embed", fake_embed)
    src = {"title": "R", "segments": SEGS}
    assert rag.search("what makes it halt?", [src], k=1) == []    # keywords alone: "halt" never appears
    monkeypatch.setattr(rag, "_stored", lambda lesson_id: [
        {"idx": i, "loc": c["loc"], "text": c["text"], "vector": fake_embed([c["text"]])[0].tobytes()}
        for i, c in enumerate(rag.chunks_for(SEGS[1:2]) + rag.chunks_for(SEGS[2:3]))])
    hits = rag.search("what makes it halt?", [{**src, "lesson_id": 1}], k=1)
    assert "stops" in hits[0]["text"]                              # found by meaning, no shared keyword


def test_exports():
    import io
    import zipfile
    from app import exports
    srt = exports.transcript_srt(SEGS)
    assert srt.startswith("1\n00:00:00,000 --> 00:00:06,000\nRecursion")
    assert exports.transcript_txt(SEGS).splitlines()[1] == "[0:06] A base case is the condition that stops the recursion."
    deck = exports.anki_deck(7, "Recursion", [{"id": 1, "concept": "recursion", "front": "What is <recursion>?", "back": "Self-call"}])
    assert "collection.anki2" in zipfile.ZipFile(io.BytesIO(deck)).namelist()
    pack, _ = ai.study_pack("Recursion 101", SEGS)
    report = {"meta": {"title": "Recursion 101 — naïve café", "source_type": "text", "source": "x", "length": "3 lines",
                       "reader": "Priya"}, "analysis": pack["analysis"], "provenance": pack["provenance"],
              "quiz": pack["quiz"], "learner": None}
    assert exports.report_pdf(report)[:5] == b"%PDF-"


def test_prompt_echoes_are_replaced(monkeypatch):
    """A small model sometimes returns the instructions as content ("A paragraph of 4-6 sentences")."""
    echo = {"summary": "A paragraph of 4-6 sentences", "topics": ["Recursion"], "prerequisites": [],
            "difficulty": "beginner", "difficulty_reason": "r", "study_minutes": 10,
            "key_takeaways": ["3-6 key points a student must remember [0:00]"],
            "sections": [{"title": "Chapter title", "loc": "", "end_loc": "[0:11]", "summary": "one sentence",
                          "points": ["p"]}]}

    def fake(messages, *, schema=None, max_tokens=4096):
        if schema is ai.OUTLINE_SCHEMA:
            return json.dumps(echo)
        return fake_ollama([])(messages, schema=schema, max_tokens=max_tokens)

    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    monkeypatch.setattr(ai, "_ollama", fake)
    pack, engine = ai.study_pack("Recursion 101", SEGS)
    a = pack["analysis"]
    assert engine == "ollama"
    assert "paragraph of 4-6" not in a["summary"] and "Recursion" in a["summary"]
    assert all(s["title"] != "Chapter title" for s in a["sections"])
    assert not any("key points a student" in k for k in a["key_takeaways"])
    repairs = pack["provenance"]["repairs"]
    assert repairs["echoes_removed"] >= 2 and {"summary", "chapters", "key_points"} <= set(repairs["topped_up"])


def test_answer_positions_are_shuffled_reproducibly(monkeypatch):
    """A model that always puts the answer at B must not produce a quiz you can pass by always picking B."""
    quiz = {"quiz": [{"concept": "recursion", "bloom": "remember", "question": f"Question number {n}?",
                      "options": [f"wrong {n} one", f"right answer {n}", f"wrong {n} two", f"wrong {n} three"],
                      "answer": "B", "explanation": f"The right answer {n} is correct [0:00]"} for n in range(8)]}

    def fake(messages, *, schema=None, max_tokens=4096):
        if schema is ai.QUIZ_SCHEMA:
            return json.dumps(quiz)
        return fake_ollama([])(messages, schema=schema, max_tokens=max_tokens)

    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    monkeypatch.setattr(ai, "_ollama", fake)
    first, _ = ai.study_pack("Recursion 101", SEGS)
    model_qs = [q for q in first["quiz"] if q["question"].startswith("Question number")]
    assert all(q["options"][q["answer_index"]].startswith("right answer") for q in model_qs)
    assert len({q["answer_index"] for q in model_qs}) >= 3                  # answers spread over positions
    again, _ = ai.study_pack("Recursion 101", SEGS)
    assert [q["options"] for q in again["quiz"]] == [q["options"] for q in first["quiz"]]  # reproducible
