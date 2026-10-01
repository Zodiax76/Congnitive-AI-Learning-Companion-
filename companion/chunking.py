"""Semantic chunking: the passages RAG searches, each carrying the metadata the brief asks for.

    Document ─▶ structural segmentation ─▶ semantic segmentation ─▶ chunk creation ─▶ metadata attachment

Structural segmentation follows what Phase 4 already found in the source:
  PDF       one section per heading (from docstruct's heading_path). A heading stays with the text
            under it, a chapter is the first heading level that varies across the document.
  media     one section per topic of the speech outline (YouTube chapters, else TextTiling).
  other     the whole text is one section.
A chunk never crosses a section, and never spans two pages, so a citation names one page.

Semantic segmentation splits a section that is too long for one passage where its vocabulary
changes most (the lowest lexical cohesion between the units before and after a gap, as in
TextTiling), near the target size, instead of every N words. A table, list, figure or reference
entry is never cut unless it alone is longer than a passage.

Every chunk carries document_id, lecture_id, chapter_id, page_number, timestamp_start,
timestamp_end, source_type and topic (see META_FIELDS), plus where it starts and ends (loc/end_loc).
"""
import math
from collections import Counter

from . import offline
from .ingest import locator

CHUNKER_VERSION = 2       # 1 was Phase 3's fixed ~120-word passages; stored indexes older than this are rebuilt
TARGET_WORDS = 120        # a passage's usual size
MAX_WORDS = 200           # a section up to this long is one passage; no passage is longer unless one unit is
MIN_WORDS = 40            # no cut leaves a piece shorter than this (unless the section itself is)
WINDOW_WORDS = 60         # words either side of a gap compared when choosing where to cut
ATOMIC = {"table", "list", "figure", "reference"}
META_FIELDS = ("document_id", "lecture_id", "chapter_id", "chapter", "page_number", "page_label",
               "timestamp_start", "timestamp_end", "source_type", "topic", "section_path", "kinds", "speakers", "words")


def document_id(source_type: str | None, source_ref: str | None = None, sha256: str | None = None,
                lesson_id: int | None = None) -> str | None:
    """Identifies the source content, so the same file or video read into two lessons shares it.
    (lecture_id identifies the lesson.)"""
    if sha256:
        return f"sha256:{sha256[:16]}"
    if source_type == "youtube" and source_ref:
        return f"youtube:{source_ref}"
    if source_type == "sample" and source_ref:
        return f"sample:{source_ref}"
    return f"lesson:{lesson_id}" if lesson_id is not None else None


def _words(text: str) -> int:
    return len(text.split())


# ---------------------------------------------------------------- structural segmentation

def _chapter_depth(paths: list[list[str]]) -> int:
    """The heading depth that names chapters: skip levels every heading shares (a document title)."""
    depth = 1
    while True:
        deeper = [p for p in paths if len(p) > depth]
        if not deeper or len({tuple(p[:depth]) for p in paths if len(p) >= depth}) > 1:
            return depth
        depth += 1


def _document_sections(segments: list[dict]) -> list[dict]:
    sections = []
    for seg in segments:
        path = list(seg.get("heading_path") or [])
        if not sections or seg.get("kind") == "heading" or path != sections[-1]["path"]:
            sections.append({"path": path, "segments": []})
        sections[-1]["segments"].append(seg)
    # A heading followed straight by a subheading has no text of its own: it joins its subsection.
    merged = []
    for section in sections:
        prev = merged[-1] if merged else None
        if (prev and all(s.get("kind") == "heading" for s in prev["segments"])
                and section["path"][:len(prev["path"])] == prev["path"] and len(section["path"]) > len(prev["path"])):
            section = {"path": section["path"], "segments": prev["segments"] + section["segments"]}
            merged.pop()
        merged.append(section)
    depth = _chapter_depth([s["path"] for s in merged if s["path"]])
    order: dict[tuple, int] = {}
    for section in merged:
        path = section["path"]
        chapter = tuple(path[:depth]) if len(path) >= depth else None
        if chapter is not None and chapter not in order:
            order[chapter] = len(order) + 1
        section.update(chapter=chapter[-1] if chapter else None, chapter_no=order.get(chapter),
                       topic=path[-1] if path else None)
    return merged


