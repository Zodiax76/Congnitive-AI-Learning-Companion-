"""Chapter detection (Phase 5.2): the chapters a study kit is organised by.

Phase 4 already read the structure of every source; the study kit's chapters follow it rather than
cutting the material into equal word counts:

    source                         chapters                                                  method
    PDF with headings              one per chapter-level heading (chunking.sections)        "headings"
    timed transcript               one per speech-outline section: the video's own
                                   chapters, else lexical-cohesion topics (TextTiling)      "chapters" / "lexical"
    any other text, or a PDF       topic boundaries by lexical cohesion, using each
    with fewer than two chapters   word's position as its time                              "lexical"
    too short to divide            the whole material is one chapter                        "whole"

Chapters are contiguous, in reading order, and together cover every segment exactly once. Each one
keeps its links: to the transcript (`segments`, a half-open range of segment indices), its
timestamps or pages (`start`/`end`, `page`/`end_page`, `loc`/`end_loc`) and, once the study kit is
generated, its summary, concepts, questions and flashcards (link()).
"""
import re

from . import chunking, offline, speech
from .ingest import locator

READING_PACE = 2.5     # words per second: the position an untimed word is given for TextTiling
SNAP = 3               # a topic boundary this many segments from a heading moves to the heading
METHODS = ("headings", "chapters", "lexical", "whole", "model")
_NUMBERING = re.compile(r"^\s*(?:(?:chapter|part|section|unit|lecture)\s+)?(?:\d+(?:\.\d+)*|[ivxlc]+)[.:)]?\s+(?=\S)", re.I)


def plain_title(title: str) -> str:
    """"2.1 Heat engines" or "Chapter 3: Routing" without its numbering, for use in a sentence."""
    stripped = _NUMBERING.sub("", title or "").strip()
    return stripped or (title or "").strip()


def _text(seg: dict) -> str:
    return (seg.get("text") or "").strip()


# ---------------------------------------------------------------- detection

def _from_structure(segments: list[dict], outline: list[dict] | None) -> tuple[list[dict], str | None]:
    """Chapters from chunking's structural segmentation, so a chapter's number matches the
    chapter_id of the search passages inside it."""
    index = {id(s): i for i, s in enumerate(segments)}
    groups: list[dict] = []
    for section in chunking.sections(segments, outline):
        ids = [index[id(s)] for s in section["segments"]]
        if section["chapter_no"] is None:   # text before the first chapter: _fill gives it to the first
            if groups:
                groups[-1]["indices"].extend(ids)
            continue
        if groups and groups[-1]["chunk_chapter"] == section["chapter_no"]:
            groups[-1]["indices"].extend(ids)
        else:
            groups.append({"title": section["chapter"] or "", "chunk_chapter": section["chapter_no"], "indices": ids})
    if not groups:
        return [], None
    timed = any(s.get("start") is not None for s in segments) and not any(s.get("kind") for s in segments)
    method = ((outline or [{}])[0].get("method") or "lexical") if timed else "headings"
    return groups, method


