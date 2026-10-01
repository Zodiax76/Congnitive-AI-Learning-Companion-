"""Phase 4: semantic chunking. Structural segmentation, then semantic segmentation, then chunk
creation, then metadata attachment (document_id, lecture_id, chapter_id, page_number,
timestamp_start/end, source_type, topic).

The documents are the Phase 4 test notes (generated with fpdf2) and transcripts written out here,
so every expected section, cut and field is known.
"""
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from companion import ai, chunking, ingest, offline, speech
from conftest import drain, ready_lesson, ready_sample
from platform_core import db, models, security, vectors
from services.learning import pipeline, store
from services.rag.app import app as rag_app, chunks_for
from test_documents import Notes, build, lecture
from test_ingestion import upload
from test_speech import ASTRONOMY, NETWORKS, PHOTOSYNTHESIS, three_topics, timed

REQUIRED = ("document_id", "lecture_id", "chapter_id", "page_number", "timestamp_start", "timestamp_end",
            "source_type", "topic")


def words_of(chunks):
    return " ".join(c["text"] for c in chunks).split()


def para(text, page=1, block=1, path=None, kind="paragraph"):
    return {"text": text, "start": None, "page": page, "block": block, "kind": kind, "heading_path": path or []}


@pytest.fixture
def notes(tmp_path):
    return build(tmp_path, lecture, header_text="PHY201 Thermodynamics - Lecture notes")


# ---------------------------------------------------------------- structural segmentation (PDF)

def test_document_chunks_follow_its_headings(notes):
    segments, _ = notes
    chunks = chunking.chunk(segments, {"document_id": "sha256:abc", "lecture_id": 5, "source_type": "pdf"})
    # One chunk per section. The title "Thermodynamics" opens every path, so chapters are the next level.
    assert [(c["chapter_id"], c["chapter"], c["topic"], c["page_number"]) for c in chunks] == [
        ("5:1", "1 Entropy", "1 Entropy", 1), ("5:1", "1 Entropy", "1.1 Microstates", 1),
        ("5:2", "2 Heat engines", "2 Heat engines", 2), ("5:2", "2 Heat engines", "Key terms", 2),
        ("5:3", "References", "References", 3)]
    # A heading with no text of its own (the title) goes with the section under it; every heading
    # opens the chunk holding its text.
    assert chunks[0]["text"].startswith("Thermodynamics\n1 Entropy\nEntropy measures")
    assert chunks[1]["text"].startswith("1.1 Microstates\nThree facts") and chunks[4]["text"].startswith("References\n[1]")
    assert chunks[1]["section_path"] == ["Thermodynamics", "1 Entropy", "1.1 Microstates"]
    assert chunks[1]["kinds"] == ["heading", "list", "paragraph", "table"]
    assert chunks[2]["kinds"] == ["figure", "heading", "paragraph"]
    # Metadata attached to every chunk, in the shape the brief names.
    for c in chunks:
        assert all(k in c for k in REQUIRED)
        assert (c["document_id"], c["lecture_id"], c["source_type"]) == ("sha256:abc", 5, "pdf")
        assert c["timestamp_start"] is None and c["timestamp_end"] is None
        assert c["loc"] == f"[p. {c['page_number']}]" == c["end_loc"] and c["page_label"] == str(c["page_number"])
    assert [c["idx"] for c in chunks] == list(range(5))


def test_tables_lists_and_references_are_never_cut(notes):
    segments, _ = notes
    chunks = chunking.chunk(segments)
    for seg in segments:
        if seg["kind"] in chunking.ATOMIC:
            assert sum(seg["text"] in c["text"] for c in chunks) == 1, seg["text"][:40]
    joined = "\n".join(c["text"] for c in chunks)
    assert "Table 1: Specific heats of common gases\nGas | Cp (kJ/kg K) | Cv (kJ/kg K)" in joined
    assert "Page 2 of 3" not in joined and "PHY201" not in joined      # page furniture never reaches search


def test_every_word_is_kept_once_and_in_order(notes):
    segments, _ = notes
    assert words_of(chunking.chunk(segments)) == " ".join(s["text"] for s in segments).split()


def test_a_heading_at_the_foot_of_a_page_goes_with_its_text():
    body = "Gibbs energy decides whether a reaction is spontaneous at constant temperature and pressure."
    segments = [para("Enthalpy is the heat content of a system at constant pressure.", 1, 1, ["Enthalpy"]),
                para("Gibbs energy", 1, 2, ["Gibbs energy"], kind="heading"),
                para(body, 2, 1, ["Gibbs energy"])]
    chunks = chunking.chunk(segments)
    assert len(chunks) == 2
    assert chunks[1]["text"] == f"Gibbs energy\n{body}"
    assert chunks[1]["page_number"] == 2 and chunks[1]["loc"] == "[p. 2]"   # the citation names where the text is


