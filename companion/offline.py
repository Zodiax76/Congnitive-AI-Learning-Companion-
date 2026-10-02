"""Offline engine: extractive, heuristic versions of every AI feature.

It runs with no API key and no network so the whole flow can be demonstrated
anywhere. Output shapes match the local-model engine in ai.py exactly, so the rest
of the app never needs to know which engine produced a result.
"""
import math
import random
import re
from collections import Counter

from .ingest import locator

STOP = set("""
a about above after again against all am an and any are aren't as at be because been before being below
between both but by can can't cannot could couldn't did didn't do does doesn't doing don't down during each
few for from further had hadn't has hasn't have haven't having he he'd he'll he's her here here's hers herself
him himself his how how's i i'd i'll i'm i've if in into is isn't it it's its itself let's me more most mustn't
my myself no nor not of off on once only or other ought our ours ourselves out over own same shan't she she'd
she'll she's should shouldn't so some such than that that's the their theirs them themselves then there there's
these they they'd they'll they're they've this those through to too under until up very was wasn't we we'd
we'll we're we've were weren't what what's when when's where where's which while who who's whom why why's with
won't would wouldn't you you'd you'll you're you've your yours yourself yourselves also just like know going
really gonna okay ok right thing things actually want kind sort lot lots yeah mean get gets got let say says said
look see make makes way well one two three first second next now today going us will may might much many even
use used using called call new good great big little bit back go goes come comes take takes put give given
every another something anything everything someone basically simply pretty quite need needs let's here's
um uh oh hey hi welcome video lecture talk talking today's able still yes wait example examples
""".split())


def words(text: str) -> list[str]:
    return re.findall(r"[a-z][a-z0-9'-]*[a-z0-9]|[a-z]", text.lower())


def stem(word: str) -> str:
    for suffix in ("ing", "ies", "es", "s", "ed"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4 and not word.endswith("ss"):
            return word[: -len(suffix)] + ("y" if suffix == "ies" else "")
    return word


def content_words(text: str) -> list[str]:
    return [w for w in words(text) if w not in STOP and len(w) > 2 and not w.isdigit()]


def stems(text: str) -> set[str]:
    return {stem(w) for w in content_words(text)}


# ---------------------------------------------------------------- units & chunks

def build_units(segments: list[dict], max_words: int = 35) -> list[dict]:
    """Sentence-like units, each carrying the locator (and page) of the segment it starts in.

    Auto-generated captions often have no punctuation, so a unit also ends
    once it reaches max_words. A unit never runs across a page break or out of a
    PDF paragraph, so its locator is exact.
    """
    units, text, loc, page = [], [], "", None

    def flush():
        if text:
            units.append({"text": " ".join(text), "loc": loc, "page": page})
            text.clear()

    for seg in segments:
        if text and seg.get("page") != page:
            flush()
        pieces = []
        for sentence in re.split(r"(?<=[.!?])\s+", seg["text"]):
            toks = sentence.split()
            pieces += [" ".join(toks[i:i + max_words]) for i in range(0, len(toks), max_words)]
        for piece in pieces:
            if not text:
                loc, page = locator(seg), seg.get("page")
            text.append(piece.strip())
            if piece.rstrip().endswith((".", "!", "?")) or len(" ".join(text).split()) >= max_words:
                flush()
        if seg.get("block") is not None:  # a PDF paragraph ends here even without a full stop
            flush()
    flush()
    for i, unit in enumerate(units):
        unit["i"] = i
    return units


def build_chunks(units: list[dict], target_words: int = 120) -> list[dict]:
    """~target_words passages for search. A passage never spans two pages, so a PDF citation names
    one page; loc/end_loc give where it starts and ends (timestamps for media)."""
    chunks, current = [], []
    for unit in units:
        if current and unit.get("page") != current[-1].get("page"):
            chunks.append(current)
            current = []
        current.append(unit)
        if sum(len(u["text"].split()) for u in current) >= target_words:
            chunks.append(current)
            current = []
    if current:
        chunks.append(current)
    return [{"text": " ".join(u["text"] for u in c), "loc": c[0]["loc"], "end_loc": c[-1]["loc"],
             "page": c[0].get("page"), "units": c} for c in chunks]


class BM25:
    def __init__(self, docs: list[str], k1: float = 1.5, b: float = 0.75):
        self.docs = [[stem(w) for w in content_words(d)] for d in docs]
        self.k1, self.b = k1, b
        self.avgdl = sum(map(len, self.docs)) / max(len(self.docs), 1) or 1
        self.df = Counter()
        for doc in self.docs:
            self.df.update(set(doc))
        self.tf = [Counter(doc) for doc in self.docs]

    def scores(self, query: str) -> list[float]:
        n = len(self.docs)
        q = [stem(w) for w in content_words(query)]
        out = []
        for doc, tf in zip(self.docs, self.tf):
            score = 0.0
            for term in q:
                if term not in tf:
                    continue
                idf = math.log(1 + (n - self.df[term] + 0.5) / (self.df[term] + 0.5))
                f = tf[term]
                score += idf * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * len(doc) / self.avgdl))
            out.append(score)
        return out

    def top(self, query: str, k: int) -> list[int]:
        scores = self.scores(query)
        ranked = sorted(range(len(scores)), key=lambda i: -scores[i])
        return [i for i in ranked[:k] if scores[i] > 0]


