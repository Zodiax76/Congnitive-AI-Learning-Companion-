"""Document intelligence (Phase 4): read a PDF by its structure, not as a stream of lines.

    analyse(pages) -> (blocks, structure)

`pages` is what pdfdoc extracts: for each page its number, how it was read ("text" or "ocr"), its size
in points, its text pieces (each with a 0-1 top-left-origin bbox, and the font size and weight where
the PDF has a text layer) and the boxes of its images. Every block that comes back has a `kind`:

    heading     larger than the body text, or bold and short; with a `level` (1 = largest)
    paragraph   running text
    list        bulleted or numbered items, kept as `items`
    table       cells aligned in columns over two or more rows, kept as `rows` (with its `caption`)
    figure      an image and its "Figure 3: …" caption (or a caption whose figure is vector art)
    caption     a "Table 2" / "Figure 4" caption with nothing to attach it to
    reference   one entry of a References / Bibliography section, or a "[12] …" line

Page furniture is found and taken out, because it would otherwise turn up in search passages and
notes: **page numbers** ("3", "Page 3 of 9", "- iv -") at the very top or bottom of a page, and
**running headers and footers**, lines that repeat (numbers aside) in the same margin on at least half
the pages. The printed page number is kept as `page_label` on the page's blocks.

Two-column pages are read column by column (a full-width title or figure caption splits the page
into bands), so a paragraph is never stitched together from both columns. Every block keeps the
`heading_path` of the headings above it, which later stages use as its chapter and section.

Everything here is plain geometry and patterns: no model, no network, deterministic.
"""
import math
import re
from collections import Counter

KINDS = ("heading", "paragraph", "list", "table", "figure", "caption", "reference")

TOP_BAND, BOTTOM_BAND = 0.1, 0.9   # where running headers, footers and page numbers live
PARAGRAPH_GAP = 0.9                # a vertical gap above this many line-heights starts a new block
HEADING_RATIO = 1.15               # a heading's font is at least this much larger than the body text
OCR_HEADING_RATIO = 1.3            # OCR only has line heights, which are noisier than font sizes
CELL_GAP_EM = 0.8                  # pieces of one line closer than this (in ems) are the same line;
                                   # a two-column gutter is about 1 em, a word space 0.25-0.5
MIN_FIGURE_AREA = 0.01             # images smaller than 1% of the page are icons or bullets
MAX_FIGURE_AREA = 0.6              # an image covering most of the page is its background, not a figure
MAX_HEADING_WORDS = 20
MAX_FURNITURE_WORDS = 12

_BULLET = re.compile(r"^\s*([•●○◦▪▫■□‣⁃∙·➢➤►✓✔◆◇])\s*")
_ENUM = re.compile(r"^\s*(\(?(?:\d{1,3}|[a-zA-Z]|[ivxIVX]{1,5})[.)]|[-–—*])\s+(?=\S)")
_ROMAN = re.compile(r"^(?=[mdclxvi])m{0,3}(cm|cd|d?c{0,3})(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})$", re.I)
_PAGE_NO = re.compile(r"^(?:page|pg\.?|p\.)?\s*[-–—]?\s*(\d{1,4}|[mdclxvi]{1,7})\s*[-–—]?\s*(?:(?:of|/)\s*\d{1,4})?$", re.I)
_PAGE_IN_TEXT = re.compile(r"\bpage\s+(\d{1,4})\b", re.I)
_CAPTION = re.compile(r"^(?P<what>fig(?:ure)?s?\.?|table|tab\.|chart|diagram|plate|graph|illustration)\s*"
                      r"(?P<n>\d+(?:[.\-]\d+)*|[ivx]+)\b\s*(?P<sep>[.:\-–—])?", re.I)
_FIGURE_WORDS = ("fig", "chart", "diagram", "plate", "graph", "illustration")
_REF_HEADING = re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*|[ivx]+\.\s*)?(references|bibliography|works cited|literature cited|"
                          r"reference list|sources|further reading|citations)\s*$", re.I)
_REF_ENTRY = re.compile(r"^\s*(\[\d{1,4}\]|\d{1,3}\.\s)")
_SENTENCE_END = (".", "!", "?", ":", ";")


def _words(text: str) -> int:
    return len(text.split())


