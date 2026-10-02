"""Phase 5, part 1: summary levels (5.1) and automatic chapter detection (5.2).

Chapters follow the structure Phase 4 found: a PDF's headings, a video's chapters or the speech
outline, else lexical-cohesion topics. Each chapter links to its transcript range, its times or
pages, its summary, concepts, questions and flashcards. Summaries come in the brief's levels:
executive, overall, detailed (concept by concept), per chapter, and key points.

The documents are the Phase 4 test notes and transcripts, so every expected chapter is known. The
local model is faked; nothing here needs a network or a language model.
"""
import json
import re

import pytest

from companion import ai, chapters, chunking, exports, offline, speech
from companion.ingest import locator
from conftest import ready_lesson, ready_sample
from services.learning import pipeline
from test_chunking import notes_pdf
from test_documents import build, lecture
from test_ingestion import upload
from test_speech import ASTRONOMY, NETWORKS, PHOTOSYNTHESIS, three_topics, timed

LOC = re.compile(r"\[[^\]]+\]")


@pytest.fixture
def notes(tmp_path):
    segments, _ = build(tmp_path, lecture, header_text="PHY201 Thermodynamics - Lecture notes")
    return segments


def untimed(lines):
    return [{"text": line, "start": None, "page": None} for line in lines]


def topics_text():
    """The three Phase 4 topics, each said twice over, as plain untimed text."""
    lines, starts = [], []
    for topic in (NETWORKS, PHOTOSYNTHESIS, ASTRONOMY):
        starts.append(len(lines))
        lines += topic + topic[::-1][1:]
    return untimed(lines), starts


def assert_partition(found, segments):
    """Chapters are contiguous, in order, and cover every segment exactly once."""
    assert found[0]["segments"][0] == 0 and found[-1]["segments"][1] == len(segments)
    for a, b in zip(found, found[1:]):
        assert a["segments"][1] == b["segments"][0]
    assert all(a < b for a, b in (c["segments"] for c in found))
    assert [c["no"] for c in found] == list(range(1, len(found) + 1))


def chapter_text(segments, ch):
    return " ".join(s["text"] for s in chapters.chapter_segments(segments, ch))


# ---------------------------------------------------------------- 5.2 chapter detection

def test_document_chapters_follow_its_headings(notes):
    found = chapters.detect(notes)
    assert [(c["title"], c["method"], c["page"], c["end_page"], c["references"]) for c in found] == [
        ("1 Entropy", "headings", 1, 1, False), ("2 Heat engines", "headings", 2, 2, False),
        ("References", "headings", 3, 3, True)]
    assert_partition(found, notes)
    # The title heading that opens every path is not a chapter; it goes with the first.
    assert notes[found[0]["segments"][0]]["text"] == "Thermodynamics"
    assert all(c["loc"] == f"[p. {c['page']}]" and c["start"] is None for c in found)


def test_chapter_numbers_match_the_search_passages(notes):
    """A chapter and the passages inside it share a number, so search can be narrowed to a chapter."""
    found = chapters.detect(notes)
    passages = chunking.chunk(notes, {"lecture_id": 7})
    for c in found:
        inside = [p for p in passages if any(p["text"].startswith(s["text"].split("\n")[0]) or s["text"] in p["text"]
                                             for s in chapters.chapter_segments(notes, c) if s.get("kind") != "heading")]
        assert inside and {p["chapter_id"] for p in inside} == {f"7:{c['chunk_chapter']}"}


def test_text_before_the_first_heading_joins_the_first_chapter():
    segs = [{"text": "Some preface text before any heading appears here.", "start": None, "page": 1, "kind": "paragraph",
             "heading_path": []},
            {"text": "Alpha", "start": None, "page": 1, "kind": "heading", "heading_path": ["Alpha"]},
            {"text": "Alpha is the first letter.", "start": None, "page": 1, "kind": "paragraph", "heading_path": ["Alpha"]},
            {"text": "Beta", "start": None, "page": 2, "kind": "heading", "heading_path": ["Beta"]},
            {"text": "Beta is the second letter.", "start": None, "page": 2, "kind": "paragraph", "heading_path": ["Beta"]}]
    found = chapters.detect(segs)
    assert [(c["title"], c["segments"]) for c in found] == [("Alpha", [0, 3]), ("Beta", [3, 5])]