# ---------------------------------------------------------------- analysis pieces

def keywords(units: list[dict], n: int = 12) -> list[tuple[str, float]]:
    uni, bi, surface = Counter(), Counter(), {}
    for unit in units:
        toks = words(unit["text"])
        for w in toks:
            if w not in STOP and len(w) > 2 and not w.isdigit():
                uni[stem(w)] += 1
                surface.setdefault(stem(w), Counter())[w] += 1
        for a, b in zip(toks, toks[1:]):
            if a not in STOP and b not in STOP and len(a) > 2 and len(b) > 2 and not (a.isdigit() or b.isdigit()):
                key = f"{stem(a)} {stem(b)}"
                bi[key] += 1
                surface.setdefault(key, Counter())[f"{a} {b}"] += 1
    scored = {k: c * (1 + len(k) / 12) for k, c in uni.items() if c >= 2}
    scored.update({k: c * 3.0 for k, c in bi.items() if c >= 2})
    chosen: list[tuple[str, float]] = []
    for key, score in sorted(scored.items(), key=lambda kv: -kv[1]):
        parts = key.split()
        # Skip a word already covered by a chosen phrase, and a phrase whose words were both chosen.
        if len(parts) == 1 and any(key in c.split() for c, _ in chosen):
            continue
        if len(parts) == 2 and all(p in [c for c, _ in chosen] for p in parts):
            continue
        chosen.append((key, score))
        if len(chosen) >= n:
            break
    return [(surface[k].most_common(1)[0][0], s) for k, s in chosen]


GENERIC = set("""goal idea key problem question answer point reason part step result opposite main important
most best way case type types kind thing answer size number fraction value values rest""".split())
_TERM = r"((?:[a-z][\w'-]*\s){0,2}[a-z][\w'-]*)"
_DEFINES = re.compile(r"^(?:so,?\s|now,?\s|and\s|but\s)?(?:an?\s|the\s)?" + _TERM +
                      r"\s+(?:is|are|refers to|means|measures|finds|describes|represents|combines)\s", re.I)
_CALLED = re.compile(r"\b(?:called|known as|termed)\s+(?:an?\s|the\s)?" + _TERM + r"(?=\s*[,.;]|\s+(?:or|and)\b|\s*$)", re.I)


def defined_terms(units: list[dict]) -> Counter:
    """Terms the material itself introduces: "Overfitting is ...", "... is called a feature"."""
    found = Counter()
    for unit in units:
        for pattern in (_DEFINES, _CALLED):
            for match in pattern.finditer(unit["text"]):
                term = match.group(1).lower().strip()
                toks = term.split()
                if any(t in STOP or t in GENERIC or t.isdigit() for t in toks) or len(term) < 3:
                    continue
                found[term] += 1
    return found


def pick_concepts(units: list[dict], n: int = 10) -> list[tuple[str, float]]:
    """Defined terms first (ranked by how often the material uses them), then frequent keywords."""
    full_text = " ".join(u["text"] for u in units)
    scored = {}
    for term in defined_terms(units):
        uses = len(_term_pattern(term).findall(full_text))
        scored[term] = uses + 2
    picked = sorted(scored.items(), key=lambda kv: -kv[1])[:n]
    if len(picked) < 6:
        taken = {t for t, _ in picked}
        picked += [(t, s) for t, s in keywords(units, n=n) if t not in taken][: n - len(picked)]
    return picked


def _term_pattern(term: str) -> re.Pattern:
    return re.compile(r"\b" + r"\s+".join(re.escape(p) for p in term.split()) + r"(?:e?s)?\b", re.I)


