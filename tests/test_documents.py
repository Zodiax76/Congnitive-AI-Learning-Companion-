"""Phase 4: document intelligence — headings, paragraphs, lists, tables, figures, page numbers,
running headers/footers and references, found in a PDF's layout.

Every PDF is generated here with fpdf2, so each expected block, kind and level is known. The
unit tests at the end drive docstruct.analyse with hand-placed lines, for layouts (two columns, OCR,
references by hanging indent) that are awkward to produce exactly with a PDF library.
"""
import io

import pytest
from fpdf import FPDF
from PIL import Image

from companion import docstruct, offline, pdfdoc
from conftest import ready_lesson
from services.rag.app import chunks_for
from test_ingestion import scanned_pdf, upload

BODY = ("Entropy measures how many microscopic arrangements match the state of a system. In an isolated "
        "system it never decreases, which is the second law of thermodynamics.")
BODY2 = ("A heat engine takes heat from a hot reservoir, turns part of it into work and rejects the rest "
         "to a cold reservoir. No engine can do better than a reversible one.")


class Notes(FPDF):
    """Lecture notes with an optional running header, footer and page-number style."""

    def __init__(self, header_text=None, footer_text=None, numbers="Page {n} of {total}", **kw):
        super().__init__(**kw)
        self.header_text, self.footer_text, self.numbers = header_text, footer_text, numbers
        self.alias_nb_pages("{total}")
        self.set_auto_page_break(True, margin=25)

    def header(self):
        if self.header_text:
            self.set_font("Helvetica", size=8)
            self.cell(0, 5, self.header_text, align="C")
            self.ln(12)

    def footer(self):
        self.set_y(-15)
        if self.footer_text and self.footer_text.endswith("."):
            self.set_font("Helvetica", size=7)
            self.cell(0, 5, self.footer_text, align="C")
            return
        self.set_font("Helvetica", size=8)
        if self.footer_text:
            self.cell(0, 5, self.footer_text, align="L")
            self.set_x(self.l_margin)
        if self.numbers:
            self.cell(0, 5, self.numbers.format(n=self.page_no(), total="{total}"), align="R")

    def heading(self, text, size=16, bold=True):
        self.set_font("Helvetica", "B" if bold else "", size)
        self.multi_cell(0, size * 0.5, text, new_x="LMARGIN", new_y="NEXT")
        self.ln(3)

    def para(self, text, size=11, style=""):
        self.set_font("Helvetica", style, size)
        self.multi_cell(0, 5.5, text, new_x="LMARGIN", new_y="NEXT")
        self.ln(4)

    def bullets(self, items, marker="\x95"):
        self.set_font("Helvetica", size=11)
        for item in items:
            self.set_x(self.l_margin + 4)
            self.cell(5, 5.5, marker)
            self.multi_cell(0, 5.5, item, new_x="LMARGIN", new_y="NEXT")
        self.ln(4)

    def table_of(self, rows):
        self.set_font("Helvetica", size=10)
        with self.table(first_row_as_headings=False) as t:
            for row in rows:
                r = t.row()
                for cell in row:
                    r.cell(cell)
        self.ln(4)

    def bottom_line(self, text):
        """A line in the bottom margin, outside header()/footer() (auto page breaks would move it)."""
        self.set_auto_page_break(False)
        self.set_y(-15)
        self.set_font("Helvetica", size=8)
        self.cell(0, 5, text, align="C")
        self.set_auto_page_break(True, margin=25)

    def picture(self, w=60, h=30, colour="steelblue"):
        img = Image.new("RGB", (int(w * 4), int(h * 4)), colour)
        buf = io.BytesIO()
        img.save(buf, "PNG")
        self.image(buf, w=w, h=h)
        self.ln(2)


def build(tmp_path, fill, name="notes.pdf", **kw):
    pdf = Notes(**kw)
    fill(pdf)
    path = tmp_path / name
    path.write_bytes(bytes(pdf.output()))
    return pdfdoc.extract(path)


def kinds(segments, page=None):
    return [(s["kind"], s["text"].split("\n")[0][:30]) for s in segments if page is None or s["page"] == page]