def test_a_section_running_over_a_page_break_is_cut_there():
    path = ["Entropy"]
    segments = [para("Entropy is a measure of disorder and it keeps", 1, 1, path),
                para("increasing on the next page.", 2, 1, path)]
    chunks = chunking.chunk(segments)
    assert [(c["page_number"], c["topic"]) for c in chunks] == [(1, "Entropy"), (2, "Entropy")]


def test_a_lone_title_is_a_chapter_when_nothing_else_varies():
    segments = [para("Notes", 1, 1, ["Notes"], kind="heading"), para("Only one section here.", 1, 2, ["Notes"])]
    chunks = chunking.chunk(segments, {"lecture_id": 1})
    assert [(c["chapter_id"], c["topic"], c["text"]) for c in chunks] == [("1:1", "Notes", "Notes\nOnly one section here.")]


def test_text_before_the_first_heading_has_no_chapter():
    segments = [para("A preface before any heading.", 1, 1, []), para("Part A", 1, 2, ["Part A"], kind="heading"),
                para("Body of part A.", 1, 3, ["Part A"]), para("Part B", 1, 4, ["Part B"], kind="heading"),
                para("Body of part B.", 1, 5, ["Part B"])]
    chunks = chunking.chunk(segments)
    assert [(c["chapter_id"], c["topic"]) for c in chunks] == [(None, None), ("1", "Part A"), ("2", "Part B")]


# ---------------------------------------------------------------- semantic segmentation

def test_a_long_section_is_cut_where_its_topic_changes():
    """Two topics of ~110 words in one untitled text: the cut falls exactly between them, not at
    the 120th word as the fixed-size chunker cut it."""
    segments = [{"text": line, "start": None, "page": None} for line in NETWORKS + PHOTOSYNTHESIS]
    first_topic = len(" ".join(NETWORKS).split())
    assert sum(len(s["text"].split()) for s in segments) > chunking.MAX_WORDS
    chunks = chunking.chunk(segments)
    assert len(chunks) == 2
    assert chunks[0]["text"] == " ".join(NETWORKS) and chunks[1]["text"] == " ".join(PHOTOSYNTHESIS)
    fixed = offline.build_chunks(offline.build_units(segments))
    assert len(fixed[0]["text"].split()) != first_topic                  # the old cut split a topic


def test_the_topic_change_wins_over_the_target_size():
    """74 words on networks, then 157 on photosynthesis: a size-only cut would fall inside the second
    topic (near word 120); the cut is at the change of topic instead."""
    first, second = NETWORKS[:6], PHOTOSYNTHESIS + PHOTOSYNTHESIS[::-1][1:6]
    chunks = chunking.chunk([{"text": line, "start": None, "page": None} for line in first + second])
    assert [c["text"] for c in chunks] == [" ".join(first), " ".join(second)]


def test_passage_sizes_stay_within_bounds():
    lines = (NETWORKS + PHOTOSYNTHESIS + ASTRONOMY) * 3
    chunks = chunking.chunk([{"text": line, "start": None, "page": None} for line in lines])
    sizes = [c["words"] for c in chunks]
    assert len(chunks) >= 4 and max(sizes) <= chunking.MAX_WORDS and min(sizes) >= chunking.MIN_WORDS
    assert words_of(chunks) == " ".join(lines).split()
    assert sizes == [len(c["text"].split()) for c in chunks]


def test_a_section_short_enough_is_one_passage():
    lines = NETWORKS[:6]
    chunks = chunking.chunk([{"text": line, "start": None, "page": None} for line in lines])
    assert len(chunks) == 1 and chunks[0]["text"] == " ".join(lines)


def test_an_oversized_table_is_split_without_losing_rows():
    rows = [f"Gas {i} | {i}.005 | {i}.718 | inert at room temperature" for i in range(60)]
    table = para("\n".join(rows), kind="table", path=["Data"])
    chunks = chunking.chunk([table])
    assert len(chunks) > 1 and all(c["words"] <= chunking.MAX_WORDS for c in chunks)
    assert words_of(chunks) == table["text"].split()


def test_no_cut_follows_a_heading_directly():
    """A heading opens its run and no piece may be shorter than MIN_WORDS, so it keeps its text."""
    lines = NETWORKS + PHOTOSYNTHESIS
    segments = [para("Overview", 1, 1, ["Overview"], kind="heading")] + [
        para(line, 1, i + 2, ["Overview"]) for i, line in enumerate(lines)]
    chunks = chunking.chunk(segments)
    assert all(c["text"].split("\n")[-1] != "Overview" for c in chunks)
    assert chunks[0]["text"].startswith("Overview\n")


