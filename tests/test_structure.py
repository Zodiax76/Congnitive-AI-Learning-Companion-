"""Brief §4: speech and document intelligence, and semantic chunking with metadata."""
import hashlib
import io

import numpy as np
import pytest

from companion import chunking, docstructure, ingest, pdfdoc, transcript
from conftest import ready_lesson, ready_sample
from platform_core import db, models, vectors
from sample_docs import lecture_notes_pdf
from services.learning import store as learning_store
from services.learning.pipeline import sample_segments


class FakeEmbedder(models.Embedder):
    """Deterministic bag-of-words vectors: similar wording, similar vector. Stands in for Ollama."""
    name, dimensions = "fake-embedder", 64

    def available(self):
        return True

    def embed(self, texts):
        out = np.zeros((len(texts), self.dimensions), dtype=np.float32)
        for i, t in enumerate(texts):
            for w in t.lower().split():
                out[i, int(hashlib.md5(w.strip(".,;:").encode()).hexdigest(), 16) % self.dimensions] += 1
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        return out / np.where(norms == 0, 1, norms)


@pytest.fixture
def embedder():
    fake = FakeEmbedder()
    models.use("embedder", fake)
    yield fake
    models.reset()


def upload(client, name, data):
    return client.post("/api/lessons/upload", files={"file": (name, data, "application/octet-stream")})


# ---------------------------------------------------------------- speech processing

def test_transcript_normalisation_and_segment_detection():
    raw = [{"text": "um so today we will we will look at", "start": 0.0, "end": 2.0},
           {"text": "the transport layer.", "start": 2.0, "end": 3.5},          # completes the sentence
           {"text": "it has two protocols", "start": 3.6, "end": 5.0},
           {"text": "[Music]", "start": 5.0, "end": 9.0},
           {"text": "after the break", "start": 9.5, "end": 11.0}]               # a 4.5 s pause before it
    segs, info = transcript.process(raw, "captions")
    assert [s["text"] for s in segs] == ["So today we will look at the transport layer.", "It has two protocols",
                                         "After the break"]
    assert (segs[0]["start"], segs[0]["end"]) == (0.0, 3.5)
    assert segs[0]["raw"].startswith("um so today")                            # the original is kept
    assert info["raw_segments"] == 5 and info["segments"] == 3
    assert transcript.normalize("This is is a test test of the the system , uh, right ?") == "This is a test of the system, right?"


def test_speakers_come_from_the_source_only():
    marked = [{"text": ">> can you explain TCP?", "start": 0.0, "end": 2.0},
              {"text": ">> sure, it is reliable.", "start": 2.5, "end": 4.0}]
    segs, info = transcript.process(marked, "captions")
    assert [s.get("turn") for s in segs] == [1, 2] and not any(s.get("speaker") for s in segs)   # changes, not names
    assert info["speaker_turns"] == 2 and info["speakers"] == []
    named = [{"text": "<v Anna>It uses a handshake.", "start": 0.0}, {"text": "DR SMITH: Exactly right.", "start": 2.0}]
    segs, info = transcript.process(named, "subtitles")
    assert [s["speaker"] for s in segs] == ["Anna", "Dr Smith"] and info["speakers"] == ["Anna", "Dr Smith"]
    _segs, info = transcript.process([{"text": "Hello there.", "start": 0.0, "end": 1.0}], "whisper")
    assert "Whisper does not identify speakers" in info["speaker_source"]


def test_vtt_voice_tags_survive_upload(new_user):
    client = new_user()
    vtt = ("WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n<v Prof. Rao>A stack is last in, first out.\n\n"
           "00:00:05.000 --> 00:00:08.000\n<v Student>And a queue is first in, first out?\n")
    lesson = ready_lesson(client, upload(client, "ds.vtt", vtt.encode()))
    assert lesson["status"] == "ready", lesson["status_detail"]
    assert [(s["speaker"], s["text"]) for s in lesson["segments"]] == [
        ("Prof. Rao", "A stack is last in, first out."), ("Student", "And a queue is first in, first out?")]
    assert lesson["source_meta"]["speech"]["speakers"] == ["Prof. Rao", "Student"]


# ---------------------------------------------------------------- document processing

@pytest.fixture(scope="module")
def notes(tmp_path_factory):
    path = tmp_path_factory.mktemp("docs") / "notes.pdf"
    path.write_bytes(lecture_notes_pdf())
    return pdfdoc.extract(path)