# ---------------------------------------------------------------- a full set of lecture notes

def lecture(pdf):
    pdf.add_page()
    pdf.heading("Thermodynamics", size=22)
    pdf.heading("1 Entropy", size=16)
    pdf.para(BODY)
    pdf.heading("1.1 Microstates", size=13)
    pdf.para("Three facts about microstates:")
    pdf.bullets(["A microstate is one exact arrangement of every particle.",
                 "A macrostate is described by pressure, volume and temperature, and many microstates "
                 "share it, which is why this item is long enough to wrap onto a second line.",
                 "Boltzmann linked the two with S = k ln W."])
    pdf.para("Table 1: Specific heats of common gases", size=9)
    pdf.table_of([("Gas", "Cp (kJ/kg K)", "Cv (kJ/kg K)"), ("Air", "1.005", "0.718"),
                  ("Helium", "5.193", "3.116"), ("Steam", "1.996", "1.463")])
    pdf.add_page()
    pdf.heading("2 Heat engines", size=16)
    pdf.para(BODY2)
    pdf.picture()
    pdf.para("Figure 1: A heat engine between two reservoirs.", size=9, style="I")
    pdf.para("Figure 1 shows that the engine rejects heat. " + BODY2)
    pdf.heading("Key terms", size=11)
    pdf.para("Reservoir, efficiency and the Carnot cycle are defined in the glossary.")
    pdf.add_page()
    pdf.heading("References", size=16)
    pdf.para("[1] Carnot, S. (1824). Reflections on the Motive Power of Fire. Paris: Bachelier.\n"
             "[2] Clausius, R. (1865). The Mechanical Theory of Heat. London: Van Voorst.\n"
             "[3] Boltzmann, L. (1877). On the relationship between the second law and probability. Vienna.")


@pytest.fixture
def notes(tmp_path):
    return build(tmp_path, lecture, header_text="PHY201 Thermodynamics - Lecture notes")


def test_every_block_kind_is_found(notes):
    segments, info = notes
    assert kinds(segments) == [
        ("heading", "Thermodynamics"), ("heading", "1 Entropy"), ("paragraph", "Entropy measures how many micr"),
        ("heading", "1.1 Microstates"), ("paragraph", "Three facts about microstates:"),
        ("list", "A microstate is one exact arra"), ("table", "Table 1: Specific heats of com"),
        ("heading", "2 Heat engines"), ("paragraph", "A heat engine takes heat from "),
        ("figure", "Figure 1: A heat engine betwee"), ("paragraph", "Figure 1 shows that the engine"),
        ("heading", "Key terms"), ("paragraph", "Reservoir, efficiency and the "),
        ("heading", "References"), ("reference", "[1] Carnot, S. (1824). Reflect"),
        ("reference", "[2] Clausius, R. (1865). The M"), ("reference", "[3] Boltzmann, L. (1877). On t")]
    s = info["structure"]
    assert (s["headings"], s["paragraphs"], s["lists"], s["tables"], s["figures"], s["references"]) == (6, 5, 1, 1, 1, 3)
    assert s["body_font_size"] == 11.0
    assert info["paragraphs"] == len(segments) == s["blocks"]       # kept for lessons from Phase 3


def test_heading_levels_and_paths(notes):
    segments, info = notes
    levels = [(s["text"], s["level"]) for s in segments if s["kind"] == "heading"]
    # 22 pt, 16 pt, 13 pt; "Key terms" is bold at body size, so below every larger heading.
    assert levels == [("Thermodynamics", 1), ("1 Entropy", 2), ("1.1 Microstates", 3), ("2 Heat engines", 2),
                      ("Key terms", 4), ("References", 2)]
    by_text = {s["text"].split("\n")[0][:12]: s for s in segments}
    assert by_text["Three facts "]["heading_path"] == ["Thermodynamics", "1 Entropy", "1.1 Microstates"]
    assert by_text["A heat engin"]["heading_path"] == ["Thermodynamics", "2 Heat engines"]
    assert by_text["Reservoir, e"]["heading_path"] == ["Thermodynamics", "2 Heat engines", "Key terms"]
    assert info["structure"]["outline"][:2] == [{"title": "Thermodynamics", "level": 1, "page": 1},
                                                {"title": "1 Entropy", "level": 2, "page": 1}]