# ---------------------------------------------------------------- timed transcripts

def test_transcript_chunks_follow_the_speech_outline():
    segments, starts = three_topics()
    outline = speech.outline(segments)
    assert len(outline) == 3
    chunks = chunking.chunk(segments, {"lecture_id": 9, "source_type": "audio", "document_id": "sha256:f00"}, outline)
    titles = [o["title"] for o in outline]
    assert [c["topic"] for c in chunks] == sorted((c["topic"] for c in chunks), key=titles.index)
    assert {c["chapter_id"] for c in chunks} == {"9:1", "9:2", "9:3"}
    for c in chunks:
        section = outline[int(c["chapter_id"].split(":")[1]) - 1]
        assert c["topic"] == c["chapter"] == section["title"]
        assert section["start"] <= c["timestamp_start"] < c["timestamp_end"] <= section["end"] + 1e-6   # never crosses a topic
        assert c["loc"] == f"[{ingest.fmt_time(c['timestamp_start'])}]"
        assert c["page_number"] is None and c["source_type"] == "audio"
    assert chunks[-1]["timestamp_end"] == segments[-1]["end"]                # ends where the last caption does
    assert words_of(chunks) == " ".join(s["text"] for s in segments).split()


def test_transcript_without_end_times_ends_at_the_next_caption():
    segments = [{"text": t, "start": float(i * 4), "page": None} for i, t in enumerate(NETWORKS[:4])]
    chunks = chunking.chunk(segments, outline=[{"start": 0.0, "end": 16.0, "title": "Networks"}])
    assert [(c["timestamp_start"], c["timestamp_end"], c["topic"]) for c in chunks] == [(0.0, 12.0, "Networks")]


def test_transcript_with_no_outline_is_one_section():
    chunks = chunking.chunk(timed(NETWORKS))
    assert len(chunks) == 1 and chunks[0]["chapter_id"] is None and chunks[0]["topic"] is None
    assert chunks[0]["timestamp_start"] == 0.0 and chunks[0]["loc"] == "[0:00]"


def test_captions_before_the_first_section_join_it():
    segments = timed(["An early word before the chapters start."] + NETWORKS[:3], start=2.0)
    outline = [{"start": 5.0, "end": 30.0, "title": "Chapter A"}, {"start": 30.0, "end": 60.0, "title": "Chapter B"}]
    chunks = chunking.chunk(segments, outline=outline)
    assert [c["topic"] for c in chunks] == ["Chapter A"] and chunks[0]["timestamp_start"] == 2.0


def test_speakers_are_listed_on_their_chunks():
    segments = timed(NETWORKS[:3])
    segments[0]["speaker"], segments[2]["speaker"] = "Dr Rao", "Sam"
    assert chunking.chunk(segments)[0]["speakers"] == ["Dr Rao", "Sam"]


# ---------------------------------------------------------------- metadata helpers and edge cases

@pytest.mark.parametrize("args, expected", [
    (("pdf", "ab/cd.bin", "0123456789abcdef0123", 4), "sha256:0123456789abcdef"),
    (("youtube", "dQw4w9WgXcQ", "", 4), "youtube:dQw4w9WgXcQ"),
    (("sample", "intro_to_ml", "", 4), "sample:intro_to_ml"),
    (("text", "x", "", 4), "lesson:4"),
    ((None, None, None, None), None),
])
def test_document_ids(args, expected):
    assert chunking.document_id(*args) == expected


def test_embedding_text_adds_the_section_path_only_when_missing():
    plain = {"text": "It is measured in joules per kelvin.", "section_path": ["Thermodynamics", "1 Entropy"]}
    assert chunking.embedding_text(plain) == "Thermodynamics › 1 Entropy\nIt is measured in joules per kelvin."
    headed = {"text": "1 Entropy\nIt is measured in joules per kelvin.", "section_path": ["Thermodynamics", "1 Entropy"]}
    assert chunking.embedding_text(headed) == headed["text"]
    assert chunking.embedding_text({"text": "No sections.", "section_path": []}) == "No sections."


def test_empty_and_blank_input():
    assert chunking.chunk([]) == []
    assert chunking.chunk([{"text": "   ", "start": None, "page": 1}]) == []
    assert chunking.summary([]) == {"version": chunking.CHUNKER_VERSION, "chunks": 0, "chapters": 0, "topics": 0,
                                    "median_words": 0, "max_words": 0}