def test_youtube_chapters_become_the_chapters():
    segments, starts = three_topics()
    marks = [{"start": s, "title": t} for s, t in zip(starts, ("Networks", "Photosynthesis", "Stars"))]
    cleaned, info = speech.process(segments, chapters=marks, duration=segments[-1]["end"] + 5)
    found = chapters.detect(cleaned, info["outline"])
    assert [(c["title"], c["method"]) for c in found] == [("Networks", "chapters"), ("Photosynthesis", "chapters"),
                                                         ("Stars", "chapters")]
    assert [c["start"] for c in found] == [0.0, round(starts[1], 3), round(starts[2], 3)]
    assert [c["end"] for c in found] == [round(starts[1], 3), round(starts[2], 3), round(segments[-1]["end"] + 5, 3)]
    assert_partition(found, cleaned)


def test_transcript_chapters_are_its_topic_sections():
    segments, starts = three_topics()
    cleaned, info = speech.process(segments)
    found = chapters.detect(cleaned, info["outline"])
    assert len(found) == 3 and {c["method"] for c in found} == {"lexical"}
    assert [c["title"] for c in found] == [o["title"] for o in info["outline"]]
    for c, true_start in zip(found[1:], starts[1:]):
        assert abs(c["start"] - true_start) <= 10
    assert found[0]["loc"] == "[0:00]" and found[0]["end"] == found[1]["start"]


def test_untimed_text_is_divided_where_its_vocabulary_changes():
    segs, starts = topics_text()
    found = chapters.detect(segs)
    assert len(found) == 3 and {c["method"] for c in found} == {"lexical"}
    assert all(abs(c["segments"][0] - s) <= 1 for c, s in zip(found, starts))
    assert all(c["start"] is None and c["loc"] == "" for c in found)
    vocabulary = " ".join(PHOTOSYNTHESIS).lower()
    assert all(w in vocabulary for w in found[1]["title"].lower().replace("&", " ").split())   # named from its own words
    assert_partition(found, segs)


def test_a_document_with_one_heading_is_divided_by_its_topics():
    segs, starts = topics_text()
    doc = [{"text": "Three Topics", "start": None, "page": 1, "kind": "heading", "heading_path": ["Three Topics"]}]
    doc += [{**s, "page": 1, "kind": "paragraph", "heading_path": ["Three Topics"]} for s in segs]
    found = chapters.detect(doc)
    assert len(found) == 3 and found[0]["method"] == "lexical"
    assert_partition(found, doc)
    for c in found:   # no chapter ends on a heading
        assert doc[c["segments"][1] - 1]["kind"] != "heading"


def test_a_topic_boundary_moves_to_the_subheading_next_to_it():
    """TextTiling cuts at ~20-word blocks; a document's subheading a line or two away is the real cut,
    and names the chapter."""
    doc = [{"text": "Three Topics", "start": None, "page": 1, "kind": "heading", "heading_path": ["Three Topics"]}]
    heads = []
    for names, topic in ((["Layers"], NETWORKS), (["Part two", "Plants"], PHOTOSYNTHESIS), (["Stars"], ASTRONOMY)):
        heads.append(len(doc))   # "Part two" directly above "Plants": both open the chapter, the inner one names it
        doc += [{"text": name, "start": None, "page": 1, "kind": "heading", "heading_path": ["Three Topics"]} for name in names]
        doc += [{"text": line, "start": None, "page": 1, "kind": "paragraph", "heading_path": ["Three Topics"]}
                for line in topic + topic[::-1][1:]]
    found = chapters.detect(doc)
    assert [(c["segments"][0], c["title"], c["method"]) for c in found] == [
        (0, "Layers", "lexical"), (heads[1], "Plants", "lexical"), (heads[2], "Stars", "lexical")]


def test_short_material_is_one_chapter():
    segs = untimed(NETWORKS[:3])
    found = chapters.detect(segs)
    assert [(c["method"], c["segments"], c["title"]) for c in found] == [("whole", [0, 3], "")]