def test_lists_keep_items_and_wrapped_lines(notes):
    segments, _ = notes
    (lst,) = [s for s in segments if s["kind"] == "list"]
    assert len(lst["items"]) == 3
    assert lst["items"][0] == "A microstate is one exact arrangement of every particle."
    assert lst["items"][1].endswith("wrap onto a second line.") and "\x95" not in lst["text"] and "•" not in lst["text"]
    assert lst["text"] == "\n".join(lst["items"])


def test_tables_keep_rows_columns_and_caption(notes):
    segments, _ = notes
    (table,) = [s for s in segments if s["kind"] == "table"]
    assert table["caption"] == "Table 1: Specific heats of common gases"
    assert table["rows"] == [["Gas", "Cp (kJ/kg K)", "Cv (kJ/kg K)"], ["Air", "1.005", "0.718"],
                             ["Helium", "5.193", "3.116"], ["Steam", "1.996", "1.463"]]
    assert table["text"].splitlines()[1:3] == ["Gas | Cp (kJ/kg K) | Cv (kJ/kg K)", "Air | 1.005 | 0.718"]
    # The caption sits above the table, so the table's box starts at the caption.
    x0, y0, x1, y1 = table["bbox"]
    assert 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1


def test_figures_pair_image_and_caption_and_a_sentence_is_not_a_caption(notes):
    segments, info = notes
    (fig,) = [s for s in segments if s["kind"] == "figure"]
    assert fig["text"] == "Figure 1: A heat engine between two reservoirs."
    img = fig["image_bbox"]
    assert img[3] <= fig["bbox"][3] and fig["bbox"][1] == img[1]      # the box covers image and caption
    assert info["structure"]["figure_list"] == [{"page": 2, "bbox": img, "caption": fig["text"]}]
    # "Figure 1 shows that…" in body type is a sentence about the figure, so it stays a paragraph.
    assert any(s["kind"] == "paragraph" and s["text"].startswith("Figure 1 shows") for s in segments)


def test_page_numbers_and_running_headers_are_removed_and_labelled(notes):
    segments, info = notes
    text = " ".join(s["text"] for s in segments)
    assert "Lecture notes" not in text and "Page 1 of 3" not in text
    assert info["structure"]["removed"] == {"page_numbers": 3, "headers": 3, "footers": 0}
    assert {s["page"]: s["page_label"] for s in segments} == {1: "1", 2: "2", 3: "3"}
    assert [s["block"] for s in segments if s["page"] == 1] == list(range(1, 8))   # renumbered after removal


def test_references_are_split_into_entries(notes):
    segments, _ = notes
    refs = [s for s in segments if s["kind"] == "reference"]
    assert [r["text"][:3] for r in refs] == ["[1]", "[2]", "[3]"]
    assert refs[1]["text"] == "[2] Clausius, R. (1865). The Mechanical Theory of Heat. London: Van Voorst."
    assert all(r["heading_path"] == ["Thermodynamics", "References"] for r in refs)
    assert refs[0]["bbox"][3] <= refs[1]["bbox"][1] + 1e-6           # each entry has its own box


def test_structured_segments_feed_search_units(notes):
    segments, _ = notes
    units = offline.build_units(segments)
    assert all(u["page"] is not None for u in units)
    chunks = chunks_for(segments)
    assert chunks and all(c["loc"].startswith("[p. ") for c in chunks)
    joined = " ".join(c["text"] for c in chunks)
    assert "Helium | 5.193 | 3.116" in joined and "Page 2 of 3" not in joined


# ---------------------------------------------------------------- page furniture