def _lexical(segments: list[dict]) -> list[dict]:
    """Topic boundaries where the vocabulary changes (speech.outline's TextTiling). Untimed text is
    given times from its word positions, so the same minimum section sizes apply."""
    live = [i for i, s in enumerate(segments) if _text(s)]
    timed = all(segments[i].get("start") is not None for i in live)
    probe, words = [], 0
    for i in live:
        start = float(segments[i]["start"]) if timed else words / READING_PACE
        probe.append({"text": _text(segments[i]), "start": start, "end": segments[i].get("end") if timed else None, "i": i})
        words += len(_text(segments[i]).split())
    if not timed:
        for p, nxt in zip(probe, probe[1:] + [None]):
            p["end"] = nxt["start"] if nxt else words / READING_PACE
    sections = speech.outline(probe)
    if len(sections) < 2:
        return []
    cuts, k = [], 0   # positions in probe where a new section starts
    for j, p in enumerate(probe):
        if k + 1 < len(sections) and p["start"] >= sections[k + 1]["start"]:
            while k + 1 < len(sections) and p["start"] >= sections[k + 1]["start"]:
                k += 1
            cuts.append(j)
    # TextTiling cuts at its ~20-word blocks, so a cut can land a line or two from a subheading the
    # document has right there: the heading is where the topic really changes. A heading never ends
    # a chapter either way.
    is_heading = [segments[p["i"]].get("kind") == "heading" for p in probe]
    for n, cut in enumerate(cuts):
        low = (cuts[n - 1] if n else 0) + 1
        high = cuts[n + 1] if n + 1 < len(cuts) else len(probe)
        near = [h for h in range(max(low, cut - SNAP), min(high, cut + SNAP + 1)) if is_heading[h]]
        if near:
            cut = min(near, key=lambda h: (abs(h - cut), h))
        while cut - 1 >= low and is_heading[cut - 1]:   # headings directly above go with it
            cut -= 1
        cuts[n] = cut
    edges = [0] + cuts + [len(probe)]
    groups = []
    for section, a, b in zip(sections, edges, edges[1:]):
        title, j = section["title"], a
        while j < b and is_heading[j]:   # a chapter that opens with a heading is named by it (the innermost)
            title, j = probe[j]["text"], j + 1
        groups.append({"title": title, "chunk_chapter": None, "indices": [p["i"] for p in probe[a:b]]})
    return [g for g in groups if g["indices"]]


def _fill(groups: list[dict], segments: list[dict]) -> None:
    """Give the segments no chapter claimed (blank ones, which no detector sees, and text before the
    first heading) to the chapter before them, or to the first chapter, so every segment belongs to
    exactly one chapter and each chapter is a contiguous range."""
    owner = {i: n for n, g in enumerate(groups) for i in g["indices"]}
    current = 0
    for i in range(len(segments)):
        current = owner.get(i, current)
        owner[i] = current
    for n, g in enumerate(groups):
        g["indices"] = [i for i in range(len(segments)) if owner[i] == n]


def _describe(no: int, group: dict, method: str, segments: list[dict], outline: list[dict] | None,
              following: dict | None) -> dict:
    idx = group["indices"]
    first, last = segments[idx[0]], segments[idx[-1]]
    body = [segments[i] for i in idx if _text(segments[i]) and segments[i].get("kind") != "heading"]
    start = end = None
    if first.get("start") is not None:
        start = float(first["start"])
        if group.get("chunk_chapter") and outline:
            marks = sorted((o for o in outline if o.get("start") is not None), key=lambda o: float(o["start"]))
            mark = marks[group["chunk_chapter"] - 1] if group["chunk_chapter"] <= len(marks) else None
            if mark is not None:
                start = min(start, float(mark["start"]))
        if following is not None and segments[following["indices"][0]].get("start") is not None:
            end = float(segments[following["indices"][0]]["start"])
        else:
            ends = [float(s.get("end") if s.get("end") is not None else s["start"]) for s in (segments[i] for i in idx)
                    if s.get("start") is not None]
            outline_end = max((float(o["end"]) for o in outline or [] if o.get("end") is not None), default=0.0)
            end = max(ends + [outline_end])
        if no == 1 and start < 1.0:
            start = 0.0
    pages = [segments[i]["page"] for i in idx if segments[i].get("page") is not None]
    return {
        "no": no, "title": group["title"].strip(), "method": method,
        "segments": [idx[0], idx[-1] + 1],
        "loc": locator(first), "end_loc": locator(last),
        "start": round(start, 3) if start is not None else None, "end": round(end, 3) if end is not None else None,
        "page": min(pages) if pages else None, "end_page": max(pages) if pages else None,
        "words": sum(len(s["text"].split()) for s in body),
        "references": bool(body) and all(s.get("kind") == "reference" for s in body),
        "chunk_chapter": group.get("chunk_chapter"),
    }


def detect(segments: list[dict], outline: list[dict] | None = None) -> list[dict]:
    """The material's chapters, in order. outline is source_meta.speech.outline for a timed transcript."""
    if not any(_text(s) for s in segments):
        return []
    groups, method = _from_structure(segments, outline)
    if len(groups) < 2:
        lexical = _lexical(segments)
        if lexical:
            groups, method = lexical, "lexical"
    if not groups:
        groups, method = [{"title": "", "chunk_chapter": None, "indices": [i for i, s in enumerate(segments) if _text(s)]}], "whole"
    _fill(groups, segments)
    groups = [g for g in groups if g["indices"]]
    return [_describe(n, g, method, segments, outline, groups[n] if n < len(groups) else None)
            for n, g in enumerate(groups, 1)]