def test_chunking_is_deterministic(notes):
    segments, _ = notes
    assert chunking.chunk(segments) == chunking.chunk(json.loads(json.dumps(segments)))


def test_the_vector_store_keeps_every_metadata_field():
    assert vectors.META == chunking.META_FIELDS


# ---------------------------------------------------------------- RAG service, vector stores, chat

class ToyEmbedder(models.Embedder):
    name = "toy"
    vocab = ["entropy", "heat", "engine", "gas", "reference", "microstate", "joules"]

    def __init__(self):
        self.seen = []

    def available(self):
        return True

    def embed(self, texts):
        self.seen += texts
        m = np.asarray([[t.lower().count(w) for w in self.vocab] for t in texts], dtype=np.float32) + 1e-3
        return m / np.linalg.norm(m, axis=1, keepdims=True)


def test_indexed_passages_and_search_hits_carry_their_metadata(notes):
    segments, _ = notes
    rag = TestClient(rag_app)
    headers = {"X-Service-Token": security.issue_service_token("test")}
    toy = ToyEmbedder()
    models.use("embedder", toy)
    try:
        r = rag.post("/internal/index", headers=headers, json={
            "lesson_id": 91001, "segments": segments, "context": {"document_id": "sha256:feed", "source_type": "pdf"}}).json()
        assert r["indexed"] == 5 and r["chunking"]["chunks"] == 5 and r["chunking"]["chapters"] == 3
        assert toy.seen == [c["text"] for c in chunks_for(segments)]   # each opens with its heading: nothing added
        stored = vectors.store().passages(91001)
        assert [(p["chapter_id"], p["topic"], p["page_number"]) for p in stored][:2] == [
            ("91001:1", "1 Entropy", 1), ("91001:1", "1.1 Microstates", 1)]
        hits = rag.post("/internal/search", headers=headers, json={
            "question": "heat engine", "k": 2, "sources": [{"lesson_id": 91001, "title": "Notes"}]}).json()
        assert hits["mode"] == "hybrid" and hits["hits"][0]["topic"] == "2 Heat engines"
        top = hits["hits"][0]
        assert (top["document_id"], top["lecture_id"], top["chapter_id"], top["source_type"], top["page_number"]) == (
            "sha256:feed", 91001, "91001:2", "pdf", 2)
    finally:
        rag.post("/internal/index/91001/delete", headers=headers)
        models.reset()


def test_index_reports_chunking_without_an_embedding_model(notes):
    segments, _ = notes
    rag = TestClient(rag_app)
    headers = {"X-Service-Token": security.issue_service_token("test")}
    r = rag.post("/internal/index", headers=headers, json={"lesson_id": 91002, "segments": segments}).json()
    assert r["indexed"] == 0 and r["reason"] == "embedding model unavailable" and r["chunking"]["chunks"] == 5
    empty = rag.post("/internal/index", headers=headers, json={"lesson_id": 91003, "segments": []}).json()
    assert empty == {"indexed": 0, "chunking": chunking.summary([]), "reason": "no text"}


def test_keyword_search_of_an_unindexed_lesson_has_metadata_too(notes):
    segments, _ = notes
    hits = chunks_for(segments, {"lecture_id": 3})
    assert hits[4]["topic"] == "References" and hits[4]["chapter_id"] == "3:3"
    rag = TestClient(rag_app)
    headers = {"X-Service-Token": security.issue_service_token("test")}
    found = rag.post("/internal/search", headers=headers, json={
        "question": "Clausius mechanical theory of heat", "k": 1,
        "sources": [{"lesson_id": 91004, "title": "Notes", "segments": segments}]}).json()
    assert found["mode"] == "keywords" and found["hits"][0]["topic"] == "References"
    assert found["hits"][0]["lecture_id"] == 91004


def test_the_sqlite_vector_store_keeps_metadata(monkeypatch):
    sqlite = vectors.SqliteStore()
    chunk = chunking.chunk([para("Entropy rises.", 4, 1, ["Thermo", "1 Entropy"])], {"lecture_id": 77, "source_type": "pdf"})[0]
    sqlite.upsert(77, [{**chunk, "vector": np.ones(3, dtype=np.float32) / np.sqrt(3)}])
    try:
        (stored,) = sqlite.passages(77)
        assert (stored["topic"], stored["chapter_id"], stored["page_number"], stored["section_path"]) == (
            "1 Entropy", "77:1", 4, ["Thermo", "1 Entropy"])
        assert "meta" not in stored
        (hit,) = sqlite.search(np.ones(3) / np.sqrt(3), [77], 1)
        assert hit["topic"] == "1 Entropy" and hit["lecture_id"] == 77 and hit["score"] == pytest.approx(1.0, abs=1e-5)
    finally:
        sqlite.delete(77)