def test_blank_segments_belong_to_the_chapter_before_them():
    segs, _ = topics_text()
    segs.insert(5, {"text": "   ", "start": None, "page": None})
    segs.append({"text": "", "start": None, "page": None})
    found = chapters.detect(segs)
    assert_partition(found, segs)


@pytest.mark.parametrize("segments", [[], [{"text": "  ", "start": None, "page": None}]])
def test_no_text_has_no_chapters(segments):
    assert chapters.detect(segments) == []


@pytest.mark.parametrize("title, plain", [
    ("1 Entropy", "Entropy"), ("2.1 Heat engines", "Heat engines"), ("Chapter 3: Routing", "Routing"),
    ("IV. Results", "Results"), ("Part 2) Switching", "Switching"), ("OSI Model", "OSI Model"),
    ("2024 in review", "in review"), ("3", "3"), ("", "")])
def test_plain_title(title, plain):
    assert chapters.plain_title(title) == plain


def test_model_sections_become_chapters_from_where_they_start():
    segs = timed(NETWORKS)
    proposed = [{"title": "Layers", "loc": locator(segs[0])}, {"title": "Invented", "loc": "[59:59]"},
                {"title": "Routing", "loc": locator(segs[6])}, {"title": "Backwards", "loc": locator(segs[2])}]
    found, kept = chapters.from_locators(segs, proposed)
    assert [k["title"] for k in kept] == ["Layers", "Routing"]
    assert [(c["title"], c["segments"], c["method"]) for c in found] == [("Layers", [0, 6], "model"),
                                                                       ("Routing", [6, 10], "model")]


# ---------------------------------------------------------------- 5.1 summaries, offline engine

def test_chapter_summaries_come_from_their_own_chapter(notes):
    a = offline.study_pack("Thermodynamics", notes)["analysis"]
    assert [s["title"] for s in a["sections"]] == ["1 Entropy", "2 Heat engines", "References"]
    assert a["chapter_method"] == "headings"
    for sec in a["sections"][:2]:
        text = chapter_text(notes, sec)
        sentences = re.split(r"(?<=[.!?])\s+", sec["summary"])
        assert 1 <= len(sentences) <= 3 and len(sec["summary"].split()) <= 80
        assert all(s.rstrip(".") in text for s in sentences)          # extractive, and from this chapter only
        assert sec["points"] and all(LOC.search(p).group(0) == f"[p. {sec['page']}]" for p in sec["points"])
        assert not any(p.rsplit(" [", 1)[0] in sec["summary"] for p in sec["points"])   # no point repeats the summary
        assert len(sentences) == len(set(sentences))   # the notes repeat a paragraph; the summary doesn't


def test_tables_figures_and_references_are_not_summarised_or_tested(notes):
    pack = offline.study_pack("Thermodynamics", notes)
    a = pack["analysis"]
    refs = a["sections"][2]
    assert refs["references"] and refs["points"] == [] and refs["summary"] == "The 3 works this material cites."
    written = json.dumps([a["summary"], a["executive_summary"], a["detailed_summary"], a["key_takeaways"],
                          [s["summary"] for s in a["sections"][:2]], pack["quiz"], pack["flashcards"]])
    for fragment in ("Carnot, S.", "Clausius", "Bachelier", "Cp (kJ/kg K)", "Helium | 5.193", "Figure 1: A heat engine"):
        assert fragment not in written, fragment


def test_executive_summary_names_the_documents_chapters(notes):
    a = offline.study_pack("Thermodynamics", notes)["analysis"]
    assert a["executive_summary"] == ("Entropy measures how many microscopic arrangements match the state of a system. "
                                      "It covers Entropy and Heat engines.")


def test_executive_summary_of_a_talk_names_its_concepts():
    title, segs = pipeline.sample_segments()
    cleaned, info = speech.process(segs)
    a = offline.study_pack(title, cleaned, chapters.detect(cleaned, info["outline"]))["analysis"]
    lead, cover = a["executive_summary"].split(". ", 1)
    assert "machine learning" in lead and cover.startswith("Its key concepts are ")
    assert len(a["executive_summary"].split()) <= 50
    top = [c["term"] for c in sorted(a["concepts"], key=lambda c: -c["importance"])[:4]]
    assert all(t in cover for t in top)