def test_pdf_structure_is_recognised(notes):
    segs, info = notes
    kinds = [(s["page"], s["kind"]) for s in segs]
    assert kinds == [(1, "heading"), (1, "paragraph"), (1, "paragraph"), (1, "heading"), (1, "list"), (1, "figure"),
                     (2, "heading"), (2, "paragraph"), (2, "heading"), (2, "list"), (2, "table"), (2, "paragraph"),
                     (3, "heading"), (3, "paragraph"), (3, "paragraph"), (3, "heading"),
                     (3, "reference"), (3, "reference"), (3, "reference")]
    headings = [(s["text"], s["level"]) for s in segs if s["kind"] == "heading"]
    assert headings == [("1 Introduction to the Transport Layer", 1), ("1.1 Services of the transport layer", 2),
                        ("2 TCP and UDP Compared", 1), ("2.1 Steps of the three-way handshake", 2),
                        ("3 Flow Control and Congestion Control", 1), ("References", 1)]
    sections = {s["id"]: s for s in info["structure"]["sections"]}
    assert sections["s2"]["parent"] == "s1" and sections["s4"]["parent"] == "s3"
    lists = [s for s in segs if s["kind"] == "list"]
    assert len(lists[0]["items"]) == 3 and not lists[0]["ordered"] and lists[1]["ordered"]
    assert lists[1]["items"][0] == "The client sends a SYN segment with its initial sequence number."
    table = next(s for s in segs if s["kind"] == "table")
    assert table["rows"][0] == ["Property", "TCP", "UDP"] and table["rows"][4] == ["Header size", "20 bytes", "8 bytes"]
    assert table["caption"] == "Table 1: TCP and UDP compared." and "Header size: TCP 20 bytes; UDP 8 bytes." in table["text"]
    figure = next(s for s in segs if s["kind"] == "figure")
    assert figure["caption"] == "Figure 1: The layers of the Internet protocol stack." and figure["section"] == "s2"
    refs = [s["text"] for s in segs if s["kind"] == "reference"]
    assert len(refs) == 3 and refs[1].startswith("[2] Postel")


def test_page_furniture_is_removed_and_kept_as_labels(notes):
    segs, info = notes
    st = info["structure"]
    assert st["page_labels"] == {1: "1", 2: "2", 3: "3"}
    assert st["running_headers_removed"] == ["computer networks - lecture notes"]
    assert not any("Lecture Notes" in s["text"] or s["text"].startswith("Page ") for s in segs)
    assert all(s["page_label"] == str(s["page"]) for s in segs)


def test_list_items_and_captions_without_layout_signals():
    def line(text, y, size=11.0, bold=False, x=0.1):
        return {"text": text, "bbox": [x, y, 0.9, y + 0.015], "size": size, "bold": bold, "italic": False}

    page = {"number": 1, "method": "text", "width": 595, "height": 842, "tables": [], "figures": [],
            "lines": [line("Key ideas", 0.1, bold=True), line("• Encapsulation hides the header.", 0.13),
                      line("• Each layer adds its own header.", 0.15), line("A plain closing sentence.", 0.2),
                      line("vii", 0.96)]}
    segs, info = docstructure.build([page])
    assert [s["kind"] for s in segs] == ["heading", "list", "paragraph"]
    assert segs[1]["items"] == ["Encapsulation hides the header.", "Each layer adds its own header."]
    assert info["page_labels"] == {1: "vii"}


def test_markdown_headings_become_sections():
    md = "# Sorting\n\nSorting puts items in order.\n\n## Merge sort\n\nMerge sort splits and merges.\n- It is stable.\n"
    segs = ingest.text_segments(md)
    assert [(s["kind"], s.get("section"), s["text"]) for s in segs] == [
        ("heading", "s1", "Sorting"), ("paragraph", "s1", "Sorting puts items in order."),
        ("heading", "s2", "Merge sort"), ("paragraph", "s2", "Merge sort splits and merges. It is stable.")]
    assert ingest.text_segments("Just text.\n\nMore text.")[0] == {"text": "Just text.", "start": None, "page": None}


# ---------------------------------------------------------------- semantic chunking

def test_pdf_chunks_follow_sections_and_carry_metadata(notes):
    segs, _ = notes
    chunks, st = chunking.analyse(segs, "pdf", lesson_id=7, document_id="doc-abc")
    assert st["segmentation"] == "heading" and st["method"] == "lexical"
    # References are not a chapter of their own: they belong to the last chapter.
    assert [(c["section_id"], c["chapter_id"]) for c in chunks] == [("s1", "s1"), ("s2", "s1"), ("s3", "s3"), ("s4", "s3"),
                                                                  ("s5", "s5"), ("s6", "s5")]
    c = chunks[1]
    for key in ("chunk_id", "document_id", "lecture_id", "chapter_id", "page_number", "timestamp_start", "timestamp_end",
                "source_type", "topic"):
        assert key in c, key
    assert (c["document_id"], c["lecture_id"], c["source_type"], c["page_number"]) == ("doc-abc", 7, "pdf", 1)
    assert c["topic"] == "1.1 Services of the transport layer" and not c["text"].startswith("1.1")   # heading is the topic
    assert "Figure 1" in c["text"]                                                               # the caption is searchable
    assert all(c["page_number"] == c["page_end"] for c in chunks)