def _union(boxes) -> list[float]:
    boxes = list(boxes)
    return [round(min(b[0] for b in boxes), 4), round(min(b[1] for b in boxes), 4),
            round(max(b[2] for b in boxes), 4), round(max(b[3] for b in boxes), 4)]


def _height(box) -> float:
    return max(box[3] - box[1], 1e-6)


def _clean(text: str) -> str:
    return " ".join(text.replace("\x02", "-").replace("\xad", "").split())


# ---------------------------------------------------------------- lines and rows

def _rows(cells: list[dict]) -> list[list[dict]]:
    """Group pieces that share a baseline into rows (top to bottom), each row sorted left to right."""
    rows: list[list[dict]] = []
    for cell in sorted(cells, key=lambda c: ((c["bbox"][1] + c["bbox"][3]) / 2, c["bbox"][0])):
        if rows:
            row = rows[-1]
            top, bottom = min(c["bbox"][1] for c in row), max(c["bbox"][3] for c in row)
            overlap = min(bottom, cell["bbox"][3]) - max(top, cell["bbox"][1])
            if overlap >= 0.5 * min(bottom - top, _height(cell["bbox"])):
                row.append(cell)
                continue
        rows.append([cell])
    return [sorted(r, key=lambda c: c["bbox"][0]) for r in rows]


def _merge(pieces: list[dict], page: dict) -> dict:
    """Pieces of one line → one line, with the size and weight most of its characters have."""
    sizes, bold, chars, scores = Counter(), 0, 0, []
    for p in pieces:
        n = p.get("chars") or max(len(p["text"].strip()), 1)
        if p.get("size"):
            sizes[round(p["size"] * 2) / 2] += n
        bold += n if p.get("bold") else 0
        chars += n
        scores += p.get("scores") or ([p["score"]] if p.get("score") is not None else [])
    return {"text": _clean(" ".join(p["text"] for p in pieces)), "bbox": _union(p["bbox"] for p in pieces),
            "size": sizes.most_common(1)[0][0] if sizes else None, "bold": bold * 2 > chars,
            "scores": scores, "chars": chars}


def _cells(pieces: list[dict], page: dict) -> list[dict]:
    """Merge the pieces pdfium returns (it splits a line at every font change) into lines, keeping
    pieces apart where a wide gap separates them: those are table cells or separate columns."""
    width = page.get("width") or 612.0
    out = []
    for row in _rows([p for p in pieces if p["text"].strip()]):
        group = [row[0]]
        for piece in row[1:]:
            size = piece.get("size") or _height(piece["bbox"]) * (page.get("height") or 792.0)
            em = size / width
            if piece["bbox"][0] - group[-1]["bbox"][2] < CELL_GAP_EM * em:
                group.append(piece)
            else:
                out.append(_merge(group, page))
                group = [piece]
        out.append(_merge(group, page))
    return [c for c in out if c["text"]]


# ---------------------------------------------------------------- page furniture

def _furniture_key(text: str) -> str:
    return re.sub(r"\d+", "#", text.lower()).strip()


def _page_number(text: str) -> str | None:
    m = _PAGE_NO.match(text.strip())
    if not m:
        return None
    value = m.group(1)
    if not value.isdigit() and not _ROMAN.match(value):
        return None
    return value