def test_detailed_summary_explains_each_main_concept():
    title, segs = pipeline.sample_segments()
    cleaned, info = speech.process(segs)
    pack = offline.study_pack(title, cleaned, chapters.detect(cleaned, info["outline"]))
    a = pack["analysis"]
    concepts = {c["term"]: c for c in a["concepts"]}
    allowed = {locator(s) for s in cleaned}
    seen = []
    assert 3 <= len(a["detailed_summary"]) <= 6
    for d in a["detailed_summary"]:
        assert d["concept"] in concepts and concepts[d["concept"]]["definition"] in d["text"]
        locs = LOC.findall(d["text"])
        assert locs and set(locs) <= allowed
        sentences = [s.strip() for s in LOC.split(d["text"]) if s.strip()]
        assert len(sentences) == len(locs)                              # every sentence has its locator
        seen += sentences
        assert d["chapter"] == concepts[d["concept"]]["chapter"]
    assert len(seen) == len(set(seen))                                  # no sentence is used twice
    order = [concepts[d["concept"]]["loc"] for d in a["detailed_summary"]]
    assert order == sorted(order, key=lambda loc: [int(x) for x in loc.strip("[]").split(":")])   # reading order


def test_a_concept_defined_by_a_repeated_sentence_gets_one_entry(notes):
    a = offline.study_pack("Thermodynamics", notes)["analysis"]
    texts = [d["text"] for d in a["detailed_summary"]]
    sentence = "A heat engine takes heat from a hot reservoir"
    assert sum(sentence in t for t in texts) == 1


def test_summaries_state_rather_than_ask():
    title, segs = pipeline.sample_segments()
    cleaned, info = speech.process(segs)
    a = offline.study_pack(title, cleaned, chapters.detect(cleaned, info["outline"]))["analysis"]
    assert not any("?" in s["summary"] for s in a["sections"])
    assert not any(t.endswith("?") for t in a["key_takeaways"])


# ---------------------------------------------------------------- 5.2 links

def test_each_chapter_links_to_its_concepts_questions_and_cards():
    title, segs = pipeline.sample_segments()
    cleaned, info = speech.process(segs)
    found = chapters.detect(cleaned, info["outline"])
    pack = offline.study_pack(title, cleaned, found)
    a = pack["analysis"]
    owner = {}
    for sec in a["sections"]:
        for term in sec["concepts"] + sec["terms"]:
            assert term.lower() not in owner, term                      # a term belongs to one chapter
            owner[term.lower()] = sec["no"]
        locs = {locator(s) for s in chapters.chapter_segments(cleaned, sec)}
        for term in sec["concepts"]:
            assert next(c for c in a["concepts"] if c["term"] == term)["loc"] in locs
    assert all(c["chapter"] == owner[c["term"].lower()] for c in a["concepts"])
    for sec in a["sections"]:
        assert sec["questions"] == sum(owner.get(q["concept"].lower()) == sec["no"] for q in pack["quiz"])
        assert sec["flashcards"] == sum(owner.get(f["concept"].lower()) == sec["no"] for f in pack["flashcards"])
    assert sum(s["questions"] for s in a["sections"]) >= len(pack["quiz"]) - 2   # nearly every question has a chapter
    assert sum(s["flashcards"] for s in a["sections"]) == len(pack["flashcards"])


def test_a_concept_on_a_page_two_chapters_share_goes_where_it_is_used():
    segs = [{"text": "Alpha", "start": None, "page": 1, "kind": "heading", "heading_path": ["Alpha"]},
            {"text": "Alpha particles are helium nuclei.", "start": None, "page": 1, "kind": "paragraph", "heading_path": ["Alpha"]},
            {"text": "Beta", "start": None, "page": 1, "kind": "heading", "heading_path": ["Beta"]},
            {"text": "A beta particle is an electron. Beta particles are light, and beta decay emits them.",
             "start": None, "page": 1, "kind": "paragraph", "heading_path": ["Beta"]}]
    analysis = {"sections": chapters.detect(segs), "concepts": [{"term": "beta particle", "loc": "[p. 1]"}],
                "glossary": [], "detailed_summary": []}
    chapters.link(analysis, [], [], segs)
    assert analysis["concepts"][0]["chapter"] == 2 and analysis["sections"][1]["concepts"] == ["beta particle"]


