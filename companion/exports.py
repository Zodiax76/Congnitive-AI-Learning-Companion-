"""Exports: lecture report and study guide as PDF, flashcards as an Anki deck (.apkg, or a text file Anki
imports), transcript as SRT/TXT.

Brief section 13:
    Study guide   Title · Summary · Chapters · Key concepts · Glossary · Questions · References
    Anki          Front · Back · Tags · Source · Chapter · Difficulty
"""
import hashlib
import html
import os
import re
import tempfile
import time
from pathlib import Path

from .ingest import fmt_time, locator

# A Unicode TrueType font makes non-English text print correctly; the core font is Latin-1 only.
FONT_CANDIDATES = [
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/Library/Fonts/Arial.ttf", "/Library/Fonts/Arial Bold.ttf"),
]


NOT_RECORDED = "not recorded: this lesson was made before generation details were kept (Regenerate records them)"


def generated_by(prov: dict) -> str:
    """Who generated a lesson, or a plain statement that it isn't known (lessons from early versions)."""
    if not prov.get("engine") and not prov.get("model"):
        return NOT_RECORDED
    return " · ".join(p for p in [prov.get("model") or prov.get("engine"), prov.get("model_digest", "")[:19]] if p)


def _stable_id(*parts) -> int:
    return int(hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:8], 16)


class _Doc:
    """The shared look of the PDF exports: a Unicode font when one is installed, headings, bullets."""

    def __init__(self):
        from fpdf import FPDF

        self.pdf = pdf = FPDF(format="A4")
        pdf.set_auto_page_break(True, margin=15)
        pdf.set_margins(18, 16, 18)
        self.font = next(((r, b) for r, b in FONT_CANDIDATES if os.path.exists(r) and os.path.exists(b)), None)
        if self.font:
            pdf.add_font("Body", "", self.font[0])
            pdf.add_font("Body", "B", self.font[1])
            self.family, self.clean = "Body", (lambda t: str(t))
        else:
            self.family, self.clean = "helvetica", (lambda t: str(t).encode("latin-1", "replace").decode("latin-1"))

    def text(self, t, size=10.5, bold=False, gap=1.5, color=(30, 34, 51), link=""):
        self.pdf.set_font(self.family, "B" if bold else "", size)
        self.pdf.set_text_color(*color)
        self.pdf.multi_cell(0, size * 0.5, self.clean(t), new_x="LMARGIN", new_y="NEXT", link=link)
        self.pdf.ln(gap)

    def heading(self, t):
        self.pdf.ln(2)
        self.text(t, size=14, bold=True, gap=1, color=(79, 70, 229))
        self.pdf.set_draw_color(226, 229, 238)
        self.pdf.line(self.pdf.l_margin, self.pdf.get_y(), self.pdf.w - self.pdf.r_margin, self.pdf.get_y())
        self.pdf.ln(2)

    def bullet(self, t, indent=4, size=10.5):
        self.pdf.set_x(self.pdf.l_margin + indent)
        self.pdf.set_font(self.family, "", size)
        self.pdf.set_text_color(30, 34, 51)
        self.pdf.multi_cell(0, size * 0.5, self.clean("• " + t), new_x="LMARGIN", new_y="NEXT")
        self.pdf.ln(0.6)

    def rows(self, rows):
        for label, value in rows:
            self.pdf.set_text_color(99, 107, 128)
            self.pdf.set_font(self.family, "B", 9.5)
            self.pdf.cell(32, 5.5, self.clean(label))
            self.pdf.set_font(self.family, "", 9.5)
            self.pdf.set_text_color(30, 34, 51)
            self.pdf.multi_cell(0, 5.5, self.clean(value), new_x="LMARGIN", new_y="NEXT")

    def bytes(self) -> bytes:
        return bytes(self.pdf.output())


# ---------------------------------------------------------------- references

LOC = re.compile(r"\[(\d{1,2}:\d{2}(?::\d{2})?)\]|\[pp?\. ?(\d+)(?:[–-]\d+)?\]")


def _seconds(t: str) -> int:
    total = 0
    for part in t.split(":"):
        total = total * 60 + int(part)
    return total