def _strip_furniture(pages: list[dict], bodies: dict) -> dict:
    """Remove page numbers and running headers/footers from every page's cells; set page labels."""
    zone = lambda c: "top" if c["bbox"][3] <= TOP_BAND else "bottom" if c["bbox"][1] >= BOTTOM_BAND else None
    seen: Counter = Counter()
    for page in pages:
        seen.update({(zone(c), _furniture_key(c["text"])) for c in page["cells"] if zone(c)})
    min_pages = max(2, math.ceil(len(pages) / 2))
    removed = {"page_numbers": 0, "headers": 0, "footers": 0}
    for page in pages:
        body = bodies.get(page["method"])
        drop = set()
        for where in ("top", "bottom"):
            rows = _rows([c for c in page["cells"] if zone(c) == where])
            if where == "bottom":
                rows.reverse()
            # Furniture sits at the edge: walk inwards from it and stop at the first line that isn't.
            for row in rows:
                kinds = []
                for c in row:
                    number = _page_number(c["text"])
                    repeated = len(pages) >= 2 and seen[(where, _furniture_key(c["text"]))] >= min_pages
                    heading_sized = body and c.get("size") and c["size"] >= body * HEADING_RATIO
                    small = body and c.get("size") and c["size"] < body * 0.95
                    if number is not None:
                        kinds.append(("page_numbers", number))
                    # A running header is a short line in small or body type; the same chapter title atop
                    # two pages, or a templated sentence that opens every page, is content. (A footer in
                    # small type may end in a full stop: "All rights reserved.")
                    elif repeated and not heading_sized and _words(c["text"]) <= MAX_FURNITURE_WORDS \
                            and (small or not c["text"].rstrip().endswith(".")):
                        found = _PAGE_IN_TEXT.search(c["text"])
                        kinds.append(("headers" if where == "top" else "footers", found.group(1) if found else None))
                    else:
                        kinds.append(None)
                if not all(kinds):
                    break
                for c, (kind, label) in zip(row, kinds):
                    drop.add(id(c))
                    removed[kind] += 1
                    if label and not page.get("label"):
                        page["label"] = label
        page["cells"] = [c for c in page["cells"] if id(c) not in drop]
        # Icons, bullets and repeated logos in the margins are furniture too, not figures.
        page["images"] = [b for b in page.get("images", [])
                          if MIN_FIGURE_AREA <= (b[2] - b[0]) * (b[3] - b[1]) <= MAX_FIGURE_AREA
                          and not (b[3] <= TOP_BAND or b[1] >= BOTTOM_BAND)]
    return removed


# ---------------------------------------------------------------- columns