def test_a_concept_the_material_never_uses_has_no_chapter():
    segs = timed(NETWORKS)
    analysis = {"sections": chapters.detect(segs), "concepts": [{"term": "quantum foam", "loc": ""}],
                "glossary": [{"term": "quantum foam", "loc": ""}], "detailed_summary": []}
    chapters.link(analysis, [{"concept": "quantum foam"}], [], segs)
    assert analysis["concepts"][0]["chapter"] is None and analysis["sections"][0]["questions"] == 0


def test_notes_show_every_summary_level_and_the_chapter_links(notes):
    pack = offline.study_pack("Thermodynamics", notes)
    md = pack["notes_md"]
    order = [md.index(h) for h in ("## In brief", "## Summary", "## Key concepts", "## Detailed summary",
                                   "## Chapters", "## Key points")]
    assert order == sorted(order)
    assert "### 1. 1 Entropy [p. 1]" in md and "### 3. References [p. 3]" in md
    assert "- *Concepts:* " in md


def test_the_study_pack_is_deterministic(notes):
    assert offline.study_pack("T", notes) == offline.study_pack("T", notes)


def test_only_headings_and_references_still_give_a_study_kit():
    segs = [{"text": "References", "start": None, "page": 1, "kind": "heading", "heading_path": ["References"]},
            {"text": "[1] Carnot, S. (1824). Reflections on the Motive Power of Fire is the classic work on heat engines.",
             "start": None, "page": 1, "kind": "reference", "heading_path": ["References"]}]
    pack = offline.study_pack("Refs", segs)
    assert pack["analysis"]["sections"][0]["references"] and pack["analysis"]["summary"]


# ---------------------------------------------------------------- the local model, faked

def outline_reply(**over):
    reply = {"executive_summary": "Thermodynamics explains entropy and engines [p. 1].",
             "summary": "Entropy counts arrangements and never decreases in an isolated system, which is the second law. "
                        "Heat engines turn part of the heat they take in into work and reject the rest. "
                        "No engine beats a reversible one, and the notes close with their references.",
             "detailed_summary": [{"concept": "entropy", "text": "Entropy counts microstates [p. 1]. It never falls [p. 9]."}],
             "topics": ["Entropy", "Engines"], "prerequisites": [], "difficulty": "intermediate",
             "difficulty_reason": "r", "study_minutes": 20, "key_takeaways": ["Entropy never decreases in isolation [p. 1]"],
             "sections": [{"title": "Entropy and microstates", "loc": "[p. 7]", "end_loc": "[p. 1]",
                           "summary": "Entropy counts the microstates of a macrostate.", "points": ["S = k ln W [p. 5]"]},
                          {"title": "Engines", "loc": "[p. 2]", "end_loc": "[p. 2]",
                           "summary": "An engine turns heat into work.", "points": ["No engine beats a reversible one [p. 2]"]},
                          {"title": "References", "loc": "[p. 3]", "end_loc": "[p. 3]", "summary": "Sources.", "points": []}]}
    reply.update(over)
    return reply


def fake_model(monkeypatch, outline, seen):
    def generate(messages, *, schema=None, max_tokens=4096):
        seen.append(messages)
        if schema is ai.OUTLINE_SCHEMA:
            return json.dumps(outline)
        if schema is ai.CONCEPTS_SCHEMA:
            return json.dumps({"concepts": [], "glossary": [], "relations": []})
        if schema is ai.QUIZ_SCHEMA:
            return json.dumps({"quiz": []})
        if schema is ai.PART_SCHEMA:
            return json.dumps({"title": "Part", "summary": "A part.", "points": ["p [0:00]"], "terms": []})
        raise AssertionError(schema)
    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    monkeypatch.setattr(ai, "_generate", generate)