def references(cited: list[tuple[str, str]], meta: dict) -> list[dict]:
    """Every locator the guide cites, in the order of the lecture (or document), each once, with what in
    the guide cites it, a full citation, and for a YouTube lecture a link straight to that moment.
    cited: (text containing locators, what it is: "Chapter 2", "loss function", "Q4")."""
    found: dict[str, dict] = {}
    for text, label in cited:
        for m in LOC.finditer(text or ""):
            key = m.group(0)
            if key not in found:
                if m.group(1):
                    where, order = f"at {m.group(1)}", _seconds(m.group(1))
                    link = f"{meta['url']}&t={order}s" if meta.get("url") else ""
                else:
                    where, order, link = f"page {m.group(2)}", int(m.group(2)) * 100_000, ""
                found[key] = {"locator": key, "where": where, "link": link, "order": order, "cited_by": [],
                              "citation": f"{meta['title']}{' (' + meta['author'] + ')' if meta.get('author') else ''}, {where}"}
            if label and label not in found[key]["cited_by"]:
                found[key]["cited_by"].append(label)
    return sorted(found.values(), key=lambda r: r["order"])


# ---------------------------------------------------------------- study guide (brief section 13)

def study_guide_pdf(guide: dict) -> bytes:
    """Title · Summary · Chapters · Key concepts · Glossary · Questions · References. Sections the reader
    wasn't given (a share without the quiz, say) are left out."""
    a, meta = guide["analysis"], guide["meta"]
    d = _Doc()
    d.pdf.add_page()
    d.text("STUDY GUIDE", size=9, bold=True, color=(99, 107, 128), gap=0.5)
    d.text(meta["title"], size=22, bold=True, gap=2)
    d.rows([("Source", meta["source_label"]), ("Length", meta["length"]),
            ("Difficulty", a.get("difficulty", "")), ("Study time", f"about {a.get('study_minutes', '?')} minutes"),
            ("Prepared", time.strftime("%Y-%m-%d", time.localtime(guide.get("generated_at") or time.time())) + f" for {meta['reader']}")])
    cited: list[tuple[str, str]] = []

    if a.get("summary"):
        d.heading("Summary")
        if a.get("executive_summary"):
            d.text(a["executive_summary"], bold=True, size=10.5)
        d.text(a["summary"])
        cited += [(a.get("executive_summary", ""), "Summary"), (a["summary"], "Summary")]
        for t in a.get("key_takeaways", []):
            d.bullet(t)
            cited.append((t, "Summary"))

    if a.get("sections"):
        d.heading("Chapters")
        for n, ch in enumerate(a["sections"], 1):
            span = ch.get("loc", "") + (f" – {ch['end_loc']}" if ch.get("end_loc") and ch.get("end_loc") != ch.get("loc") else "")
            d.text(f"{n}. {ch.get('title', '')}  {span}", size=11, bold=True, gap=0.5)
            if ch.get("summary"):
                d.text(ch["summary"], size=10, color=(70, 76, 96), gap=0.8)
            for p in ch.get("points", []):
                d.bullet(p, size=10)
            if ch.get("concepts"):
                d.text("Concepts: " + ", ".join(ch["concepts"]), size=9, color=(99, 107, 128), gap=1.2)
            cited += [(t, f"Chapter {n}") for t in [span, ch.get("summary", ""), *ch.get("points", [])]]

    if a.get("concepts"):
        d.heading("Key concepts")
        for c in sorted(a["concepts"], key=lambda c: -c.get("importance", 0)):
            d.text(c["term"], size=10.5, bold=True, gap=0.3)
            d.text(f"{c['definition']} {c.get('loc', '')}", size=10, gap=1.2)
            cited.append((c.get("loc", ""), c["term"]))

    if a.get("glossary"):
        d.heading("Glossary")
        for g in sorted(a["glossary"], key=lambda g: g["term"].lower()):
            d.text(f"{g['term']} — {g['definition']} {g.get('loc', '')}", size=9.5, gap=0.8)
            cited.append((g.get("loc", ""), g["term"]))

    quiz = guide.get("quiz") or []
    if quiz:
        d.heading("Questions")
        for n, q in enumerate(quiz, 1):
            kind = " · ".join(filter(None, [q.get("qtype", "mcq").replace("_", " "), q.get("bloom"), q.get("difficulty")]))
            d.text(f"Q{n} ({kind}). {q['question']}", size=10, bold=True, gap=0.3)
            for j, o in enumerate(q["options"]):
                d.bullet(f"{chr(65 + j)}. {o}", indent=6, size=10)
            if not q["options"]:
                d.bullet("Your answer: ______________________________", indent=6, size=10)
        d.text("Answers", size=11, bold=True, gap=0.8, color=(79, 70, 229))
        for n, q in enumerate(quiz, 1):
            given = chr(65 + q["answer_index"]) if q["answer_index"] >= 0 and q["options"] else q.get("answer_text", "")
            where = q.get("loc", "") if q.get("loc", "") not in q["explanation"] else ""
            d.text(f"Q{n}: {given} — {q['explanation']} {where}".rstrip(), size=9, gap=0.6)
            cited.append((f"{q['explanation']} {q.get('loc', '')}", f"Q{n}"))

    d.heading("References")
    d.text(f"Source. {meta['source_citation']}", size=9.5, gap=1, link=meta.get("url", ""))
    refs = references(cited, meta)
    if refs:
        d.text(f"Every bracketed locator points to the moment or page of “{meta['title']}” it comes from. In order, with "
               "what in this guide cites it" + (" (each links to that moment of the video)" if meta.get("url") else "") + ":",
               size=9, color=(99, 107, 128), gap=0.8)
        for r in refs:
            d.text(f"{r['locator']}  {', '.join(r['cited_by'][:8])}{' …' if len(r['cited_by']) > 8 else ''}",
                   size=9, gap=0.4, link=r["link"])
    prov = guide.get("provenance") or {}
    d.pdf.ln(2)
    if prov.get("engine") or prov.get("model"):
        d.text(f"Generated by {generated_by(prov)} (prompt {prov.get('prompt_version') or 'unknown'}) from a transcript with "
               f"SHA-256 {(prov.get('input_sha256') or 'unknown')[:16]}…, on this machine.", size=8, color=(99, 107, 128))
    else:
        d.text(f"How it was generated: {NOT_RECORDED}.", size=8, color=(99, 107, 128))
    return d.bytes()