def test_sqlite_passages_from_before_chunk_metadata_still_load():
    sqlite = vectors.SqliteStore()
    with db.connect(sqlite.path) as conn:
        conn.execute("INSERT OR REPLACE INTO passages (lesson_id, idx, loc, text, vector) VALUES (?,?,?,?,?)",
                     (78, 0, "[0:00]", "old passage", np.zeros(3, dtype=np.float32).tobytes()))
    try:
        (old,) = sqlite.passages(78)
        assert old["text"] == "old passage" and old.get("topic") is None
    finally:
        sqlite.delete(78)


def test_chat_passages_name_their_topic():
    hits = [{"title": "Notes", "loc": "[p. 2]", "text": "A heat engine…", "topic": 'The "Carnot" cycle'},
            {"title": "Notes", "loc": "[0:10]", "text": "Untitled passage", "topic": None}]
    big = [{"title": "Notes", "segments": [{"text": "word " * 40_000, "start": None, "page": 1}]}]
    material = ai._chat_material("heat", big, lambda q, k: hits)
    assert '<passage title="Notes" topic="The \'Carnot\' cycle">\n[p. 2] A heat engine…' in material
    assert '<passage title="Notes">\n[0:10] Untitled passage' in material


def test_keyword_fallback_retrieval_uses_semantic_chunks(notes):
    segments, _ = notes
    hits = ai._keyword_retrieve("Boltzmann microstate", [{"title": "Notes", "segments": segments}], 1)
    assert hits[0]["topic"] == "1.1 Microstates" and hits[0]["loc"] == "[p. 1]"


# ---------------------------------------------------------------- pipeline

def notes_pdf() -> bytes:
    pdf = Notes(header_text="PHY201 Thermodynamics - Lecture notes")
    lecture(pdf)
    return bytes(pdf.output())


def test_an_uploaded_pdf_records_its_chunking(new_user):
    client = new_user()
    lesson = ready_lesson(client, upload(client, "notes.pdf", notes_pdf()))
    assert lesson["status"] == "ready", lesson["status_detail"]
    c = lesson["source_meta"]["chunking"]
    assert (c["version"], c["chunks"], c["chapters"], c["topics"]) == (chunking.CHUNKER_VERSION, 5, 3, 5)
    assert c["document_id"] == f"sha256:{lesson['source_sha256'][:16]}"


def test_a_transcript_lesson_is_chunked_by_its_outline(new_user):
    client = new_user()
    lesson = ready_sample(client)
    c = lesson["source_meta"]["chunking"]
    outline = lesson["source_meta"]["speech"]["outline"]
    assert c["chapters"] == len(outline) == 5 and c["document_id"] == "sample:intro_to_ml"


def test_stale_indexes_are_rebuilt_without_touching_the_lesson(new_user, monkeypatch):
    client = new_user()
    lesson = ready_sample(client)
    before = client.get(f"/api/lessons/{lesson['id']}").json()
    with db.connect(store.DB) as conn:   # as indexed by Phase 3: no chunking record
        meta = db.loads(db.one(conn, "SELECT source_meta FROM lessons WHERE id=?", lesson["id"])["source_meta"], {})
        meta.pop("chunking")
        conn.execute("UPDATE lessons SET source_meta=? WHERE id=?", (json.dumps(meta), lesson["id"]))
    drain()                                   # nothing else pending
    statuses = []
    real = store.set_status
    monkeypatch.setattr(store, "set_status", lambda lid, status, detail="": (statuses.append((lid, status)), real(lid, status, detail)))
    assert pipeline.reindex_stale() >= 1
    assert pipeline.reindex_stale() == 0      # already queued: not queued twice
    drain()
    after = client.get(f"/api/lessons/{lesson['id']}").json()
    assert after["source_meta"]["chunking"]["version"] == chunking.CHUNKER_VERSION
    assert after["status"] == "ready" and not [s for s in statuses if s[0] == lesson["id"]]   # never shown as re-indexing
    assert before["analysis"] and before["quiz"]
    assert after["analysis"] == before["analysis"] and after["quiz"] == before["quiz"]          # study kit kept
    assert pipeline.reindex_stale() == 0      # up to date now


def test_lessons_without_text_or_not_ready_are_not_reindexed(new_user):
    client = new_user()
    lesson = ready_sample(client)
    with db.connect(store.DB) as conn:
        conn.execute("UPDATE lessons SET status='failed', source_meta='{}' WHERE id=?", (lesson["id"],))
    assert pipeline.reindex_stale() == 0
