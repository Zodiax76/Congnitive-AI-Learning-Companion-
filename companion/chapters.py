"""Chapters: where they come from, and what links to each one.

Chapter *boundaries* come from the material's structure (brief §4): a lecture's topics, found where
the content changes, or a document's own headings. The language model (or the offline engine) only
titles and summarises them, so a chapter always spans real, contiguous material, and its time range
or page range is exact.

    skeleton(structure, segments) -> [chapter]    ids, spans and seed titles
    Locator(chapters, segments).chapter_of(loc, hint)  which chapter a "[12:30]" or "[p. 4]" falls in
    link(analysis, quiz, cards, chapters, segments)    chapter_id on every concept, term, question
                                                       and card; each chapter lists its concepts
"""
import re

from . import offline

MIN_CHAPTER_WORDS = 40
_TIME = re.compile(r"^\[(?:(\d+):)?(\d{1,2}):(\d{2})\]$")
_PAGE = re.compile(r"^\[p\. (\d+)\]$")


def seconds(loc: str) -> float | None:
    m = _TIME.match((loc or "").strip())
    return int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) if m else None


def page(loc: str) -> int | None:
    m = _PAGE.match((loc or "").strip())
    return int(m.group(1)) if m else None


def _choose_sections(sections: list[dict]) -> list[dict]:
    """Headings: the shallowest level that gives at least two chapters (one H1 title over many H2s
    gives chapters at H2). References and tiny front matter are not chapters."""
    usable = [s for s in sections if not re.match(r"^\s*(\d+\.?\s*)?(references|bibliography|works cited)\s*$", s["title"], re.I)]
    if usable and usable[0]["id"] == "s0" and usable[0]["words"] < MIN_CHAPTER_WORDS:
        usable = usable[1:]
    levels = sorted({s.get("level", 1) for s in usable})
    for level in levels:
        tops = [s for s in usable if s.get("level", 1) <= level]
        if len(tops) >= 2:
            return tops
    return usable


def skeleton(structure: dict, segments: list[dict]) -> list[dict]:
    """Chapters with id, seed title, span (loc/end_loc, start/end, page_start/page_end) and keywords."""
    sections = (structure or {}).get("sections") or []
    if structure.get("segmentation") == "heading":
        chosen = _choose_sections(sections)
        # A chapter runs from its heading to the next chosen heading: fold the subsections in.
        order = [s["id"] for s in sections]
        chosen_ids = [s["id"] for s in chosen]
        merged = []
        for i, ch in enumerate(chosen):
            start = order.index(ch["id"])
            end = order.index(chosen_ids[i + 1]) if i + 1 < len(chosen_ids) else len(order)
            parts = [s for s in sections[start:end] if not re.match(r"^\s*(\d+\.?\s*)?(references|bibliography)\s*$", s["title"], re.I)]
            merged.append({**ch, "end_loc": parts[-1]["end_loc"], "end": parts[-1].get("end"),
                           "page_end": parts[-1].get("page_end"), "words": sum(p["words"] for p in parts),
                           "sections": [p["id"] for p in parts]})
        chosen = merged
    else:
        chosen = [{**s, "sections": [s["id"]]} for s in sections]
    if len(chosen) < 2:
        chosen = _fallback(segments) or chosen
    return [{"id": c["id"], "title": c["title"], "loc": c["loc"], "end_loc": c["end_loc"], "start": c.get("start"),
             "end": c.get("end"), "page_start": c.get("page_start"), "page_end": c.get("page_end"),
             "keywords": c.get("keywords", [])[:6], "words": c.get("words"), "sections": c.get("sections", [c["id"]])}
            for c in chosen]


def _fallback(segments: list[dict]) -> list[dict]:
    """No usable structure (an old lesson, or very short material): equal parts, as before."""
    units = offline.build_units(segments)
    if not units:
        return []
    total = sum(len(u["text"].split()) for u in units)
    k = max(1, min(8, round(total / 250)))
    out = []
    for n, part in enumerate(offline.split_sections(units, k), start=1):
        terms = [t for t, _ in offline.keywords(part, n=4)]
        out.append({"id": f"c{n}", "title": " & ".join(t[0].upper() + t[1:] for t in terms[:2]) or "Overview",
                    "loc": part[0]["loc"], "end_loc": part[-1]["loc"], "start": part[0].get("start"),
                    "end": part[-1].get("end"), "page_start": part[0].get("page"), "page_end": part[-1].get("page"),
                    "keywords": terms, "words": sum(len(u["text"].split()) for u in part), "sections": []})
    return out