def test_lectures_are_divided_into_time_ranged_topics():
    _title, segs = sample_segments()
    chunks, st = chunking.analyse(segs, "sample", lesson_id=1)
    topics = st["sections"]
    assert st["segmentation"] == "topic" and len(topics) >= 2
    assert topics[0]["start"] == 0.0 and all(a["end"] <= b["start"] for a, b in zip(topics, topics[1:]))
    assert sum(t["words"] for t in topics) == sum(len(s["text"].split()) for s in segs)
    for c in chunks:                                           # a chunk stays inside its topic
        topic = next(t for t in topics if t["id"] == c["chapter_id"])
        assert topic["start"] <= c["timestamp_start"] <= c["timestamp_end"] <= topic["end"]
        assert chunking.MIN_WORDS // 2 <= c["words"] <= chunking.MAX_WORDS


def test_embedding_and_lexical_segmentation(embedder):
    _title, segs = sample_segments()
    _chunks, st = chunking.analyse(segs, "sample", embed=embedder.embed)
    assert st["method"] == "embedding"

    def broken(texts):
        raise models.ModelError("embedding server went away")

    _chunks, st = chunking.analyse(segs, "sample", embed=broken)      # falls back instead of failing
    assert st["method"] == "lexical"


def test_index_stores_chunk_metadata_and_structure(new_user, embedder):
    client = new_user()
    lesson = ready_lesson(client, upload(client, "notes.pdf", lecture_notes_pdf()))
    assert lesson["status"] == "ready", lesson["status_detail"]
    st = lesson["structure"]
    assert st["segmentation"] == "heading" and [s["title"] for s in st["sections"]][:2] == [
        "1 Introduction to the Transport Layer", "1.1 Services of the transport layer"]
    data = client.get(f"/api/lessons/{lesson['id']}/passages").json()
    assert data["indexed"] and len(data["passages"]) == st["chunks"]
    stored = data["passages"][3]
    assert stored["chapter_id"] == "s3" and stored["section_id"] == "s4" and stored["lecture_id"] == lesson["id"]
    assert stored["document_id"].startswith("doc-") and stored["source_type"] == "pdf"
    hits = vectors.store().search(embedder.embed(["three-way handshake SYN ACK"])[0], [lesson["id"]], 3)
    assert hits and hits[0]["chapter_id"] == "s3" and hits[0]["topic"]


def test_sample_lesson_has_topics_without_an_embedder(new_user):
    client = new_user()
    lesson = ready_sample(client)
    st = lesson["structure"]
    assert st["segmentation"] == "topic" and st["method"] == "lexical" and len(st["sections"]) >= 2
    data = client.get(f"/api/lessons/{lesson['id']}/passages").json()     # not indexed: computed on the fly
    assert not data["indexed"] and len(data["passages"]) == st["chunks"]
    assert data["passages"][0]["timestamp_start"] == 0.0 and data["passages"][0]["chapter_id"] == "t1"


def test_phase3_database_gets_structure_column(tmp_path):
    path = tmp_path / "learning.db"
    db.init(path, """CREATE TABLE lessons (id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL, title TEXT NOT NULL,
                     source_type TEXT NOT NULL, source_ref TEXT NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL,
                     source_meta TEXT NOT NULL DEFAULT '{}');
                     INSERT INTO lessons (id, owner_id, title, source_type, source_ref, status, created_at)
                     VALUES (1, 1, 'Old', 'pdf', 'lessons/x.pdf', 'ready', 0);""")
    db.init(path, learning_store.SCHEMA, learning_store.MIGRATIONS)
    with db.connect(path) as conn:
        assert db.one(conn, "SELECT structure FROM lessons WHERE id=1")["structure"] == "{}"


def test_sqlite_vector_store_keeps_metadata(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPANION_DATA_DIR", str(tmp_path))
    store = vectors.SqliteStore()
    store.upsert(5, [{"idx": 0, "loc": "[p. 2]", "text": "TCP", "vector": np.ones(4) / 2, "end_loc": "[p. 2]", "page": 2,
                      "chapter_id": "s3", "topic": "TCP and UDP", "timestamp_start": None}])
    stored = store.passages(5)[0]
    assert stored["chapter_id"] == "s3" and stored["topic"] == "TCP and UDP" and stored["page"] == 2
    assert store.search(np.ones(4) / 2, [5], 1)[0]["chapter_id"] == "s3"