# ---------------------------------------------------------------- PDF report

def report_pdf(report: dict) -> bytes:
    d = _Doc()
    pdf, font, family, clean, text, heading, bullet = d.pdf, d.font, d.family, d.clean, d.text, d.heading, d.bullet

    a, meta, prov = report["analysis"], report["meta"], report["provenance"]
    pdf.add_page()
    text("LECTURE REPORT", size=9, bold=True, color=(99, 107, 128), gap=0.5)
    text(meta["title"], size=20, bold=True, gap=2)
    rows = [("Source", f"{meta['source_type']} · {meta['source']}"), ("Length", meta["length"]),
            ("Difficulty", f"{a.get('difficulty', '')} — {a.get('difficulty_reason', '')}"),
            ("Study time", f"about {a.get('study_minutes', '?')} minutes"),
            ("Generated by", generated_by(prov)),
            ("Generated on", time.strftime("%Y-%m-%d %H:%M", time.localtime(prov["generated_at"])) if prov.get("generated_at")
             else "not recorded"),
            ("Prepared for", meta["reader"])]
    pdf.set_font(family, "", 9.5)
    for label, value in rows:
        pdf.set_text_color(99, 107, 128)
        pdf.set_font(family, "B", 9.5)
        pdf.cell(32, 5.5, clean(label))
        pdf.set_font(family, "", 9.5)
        pdf.set_text_color(30, 34, 51)
        pdf.multi_cell(0, 5.5, clean(value), new_x="LMARGIN", new_y="NEXT")

    if a.get("executive_summary"):
        heading("In brief")
        text(a["executive_summary"])
    heading("Summary")
    text(a["summary"])
    if a.get("topics"):
        text("Topics: " + ", ".join(a["topics"]), size=9.5, color=(99, 107, 128))
    if a.get("detailed_summary"):
        heading("Detailed summary")
        for d in a["detailed_summary"]:
            text(d["concept"], size=10.5, bold=True, gap=0.3)
            text(d["text"], size=10, gap=1.2)

    heading("Chapters")
    for n, ch in enumerate(a.get("sections", []), 1):
        span = ch.get("loc", "") + (f" – {ch['end_loc']}" if ch.get("end_loc") and ch.get("end_loc") != ch.get("loc") else "")
        text(f"{n}. {ch['title']}  {span}", size=11, bold=True, gap=0.5)
        if ch.get("summary"):
            text(ch["summary"], size=10, color=(70, 76, 96), gap=0.8)
        for p in ch.get("points", []):
            bullet(p)
        pdf.ln(1)

    heading("Key points")
    for t in a.get("key_takeaways", []):
        bullet(t)

    heading("Key concepts")
    for c in a.get("concepts", []):
        text(f"{c['term']}  {'●' * c.get('importance', 0) if font else ''}", size=10.5, bold=True, gap=0.3)
        text(f"{c['definition']} {c.get('loc', '')}", size=10, gap=1.2)

    if a.get("glossary"):
        heading("Glossary")
        for g in a["glossary"]:
            text(f"{g['term']} — {g['definition']} {g.get('loc', '')}", size=9.5, gap=0.8)

    if a.get("relations"):
        heading("Concept map")
        for r in a["relations"]:
            bullet(f"{r['source']}  —{r['relation']}→  {r['target']}")

    learner = report.get("learner")
    if learner:
        heading("Your progress on this lecture")
        text(f"Mastery {learner['mastery'] if learner['mastery'] is not None else '–'}% · quiz accuracy "
             f"{learner['quiz_accuracy'] if learner['quiz_accuracy'] is not None else '–'}% "
             f"({learner['quiz_answers']} answers) · {learner['cards_reviewed']} flashcards reviewed · "
             f"{learner['explanations']} explanations graded")
        for c in learner["concepts"]:
            bullet(f"{c['term']}: {c['mastery']}%" if c["mastery"] is not None else f"{c['term']}: not practised")

    if report.get("quiz"):
        heading("Self-test")
        for n, q in enumerate(report["quiz"], 1):
            kind = " · ".join(filter(None, [q.get("qtype", "mcq").replace("_", " "), q.get("bloom"), q.get("difficulty")]))
            text(f"Q{n} ({kind}). {q['question']}", size=10, bold=True, gap=0.3)
            for j, o in enumerate(q["options"]):
                bullet(f"{chr(65 + j)}. {o}", indent=6)
            if not q["options"]:
                bullet("Write your answer: ______________________________", indent=6)
        pdf.add_page()
        heading("Answers")
        for n, q in enumerate(report["quiz"], 1):
            given = f"{chr(65 + q['answer_index'])}" if q["answer_index"] >= 0 else q.get("answer_text", "")
            text(f"Q{n}: {given} — {q['explanation']}", size=9.5, gap=0.8)

    heading("How this report was produced")
    text((f"Engine: {prov.get('engine')}; model: {generated_by(prov)}; prompt version {prov.get('prompt_version') or 'unknown'}; "
          f"settings {prov.get('options', {})}. Input fingerprint (SHA-256 of the transcript): {prov.get('input_sha256') or 'unknown'}. "
          if prov.get("engine") or prov.get("model") else f"Generation details: {NOT_RECORDED}. ") +
         "Every locator in brackets points to the timestamp or page the statement comes from.",
         size=8.5, color=(99, 107, 128))
    return bytes(pdf.output())


