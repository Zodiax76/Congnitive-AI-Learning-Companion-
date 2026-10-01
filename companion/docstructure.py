"""Document structure from positioned text lines: headings, paragraphs, lists, tables, figures,
captions, references, page numbers.

    build(pages) -> (segments, info)

Each page is {"number", "method": "text" | "ocr", "width", "height" (points), "lines", "tables",
"figures"}. A line is {"text", "bbox": [x0, y0, x1, y1] (0–1, top-left origin), "size" (points),
"bold", "italic", "score" (OCR only)}. Tables are {"bbox", "rows"}; figures are {"bbox"}.

The analysis works on the whole document, because some signals only exist across pages: the body
font size, and running headers that repeat on every page. Steps:

1. Page furniture: a line in the top or bottom margin that is a page number ("7", "Page 7",
   "7 of 12", "vii") is removed and kept as the page's printed label. A margin line that repeats on
   most pages is a running header or footer and is removed too.
2. Lines inside a detected table are taken out and replaced by the table itself.
3. Each remaining line is a caption ("Figure 2: …", "Table 1 …"), a list item (a bullet or
   "1." / "a)" / "(iii)"), a heading (noticeably larger than the body text, or bold, short and
   unpunctuated), or body text.
4. Lines become blocks: consecutive body lines form a paragraph until a gap or a size change; a list
   item takes its continuation lines; a multi-line heading is one heading.
5. Heading levels come from the section number when there is one ("2.1" → level 2), otherwise from
   font size: the largest heading size is level 1.
6. Every block gets the section it belongs to. Blocks under a "References"/"Bibliography" heading
   are split into one reference per entry.
"""
import re
import statistics

MARGIN = 0.075                 # top/bottom share of the page where headers, footers and page numbers live
HEADING_RATIO = 1.12           # a line this much larger than body text is a heading
PARAGRAPH_GAP = 0.9            # a vertical gap above this many line-heights starts a new block
BULLET = re.compile(r"^\s*(?:[•◦▪‣●○■□➢►–\-*·]|\(?\d{1,2}[.)]|\(?[a-z][.)]|\(?[ivx]{1,4}\))\s+(?=\S)", re.I)
CAPTION = re.compile(r"^\s*(fig(?:ure)?\.?|table|tab\.|chart|diagram)\s*(\d+[\w.-]*)\s*[:.–-]?\s*", re.I)
NUMBERED = re.compile(r"^\s*((?:\d+\.)*\d+)\.?\s+(?=[A-Za-z])")
CHAPTER = re.compile(r"^\s*(chapter|part|section|unit|lecture)\s+(\d+|[ivx]+)\b", re.I)
REFERENCES = re.compile(r"^\s*(?:\d+\.?\s*)?(references|bibliography|works cited|sources|further reading|reading list)\s*$", re.I)
REF_ENTRY = re.compile(r"^\s*(?:\[\d+\]|\d+\.\s)")
PAGE_NUMBER = re.compile(r"^\s*(?:page\s+)?(\d{1,4}|[ivxlc]{1,7})(?:\s*(?:of|/)\s*\d{1,4})?\s*$", re.I)


def _norm(text: str) -> str:
    return re.sub(r"\d+", "#", " ".join(text.split()).lower())


def _furniture(pages: list[dict]) -> tuple[dict, list[str]]:
    """Remove page numbers and running headers/footers in place. Returns (page labels, removed headers)."""
    labels, repeats = {}, {}
    for page in pages:
        for line in page["lines"]:
            if line["bbox"][1] < MARGIN or line["bbox"][3] > 1 - MARGIN:
                key = _norm(line["text"])
                repeats.setdefault(key, set()).add(page["number"])
    threshold = max(2, round(0.5 * len(pages)))
    running = {k for k, on in repeats.items() if len(on) >= threshold and not PAGE_NUMBER.match(k.replace("#", "1"))}
    for page in pages:
        keep = []
        for line in page["lines"]:
            in_margin = line["bbox"][1] < MARGIN or line["bbox"][3] > 1 - MARGIN
            m = PAGE_NUMBER.match(line["text"]) if in_margin else None
            if m:
                labels[page["number"]] = m.group(1)
            elif not (in_margin and _norm(line["text"]) in running):
                keep.append(line)
        page["lines"] = keep
    return labels, sorted(running)


def _inside(line: dict, box: list[float]) -> bool:
    cx, cy = (line["bbox"][0] + line["bbox"][2]) / 2, (line["bbox"][1] + line["bbox"][3]) / 2
    return box[0] - 0.01 <= cx <= box[2] + 0.01 and box[1] - 0.01 <= cy <= box[3] + 0.01