def test_footer_with_page_number_inside_and_roman_numbers(tmp_path):
    def fill(pdf):
        for n in range(4):
            pdf.add_page()
            pdf.para(f"Section {n} discusses topic {n}. " + BODY)
    segments, info = build(tmp_path, fill, footer_text="PHY201 - Spring term 2026", numbers="- {n} -")
    assert info["structure"]["removed"] == {"page_numbers": 4, "headers": 0, "footers": 4}
    assert all("Spring term" not in s["text"] for s in segments)
    assert [s["page_label"] for s in segments] == ["1", "2", "3", "4"]

    segments, info = build(tmp_path, fill, name="roman.pdf", numbers="{n}")
    assert info["structure"]["removed"]["page_numbers"] == 4

    segments, info = build(tmp_path, fill, name="copyright.pdf", footer_text="(c) 2026 University. All rights reserved.")
    assert info["structure"]["removed"]["footers"] == 4 and all("reserved" not in s["text"] for s in segments)

    def roman(pdf):
        for numeral in ("i", "ii", "iii"):
            pdf.add_page()
            pdf.para("Preface. " + BODY)
            pdf.bottom_line(numeral)
    segments, info = build(tmp_path, roman, name="preface.pdf", numbers=None)
    assert [s["page_label"] for s in segments] == ["i", "ii", "iii"]


def test_furniture_guards(tmp_path):
    # One page: nothing repeats, so a header-like first line is kept; a number in the text stays.
    def one(pdf):
        pdf.add_page()
        pdf.para("Course handout")
        pdf.para("The answer to question 4 is 42.")
    segments, info = build(tmp_path, one, numbers=None)
    assert [s["text"] for s in segments] == ["Course handout", "The answer to question 4 is 42."]
    assert info["structure"]["removed"] == {"page_numbers": 0, "headers": 0, "footers": 0}

    # The same heading at the top of two pages is a heading, not a running header.
    def repeated(pdf):
        for _ in range(2):
            pdf.add_page()
            pdf.heading("Exercises", size=18)
            pdf.para(BODY)
    segments, info = build(tmp_path, repeated, name="exercises.pdf", numbers=None)
    assert [s["kind"] for s in segments] == ["heading", "paragraph", "heading", "paragraph"]

    # Templated text opening every page (only its numbers change) is long, so it is content.
    def templated(pdf):
        for n in range(3):
            pdf.add_page()
            pdf.para(f"Worksheet {n}: answer every question below in full sentences, showing your working.")
            pdf.para(BODY)
    segments, info = build(tmp_path, templated, name="worksheets.pdf", numbers=None)
    assert len(segments) == 6 and info["structure"]["removed"]["headers"] == 0

    # A number at the bottom of a page that isn't the last thing on it is content.
    def table_end(pdf):
        pdf.add_page()
        pdf.set_y(-40)
        pdf.para("Total")
        pdf.para("1250")
        pdf.bottom_line("Prepared by the department")
    segments, info = build(tmp_path, table_end, name="end.pdf", numbers=None)
    assert "1250" in [s["text"] for s in segments]


# ---------------------------------------------------------------- lists, paragraphs, headings