# ---------------------------------------------------------------- Anki

# A card's difficulty follows its Bloom level: recalling is easier than evaluating.
BLOOM_DIFFICULTY = {"remember": "easy", "understand": "easy", "apply": "medium", "analyze": "medium",
                    "evaluate": "hard", "create": "hard"}
ANKI_FIELDS = ["Front", "Back", "Source", "Chapter", "Difficulty", "Concept"]


def _tag(t: str) -> str:
    return re.sub(r"[^\w-]+", "-", (t or "").strip().lower()).strip("-")[:60]


def anki_notes(title: str, cards: list[dict], chapters: dict[str, str], source: dict) -> list[dict]:
    """The brief's fields for each card: Front, Back, Tags, Source, Chapter, Difficulty (and the concept).

    cards: rows with front, back, concept, bloom, chapter_id, loc. chapters: id → title.
    source: {"title", "url"}; a timestamp becomes a link to that moment of a YouTube lecture."""
    notes = []
    for c in cards:
        loc = (c.get("loc") or "").strip("[]")
        where = f"{source['title']}, {'page ' + loc[3:].strip() if loc.startswith('p') else 'at ' + loc}" if loc else source["title"]
        link = f"{source['url']}&t={_seconds(loc)}s" if source.get("url") and loc and ":" in loc else ""
        chapter = chapters.get(c.get("chapter_id") or "", "")
        difficulty = BLOOM_DIFFICULTY.get(c.get("bloom") or "remember", "easy")
        notes.append({"id": c["id"], "front": c["front"], "back": c["back"], "source": where, "link": link, "chapter": chapter,
                      "difficulty": difficulty, "concept": c["concept"],
                      "tags": [t for t in ["cognitive-companion", f"lesson::{_tag(title)}", f"concept::{_tag(c['concept'])}",
                                           f"bloom::{c.get('bloom') or 'remember'}", f"difficulty::{difficulty}",
                                           f"chapter::{_tag(chapter)}" if chapter else ""] if t]})
    return notes