def definition_unit(term: str, units: list[dict]) -> dict | None:
    pat = _term_pattern(term)
    cue = re.compile(r"^(?:so,?\s|now,?\s|and\s|but\s)?(?:an?\s|the\s)?" + pat.pattern +
                     r"\s+(?:is|are|refers to|means|measures|finds|describes|represents|combines)\b", re.I)
    named = re.compile(r"\b(?:called|known as|termed|named)\s+(?:an?\s+|the\s+)?" + pat.pattern, re.I)
    best, best_score = None, -1.0
    for unit in units:
        if not pat.search(unit["text"]):
            continue
        n = len(unit["text"].split())
        score = 1.0 + (3 if cue.search(unit["text"]) else 0) + (2 if named.search(unit["text"]) else 0)
        score -= 1.5 if n < 6 or n > 45 else 0
        if score > best_score:
            best, best_score = unit, score
    return best


def syllables(word: str) -> int:
    return max(1, len(re.findall(r"[aeiouy]+", word.lower().rstrip("e"))))


def difficulty(units: list[dict]) -> tuple[str, str]:
    toks = [w for u in units for w in words(u["text"])]
    if not toks:
        return "beginner", "Very little text to judge."
    wps = len(toks) / max(len(units), 1)
    spw = sum(syllables(w) for w in toks) / len(toks)
    ease = 206.835 - 1.015 * wps - 84.6 * spw
    level = "beginner" if ease >= 60 else "intermediate" if ease >= 40 else "advanced"
    return level, f"Readability score {ease:.0f}/100 (Flesch): ~{wps:.0f} words per sentence, {spw:.2f} syllables per word."


def split_sections(units: list[dict], k: int) -> list[list[dict]]:
    total = sum(len(u["text"].split()) for u in units)
    target, sections, current, count = total / k, [], [], 0
    for unit in units:
        current.append(unit)
        count += len(unit["text"].split())
        if count >= target * (len(sections) + 1) and len(sections) < k - 1:
            sections.append(current)
            current = []
    if current:
        sections.append(current)
    return sections


def _unit_score(unit: dict, weights: dict[str, float]) -> float:
    text = unit["text"].lower()
    n = len(unit["text"].split())
    if n < 6:
        return 0.0
    return sum(w for term, w in weights.items() if _term_pattern(term).search(text)) / math.sqrt(n)


def _clean(text: str) -> str:
    text = text.strip()
    text = text[0].upper() + text[1:] if text else text
    return text if text.endswith((".", "!", "?")) else text + "."


# ---------------------------------------------------------------- study pack

# Not sentences to summarise, define or test: headings name chapters, reference entries cite other
# work, and a table's cells or a figure's caption read as fragments once run together.
CONTENT_EXCLUDED = {"heading", "reference", "table", "figure", "caption"}


def _chapter_units(segments: list[dict], chapters: list[dict]) -> tuple[list[dict], list[list[dict]]]:
    """Units of each chapter (a unit never crosses a chapter), numbered across the whole material,
    without the blocks in CONTENT_EXCLUDED."""
    units, per_chapter = [], []
    for ch in chapters:
        a, b = ch["segments"]
        content = [s for s in segments[a:b] if s.get("kind") not in CONTENT_EXCLUDED]
        mine = build_units(content)
        for u in mine:
            u["i"], u["ch"] = len(units), ch["no"]
            units.append(u)
        per_chapter.append(mine)
    return units, per_chapter


def _summarise_chapter(units: list[dict], weights: dict[str, float], max_words: int = 70) -> tuple[list[dict], list[dict]]:
    """A chapter's summary (its 1-3 most central sentences, in reading order) and its key points
    (the next most central, each with its locator). Points never repeat the summary; a chapter too
    short for both uses its summary sentences as its points, so each chapter has a traceable point."""
    local = dict(keywords(units, n=6))
    top = max(local.values(), default=1.0)
    scoring = {**{t: 0.5 * w / top for t, w in local.items()}, **weights}
    # A summary states things: the lecturer's questions ("So how does a model learn?") are left out.
    ranked = [u for u in sorted(units, key=lambda u: (-_unit_score(u, scoring), u["i"]))
              if len(u["text"].split()) >= 6 and not u["text"].rstrip().endswith("?")]
    ranked = _distinct(ranked or units[:1])
    chosen, n = [], 0
    for u in ranked:
        size = len(u["text"].split())
        if chosen and (n + size > max_words or len(chosen) == 3 or _unit_score(u, scoring) == 0):
            break
        chosen.append(u)
        n += size
    ids = {u["i"] for u in chosen}
    points = [u for u in ranked if u["i"] not in ids and _unit_score(u, scoring) > 0][:3] or chosen
    return sorted(chosen, key=lambda u: u["i"]), sorted(points, key=lambda u: u["i"])