def _timed_sections(segments: list[dict], outline: list[dict]) -> list[dict]:
    marks = sorted((float(o["start"]), str(o.get("title") or "").strip()) for o in outline if o.get("start") is not None)
    sections = [{"path": [title] if title else [], "segments": [], "chapter": title or None, "chapter_no": i + 1,
                 "topic": title or None} for i, (_, title) in enumerate(marks)]
    for seg in segments:
        i = 0
        while i + 1 < len(marks) and float(seg["start"]) >= marks[i + 1][0]:
            i += 1
        sections[i]["segments"].append(seg)
    return [s for s in sections if s["segments"]]


def sections(segments: list[dict], outline: list[dict] | None = None) -> list[dict]:
    """Structural segmentation: [{"path", "segments", "chapter", "chapter_no", "topic"}] in reading order."""
    segments = [s for s in segments if (s.get("text") or "").strip()]
    if not segments:
        return []
    if any(s.get("kind") or s.get("heading_path") for s in segments):
        return _document_sections(segments)
    timed = all(s.get("start") is not None for s in segments)
    if timed and outline and any(o.get("start") is not None for o in outline):
        return _timed_sections(segments, outline)
    return [{"path": [], "segments": segments, "chapter": None, "chapter_no": None, "topic": None}]


# ---------------------------------------------------------------- semantic segmentation

def _units(seg: dict, end: float | None) -> list[dict]:
    """Break candidates for one segment: a whole atomic block, else sentence-like units."""
    kind = seg.get("kind") or "paragraph"
    base = {"seg": seg, "kind": kind, "end": end}
    if kind == "heading" or (kind in ATOMIC and _words(seg["text"]) <= MAX_WORDS):
        return [{**base, "text": seg["text"].strip(), "loc": locator(seg), "page": seg.get("page")}]
    return [{**base, **u} for u in offline.build_units([seg])]


def _cohesion(before: list[dict], after: list[dict]) -> float:
    """Cosine similarity of the stemmed content words either side of a gap (0 = nothing shared)."""
    def bag(units):
        return Counter(offline.stem(w) for u in units for w in offline.content_words(u["text"]))
    a, b = bag(before), bag(after)
    dot = sum(a[w] * b[w] for w in a.keys() & b.keys())
    norm = math.sqrt(sum(v * v for v in a.values()) * sum(v * v for v in b.values()))
    return dot / norm if norm else 0.0


def _window(units: list[dict], start: int, step: int) -> list[dict]:
    out, n, i = [], 0, start
    while 0 <= i < len(units) and n < WINDOW_WORDS:
        out.append(units[i])
        n += _words(units[i]["text"])
        i += step
    return out


def _split(units: list[dict]) -> list[list[dict]]:
    """Cut a run of units into passages at the gaps where the vocabulary changes most."""
    sizes = [_words(u["text"]) for u in units]
    pieces, start = [], 0
    while start < len(units):
        total = sum(sizes[start:])
        if total <= MAX_WORDS:
            pieces.append(units[start:])
            break
        best, best_score, running = None, None, 0
        for cut in range(start + 1, len(units)):
            running += sizes[cut - 1]
            if running > MAX_WORDS:
                break
            rest = total - running
            if running < MIN_WORDS or rest < MIN_WORDS:   # (so a heading, which opens its run, is never cut off)
                continue
            score = (_cohesion(_window(units, cut - 1, -1), _window(units, cut, 1))
                     + 0.25 * abs(running - TARGET_WORDS) / TARGET_WORDS)   # prefer cuts near the target size
            if not units[cut - 1]["text"].rstrip().endswith((".", "!", "?", ":")) and units[cut - 1]["kind"] not in ATOMIC:
                score += 0.1                                                 # and after a finished sentence
            if best_score is None or score < best_score:
                best, best_score = cut, score
        if best is None:   # one oversized unit, or nothing allowed: take what fits (at least one unit)
            best, running = start + 1, sizes[start]
            while best < len(units) and running + sizes[best] <= MAX_WORDS:
                running += sizes[best]
                best += 1
        pieces.append(units[start:best])
        start = best
    return pieces


def _page_runs(units: list[dict]) -> list[list[dict]]:
    runs = []
    for unit in units:
        if runs and unit["page"] == runs[-1][-1]["page"]:
            runs[-1].append(unit)
        else:
            runs.append([unit])
    out = []
    for run in runs:   # a heading left alone at the foot of a page goes with its text on the next page
        if out and all(u["kind"] == "heading" for u in out[-1]):
            out[-1] = out[-1] + run
        else:
            out.append(run)
    return out