def _regions(cells: list[dict]) -> tuple[list[list[dict]], bool]:
    """Split a page into reading-order regions: one for a single-column page; for a two-column page,
    bands separated by full-width lines, each band read left column first."""
    best = None
    for step in range(60, 141):
        gutter = step / 200
        left = [c for c in cells if c["bbox"][2] <= gutter]
        right = [c for c in cells if c["bbox"][0] >= gutter]
        if len(left) < 3 or len(right) < 3:
            continue
        widths = lambda side: sorted(c["bbox"][2] - c["bbox"][0] for c in side)[len(side) // 2]
        if widths(left) < 0.25 or widths(right) < 0.25:  # narrow cells are a table, not columns of text
            continue
        crossing = len(cells) - len(left) - len(right)
        if crossing > 0.3 * len(cells):
            continue
        score = min(len(left), len(right)) - crossing
        if best is None or score > best[0]:
            best = (score, gutter)
    if best is None:
        return [cells], False
    gutter = best[1]
    regions, band, spanning = [], [], []

    def close_band():
        if band:
            regions.append([c for c in band if c["bbox"][2] <= gutter])
            regions.append([c for c in band if c["bbox"][2] > gutter])
            band.clear()

    for cell in sorted(cells, key=lambda c: c["bbox"][1]):
        crosses = cell["bbox"][0] < gutter < cell["bbox"][2]
        if crosses:
            close_band()
            spanning.append(cell)
        else:
            if spanning:
                regions.append(spanning)
                spanning = []
            band.append(cell)
    close_band()
    if spanning:
        regions.append(spanning)
    return [r for r in regions if r], True


# ---------------------------------------------------------------- tables

def _table_runs(rows: list[list[dict]]) -> list[tuple[int, int, list[float]]]:
    """(first row, last row, column left edges) for each run of rows whose cells line up in columns.

    A run is at least two rows with two or more cells each, close together; a short single-cell row
    inside it (a cell that wrapped, or a row with empty cells) is allowed. Every row must map onto the
    columns of the run's fullest row, and cells are short: justified prose split at wide spaces, or
    two columns of text, have long ones."""
    def close(a, b):
        return min(c["bbox"][1] for c in b) - max(c["bbox"][3] for c in a) <= 2.5 * max(_height(c["bbox"]) for c in a)

    def short(row):
        return len(row) == 1 and _words(row[0]["text"]) <= 6 and row[0]["bbox"][2] - row[0]["bbox"][0] <= 0.5

    runs, i = [], 0
    while i < len(rows):
        if len(rows[i]) < 2:
            i += 1
            continue
        j = i
        while j + 1 < len(rows) and close(rows[j], rows[j + 1]) and (len(rows[j + 1]) >= 2 or short(rows[j + 1])):
            j += 1
        while j > i and len(rows[j]) < 2:
            j -= 1
        run = rows[i:j + 1]
        anchors = [c["bbox"][0] for c in max(run, key=len)]
        words = sorted(_words(c["text"]) for r in run for c in r)
        if sum(len(r) >= 2 for r in run) >= 2 and words[len(words) // 2] <= 8 \
                and all(_columns_of(r, anchors) is not None for r in run):
            runs.append((i, j, anchors))
            i = j + 1
        else:
            i += 1
    return runs


def _columns_of(row: list[dict], anchors: list[float]) -> list[int] | None:
    """The column index of every cell in the row, or None when two cells fall in the same column."""
    tol = 0.03
    out = []
    for cell in row:
        x0, x1 = cell["bbox"][0], cell["bbox"][2]
        index = None
        for k, a in enumerate(anchors):
            end = anchors[k + 1] if k + 1 < len(anchors) else 1.0
            if a - tol <= x0 < end - tol or (x0 < a and x1 > a + tol):  # starts in the column, or reaches into it
                index = k
                break
        if index is None or (out and index <= out[-1]):
            return None
        out.append(index)
    return out


def _table_block(rows: list[list[dict]], anchors: list[float]) -> dict:
    grid = []
    for row in rows:
        values = [""] * len(anchors)
        for cell, k in zip(row, _columns_of(row, anchors)):
            values[k] = cell["text"]
        grid.append(values)
    # Drop columns that are empty in every row (an anchor from a row that turned out to be a header).
    keep = [k for k in range(len(anchors)) if any(r[k] for r in grid)]
    grid = [[r[k] for k in keep] for r in grid]
    lines = [c for r in rows for c in r]
    return {"kind": "table", "rows": grid, "lines": lines, "text": "\n".join(" | ".join(r) for r in grid)}


# ---------------------------------------------------------------- lists and paragraphs

def _marker(text: str, fresh: bool) -> str | None:
    """The list marker a line starts with, if it really is one. A bullet always is. A number, letter or
    dash only where a new item can start (`fresh`: the first line, after a gap, after a line that
    ended a sentence, or inside a list), so a wrapped line that happens to begin "– which" or "3. The"
    mid-sentence isn't taken for a list item."""
    m = _BULLET.match(text)
    if m:
        return m.group(0)
    m = _ENUM.match(text)
    return m.group(0) if m and fresh else None


def _strip_marker(text: str) -> str:
    m = _BULLET.match(text) or _ENUM.match(text)
    return _clean(text[m.end():] if m else text)


def _blocks(lines: list[dict], method: str) -> list[dict]:
    """Lines of one region (top to bottom) → paragraphs and lists, split on gaps, style and markers."""
    tolerance = 0.25 if method == "ocr" else 0.12  # OCR line heights vary with ascenders and descenders
    blocks: list[dict] = []
    current: dict | None = None

    def styled(a, b):  # a font-size or weight change between two lines
        if a.get("size") and b.get("size") and abs(a["size"] - b["size"]) > tolerance * max(a["size"], b["size"]):
            return True
        if a["bold"] != b["bold"]:
            bold = a if a["bold"] else b
            return _words(bold["text"]) <= 12 and (bold is a or not b["text"].rstrip().endswith(_SENTENCE_END))
        return False

    for line in lines:
        prev = current["lines"][-1] if current else None
        gap = line["bbox"][1] - prev["bbox"][3] if prev else 0.0
        height = _height(prev["bbox"]) if prev else 1.0
        fresh = (prev is None or current["kind"] == "list" or gap > PARAGRAPH_GAP * height
                 or prev["text"].rstrip().endswith(_SENTENCE_END))
        marker = _marker(line["text"], fresh)
        if current and current["kind"] == "list":
            if marker and gap <= 1.6 * height and not styled(prev, line):
                current["lines"].append(line)
                current["items"].append([line])
                continue
            hanging = line["bbox"][0] > current["items"][-1][0]["bbox"][0] + 0.008  # indented under its marker
            if not marker and hanging and gap <= PARAGRAPH_GAP * height and not styled(prev, line):
                current["lines"].append(line)
                current["items"][-1].append(line)
                continue
            blocks.append(current)
            current = None
        elif current:
            indent = line["bbox"][0] - prev["bbox"][0] > 0.02 and prev["text"].rstrip().endswith((".", "!", "?"))
            if gap > PARAGRAPH_GAP * height or gap < -height or styled(prev, line) or marker or indent:
                blocks.append(current)
                current = None
        if current is None:
            current = {"kind": "list", "lines": [line], "items": [[line]]} if marker else {"kind": "paragraph", "lines": [line]}
        else:
            current["lines"].append(line)
    if current:
        blocks.append(current)
    for block in blocks:
        if block["kind"] == "list" and len(block["items"]) == 1 and not _BULLET.match(block["lines"][0]["text"]):
            block["kind"] = "paragraph"  # a lone "1. …" or "– …" line is not a list
        if block["kind"] == "list":
            block["item_lines"] = block.pop("items")
            block["items"] = [t for t in (_strip_marker(" ".join(l["text"] for l in item)) for item in block["item_lines"]) if t]
            block["text"] = "\n".join(block["items"])
        else:
            block.pop("items", None)
            block["text"] = _clean(" ".join(l["text"] for l in block["lines"]))
    return [b for b in blocks if b["text"]]


def _is_heading(block: dict, body: float | None, method: str) -> bool:
    text = block["text"]
    if block["kind"] != "paragraph" or not re.search(r"[A-Za-z]", text) or _CAPTION.match(text):
        return False
    lines, words = block["lines"], _words(text)
    if len(lines) > 3 or words > MAX_HEADING_WORDS:
        return False
    size = max((l.get("size") or 0) for l in lines)
    ratio = OCR_HEADING_RATIO if method == "ocr" else HEADING_RATIO
    if body and size >= body * ratio:
        return True
    if method != "ocr" and all(l["bold"] for l in lines) and words <= 12 and len(lines) <= 2 \
            and not text.rstrip().endswith((".", ",", ";")):
        return True
    return False


# ---------------------------------------------------------------- references

def _reference_entries(block: dict) -> list[list[dict]]:
    """One block of a References section → its entries (numbered, or by hanging indent)."""
    if block["kind"] == "list":
        return block["item_lines"]
    lines = block["lines"]
    starts = [k for k, l in enumerate(lines) if _REF_ENTRY.match(l["text"])]
    if not starts:
        left = min(l["bbox"][0] for l in lines)
        if any(l["bbox"][0] > left + 0.01 for l in lines):  # hanging indent: an entry starts at the margin
            starts = [k for k, l in enumerate(lines) if l["bbox"][0] <= left + 0.005]
    if not starts or starts[0] != 0:
        starts = [0] + starts
    bounds = starts + [len(lines)]
    return [lines[a:b] for a, b in zip(bounds, bounds[1:]) if lines[a:b]]


# ---------------------------------------------------------------- the whole document

def _body_size(pages: list[dict], method: str) -> float | None:
    sizes = Counter()
    for page in pages:
        if page["method"] == method:
            for c in page["cells"]:
                if c.get("size"):
                    sizes[c["size"]] += c["chars"]
    return sizes.most_common(1)[0][0] if sizes else None


def _attach_figures(page: dict, blocks: list[dict]) -> list[dict]:
    """Pair each image with the caption just below (or above) it; text over an image is its labels."""
    figures = []
    for box in page["images"]:
        figures.append({"image_bbox": [round(v, 4) for v in box], "caption": None, "labels": []})
    captions = [b for b in blocks if b["kind"] == "caption" and b["what"] == "figure"]
    used = set()
    for fig in sorted(figures, key=lambda f: f["image_bbox"][1]):
        img = fig["image_bbox"]
        best = None
        for b in captions:
            if id(b) in used:
                continue
            box = b["bbox"]
            if min(box[2], img[2]) - max(box[0], img[0]) <= 0:
                continue
            below, above = box[1] - img[3], img[1] - box[3]
            distance = below if -0.02 <= below <= 0.15 else above if -0.02 <= above <= 0.1 else None
            if distance is not None and (best is None or abs(distance) < best[0]):
                best = (abs(distance), b)
        if best:
            used.add(id(best[1]))
            fig["caption"] = best[1]
    return figures


def analyse(pages: list[dict]) -> tuple[list[dict], dict]:
    """Classify every page's text into structural blocks; see the module docstring.

    Each page: {"number", "method": "text" | "ocr", "width", "height" (points),
                "lines": [{"text", "bbox", "size"?, "bold"?, "score"?}], "images": [bbox, ...]}.
    Returns blocks in reading order, each {"kind", "text", "page", "block", "bbox", "lines" …}, and a
    summary of the document's structure.
    """
    for page in pages:
        page["cells"] = _cells(page.get("lines", []), page)
        if page["method"] == "ocr":  # no font sizes: the line height (in points) stands in for them
            for c in page["cells"]:
                c["size"] = round(_height(c["bbox"]) * (page.get("height") or 792.0) * 2) / 2
        page.setdefault("images", [])
    bodies = {m: _body_size(pages, m) for m in ("text", "ocr")}
    removed = _strip_furniture(pages, bodies)

    out, two_column, figures_info = [], [], []
    for page in pages:
        body = bodies[page["method"]]
        # Text sitting on an image is part of the figure (axis labels, callouts), not the page's prose.
        on_image = {}
        for c in page["cells"]:
            cx, cy = (c["bbox"][0] + c["bbox"][2]) / 2, (c["bbox"][1] + c["bbox"][3]) / 2
            for k, img in enumerate(page["images"]):
                if img[0] <= cx <= img[2] and img[1] <= cy <= img[3]:
                    on_image[id(c)] = k
                    break
        flow = [c for c in page["cells"] if id(c) not in on_image]
        regions, columns = _regions(flow)
        if columns:
            two_column.append(page["number"])
        blocks = []
        for region in regions:
            rows = _rows(region)
            runs = _table_runs(rows)
            k = 0
            pending: list[dict] = []
            for first, last, anchors in runs + [(len(rows), len(rows), None)]:
                for row in rows[k:first]:
                    pending.append(row[0] if len(row) == 1 else _merge(row, page))
                blocks += _blocks(pending, page["method"])
                pending = []
                if anchors is not None:
                    blocks.append(_table_block(rows[first:last + 1], anchors))
                k = last + 1
        for b in blocks:
            b["bbox"] = _union(l["bbox"] for l in b["lines"])
            m = _CAPTION.match(b["text"]) if b["kind"] in ("paragraph", "list") else None
            size = max((l.get("size") or 0) for l in b["lines"])
            # "Figure 3: …" is a caption; "Figure 3 shows …" is a sentence, unless it's in caption-sized type.
            if m and _words(b["text"]) <= 80 and (m.group("sep") or (body and size < body * 0.95)):
                b["kind"] = "caption"
                b["what"] = "figure" if m.group("what").lower().startswith(_FIGURE_WORDS) else "table"
                b["text"] = _clean(" ".join(l["text"] for l in b["lines"]))
                b.pop("items", None)
                b.pop("item_lines", None)
            elif _is_heading(b, body, page["method"]):
                b["kind"] = "heading"
        # Table captions join the table right next to them.
        for k, b in enumerate(blocks):
            if b["kind"] == "caption" and b["what"] == "table":
                for n in (k + 1, k - 1):
                    if 0 <= n < len(blocks) and blocks[n]["kind"] == "table" and not blocks[n].get("caption"):
                        t = blocks[n]
                        t["caption"] = b["text"]
                        t["lines"] = b["lines"] + t["lines"] if n > k else t["lines"] + b["lines"]
                        t["bbox"] = _union([t["bbox"], b["bbox"]])
                        t["text"] = b["text"] + "\n" + t["text"]
                        b["kind"] = "_merged"
                        break
        blocks = [b for b in blocks if b["kind"] != "_merged"]
        figures = _attach_figures(page, blocks)
        for k, fig in enumerate(figures):
            labels = [c["text"] for c in page["cells"] if on_image.get(id(c)) == k]
            cap = fig["caption"]
            figures_info.append({"page": page["number"], "bbox": fig["image_bbox"], "caption": cap["text"] if cap else None})
            if cap:
                cap.update(kind="figure", image_bbox=fig["image_bbox"], bbox=_union([cap["bbox"], fig["image_bbox"]]),
                           labels=labels)
                if labels:
                    cap["text"] += "\n" + " · ".join(labels)
            elif labels:  # an uncaptioned figure with text on it: its labels are still searchable
                figure = {"kind": "figure", "text": " · ".join(labels), "image_bbox": fig["image_bbox"],
                          "bbox": fig["image_bbox"], "labels": labels,
                          "lines": [c for c in page["cells"] if on_image.get(id(c)) == k]}
                below = [n for n, b in enumerate(blocks) if b["bbox"][1] >= fig["image_bbox"][1]]
                blocks.insert(below[0] if below and not columns else len(blocks), figure)
        for b in blocks:
            if b["kind"] == "caption" and b["what"] == "figure":  # a figure drawn as vector art: no image object
                b["kind"] = "figure"
                b["image_bbox"] = None
        for b in blocks:
            b["page"] = page["number"]
            b["method"] = page["method"]
            if page.get("label"):
                b["page_label"] = page["label"]
        out += blocks

    out = _levels_and_references(out, bodies)
    numbering: Counter = Counter()
    for b in out:
        numbering[b["page"]] += 1
        b["block"] = numbering[b["page"]]
    counts = Counter(b["kind"] for b in out)
    structure = {
        "blocks": len(out),
        **{k + "s" if k != "reference" else "references": counts.get(k, 0) for k in KINDS},
        "removed": removed,
        "two_column_pages": two_column,
        "figure_list": figures_info,
        "outline": [{"title": b["text"], "level": b["level"], "page": b["page"]} for b in out if b["kind"] == "heading"][:200],
        "body_font_size": bodies["text"],
        "page_labels": {str(p["number"]): p["label"] for p in pages if p.get("label")},
    }
    return out, structure


def _levels_and_references(blocks: list[dict], bodies: dict) -> list[dict]:
    """Heading levels by size, the References section split into entries, and every block's heading path."""
    heading_sizes = {}
    for method in ("text", "ocr"):
        sizes = sorted({max(l.get("size") or 0 for l in b["lines"]) for b in blocks
                        if b["kind"] == "heading" and b["method"] == method}, reverse=True)
        body = bodies[method] or 0
        ranks, last = {}, None
        for s in sizes:
            if s < body * (OCR_HEADING_RATIO if method == "ocr" else HEADING_RATIO):
                continue  # bold headings at body size: below every larger one
            if last is None or last - s > 0.75:
                ranks[s] = len(set(ranks.values())) + 1
                last = s
            else:
                ranks[s] = ranks[last]
        heading_sizes[method] = ranks
    out, stack, ref_level = [], [], None
    for b in blocks:
        if b["kind"] == "heading":
            ranks = heading_sizes[b["method"]]
            size = max(l.get("size") or 0 for l in b["lines"])
            b["level"] = min(ranks.get(size, len(set(ranks.values())) + 1), 6)
            while stack and stack[-1][0] >= b["level"]:
                stack.pop()
            stack.append((b["level"], b["text"]))
            b["heading_path"] = [t for _, t in stack]
            if ref_level is not None and b["level"] <= ref_level:
                ref_level = None
            if _REF_HEADING.match(b["text"]):
                ref_level = b["level"]
            out.append(b)
            continue
        if stack:
            b["heading_path"] = [t for _, t in stack]
        in_refs = ref_level is not None and b["kind"] in ("paragraph", "list")
        numbered = b["kind"] == "paragraph" and b["lines"] and re.match(r"^\s*\[\d{1,4}\]", b["lines"][0]["text"])
        if in_refs or numbered:
            for entry in _reference_entries(b):
                ref = {k: v for k, v in b.items() if k not in ("items", "item_lines")}
                text = _clean(" ".join(l["text"] for l in entry))
                if b["kind"] == "list":
                    text = _clean(_BULLET.sub("", text, count=1)) if _BULLET.match(text) else text
                ref.update(kind="reference", lines=entry, text=text, bbox=_union(l["bbox"] for l in entry))
                out.append(ref)
            continue
        out.append(b)
    return out