def test_numbered_and_dash_lists_and_mid_sentence_guard(tmp_path):
    def fill(pdf):
        pdf.add_page()
        pdf.para("To measure the specific heat:")
        pdf.set_font("Helvetica", size=11)
        for line in ("1. Weigh the sample.", "2. Heat it by a known amount.", "3. Record the temperature rise."):
            pdf.multi_cell(0, 5.5, line, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(4)
        for line in ("- conduction", "- convection", "- radiation"):
            pdf.multi_cell(0, 5.5, line, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(4)
        # A wrapped sentence whose second line happens to start with a dash or a number.
        pdf.multi_cell(0, 5.5, "The efficiency depends on two temperatures and the working fluid used in the cycle", new_x="LMARGIN", new_y="NEXT")
        pdf.multi_cell(0, 5.5, "- which the designer chooses - and on friction losses.", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(4)
        pdf.para("1. A single numbered line is not a list.")
    segments, _ = build(tmp_path, fill, numbers=None)
    assert [s["kind"] for s in segments] == ["paragraph", "list", "list", "paragraph", "paragraph"]
    assert segments[1]["items"] == ["Weigh the sample.", "Heat it by a known amount.", "Record the temperature rise."]
    assert segments[2]["items"] == ["conduction", "convection", "radiation"]
    assert segments[3]["text"].endswith("- which the designer chooses - and on friction losses.")


def test_heading_followed_directly_by_text_is_split_and_long_bold_is_not_a_heading(tmp_path):
    def fill(pdf):
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 11)
        pdf.multi_cell(0, 5.5, "Summary", new_x="LMARGIN", new_y="NEXT")   # no gap before the body text
        pdf.set_font("Helvetica", "", 11)
        pdf.multi_cell(0, 5.5, BODY, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(4)
        pdf.para("Warning: never open the autoclave while it is under pressure.", style="B")
        pdf.para(BODY2)
    segments, _ = build(tmp_path, fill, numbers=None)
    assert [(s["kind"], s["text"][:9]) for s in segments] == [
        ("heading", "Summary"), ("paragraph", "Entropy m"), ("paragraph", "Warning: "), ("paragraph", "A heat en")]


def test_ordinary_text_pdf_is_all_paragraphs(tmp_path):
    from test_ingestion import NOTES, text_pdf
    path = tmp_path / "plain.pdf"
    path.write_bytes(text_pdf(NOTES))
    segments, info = pdfdoc.extract(path)
    assert [s["kind"] for s in segments] == ["paragraph"] * 3
    assert info["structure"]["removed"] == {"page_numbers": 0, "headers": 0, "footers": 0}


# ---------------------------------------------------------------- figures

def test_icons_and_background_images_are_not_figures(tmp_path):
    def fill(pdf):
        pdf.add_page()
        pdf.image(_png(), x=0, y=0, w=pdf.w, h=pdf.h)              # a full-page background
        pdf.image(_png(), x=10, y=40, w=4, h=4)                     # a tiny icon
        pdf.set_y(60)
        pdf.para(BODY)
        pdf.picture(w=70, h=40)                                     # a real figure, but no caption
        pdf.para(BODY2)
    segments, info = build(tmp_path, fill, numbers=None)
    assert [s["kind"] for s in segments] == ["paragraph", "paragraph"]   # the text isn't swallowed by the background
    (fig,) = info["structure"]["figure_list"]
    assert fig["caption"] is None and fig["page"] == 1


def test_vector_figure_caption_is_still_a_figure(tmp_path):
    def fill(pdf):
        pdf.add_page()
        pdf.para(BODY)
        pdf.rect(20, 60, 80, 40)                                    # a drawing, not an image
        pdf.set_y(105)
        pdf.para("Fig. 2. The Carnot cycle on a P-V diagram.", size=9)
    segments, info = build(tmp_path, fill, numbers=None)
    assert segments[-1]["kind"] == "figure" and segments[-1].get("image_bbox") is None
    assert info["structure"]["figure_list"] == []


def _png(colour="lightgrey"):
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), colour).save(buf, "PNG")
    buf.seek(0)
    return buf


# ---------------------------------------------------------------- scanned pages

def test_scanned_page_gets_kinds_without_font_information(tmp_path):
    pytest.importorskip("rapidocr")
    path = tmp_path / "scan.pdf"
    path.write_bytes(scanned_pdf(["Chapter 3: Heat engines", "", "A heat engine converts heat into work.",
                                  "Its efficiency is limited by the Carnot cycle."]))
    segments, info = pdfdoc.extract(path)
    assert all(s["method"] == "ocr" and s["kind"] in docstruct.KINDS for s in segments)
    assert "heat engine converts heat into work" in " ".join(s["text"] for s in segments).lower()
    assert all(s["confidence"] > 0.8 for s in segments)


# ---------------------------------------------------------------- the pipeline

def test_pdf_lesson_stores_structure(new_user, tmp_path):
    client = new_user()
    pdf = Notes(header_text="PHY201 Thermodynamics - Lecture notes")
    lecture(pdf)
    lesson = ready_lesson(client, upload(client, "thermo.pdf", bytes(pdf.output())))
    assert lesson["status"] == "ready", lesson["status_detail"]
    meta = lesson["source_meta"]
    assert meta["structure"]["tables"] == 1 and meta["structure"]["references"] == 3
    assert meta["structure"]["removed"]["page_numbers"] == 3
    by_kind = {s["kind"] for s in lesson["segments"]}
    assert by_kind == {"heading", "paragraph", "list", "table", "figure", "reference"}
    assert all("lines" not in s and "item_lines" not in s for s in lesson["segments"])   # no working fields stored
    page = client.get(f"/api/lessons/{lesson['id']}/transcript.txt")
    assert page.status_code == 200 and "Page 1 of 3" not in page.text


# ---------------------------------------------------------------- docstruct on hand-placed lines

def line(text, x0, y0, x1, size=10.0, bold=False, h=0.012):
    return {"text": text, "bbox": [x0, y0, x1, y0 + h], "size": size, "bold": bold}


def page(lines, number=1, method="text", images=()):
    return {"number": number, "method": method, "width": 612.0, "height": 792.0, "lines": lines, "images": list(images)}


def column(texts, x0, x1, y0, step=0.016):
    return [line(t, x0, y0 + k * step, x1) for k, t in enumerate(texts)]


def test_two_columns_are_read_one_after_the_other():
    left = [f"left column line {k} about entropy and order in gases" for k in range(8)]
    right = [f"right column line {k} about engines and their work" for k in range(8)]
    lines = [line("A two-column paper title", 0.1, 0.12, 0.9, size=16)]
    lines += column(left, 0.08, 0.47, 0.2) + column(right, 0.53, 0.92, 0.2)
    blocks, structure = docstruct.analyse([page(lines)])
    assert structure["two_column_pages"] == [1]
    assert [b["kind"] for b in blocks] == ["heading", "paragraph", "paragraph"]
    assert blocks[1]["text"].startswith("left column line 0") and "right" not in blocks[1]["text"]
    assert blocks[2]["text"].startswith("right column line 0") and blocks[2]["text"].endswith("line 7 about engines and their work")


def test_single_column_text_with_a_short_table_is_not_two_columns():
    lines = column([BODY[:80], BODY[80:]], 0.1, 0.9, 0.2)
    for k, (a, b, c) in enumerate([("Gas", "Cp", "Cv"), ("Air", "1.005", "0.718"), ("Helium", "5.193", "3.116")]):
        y = 0.3 + k * 0.02
        lines += [line(a, 0.1, y, 0.2), line(b, 0.4, y, 0.46), line(c, 0.7, y, 0.76)]
    blocks, structure = docstruct.analyse([page(lines)])
    assert structure["two_column_pages"] == []
    assert [b["kind"] for b in blocks] == ["paragraph", "table"]
    assert blocks[1]["rows"] == [["Gas", "Cp", "Cv"], ["Air", "1.005", "0.718"], ["Helium", "5.193", "3.116"]]


def test_table_with_an_empty_cell_and_misaligned_rows():
    lines = []
    for k, cells in enumerate([[("Metal", 0.1), ("Density", 0.4), ("Melting point", 0.7)],
                               [("Iron", 0.1), ("7.87", 0.42), ("1538", 0.71)],
                               [("Mercury", 0.1), ("13.5", 0.42)]]):          # no melting point given
        lines += [line(t, x, 0.3 + k * 0.02, x + 0.12) for t, x in cells]
    blocks, _ = docstruct.analyse([page(lines)])
    assert blocks[0]["kind"] == "table"
    assert blocks[0]["rows"][2] == ["Mercury", "13.5", ""]

    # Two lines side by side that don't line up as columns are not a table.
    lines = [line("Name: Ada Lovelace", 0.1, 0.3, 0.3), line("Date: 1 October", 0.6, 0.3, 0.8),
             line("This sentence continues the form with a lot of ordinary words in it.", 0.1, 0.32, 0.9)]
    blocks, _ = docstruct.analyse([page(lines)])
    assert all(b["kind"] != "table" for b in blocks)


def test_references_by_hanging_indent_and_numbered_list():
    lines = [line("Bibliography", 0.1, 0.1, 0.3, size=14, bold=True)]
    entries = [("Carnot, S. (1824). Reflections on the Motive", "Power of Fire. Paris."),
               ("Clausius, R. (1865). The Mechanical Theory of", "Heat. London."),
               ("Joule, J. P. (1850). On the mechanical equivalent of", "heat. Phil. Trans.")]
    y = 0.15
    for first, second in entries:
        lines += [line(first, 0.1, y, 0.85), line(second, 0.13, y + 0.014, 0.5)]
        y += 0.028
    blocks, _ = docstruct.analyse([page(lines)])
    refs = [b for b in blocks if b["kind"] == "reference"]
    assert [r["text"] for r in refs] == [f"{a} {b}" for a, b in entries]

    lines = [line("References", 0.1, 0.1, 0.3, size=14, bold=True),
             line("1. Carnot, S. (1824). Reflections.", 0.1, 0.15, 0.6),
             line("2. Clausius, R. (1865). The Mechanical Theory of Heat.", 0.1, 0.165, 0.7),
             line("Appendix", 0.1, 0.3, 0.3, size=14, bold=True),
             line("The appendix has ordinary text.", 0.1, 0.35, 0.6)]
    blocks, _ = docstruct.analyse([page(lines)])
    assert [b["kind"] for b in blocks] == ["heading", "reference", "reference", "heading", "paragraph"]
    assert blocks[1]["text"] == "1. Carnot, S. (1824). Reflections."   # the entry keeps its number


def test_ocr_lines_use_line_height_for_headings():
    lines = [{"text": "Chapter 3", "bbox": [0.1, 0.1, 0.4, 0.14], "score": 0.97},           # tall line
             {"text": "A heat engine converts heat into work.", "bbox": [0.1, 0.2, 0.8, 0.22], "score": 0.99},
             {"text": "Its efficiency is limited.", "bbox": [0.1, 0.225, 0.5, 0.245], "score": 0.95},
             {"text": "So is every real engine.", "bbox": [0.1, 0.25, 0.48, 0.272], "score": 0.9}]
    blocks, structure = docstruct.analyse([page(lines, method="ocr")])
    assert [(b["kind"], b.get("level")) for b in blocks] == [("heading", 1), ("paragraph", None)]
    assert structure["body_font_size"] is None                      # no text layer in this document
    assert blocks[1]["text"] == "A heat engine converts heat into work. Its efficiency is limited. So is every real engine."


def test_text_on_an_image_becomes_the_figures_labels():
    img = [0.2, 0.3, 0.7, 0.6]
    lines = [line(BODY, 0.1, 0.2, 0.9),
             line("Hot reservoir", 0.3, 0.35, 0.45, size=7), line("Cold reservoir", 0.3, 0.55, 0.46, size=7),
             line("Figure 4: The engine.", 0.2, 0.62, 0.5, size=8),
             line(BODY2, 0.1, 0.7, 0.9)]
    blocks, structure = docstruct.analyse([page(lines, images=[img])])
    assert [b["kind"] for b in blocks] == ["paragraph", "figure", "paragraph"]
    assert blocks[1]["text"] == "Figure 4: The engine.\nHot reservoir · Cold reservoir"
    assert blocks[1]["labels"] == ["Hot reservoir", "Cold reservoir"]

    # Without a caption, labelled art is still kept (its words are searchable), in reading order.
    blocks, _ = docstruct.analyse([page([lines[0], lines[1], lines[2], lines[4]], images=[img])])
    assert [b["kind"] for b in blocks] == ["paragraph", "figure", "paragraph"]


def test_empty_and_degenerate_input():
    assert docstruct.analyse([])[0] == []
    blocks, structure = docstruct.analyse([page([]), page([line("   ", 0.1, 0.1, 0.2)], number=2)])
    assert blocks == [] and structure["blocks"] == 0
    blocks, _ = docstruct.analyse([page([line("Just one line", 0.1, 0.5, 0.3)])])
    assert [(b["kind"], b["block"], b["page"]) for b in blocks] == [("paragraph", 1, 1)]


def test_analysis_is_deterministic(tmp_path):
    first = build(tmp_path, lecture, name="a.pdf", header_text="Header")
    second = build(tmp_path, lecture, name="b.pdf", header_text="Header")
    assert first == second