def _distinct(units: list[dict]) -> list[dict]:
    """Drop a unit that repeats one already listed (material often restates a sentence word for word)."""
    seen, out = set(), []
    for u in units:
        key = " ".join(words(u["text"]))
        if key not in seen:
            seen.add(key)
            out.append(u)
    return out


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


_FRAMING = re.compile(r"^(?:introduction|recap|conclusion|summary|overview)(?::\s*|$)", re.I)


def executive_summary(opening: dict | None, sections: list[dict], concepts: list[dict]) -> str:
    """Short overview (5.1): what the material opens with, then what it covers: its chapters when
    they have real names (headings, a video's chapters), else its main concepts."""
    from .chapters import plain_title
    lead = _clean(opening["text"]) if opening else ""
    named_by_source = sections and sections[0].get("method") in ("headings", "chapters")
    content = [plain_title(s["title"]) for s in sections if not s.get("references") and s.get("title")] if named_by_source else []
    content = [t for t in content if not _FRAMING.match(t)]
    if len(content) >= 2:
        named = content[:5] + ([f"{len(content) - 5} more"] if len(content) > 5 else [])
        cover = f"It covers {_join(named)}."
    elif concepts:
        cover = f"Its key concepts are {_join([c['term'] for c in concepts[:4]])}."
    else:
        cover = ""
    return " ".join(p for p in (lead, cover) if p)


def detailed_summary(concepts: list[dict], def_units: dict[str, dict], units: list[dict], weights: dict[str, float],
                     limit: int = 6) -> list[dict]:
    """Concept-oriented explanation (5.1): for each main concept, its definition and what else the
    material says about it, in reading order, every sentence with its locator. No sentence is used
    twice, so two concepts defined by the same sentence give one entry (the more important one)."""
    key = lambda u: " ".join(words(u["text"]))   # noqa: E731
    out, used = [], set()
    ranked = sorted(concepts, key=lambda c: (-c["importance"], def_units[c["term"]]["i"]))
    main = []
    for c in ranked:
        if len(main) < limit and key(def_units[c["term"]]) not in {key(def_units[m["term"]]) for m in main}:
            main.append(c)
    homes = {key(def_units[m["term"]]) for m in main}   # each main concept's definition is kept for its own entry
    for c in sorted(main, key=lambda c: def_units[c["term"]]["i"]):
        pat, home = _term_pattern(c["term"]), def_units[c["term"]]
        others = {t: w for t, w in weights.items() if t.lower() != c["term"].lower()}
        # Supporting sentences connect the concept to another one; a passing mention says nothing about it.
        support = [u for u in units if key(u) not in used and key(u) not in homes and pat.search(u["text"])
                   and 6 <= len(u["text"].split()) <= 45 and not u["text"].rstrip().endswith("?")
                   and _unit_score(u, others) > 0]
        support = _distinct(sorted(support, key=lambda u: (-_unit_score(u, weights), u["i"])))[:2]
        picked = sorted([home] + support, key=lambda u: u["i"])
        used.update(key(u) for u in picked)
        out.append({"concept": c["term"],
                    "text": " ".join(f"{_clean(u['text'])} {u['loc']}".strip() for u in picked)})
    return out


def _section(ch: dict, units: list[dict], weights: dict[str, float], concepts: list[dict], def_units: dict,
             entries: int = 0) -> dict:
    fields = {k: ch[k] for k in ("no", "method", "segments", "start", "end", "page", "end_page", "words", "references")}
    if ch["references"] or not units:   # a references list (or a chapter of headings only) has nothing to summarise
        return {**fields, "title": ch["title"] or ("References" if ch["references"] else "Untitled"),
                "loc": ch["loc"], "end_loc": ch["end_loc"],
                "summary": f"The {entries} works this material cites." if ch["references"] and entries > 1
                else "The work this material cites." if ch["references"] else "",
                "points": [], "_best": None}
    summary, points = _summarise_chapter(units, weights)
    title = ch["title"]
    if not title:   # one undivided chapter: name it after the concepts it introduces, else its keywords
        ids = {u["i"] for u in units}
        introduced = [c["term"] for c in concepts if def_units[c["term"]]["i"] in ids]
        terms = introduced[:2] or [t for t, _ in keywords(units, n=2)]
        title = " & ".join(t[0].upper() + t[1:] for t in terms) or "Overview"
    return {**fields, "title": title, "loc": ch["loc"] or units[0]["loc"], "end_loc": ch["end_loc"] or units[-1]["loc"],
            "summary": " ".join(_clean(u["text"]) for u in summary),
            "points": [f"{_clean(u['text'])} {u['loc']}".strip() for u in points], "_best": summary[0]}