def chapter_segments(segments: list[dict], chapter: dict) -> list[dict]:
    a, b = chapter["segments"]
    return segments[a:b]


def from_locators(segments: list[dict], sections: list[dict]) -> tuple[list[dict], list[dict]]:
    """Chapters for sections a model proposed, from where each one starts (its loc). Sections whose
    loc can't be found, or that start before the previous one, are merged into the previous one.
    Returns (chapters, the sections kept, in the same order)."""
    firsts: dict[str, int] = {}
    for i, s in enumerate(segments):
        firsts.setdefault(locator(s), i)
    starts, kept = [], []
    for sec in sections:
        i = firsts.get((sec.get("loc") or "").strip())
        if not kept:
            i = 0
        if i is None or (starts and i <= starts[-1]):
            continue
        starts.append(i)
        kept.append(sec)
    groups = [{"title": sec["title"], "chunk_chapter": None, "indices": list(range(a, b))}
              for sec, a, b in zip(kept, starts, starts[1:] + [len(segments)])]
    groups = [g for g in groups if g["indices"]]
    return [_describe(n, g, "model", segments, None, groups[n] if n < len(groups) else None)
            for n, g in enumerate(groups, 1)], kept


# ---------------------------------------------------------------- links

def _where(loc: str, term: str, chapters: list[dict], locs: list[set], texts: list[str]) -> int | None:
    """The chapter a concept belongs to: the one holding its locator; when several do (a page shared
    by two chapters) or none does, the one that uses the term most."""
    candidates = [n for n, found in enumerate(locs) if loc and loc in found] or list(range(len(chapters)))
    pattern = offline._term_pattern(term)
    uses = [(len(pattern.findall(texts[n])), -n) for n in candidates]
    best = max(uses)
    if best[0] == 0 and not (loc and any(loc in found for found in locs)):
        return None
    return -best[1]


def link(analysis: dict, quiz: list[dict], flashcards: list[dict], segments: list[dict]) -> None:
    """Connect each chapter to its concepts, glossary terms, questions and flashcards (in place).

    Each concept and detailed-summary entry gets `chapter` (its chapter's number); each chapter gets `concepts`, `terms`,
    `questions` and `flashcards` (how many of each test a concept introduced in it)."""
    sections = [s for s in analysis.get("sections", []) if s.get("segments")]
    if not sections:
        return
    locs = [{locator(s) for s in chapter_segments(segments, ch)} for ch in sections]
    texts = [" ".join(_text(s) for s in chapter_segments(segments, ch)) for ch in sections]
    owner: dict[str, int] = {}
    for c in analysis.get("concepts", []):
        n = _where(c.get("loc", ""), c["term"], sections, locs, texts)
        c["chapter"] = sections[n]["no"] if n is not None else None
        if n is not None:
            owner[c["term"].lower()] = n
    terms: dict[int, list[str]] = {}
    for g in analysis.get("glossary", []):
        key = g["term"].lower()
        if key in owner:
            continue
        n = _where(g.get("loc", ""), g["term"], sections, locs, texts)
        if n is not None:
            owner[key] = n
            terms.setdefault(n, []).append(g["term"])
    for d in analysis.get("detailed_summary", []):
        n = owner.get(d["concept"].lower())
        if n is None:
            n = _where("", d["concept"], sections, locs, texts)
        d["chapter"] = sections[n]["no"] if n is not None else None
    for n, ch in enumerate(sections):
        ch["concepts"] = [c["term"] for c in analysis.get("concepts", []) if owner.get(c["term"].lower()) == n]
        ch["terms"] = terms.get(n, [])
        ch["questions"] = sum(1 for q in quiz if owner.get((q.get("concept") or "").lower()) == n)
        ch["flashcards"] = sum(1 for f in flashcards if owner.get((f.get("concept") or "").lower()) == n)