def test_the_model_is_given_the_chapters_and_cannot_move_them(monkeypatch, notes):
    seen = []
    fake_model(monkeypatch, outline_reply(), seen)
    pack, engine = ai.study_pack("Thermodynamics", notes)
    a = pack["analysis"]
    assert engine == "ollama"
    system, user = seen[0][0]["content"], seen[0][-1]["content"]
    assert "1. 1 Entropy [p. 1]\n2. 2 Heat engines [p. 2]\n3. References [p. 3]" in system and ai.KEEP_TITLES in system
    assert "## Chapter 1: 1 Entropy\n[p. 1]" in user and "## Chapter 3: References" in user
    # Titles, ranges and pages come from the structure; summaries and points from the model, with real locators.
    assert [(s["title"], s["loc"], s["page"]) for s in a["sections"]] == [
        ("1 Entropy", "[p. 1]", 1), ("2 Heat engines", "[p. 2]", 2), ("References", "[p. 3]", 3)]
    assert a["sections"][0]["summary"] == "Entropy counts the microstates of a macrostate."
    assert a["sections"][0]["points"] == ["S = k ln W [p. 1]"]
    assert a["sections"][2]["summary"] == "The 3 works this material cites."     # never the model's for references
    assert a["chapter_method"] == "headings" and pack["provenance"]["chapter_method"] == "headings"
    assert pack["provenance"]["chapters"] == 3 and pack["provenance"]["repairs"]["chapters_filled"] == 0


def test_summary_levels_from_the_model_are_kept_with_real_locators(monkeypatch, notes):
    fake_model(monkeypatch, outline_reply(), [])
    a = ai.study_pack("Thermodynamics", notes)[0]["analysis"]
    assert a["executive_summary"] == "Thermodynamics explains entropy and engines [p. 1]."
    assert a["detailed_summary"][0]["concept"] == "entropy"
    assert set(LOC.findall(a["detailed_summary"][0]["text"])) <= {"[p. 1]", "[p. 2]", "[p. 3]"}   # [p. 9] replaced
    assert a["detailed_summary"][0]["text"].startswith("Entropy counts microstates [p. 1]. It never falls")


def test_missing_or_echoed_summary_levels_are_topped_up(monkeypatch, notes):
    fake_model(monkeypatch, outline_reply(executive_summary="a short overview in 1-2 sentences",
                                          detailed_summary=[{"concept": "entropy", "text": "short"}]), [])
    pack, _ = ai.study_pack("Thermodynamics", notes)
    a, repairs = pack["analysis"], pack["provenance"]["repairs"]
    assert {"executive_summary", "detailed_summary"} <= set(repairs["topped_up"])
    fallback = offline.study_pack("Thermodynamics", notes)["analysis"]
    assert a["executive_summary"] == fallback["executive_summary"]
    assert [d["concept"] for d in a["detailed_summary"]] == [d["concept"] for d in fallback["detailed_summary"]]


def test_chapters_the_model_skipped_keep_the_extractive_summary(monkeypatch, notes):
    reply = outline_reply(sections=[{"title": "2 Heat engines", "loc": "[p. 2]", "end_loc": "[p. 2]",
                                     "summary": "Engines turn heat into work.", "points": []}])
    fake_model(monkeypatch, reply, [])
    pack, _ = ai.study_pack("Thermodynamics", notes)
    secs = pack["analysis"]["sections"]
    fallback = offline.study_pack("Thermodynamics", notes)["analysis"]["sections"]
    assert secs[1]["summary"] == "Engines turn heat into work." and secs[1]["points"] == fallback[1]["points"]
    assert secs[0]["summary"] == fallback[0]["summary"]
    assert pack["provenance"]["repairs"]["chapters_filled"] == 1


def test_lexical_chapters_take_the_models_titles(monkeypatch):
    segs, _ = three_topics()
    cleaned, info = speech.process(segs)
    titles = ["How networks are layered", "How plants make sugar", "How stars live and die"]
    reply = outline_reply(sections=[{"title": t, "loc": "[0:00]", "end_loc": "[0:00]", "summary": f"About {t}.",
                                     "points": []} for t in titles])
    seen = []
    fake_model(monkeypatch, reply, seen)
    a = ai.study_pack("Three topics", cleaned, info["outline"])[0]["analysis"]
    assert ai.BETTER_TITLES in seen[0][0]["content"]
    assert [s["title"] for s in a["sections"]] == titles
    assert [s["start"] for s in a["sections"]] == [o["start"] for o in info["outline"]]   # the model can't move them


