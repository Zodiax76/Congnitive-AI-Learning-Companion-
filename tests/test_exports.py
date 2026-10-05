"""Brief §13: the study guide PDF and the Anki export with the brief's fields."""
import io
import json
import sqlite3
import tempfile
import zipfile
from pathlib import Path

from pypdf import PdfReader

from companion import exports
from conftest import connect, ready_sample

CARDS = [{"id": 1, "concept": "Gradient descent", "front": "What does gradient descent do?", "back": "Walks downhill on the loss",
          "bloom": "understand", "chapter_id": "c2", "loc": "[2:20]"},
         {"id": 2, "concept": "Overfitting", "front": "Judge: is a 99% training score good?", "back": "Not if test accuracy drops",
          "bloom": "evaluate", "chapter_id": "c3", "loc": "[p. 4]"}]
SOURCE = {"title": "Intro to ML", "url": "https://www.youtube.com/watch?v=abc123DEF45"}


def _pdf_text(data: bytes) -> str:
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(data)).pages)


def test_anki_notes_carry_the_brief_fields():
    notes = exports.anki_notes("Intro to ML", CARDS, {"c2": "Training a model", "c3": "Generalisation"}, SOURCE)
    first, second = notes
    assert first["chapter"] == "Training a model" and first["difficulty"] == "easy"            # understand → easy
    assert second["difficulty"] == "hard"                                                        # evaluate → hard
    assert first["source"] == "Intro to ML, at 2:20" and first["link"].endswith("&t=140s")      # a link to that moment
    assert second["source"] == "Intro to ML, page 4" and second["link"] == ""
    assert {"cognitive-companion", "concept::gradient-descent", "bloom::understand", "difficulty::easy",
            "chapter::training-a-model", "lesson::intro-to-ml"} <= set(first["tags"])
    assert all(" " not in t for n in notes for t in n["tags"])                                   # Anki tags have no spaces


def test_anki_text_is_importable():
    text = exports.anki_text("Intro\tto ML", exports.anki_notes("Intro to ML", CARDS, {}, SOURCE))
    lines = text.splitlines()
    assert lines[:5] == ["#separator:tab", "#html:false", "#deck:Cognitive Companion::Intro to ML",
                         "#columns:Front\tBack\tSource\tChapter\tDifficulty\tConcept\tTags", "#tags column:7"]
    rows = [line.split("\t") for line in lines[5:]]
    assert len(rows) == 2 and all(len(r) == 7 for r in rows)
    assert rows[0][2].startswith("Intro to ML, at 2:20 https://") and rows[1][4] == "hard"


def test_apkg_has_the_fields_and_tags():
    deck = exports.anki_deck(9, "Intro to ML", exports.anki_notes("Intro to ML", CARDS, {"c2": "Training"}, SOURCE))
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "collection.anki2"
        path.write_bytes(zipfile.ZipFile(io.BytesIO(deck)).read("collection.anki2"))
        con = sqlite3.connect(path)
        models = json.loads(con.execute("SELECT models FROM col").fetchone()[0])
        notes = con.execute("SELECT flds, tags FROM notes ORDER BY id").fetchall()
        con.close()
    fields = [f["name"] for m in models.values() for f in m["flds"]]
    assert fields == ["Front", "Back", "Source", "Chapter", "Difficulty", "Concept"]
    front, back, source, chapter, difficulty, concept = notes[0][0].split("\x1f")
    assert chapter == "Training" and difficulty == "easy" and 'href="https://www.youtube.com/watch?v=abc123DEF45&amp;t=140s"' in source
    assert "bloom::understand" in notes[0][1] and "difficulty::hard" in notes[1][1]


def test_references_list_each_locator_once_in_order_with_what_cites_it():
    refs = exports.references([("see [2:20] and [p. 4]", "Chapter 1"), ("again [2:20]", "loss function"),
                               ("and [1:02:03] [0:05]", "Q3")], {**SOURCE, "author": "CS Dept"})
    assert [r["locator"] for r in refs] == ["[0:05]", "[2:20]", "[1:02:03]", "[p. 4]"]      # the lecture's order
    assert refs[1]["cited_by"] == ["Chapter 1", "loss function"]
    assert refs[1]["citation"] == "Intro to ML (CS Dept), at 2:20" and refs[1]["link"].endswith("&t=140s")
    assert refs[2]["link"].endswith("&t=3723s") and refs[3]["link"] == ""


def test_study_guide_has_the_brief_sections_and_only_what_is_shared(new_user):
    owner, friend = new_user("guide"), new_user("guide")
    lesson = ready_sample(owner)
    lid = lesson["id"]
    r = owner.get(f"/api/lessons/{lid}/study-guide.pdf")
    assert r.status_code == 200 and r.content[:5] == b"%PDF-" and "study_guide.pdf" in r.headers["content-disposition"]
    text = _pdf_text(r.content)
    order = [text.index(h) for h in ["STUDY GUIDE", "Summary", "Chapters", "Key concepts", "Glossary", "Questions", "References"]]
    assert order == sorted(order)                                         # the brief's sections, in its order
    assert lesson["title"].split(":")[0] in text and "Answers" in text
    assert "[0:" in text.split("References")[-1]                         # each cited moment is listed with its source

    connect(owner, friend)
    owner.post(f"/api/lessons/{lid}/share", json={"user_id": friend.get('/api/me').json()['id'],
                                                   "perms": ["view", "download"], "items": ["summary"]})
    shared = _pdf_text(friend.get(f"/api/lessons/{lid}/study-guide.pdf").content)
    assert "Summary" in shared and "Questions" not in shared              # the quiz wasn't shared
    owner.post(f"/api/lessons/{lid}/share", json={"user_id": friend.get('/api/me').json()['id'],
                                                   "perms": ["view"], "items": ["summary"]})
    assert friend.get(f"/api/lessons/{lid}/study-guide.pdf").status_code == 403   # no download, no guide


def test_lesson_flashcard_exports_end_to_end(new_user):
    client = new_user("anki")
    lesson = ready_sample(client)
    txt = client.get(f"/api/lessons/{lesson['id']}/flashcards.txt")
    assert txt.status_code == 200 and "_anki.txt" in txt.headers["content-disposition"]
    rows = [line.split("\t") for line in txt.text.splitlines() if not line.startswith("#")]
    assert len(rows) == lesson["flashcard_count"] and all(len(r) == 7 for r in rows)
    assert all(r[4] in ("easy", "medium", "hard") for r in rows) and any(r[3] for r in rows)   # difficulty, chapter
    assert all(r[2].startswith(lesson["title"]) for r in rows)                                 # source
    apkg = client.get(f"/api/lessons/{lesson['id']}/flashcards.apkg")
    assert "collection.anki2" in zipfile.ZipFile(io.BytesIO(apkg.content)).namelist()