def _kind(line: dict, body: float) -> str:
    text = line["text"].strip()
    words = len(text.split())
    if CAPTION.match(text) and words >= 2:
        return "caption"
    if BULLET.match(text) and not NUMBERED.match(text) or re.match(r"^\s*\(?\d{1,2}[.)]\s+[a-z]", text):
        return "item"
    big = line["size"] >= body * HEADING_RATIO
    short = words <= 14 and not text.endswith((".", ",", ";", ":")) and len(text) >= 2
    if short and (big or line.get("bold") and (NUMBERED.match(text) or CHAPTER.match(text) or words <= 8)):
        return "heading"
    if NUMBERED.match(text) and big:
        return "heading"
    if BULLET.match(text):
        return "item"
    return "body"


def _blocks(page: dict, body: float) -> list[dict]:
    """Lines (minus tables) → ordered blocks of one kind each."""
    lines = sorted(page["lines"], key=lambda l: (round(l["bbox"][1], 3), l["bbox"][0]))
    blocks: list[dict] = []
    for line in lines:
        kind = _kind(line, body)
        prev = blocks[-1] if blocks else None
        if prev:
            last = prev["lines"][-1]
            height = max(last["bbox"][3] - last["bbox"][1], 1e-6)
            gap = line["bbox"][1] - last["bbox"][3]
            close = gap <= PARAGRAPH_GAP * height
            same_size = abs(line["size"] - last["size"]) <= 0.6
            if kind == "body" and prev["kind"] == "body" and close and same_size:
                prev["lines"].append(line)
                continue
            if kind == "body" and prev["kind"] == "list" and close and line["bbox"][0] > prev["lines"][0]["bbox"][0] + 0.01:
                prev["items"][-1] += " " + line["text"].strip()             # an item running onto the next line
                prev["lines"].append(line)
                continue
            if kind == "item" and prev["kind"] == "list" and gap <= 2.5 * height:
                prev["items"].append(BULLET.sub("", line["text"], count=1).strip())
                prev["lines"].append(line)
                continue
            if kind == "heading" and prev["kind"] == "heading" and close and same_size:
                prev["lines"].append(line)
                continue
        block = {"kind": "list" if kind == "item" else kind, "lines": [line]}
        if kind == "item":
            block["items"] = [BULLET.sub("", line["text"], count=1).strip()]
            block["ordered"] = bool(re.match(r"^\s*\(?(\d+|[a-z]|[ivx]+)[.)]", line["text"], re.I))
        blocks.append(block)
    for table in page.get("tables", []):
        blocks.append({"kind": "table", "lines": [], "rows": table["rows"], "bbox": table["bbox"]})
    for figure in page.get("figures", []):
        blocks.append({"kind": "figure", "lines": [], "bbox": figure["bbox"]})
    for b in blocks:
        if b["lines"]:
            b["bbox"] = [min(l["bbox"][0] for l in b["lines"]), min(l["bbox"][1] for l in b["lines"]),
                         max(l["bbox"][2] for l in b["lines"]), max(l["bbox"][3] for l in b["lines"])]
            b["text"] = " ".join(" ".join(l["text"].split()) for l in b["lines"]).strip()
            b["size"] = statistics.median(l["size"] for l in b["lines"])
            scores = [l["score"] for l in b["lines"] if l.get("score") is not None]
            b["confidence"] = round(sum(scores) / len(scores), 3) if scores else None
    blocks.sort(key=lambda b: (round(b["bbox"][1], 3), b["bbox"][0]))
    _attach_captions(blocks)
    return blocks


def _attach_captions(blocks: list[dict]) -> None:
    """A caption describes the nearest figure (or table) above or below it on the page."""
    for cap in [b for b in blocks if b["kind"] == "caption"]:
        word = CAPTION.match(cap["text"]).group(1).lower()
        wants = "table" if word.startswith("tab") else "figure"
        targets = [b for b in blocks if b["kind"] == wants and "caption" not in b]
        if not targets:
            continue
        target = min(targets, key=lambda b: min(abs(cap["bbox"][1] - b["bbox"][3]), abs(b["bbox"][1] - cap["bbox"][3])))
        if min(abs(cap["bbox"][1] - target["bbox"][3]), abs(target["bbox"][1] - cap["bbox"][3])) < 0.12:
            target["caption"] = cap["text"]
            cap["kind"] = "_merged"