def study_pack(title: str, segments: list[dict], chapters: list[dict] | None = None) -> dict:
    """The whole study kit from the material alone. chapters: from chapters.detect (found here when
    not given)."""
    if chapters is None:
        from .chapters import detect
        chapters = detect(segments)
    units, per_chapter = _chapter_units(segments, chapters) if chapters else ([], [])
    if not units:   # nothing but headings or references: use them rather than fail
        units = build_units(segments)
        per_chapter = [units] + [[] for _ in chapters[1:]]
    if not units:
        raise ValueError("no text to analyse")
    total_words = sum(len(u["text"].split()) for u in units)
    picked = pick_concepts(units, n=12)
    weights = dict(picked)
    level, reason = difficulty(units)

    concepts, def_units = [], {}
    for term, score in picked:
        unit = definition_unit(term, units)
        if unit:
            def_units[term] = unit
            concepts.append({"term": term, "definition": _clean(unit["text"]), "loc": unit["loc"],
                             "importance": 0, "_score": score})
    top_score = max((c["_score"] for c in concepts), default=1)
    for c in concepts:
        c["importance"] = max(1, round(5 * c.pop("_score") / top_score))

    sections = [_section(ch, mine, weights, concepts, def_units,
                         sum(1 for s in segments[ch["segments"][0]:ch["segments"][1]] if s.get("kind") == "reference"))
                for ch, mine in zip(chapters, per_chapter)]
    if not sections:
        sections = [_section({"no": 1, "title": "", "method": "whole", "segments": [0, len(segments)], "loc": "",
                              "end_loc": "", "start": None, "end": None, "page": None, "end_page": None,
                              "words": total_words, "references": False}, units, weights, concepts, def_units)]

    # Summary: the opening statement plus the definitions of the three most important concepts.
    # A document opens with its subject; a talk often with a greeting, so its first sentence is tried last.
    order = units if sections[0].get("method") == "headings" else units[1:] + units[:1]
    opening = next((u for u in order if len(u["text"].split()) >= 8 and "?" not in u["text"]), units[0])
    top_defs = [def_units[c["term"]] for c in sorted(concepts, key=lambda c: -c["importance"])[:3]]
    summary_units = sorted({u["i"]: u for u in [opening] + top_defs}.values(), key=lambda u: u["i"])
    summary_ids = {u["i"] for u in summary_units}
    ranked_all = sorted(units, key=lambda u: -_unit_score(u, weights))
    takeaways = []
    for sec in sections:
        best = sec.pop("_best")
        if best and best["i"] not in summary_ids:
            takeaways.append(_clean(best["text"]))

    speech = any(s.get("start") is not None for s in segments)
    analysis = {
        "executive_summary": executive_summary(opening, sections, sorted(concepts, key=lambda c: -c["importance"])),
        "summary": " ".join(_clean(u["text"]) for u in summary_units),
        "detailed_summary": detailed_summary(concepts, def_units, units, weights),
        "topics": [s["title"] for s in sections if not s.get("references")] or [s["title"] for s in sections],
        "concepts": concepts,
        "key_takeaways": takeaways[:6] or [_clean(u["text"]) for u in ranked_all[4:8]] or [_clean(u["text"]) for u in ranked_all[:3]],
        "prerequisites": [],
        "difficulty": level,
        "difficulty_reason": reason,
        "study_minutes": max(5, round(total_words / (150 if speech else 220) * 1.6)),
        "sections": sections,
        "chapter_method": sections[0]["method"],
        "glossary": glossary_entries(units, concepts),
    }
    analysis["relations"] = find_relations(analysis["glossary"], units)
    quiz = make_quiz(concepts, [t for t, _ in keywords(units, n=12) if " " in t])
    return finish_pack(title, analysis, quiz, "offline", segments)