class Locator:
    """Which chapter a locator (with an optional hint of what was said there) belongs to."""

    def __init__(self, chapters: list[dict], segments: list[dict]):
        self.chapters = chapters
        self.units = offline.build_units(segments)
        self.by_section = {sid: c["id"] for c in chapters for sid in c.get("sections", [])}
        self.bm = offline.BM25([u["text"] for u in self.units]) if self.units else None

    def _unit_chapter(self, unit: dict) -> str | None:
        if unit.get("section") and unit["section"] in self.by_section:
            return self.by_section[unit["section"]]
        if unit.get("start") is not None:
            return self._by_time(unit["start"])
        if unit.get("page") is not None:
            return self._by_page(unit["page"])
        return None

    def _by_time(self, t: float) -> str | None:
        best = None
        for c in self.chapters:
            if c.get("start") is not None and c["start"] - 0.5 <= t:
                best = c["id"]
        return best

    def _by_page(self, p: int) -> str | None:
        best = None
        for c in self.chapters:
            if c.get("page_start") is not None and c["page_start"] <= p:
                best = c["id"]
        return best

    def chapter_of(self, loc: str = "", hint: str = "") -> str | None:
        if not self.chapters:
            return None
        t, p = seconds(loc), page(loc)
        if t is not None:
            return self._by_time(t)
        if self.bm and hint:                       # find the passage itself: exact even when one page holds two chapters
            candidates = self.bm.top(hint, 5)
            if p is not None:
                candidates = [i for i in candidates if self.units[i].get("page") == p] or candidates
            if candidates:
                found = self._unit_chapter(self.units[candidates[0]])
                if found:
                    return found
        if p is not None:
            return self._by_page(p)
        return None

    def first_mention(self, term: str) -> str:
        """The locator where the material first uses a term."""
        pat = offline._term_pattern(term)
        for u in self.units:
            if pat.search(u["text"]):
                return u["loc"]
        return ""


def link(analysis: dict, quiz: list[dict], cards: list[dict], chapters: list[dict], segments: list[dict]) -> None:
    """Give every concept, glossary term, question and card its chapter_id; give each chapter the
    concepts it introduces, and give each term its first mention and related concepts."""
    loc = Locator(chapters, segments)
    neighbours: dict[str, list[str]] = {}
    for r in analysis.get("relations", []):
        neighbours.setdefault(r["source"].lower(), []).append(r["target"])
        neighbours.setdefault(r["target"].lower(), []).append(r["source"])
    for c in analysis.get("concepts", []):
        c["chapter_id"] = loc.chapter_of(c.get("loc", ""), f"{c['term']} {c['definition']}")
    for g in analysis.get("glossary", []):
        g["chapter_id"] = loc.chapter_of(g.get("loc", ""), f"{g['term']} {g['definition']}")
        g["first_mention"] = loc.first_mention(g["term"]) or g.get("loc", "")
        g["related"] = list(dict.fromkeys(neighbours.get(g["term"].lower(), [])))[:6]
    concept_chapter = {c["term"].lower(): c.get("chapter_id") for c in analysis.get("concepts", []) + analysis.get("glossary", [])}
    for q in quiz:
        where = re.search(r"\[[^\]]+\]\s*$", q.get("explanation", ""))
        q["loc"] = q.get("loc") or (where.group(0).strip() if where else "")
        q["chapter_id"] = loc.chapter_of(q["loc"], f"{q['question']} {q.get('explanation', '')}") or concept_chapter.get(q["concept"].lower())
    for card in cards:
        where = re.search(r"\[[^\]]+\]\s*$", card.get("back", ""))
        card["loc"] = card.get("loc") or (where.group(0).strip() if where else "")
        card["chapter_id"] = loc.chapter_of(card["loc"], f"{card['front']} {card['back']}") or concept_chapter.get(card["concept"].lower())
    for ch in chapters:
        ch["concepts"] = [c["term"] for c in analysis.get("concepts", []) if c.get("chapter_id") == ch["id"]]
