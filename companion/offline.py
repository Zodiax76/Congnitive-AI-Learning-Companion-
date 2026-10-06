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
    """Sentence-like units, each carrying the locator, page, section and times of the segment it
    starts in ("end" is where its last segment ends).

    Auto-generated captions often have no punctuation, so a unit also ends
    once it reaches max_words. A unit never runs across a page break, out of a
    PDF block or across a section, so its locator is exact.
    """
    units, text, first, last = [], [], None, None

    def flush():
        if text:
            unit = {"text": " ".join(text), "loc": locator(first), "page": first.get("page"),
                    "start": first.get("start"), "end": last.get("end"), "section": first.get("section"),
                    "kind": first.get("kind")}
            units.append(unit)
            text.clear()

    for seg in segments:
        if not seg["text"].strip():
            continue
        if text and (seg.get("page") != first.get("page") or seg.get("section") != first.get("section")):
            flush()
        pieces = []
        for sentence in re.split(r"(?<=[.!?])\s+", seg["text"]):
            toks = sentence.split()
            pieces += [" ".join(toks[i:i + max_words]) for i in range(0, len(toks), max_words)]
        for piece in pieces:
            if not text:
                first = seg
            last = seg
            text.append(piece.strip())
            if piece.rstrip().endswith((".", "!", "?")) or len(" ".join(text).split()) >= max_words:
                flush()
        if seg.get("block") is not None or seg.get("kind") == "heading":  # a block ends here even without a full stop
            flush()
    flush()
    for i, unit in enumerate(units):
        unit["i"] = i
        if unit["start"] is not None and unit["end"] is None:      # a segment without an end ends where the next starts
            unit["end"] = units[i + 1]["start"] if i + 1 < len(units) and units[i + 1]["start"] is not None else unit["start"]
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

def study_pack(title: str, segments: list[dict], structure: dict | None = None) -> dict:
    from . import chapters as chaptering, chunking, practice

    units = build_units(segments)
    if not units:
        raise ValueError("no text to analyse")
    if not (structure or {}).get("sections"):
        structure = chunking.analyse(segments, "")[1]
    skeleton = chaptering.skeleton(structure, segments)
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

    # Chapters are the material's own (topics or headings); here each gets a summary and key points.
    where = chaptering.Locator(skeleton, segments)
    members: dict[str, list[dict]] = {ch["id"]: [] for ch in skeleton}
    for u in units:
        cid = where._unit_chapter(u) or (skeleton[0]["id"] if skeleton else None)
        if cid in members and u.get("kind") != "heading":
            members[cid].append(u)
    sections = []
    for ch in skeleton:
        sec_units = members.get(ch["id"]) or []
        ids = {u["i"] for u in sec_units}
        introduced = [c["term"] for c in concepts if def_units[c["term"]]["i"] in ids]
        ranked = sorted(sec_units, key=lambda u: -_unit_score(u, weights))
        points = sorted(ranked[:3], key=lambda u: u["i"])
        heading = structure.get("segmentation") == "heading"
        title_terms = introduced[:2] or [t for t, _ in keywords(sec_units, n=2)]
        sections.append({
            "id": ch["id"], "loc": ch["loc"], "end_loc": ch["end_loc"], "start": ch.get("start"), "end": ch.get("end"),
            "page_start": ch.get("page_start"), "page_end": ch.get("page_end"),
            "title": ch["title"] if heading or not title_terms else " & ".join(t[0].upper() + t[1:] for t in title_terms),
            "summary": _clean(ranked[0]["text"]) if ranked else "",
            "points": [f"{_clean(u['text'])} {u['loc']}".strip() for u in points],
            "_best": ranked[0] if ranked else None,
        })

    # Summary: the opening statement plus the definitions of the three most important concepts.
    opening = next((u for u in units[1:] + units[:1] if len(u["text"].split()) >= 8 and "?" not in u["text"]), units[0])
    by_importance = sorted(concepts, key=lambda c: -c["importance"])
    top_defs = [def_units[c["term"]] for c in by_importance[:3]]
    summary_units = sorted({u["i"]: u for u in [opening] + top_defs}.values(), key=lambda u: u["i"])
    summary_ids = {u["i"] for u in summary_units}
    ranked_all = sorted(units, key=lambda u: -_unit_score(u, weights))
    takeaways = []
    for sec in sections:
        best = sec.pop("_best")
        if best and best["i"] not in summary_ids:
            takeaways.append(_clean(best["text"]))
    detailed = []
    for c in by_importance[:5]:
        follow = practice._context(c, units)
        detailed.append({"concept": c["term"], "text": f"{c['definition']} {_clean(follow) if follow else ''} {c['loc']}".replace("  ", " ").strip()})

    speech = any(s.get("start") is not None for s in segments)
    topic_names = ", ".join(s["title"] for s in sections[:4])
    analysis = {
        "executive_summary": f"{_clean(opening['text'])} It covers {topic_names}." if topic_names else _clean(opening["text"]),
        "summary": " ".join(_clean(u["text"]) for u in summary_units),
        "detailed_summary": detailed,
        "topics": [s["title"] for s in sections],
        "concepts": concepts,
        "key_takeaways": takeaways[:6] or [_clean(u["text"]) for u in ranked_all[4:8]],
        "prerequisites": [],
        "difficulty": level,
        "difficulty_reason": reason,
        "study_minutes": max(5, round(total_words / (150 if speech else 220) * 1.6)),
        "sections": sections,
        "glossary": glossary_entries(units, concepts),
    }
    analysis["relations"] = find_relations(analysis["glossary"], units)
    quiz = practice.offline_questions(concepts, units, [t for t, _ in keywords(units, n=12) if " " in t])
    return finish_pack(title, analysis, quiz, "offline", segments=segments, skeleton=skeleton)