def finish_pack(title: str, analysis: dict, quiz: list[dict], engine_label: str, segments: list[dict] | None = None) -> dict:
    """Parts every engine derives the same way: notes, flashcards, graph-based analyze questions, and
    the links from each chapter to its concepts, questions and flashcards."""
    from .chapters import link
    quiz = quiz + analyze_questions(analysis.get("glossary") or analysis["concepts"], analysis.get("relations", []))
    flashcards = make_flashcards(analysis)
    if segments:
        link(analysis, quiz, flashcards, segments)
    return {"analysis": analysis, "notes_md": render_notes(title, analysis, engine_label),
            "quiz": quiz, "flashcards": flashcards}


def glossary_entries(units: list[dict], concepts: list[dict], limit: int = 40) -> list[dict]:
    """Every term the material defines, A to Z, each with its defining sentence and locator."""
    entries = {c["term"].lower(): {"term": c["term"], "definition": c["definition"], "loc": c["loc"]} for c in concepts}
    for term in defined_terms(units):
        if term in entries or len(entries) >= limit:
            continue
        unit = definition_unit(term, units)
        if unit:
            entries[term] = {"term": term, "definition": _clean(unit["text"]), "loc": unit["loc"]}
    return sorted(entries.values(), key=lambda e: e["term"].lower())


def find_relations(nodes: list[dict], units: list[dict], limit: int = 40) -> list[dict]:
    """Knowledge-graph edges between terms (concepts and glossary entries).

    From a term's definition naming another term: "is a" (A is a kind of B), "causes"
    (A causes / leads to B) or "involves". From two terms discussed in the same sentence:
    "related to".
    """
    edges: dict[tuple[str, str], dict] = {}
    terms = [n["term"] for n in nodes]
    for n in nodes:
        head = _term_pattern(n["term"]).pattern
        for other in terms:
            if other == n["term"] or not _term_pattern(other).search(n["definition"]):
                continue
            target = _term_pattern(other).pattern
            if re.search(r"^(?:an?\s|the\s)?" + head + r"\s+(?:is|are)\s+(?:an?|the)\s+(?:[\w-]+\s){0,2}?" + target,
                         n["definition"], re.I):
                relation = "is a"
            elif re.search(r"\b(?:causes?|leads? to|results? in)\b[^.]*?" + target, n["definition"], re.I):
                relation = "causes"
            else:
                relation = "involves"
            edges[(n["term"], other)] = {"source": n["term"], "target": other, "relation": relation, "weight": 3}
    together = Counter()
    for unit in units:
        present = [t for t in terms if _term_pattern(t).search(unit["text"])]
        for i, a in enumerate(present):
            for b in present[i + 1:]:
                if a.lower() not in b.lower() and b.lower() not in a.lower():  # "model" inside "model training"
                    together[tuple(sorted((a, b)))] += 1
    for (a, b), count in together.most_common():
        if (a, b) not in edges and (b, a) not in edges:
            edges[(a, b)] = {"source": a, "target": b, "relation": "related to", "weight": count}
    ranked = sorted(edges.values(), key=lambda e: -e["weight"])[:limit]
    return [{k: e[k] for k in ("source", "target", "relation")} for e in ranked]


def make_flashcards(analysis: dict) -> list[dict]:
    cards = [{"concept": c["term"], "front": f"What is {c['term']}?",
              "back": f"{c['definition']} {c.get('loc', '')}".strip()} for c in analysis["concepts"]]
    known = {c["term"].lower() for c in analysis["concepts"]}
    cards += [{"concept": g["term"], "front": f"Define: {g['term']}", "back": f"{g['definition']} {g.get('loc', '')}".strip()}
              for g in analysis.get("glossary", []) if g["term"].lower() not in known]
    return cards


def analyze_questions(concepts: list[dict], relations: list[dict], limit: int = 2) -> list[dict]:
    """Bloom "analyze": which concept is directly connected to this one in the material?"""
    by_term = {c["term"].lower(): c for c in concepts}
    neighbours: dict[str, set[str]] = {}
    for r in relations:
        neighbours.setdefault(r["source"].lower(), set()).add(r["target"].lower())
        neighbours.setdefault(r["target"].lower(), set()).add(r["source"].lower())
    out = []
    for r in relations:
        if len(out) >= limit:
            break
        a, b = r["source"].lower(), r["target"].lower()
        if a not in by_term or b not in by_term or any(q["concept"].lower() == a for q in out):
            continue
        unrelated = [t for t in by_term if t != a and t not in neighbours.get(a, set())]
        if len(unrelated) < 3:
            continue
        rng = random.Random(a + b)
        options = [by_term[t]["term"] for t in rng.sample(unrelated, 3)] + [by_term[b]["term"]]
        rng.shuffle(options)
        out.append({
            "concept": by_term[a]["term"], "bloom": "analyze",
            "question": f"In this material, which concept is most directly connected to {by_term[a]['term']}?",
            "options": options, "answer_index": options.index(by_term[b]["term"]),
            "explanation": f"{by_term[a]['term']} {r['relation']} {by_term[b]['term']}: {by_term[a]['definition']} "
                           f"{by_term[a].get('loc', '')}".strip(),
        })
    return out