def test_short_material_takes_the_models_own_chapters(monkeypatch):
    segs = timed(NETWORKS)
    reply = outline_reply(sections=[{"title": "Layers", "loc": locator(segs[0]), "end_loc": "", "summary": "Layers.",
                                     "points": []},
                                    {"title": "Routing", "loc": locator(segs[6]), "end_loc": "", "summary": "Routing.",
                                     "points": []}])
    seen = []
    fake_model(monkeypatch, reply, seen)
    a = ai.study_pack("Networks", segs)[0]["analysis"]
    assert "## Chapter" not in seen[0][0]["content"]
    assert [(s["title"], s["segments"], s["method"]) for s in a["sections"]] == [("Layers", [0, 6], "model"),
                                                                               ("Routing", [6, 10], "model")]
    assert a["sections"][1]["start"] == segs[6]["start"]


def test_long_material_keeps_its_chapter_marks_through_condensing(monkeypatch):
    segs, _ = three_topics()
    cleaned, info = speech.process(segs)
    long = [dict(s) for s in cleaned]
    for s in long:
        s["text"] = (s["text"] + " ") * 14
    seen = []
    fake_model(monkeypatch, outline_reply(sections=[]), seen)
    ai.study_pack("Long", long, info["outline"])
    parts = [m[-1]["content"] for m in seen if "part" in m[-1]["content"].split("\n")[0]]
    assert len(parts) >= 2 and "## Chapter 1:" in parts[0]
    outline_user = next(m[-1]["content"] for m in seen if m[0]["content"].startswith(ai.OUTLINE_PROMPT))
    assert all(f"## Chapter {n}:" in outline_user for n in (1, 2, 3))


# ---------------------------------------------------------------- through the platform

def test_a_sample_lesson_has_chapters_from_its_speech_outline(new_user):
    lesson = ready_sample(new_user())
    a, outline = lesson["analysis"], lesson["source_meta"]["speech"]["outline"]
    assert [(s["title"], s["start"]) for s in a["sections"]] == [(o["title"], o["start"]) for o in outline]
    assert a["chapter_method"] == "lexical" and a["executive_summary"] and a["detailed_summary"]
    assert lesson["provenance"]["chapters"] == len(outline)
    assert all(s["segments"] for s in a["sections"]) and a["sections"][-1]["segments"][1] == len(lesson["segments"])


def test_an_uploaded_pdf_has_chapters_from_its_headings_and_a_report(new_user):
    client = new_user()
    lesson = ready_lesson(client, upload(client, "notes.pdf", notes_pdf()))
    assert lesson["status"] == "ready", lesson["status_detail"]
    a = lesson["analysis"]
    assert [s["title"] for s in a["sections"]] == ["1 Entropy", "2 Heat engines", "References"]
    assert "## In brief" in lesson["notes_md"] and "It covers Entropy and Heat engines." in lesson["notes_md"]
    pdf = client.get(f"/api/lessons/{lesson['id']}/report.pdf")
    assert pdf.status_code == 200 and pdf.content[:5] == b"%PDF-"


def test_a_report_of_a_lesson_from_before_phase_5_still_renders():
    old = {"summary": "s", "topics": ["t"], "concepts": [], "key_takeaways": ["k"], "glossary": [], "relations": [],
           "sections": [{"title": "Intro", "loc": "[0:00]", "end_loc": "[1:00]", "summary": "s", "points": ["p"]}],
           "difficulty": "beginner", "difficulty_reason": "r", "study_minutes": 5}
    report = {"meta": {"title": "Old", "source_type": "text", "source": "x", "length": "1 line", "reader": "R"},
              "analysis": old, "provenance": {}, "quiz": [], "learner": None}
    assert exports.report_pdf(report)[:5] == b"%PDF-"