def finish_pack(title: str, analysis: dict, quiz: list[dict], engine_label: str, cards: list[dict] | None = None,
                segments: list[dict] | None = None, skeleton: list[dict] | None = None) -> dict:
    """Parts every engine derives the same way: graph-based analyze questions, flashcards when the
    engine wrote none, links from every item to its chapter, and the notes."""
    from . import chapters as chaptering, practice

    segments = segments or []
    units = build_units(segments)
    quiz = quiz + analyze_questions(analysis.get("glossary") or analysis["concepts"], analysis.get("relations", []))
    cards = cards if cards is not None else practice.offline_cards(analysis, units)
    for card in cards:
        card.setdefault("bloom", "remember")
    if skeleton:
        chaptering.link(analysis, quiz, cards, analysis["sections"], segments)
    from . import graph as kg
    analysis["graph"] = kg.build(analysis, segments, "ollama" if engine_label.startswith("local AI") else "offline")
    for q in quiz:
        q.setdefault("qtype", "mcq")
        q.setdefault("difficulty", practice.default_difficulty(q.get("bloom", "remember"), q["qtype"]))
        q.setdefault("answer_text", "")
        q.setdefault("accept", [])
    return {"analysis": analysis, "notes_md": render_notes(title, analysis, engine_label, quiz, cards),
            "quiz": quiz, "flashcards": cards}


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


def render_notes(title: str, a: dict, engine: str, quiz: list[dict] | None = None, cards: list[dict] | None = None) -> str:
    lines = [f"# {title}", "",
             f"> Study notes · {a['difficulty']} · about {a['study_minutes']} min of study · generated by the {engine} engine",
             ""]
    if a.get("executive_summary"):
        lines += ["## In brief", "", a["executive_summary"], ""]
    lines += ["## Summary", "", a["summary"], ""]
    if a.get("detailed_summary"):
        lines += ["## Detailed summary", ""]
        for d in a["detailed_summary"]:
            lines += [f"**{d['concept']}.** {d['text']}", ""]
    if a.get("prerequisites"):
        lines += ["## Before you start", ""] + [f"- {p}" for p in a["prerequisites"]] + [""]
    lines += ["## Key concepts", ""]
    lines += [f"- **{c['term']}** — {c['definition']} {c.get('loc', '')}".rstrip() for c in a["concepts"]]
    lines += ["", "## Chapters", ""]
    for n, sec in enumerate(a["sections"], 1):
        span = sec.get("loc", "")
        if sec.get("end_loc") and span and sec["end_loc"] != span:
            span = f"{span} – {sec['end_loc']}"
        lines += [f"### {n}. {sec['title']} {span}".rstrip(), ""]
        if sec.get("summary"):
            lines += [f"> {sec['summary']}", ""]
        lines += [f"- {p}" for p in sec["points"]]
        if sec.get("concepts"):
            lines += [f"- *Concepts:* {', '.join(sec['concepts'])}"]
        lines += [""]
    lines += ["## Key points", ""] + [f"- {t}" for t in a["key_takeaways"]] + [""]
    if a.get("glossary"):
        lines += ["## Glossary", ""]
        for g in a["glossary"]:
            extra = []
            if g.get("first_mention"):
                extra.append(f"first mentioned {g['first_mention']}")
            if g.get("related"):
                extra.append(f"related: {', '.join(g['related'][:4])}")
            lines.append(f"- **{g['term']}** — {g['definition']} {g.get('loc', '')}".rstrip()
                         + (f" *({'; '.join(extra)})*" if extra else ""))
        lines += [""]
    if a.get("relations"):
        lines += ["## Concept map", ""] + [f"- {r['source']} → *{r['relation']}* → {r['target']}" for r in a["relations"]] + [""]
    if quiz or cards:
        from .practice import QTYPE_LABEL

        types = Counter(q.get("qtype", "mcq") for q in quiz or [])
        levels = Counter(c.get("bloom", "remember") for c in cards or [])
        lines += ["## Practice", ""]
        if types:
            lines.append("- Quiz: " + ", ".join(f"{n} {QTYPE_LABEL.get(t, t).lower()}" for t, n in types.most_common()))
        if levels:
            lines.append("- Flashcards: " + ", ".join(f"{n} {lvl}" for lvl, n in levels.most_common()))
        lines += [""]
    lines += ["## Self-check", ""] + [f"- Can you explain **{c['term']}** without looking?" for c in a["concepts"][:6]]
    return "\n".join(lines) + "\n"