def _span(sec: dict) -> str:
    span = sec.get("loc", "")
    if sec.get("end_loc") and span and sec["end_loc"] != span:
        span = f"{span} – {sec['end_loc']}"
    return span


def render_notes(title: str, a: dict, engine: str) -> str:
    lines = [f"# {title}", "",
             f"> Study notes · {a['difficulty']} · about {a['study_minutes']} min of study · generated by the {engine} engine",
             ""]
    if a.get("executive_summary"):
        lines += ["## In brief", "", a["executive_summary"], ""]
    lines += ["## Summary", "", a["summary"], ""]
    if a.get("prerequisites"):
        lines += ["## Before you start", ""] + [f"- {p}" for p in a["prerequisites"]] + [""]
    lines += ["## Key concepts", ""]
    lines += [f"- **{c['term']}** — {c['definition']} {c.get('loc', '')}".rstrip() for c in a["concepts"]]
    lines += [""]
    if a.get("detailed_summary"):
        lines += ["## Detailed summary", ""]
        for d in a["detailed_summary"]:
            lines += [f"### {d['concept'][:1].upper() + d['concept'][1:]}", "", d["text"], ""]
    lines += ["## Chapters", ""]
    for n, sec in enumerate(a["sections"], 1):
        lines += [f"### {sec.get('no', n)}. {sec['title']} {_span(sec)}".rstrip(), ""]
        if sec.get("summary"):
            lines += [f"> {sec['summary']}", ""]
        lines += [f"- {p}" for p in sec["points"]]
        linked = [*(sec.get("concepts") or []), *(sec.get("terms") or [])]
        if linked:
            lines += [f"- *Concepts:* {', '.join(linked)}"]
        lines += [""]
    lines += ["## Key points", ""] + [f"- {t}" for t in a["key_takeaways"]] + [""]
    if a.get("glossary"):
        lines += ["## Glossary", ""] + [f"- **{g['term']}** — {g['definition']} {g.get('loc', '')}".rstrip()
                                         for g in a["glossary"]] + [""]
    if a.get("relations"):
        lines += ["## Concept map", ""] + [f"- {r['source']} → *{r['relation']}* → {r['target']}" for r in a["relations"]] + [""]
    lines += ["## Self-check", ""] + [f"- Can you explain **{c['term']}** without looking?" for c in a["concepts"][:6]]
    return "\n".join(lines) + "\n"


def _mask(text: str, term: str, replacement: str = "_____") -> str:
    return _term_pattern(term).sub(replacement, text)


def _describe(definition: str, term: str) -> str:
    """Turn "A model is a function ..." into "It is a function ..." so the option doesn't name its term."""
    text = re.sub(r"^(?:an?\s+|the\s+)?" + _term_pattern(term).pattern, "It", definition, flags=re.I)
    return _mask(text, term, "it")


def make_quiz(concepts: list[dict], vocabulary: list[str]) -> list[dict]:
    terms = [c["term"] for c in concepts]
    pool = terms + [v for v in vocabulary if v not in terms]
    quiz = []
    for n, c in enumerate(concepts[:8]):
        rng = random.Random(c["term"])
        others = [t for t in pool if t.lower() != c["term"].lower()]
        if len(others) < 3:
            continue
        if n % 2 == 0 or len(concepts) < 4:
            options = rng.sample(others, 3) + [c["term"]]
            rng.shuffle(options)
            quiz.append({
                "concept": c["term"], "bloom": "remember",
                "question": f'Fill in the blank: "{_mask(c["definition"], c["term"])}"',
                "options": options, "answer_index": options.index(c["term"]),
                "explanation": f"{c['definition']} {c['loc']}".strip(),
            })
        else:
            rivals = rng.sample([x for x in concepts if x is not c], 3)
            # Mask the asked-about term everywhere too, so a rival option can't give it away.
            options = [_mask(_describe(x["definition"], x["term"]), c["term"], "____") for x in rivals + [c]]
            rng.shuffle(options)
            answer = _mask(_describe(c["definition"], c["term"]), c["term"], "____")
            quiz.append({
                "concept": c["term"], "bloom": "understand",
                "question": f"Which statement best describes {c['term']}?",
                "options": options, "answer_index": options.index(answer),
                "explanation": f"{c['definition']} {c['loc']}".strip(),
            })
    return quiz