def _table_text(rows: list[list]) -> str:
    """A table as sentences a search can match: "Reliability: TCP acknowledged…; UDP best effort."."""
    rows = [[" ".join(str(c or "").split()) for c in r] for r in rows if any(c for c in r)]
    if not rows:
        return ""
    header, body = rows[0], rows[1:]
    if body and len(header) > 1:
        return " ".join(f"{r[0]}: " + "; ".join(f"{h} {v}".strip() for h, v in zip(header[1:], r[1:]) if v) + "."
                        for r in body if r and r[0])
    return " ".join(" | ".join(r) + "." for r in rows)


def _levels(blocks: list[dict]) -> None:
    sizes = sorted({round(b["size"] * 2) / 2 for b in blocks if b["kind"] == "heading"}, reverse=True)
    for b in blocks:
        if b["kind"] != "heading":
            continue
        numbered = NUMBERED.match(b["text"])
        if numbered:
            b["level"] = min(4, numbered.group(1).count(".") + 1)
        elif CHAPTER.match(b["text"]):
            b["level"] = 1
        else:
            b["level"] = min(4, sizes.index(round(b["size"] * 2) / 2) + 1) if sizes else 1


def _reference_entries(text: str) -> list[str]:
    parts = re.split(r"\s(?=\[\d+\]\s)|\s(?=\d+\.\s+[A-Z])", text)
    return [p.strip() for p in parts if len(p.strip()) > 8]


def build(pages: list[dict]) -> tuple[list[dict], dict]:
    labels, running = _furniture(pages)
    sizes = [l["size"] for p in pages for l in p["lines"] for _ in range(max(1, len(l["text"]) // 20))]
    body = statistics.median(sizes) if sizes else 11.0
    for page in pages:
        page["lines"] = [l for l in page["lines"] if not any(_inside(l, t["bbox"]) for t in page.get("tables", []))]
    page_blocks = [(p, _blocks(p, body)) for p in pages]
    _levels([b for _, bs in page_blocks for b in bs])

    segments, sections, stack, counts = [], [], [], {}
    in_refs_level = None
    for page, blocks in page_blocks:
        n = 0
        for b in blocks:
            if b["kind"] == "_merged":
                continue
            if b["kind"] == "heading":
                level = b["level"]
                stack = [s for s in stack if s["level"] < level]
                sid = f"s{len(sections) + 1}"
                parent = stack[-1]["id"] if stack else None
                section = {"id": sid, "title": b["text"], "level": level, "page": page["number"], "parent": parent}
                sections.append(section)
                stack.append(section)
                in_refs_level = level if REFERENCES.match(b["text"]) else (None if in_refs_level is None or level <= in_refs_level else in_refs_level)
            current = stack[-1] if stack else None
            kind = b["kind"]
            if kind == "caption":                       # a caption with nothing to attach to stays text
                kind = "paragraph"
            texts = [b.get("text", "")]
            if kind == "body":
                kind = "reference" if in_refs_level is not None else "paragraph"
                if kind == "reference":
                    texts = _reference_entries(b["text"]) or texts
            if kind == "list" and in_refs_level is not None:
                kind, texts = "reference", b["items"]
            for text in texts:
                n += 1
                seg = {"text": text, "start": None, "page": page["number"], "block": n,
                       "bbox": [round(v, 4) for v in b["bbox"]], "method": page["method"], "kind": kind,
                       "section": current["id"] if current else None}
                if kind == "heading":
                    seg["level"] = b["level"]
                elif kind == "list":
                    seg["items"], seg["ordered"] = b["items"], b["ordered"]
                    seg["text"] = "; ".join(i.rstrip(".;") for i in b["items"]) + "."
                elif kind == "table":
                    seg["rows"] = b["rows"]
                    seg["text"] = " ".join(filter(None, [b.get("caption"), _table_text(b["rows"])]))
                    if b.get("caption"):
                        seg["caption"] = b["caption"]
                elif kind == "figure":
                    seg["text"] = b.get("caption", "")
                    if b.get("caption"):
                        seg["caption"] = b["caption"]
                if page["method"] == "ocr" and b.get("confidence") is not None:
                    seg["confidence"] = b["confidence"]
                if page["number"] in labels:
                    seg["page_label"] = labels[page["number"]]
                counts[kind] = counts.get(kind, 0) + 1
                if seg["text"] or kind == "figure":
                    segments.append(seg)
    info = {"body_font_size": round(body, 1), "sections": sections, "page_labels": labels,
            "running_headers_removed": running, "blocks": counts,
            "references": [s["text"] for s in segments if s["kind"] == "reference"][:200]}
    return segments, info