def _mask(text: str, term: str, replacement: str = "_____") -> str:
    return _term_pattern(term).sub(replacement, text)


def _describe(definition: str, term: str) -> str:
    """Turn "A model is a function ..." into "It is a function ..." so the option doesn't name its term.
    Elsewhere in the sentence the term becomes a blank ("is called the ____ or the target")."""
    text = re.sub(r"^(?:an?\s+|the\s+)?" + _term_pattern(term).pattern, "It", definition, flags=re.I)
    # A plural subject takes "They": "Failures are correlated" → "They are correlated", not "It are".
    text = re.sub(r"^It (are|were|have|do|don't|aren't|weren't)\b", r"They \1", text)
    return _mask(text, term, "____")




# ---------------------------------------------------------------- chat, grading, report

def answer(question: str, sources: list[dict]) -> str:
    """Quote the passages that best match the question. sources: [{"title", "segments"}]."""
    from . import chunking

    chunks = []
    for src in sources:
        for chunk in chunking.analyse(src["segments"], "")[0]:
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


# Words that say what kind of answer is wanted rather than what it is about.
QUESTION_WORDS = {stem(w) for w in """work works working mean means meant explain explains describe define definition
difference differences purpose example examples happen happens role important importance used uses compare
relate related relationship tell""".split()}


def answer_from(question: str, passages: list[dict], sources: list[dict] | None = None) -> str:
    """Offline RAG answer: the sentences of the retrieved passages that best match the question.

    passages are the numbered sources from rag.build_context; sources (the lessons' segments, when
    given) let each quote cite the exact line it comes from rather than its passage's start."""
    q = stems(question) - QUESTION_WORDS or stems(question)   # "how does X work": X is the topic, not "work"
    candidates = []
    for p in passages:
        for sentence in re.split(r"(?<=[.!?])\s+", p["text"]):
            overlap = len(q & stems(sentence)) - (0.5 if sentence.rstrip().endswith("?") else 0)
            if overlap > 0 and len(sentence.split()) >= 5:
                candidates.append((overlap, p["n"], sentence, p))
    if not candidates:
        return ("I couldn't find that in the material. Try rephrasing with words the lecture uses, "
                "or ask about one of the key concepts.")
    best = max(c[0] for c in candidates)
    close = [c for c in candidates if c[0] >= max(1, best / 2)]      # drop sentences that match only in passing
    picked = sorted(close, key=lambda c: (-c[0], c[1]))[:4]
    lines_by_title = {src["title"]: src["segments"] for src in sources or []}

    def where(sentence: str, passage: dict) -> str:
        head = sentence[:40].lower()
        for seg in lines_by_title.get(passage["title"], []):
            if head and head in seg["text"].lower():
                return locator(seg)
        return passage["loc"]

    many = len({p["title"] for _, _, _, p in picked}) > 1
    lines = ["Here is what the material says:", ""]
    for _, _, sentence, p in sorted(picked, key=lambda c: c[1]):
        loc = where(sentence, p)
        lines.append(f"- {_clean(sentence)} {(loc + ' (' + p['title'] + ')') if many else loc}".rstrip())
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