def anki_deck(lesson_id: int, title: str, notes: list[dict]) -> bytes:
    """A .apkg package; stable ids mean re-importing updates the deck instead of duplicating it."""
    import genanki

    model = genanki.Model(
        _stable_id("model", "v2"), "Cognitive Companion card (v2)",
        fields=[{"name": f} for f in ANKI_FIELDS],
        templates=[{"name": "Card 1", "qfmt": "{{Front}}",
                    "afmt": '{{FrontSide}}<hr id="answer">{{Back}}'
                            '<div class="meta">{{Concept}} · {{Chapter}} · {{Difficulty}}</div><div class="src">{{Source}}</div>'}],
        css=".card{font-family:arial;font-size:20px;text-align:center;color:#1c2233;background:#fff}"
            ".meta{margin-top:14px;font-size:13px;color:#636b80}.src{margin-top:6px;font-size:12px;color:#636b80}",
    )
    deck = genanki.Deck(_stable_id("deck", lesson_id), f"Cognitive Companion::{title}")
    for n in notes:
        source = html.escape(n["source"]) if not n["link"] else f'<a href="{html.escape(n["link"])}">{html.escape(n["source"])}</a>'
        deck.add_note(genanki.Note(model=model, fields=[html.escape(n["front"]), html.escape(n["back"]), source,
                                                        html.escape(n["chapter"]), n["difficulty"], html.escape(n["concept"])],
                                   guid=genanki.guid_for(lesson_id, n["id"]), tags=n["tags"]))
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "deck.apkg"
        genanki.Package(deck).write_to_file(str(path))
        return path.read_bytes()


def anki_text(title: str, notes: list[dict]) -> str:
    """The same cards as a tab-separated file Anki (2.1.55+) imports with File → Import, reading the
    columns, the deck and the tags from its header. Also opens in a spreadsheet."""
    def cell(t):
        return str(t).replace("\t", " ").replace("\r", " ").replace("\n", " ")
    lines = ["#separator:tab", "#html:false", f"#deck:Cognitive Companion::{cell(title)}",
             "#columns:Front\tBack\tSource\tChapter\tDifficulty\tConcept\tTags", "#tags column:7"]
    for n in notes:
        lines.append("\t".join(cell(v) for v in [n["front"], n["back"], n["source"] + (f" {n['link']}" if n["link"] else ""),
                                                   n["chapter"], n["difficulty"], n["concept"], " ".join(n["tags"])]))
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- transcript

def transcript_srt(segments: list[dict]) -> str:
    def stamp(sec: float) -> str:
        ms = int(round(sec * 1000))
        h, ms = divmod(ms, 3_600_000)
        m, ms = divmod(ms, 60_000)
        s, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    timed = [s for s in segments if s.get("start") is not None]
    blocks = []
    for n, seg in enumerate(timed):
        end = timed[n + 1]["start"] if n + 1 < len(timed) else seg["start"] + max(2.0, len(seg["text"].split()) / 2.5)
        blocks.append(f"{n + 1}\n{stamp(seg['start'])} --> {stamp(end)}\n{seg['text']}\n")
    return "\n".join(blocks)


def transcript_txt(segments: list[dict]) -> str:
    return "\n".join(f"{locator(s)} {s['text']}".strip() for s in segments) + "\n"


def length_label(segments: list[dict]) -> str:
    words = sum(len(s["text"].split()) for s in segments)
    starts = [s["start"] for s in segments if s.get("start") is not None]
    pages = {s["page"] for s in segments if s.get("page") is not None}
    if starts:
        return f"{fmt_time(max(starts))} of speech · {words:,} words"
    if pages:
        return f"{len(pages)} pages · {words:,} words"
    return f"{words:,} words"