# ---------------------------------------------------------------- chat, grading, report

def answer(question: str, sources: list[dict]) -> str:
    """Quote the passages that best match the question. sources: [{"title", "segments"}]."""
    chunks = []
    for src in sources:
        for chunk in build_chunks(build_units(src["segments"])):
            chunk["title"] = src["title"]
            chunks.append(chunk)
    if not chunks:
        return "There is no material to search yet."
    bm = BM25([c["text"] for c in chunks])
    top = bm.top(question, 3)
    if not top:
        return ("I couldn't find that in the material. Try rephrasing with words the lecture uses, "
                "or ask about one of the key concepts.")
    q = stems(question)

    def relevance(unit):
        # Overlap with the question; statements beat the lecturer's rhetorical questions.
        return len(q & stems(unit["text"])) - (0.5 if unit["text"].rstrip().endswith("?") else 0)

    candidates = [(chunks[i]["title"], u) for i in top for u in chunks[i]["units"] if relevance(u) > 0]
    picked = sorted(candidates, key=lambda tu: -relevance(tu[1]))[:4]
    many = len(sources) > 1
    lines = ["Here is what the material says:", ""]
    for title, unit in picked:
        where = f"{unit['loc']} ({title})" if many else unit["loc"]
        lines.append(f"- {_clean(unit['text'])} {where}".rstrip())
    lines += ["", "*Offline mode quotes the material directly — start the local AI (run.bat) for explained answers.*"]
    return "\n".join(lines)


def evaluate_explanation(term: str, definition: str, context: str, text: str) -> dict:
    """Feynman check: does the learner's explanation cover the ideas around the concept?"""
    own = stems(term)
    source_words = content_words(definition + " " + context)
    surface = {}
    for w in source_words:
        surface.setdefault(stem(w), w)
    counts = Counter(stem(w) for w in source_words)
    key = [w for w, _ in counts.most_common() if w not in own][:8]
    theirs = stems(text)
    covered = [surface[w] for w in key if w in theirs]
    missing = [surface[w] for w in key if w not in theirs]
    n = len(text.split())
    coverage = len(covered) / len(key) if key else 0
    score = round(100 * (0.75 * coverage + 0.25 * min(1.0, n / 40)))
    if n < 8:
        score = min(score, 25)
    if score >= 75:
        feedback = "Strong explanation — you connected the main ideas. Try teaching it with an example next."
    elif score >= 45:
        feedback = "Partly there. You have the core, but some supporting ideas are missing."
    else:
        feedback = "Not yet. Re-read the model answer, then try explaining it again in simple words."
    return {"score": score, "strengths": covered, "gaps": missing, "feedback": feedback, "model_answer": definition}


def learning_report(stats: dict) -> dict:
    concepts = stats.get("concepts", [])
    strong = [c for c in concepts if c["mastery"] >= 75]
    weak = sorted([c for c in concepts if c["mastery"] < 60], key=lambda c: c["mastery"])
    acc = stats.get("quiz_accuracy")
    n = len(stats.get("lessons", []))
    headline = (f"{n} lesson{'' if n == 1 else 's'} studied, "
                + (f"{acc:.0f}% quiz accuracy" if acc is not None else "no quizzes taken yet")
                + f", {stats.get('due_cards', 0)} flashcards due.")
    recs = []
    if weak:
        recs.append(f"Review {', '.join(c['term'] for c in weak[:3])} — re-read the notes, then try Explain-it-back.")
    if stats.get("due_cards"):
        recs.append(f"Clear your {stats['due_cards']} due flashcards; spaced review is what makes memory stick.")
    if acc is None:
        recs.append("Take a quiz on your latest lesson to measure understanding.")
    if not stats.get("explanations"):
        recs.append("Use Explain-it-back on one concept: teaching exposes gaps fast.")
    if not recs:
        recs.append("You're on track. Add a new source or help a peer in your study group.")
    return {
        "headline": headline,
        "strengths": [f"{c['term']} ({c['lesson']})" for c in strong[:5]],
        "weak_areas": [f"{c['term']} ({c['lesson']}) — {c['mastery']}%" for c in weak[:5]],
        "recommendations": recs,
    }