# ---------------------------------------------------------------- chunk creation & metadata

def _ends(segments: list[dict]) -> dict[int, float | None]:
    """Each timed segment's end: its own, else where the next one starts, else its start."""
    timed = sorted((s for s in segments if s.get("start") is not None), key=lambda s: float(s["start"]))
    ends = {}
    for i, seg in enumerate(timed):
        nxt = timed[i + 1]["start"] if i + 1 < len(timed) else None
        ends[id(seg)] = float(seg["end"]) if seg.get("end") is not None else float(nxt if nxt is not None else seg["start"])
    return ends


def _chunk(units: list[dict], section: dict, context: dict) -> dict:
    body = [u for u in units if u["kind"] != "heading"] or units
    first, segs = body[0], list({id(u["seg"]): u["seg"] for u in units}.values())
    starts = [float(u["seg"]["start"]) for u in units if u["seg"].get("start") is not None]
    ends = [u["end"] for u in units if u["end"] is not None]
    lecture_id = context.get("lecture_id")
    chapter_id = None
    if section["chapter_no"] is not None:
        chapter_id = f"{lecture_id}:{section['chapter_no']}" if lecture_id is not None else str(section["chapter_no"])
    blocks = []   # a document's blocks stay on their own lines; a transcript's captions run on as prose
    for u in units:
        if blocks and blocks[-1][0] is u["seg"]:
            blocks[-1][1].append(u["text"])
        else:
            blocks.append((u["seg"], [u["text"]]))
    text = ("\n" if context.get("structured") else " ").join(" ".join(parts) for _, parts in blocks)
    return {
        "text": text, "loc": first["loc"], "end_loc": units[-1]["loc"], "page": first["page"],
        "document_id": context.get("document_id"), "lecture_id": lecture_id, "chapter_id": chapter_id,
        "chapter": section["chapter"], "page_number": first["page"], "page_label": first["seg"].get("page_label"),
        "timestamp_start": round(min(starts), 3) if starts else None,
        "timestamp_end": round(max(ends), 3) if starts and ends else None,
        "source_type": context.get("source_type"), "topic": section["topic"], "section_path": section["path"],
        "kinds": sorted({u["kind"] for u in units}), "words": sum(_words(u["text"]) for u in units),
        "speakers": sorted({s["speaker"] for s in segs if s.get("speaker")}),
    }


def chunk(segments: list[dict], context: dict | None = None, outline: list[dict] | None = None) -> list[dict]:
    """Passages for search, in reading order, each with idx and the metadata in META_FIELDS.

    context: {"document_id", "lecture_id", "source_type"} (any may be missing); outline: the speech
    outline (source_meta.speech.outline) of a timed transcript."""
    context = {**(context or {}), "structured": any(s.get("kind") for s in segments)}
    ends = _ends(segments)
    chunks = []
    for section in sections(segments, outline):
        units = [u for seg in section["segments"] for u in _units(seg, ends.get(id(seg)))]
        for run in _page_runs(units):
            for piece in _split(run):
                chunks.append(_chunk(piece, section, context))
    for i, c in enumerate(chunks):
        c["idx"] = i
    return chunks


def embedding_text(chunk: dict) -> str:
    """What is embedded: the passage under its section path, so a passage that never names its topic
    ("It is measured in joules per kelvin") is still found by it. The stored text stays the source's."""
    path = [p for p in chunk.get("section_path") or [] if p]
    context = " › ".join(path)
    if not context or path[-1] in chunk["text"].split("\n")[:len(path)]:   # it opens with its own heading
        return chunk["text"]
    return f"{context}\n{chunk['text']}"


def summary(chunks: list[dict]) -> dict:
    """What source_meta.chunking records about a lesson's passages."""
    sizes = sorted(c["words"] for c in chunks)
    return {"version": CHUNKER_VERSION, "chunks": len(chunks),
            "chapters": len({c["chapter_id"] for c in chunks if c["chapter_id"]}),
            "topics": len({c["topic"] for c in chunks if c["topic"]}),
            "median_words": sizes[len(sizes) // 2] if sizes else 0, "max_words": sizes[-1] if sizes else 0}
