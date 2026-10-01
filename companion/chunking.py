"""Semantic chunking: document → structural segmentation → semantic segmentation → chunks → metadata.

    analyse(segments, source_type, lesson_id, document_id, embed=None) -> (chunks, structure)

Instead of cutting every N words, chunks follow the material's own structure and meaning:

1. Units and blocks. The material is split into sentence-like units (offline.build_units), and the
   units into blocks of about 40 words that never cross a page or a section.
2. Similarity. Each block is compared with the next: cosine similarity of their embeddings when an
   embedding model is available, otherwise of their TF-IDF word vectors. A dip in similarity means
   the content moved on.
3. Structural segmentation. A PDF (or Markdown) with headings already has sections: they come from
   the document structure analysis. Material without headings (lectures, plain text) is divided into
   topics where the similarity dips deepest (TextTiling depth scores), with a minimum topic length, so
   a lecture gets time-ranged topics such as "00:00–02:15 Introduction".
4. Semantic segmentation. Within a section or topic, a chunk grows block by block and is cut once it
   is long enough and the next block is a shift in content, or when it would get too long. A chunk
   never crosses a section, topic or page.
5. Metadata. Every chunk carries what retrieval and citation need: chunk_id, document_id, lecture_id,
   chapter_id (its top-level section or topic), section_id, page_number / page_end, timestamp_start /
   timestamp_end, source_type, topic, loc / end_loc and word count.
"""
import math
from collections import Counter

import numpy as np

from . import offline

BLOCK_WORDS = 40
MIN_WORDS = 60
TARGET_WORDS = 180
MAX_WORDS = 300
TOPIC_WORDS = 450        # about one topic per this many words (≈ 3 minutes of speech)
MAX_TOPICS = 12


def _blocks(units: list[dict]) -> list[dict]:
    blocks, cur = [], []

    def flush():
        if cur:
            blocks.append({"units": list(cur), "text": " ".join(u["text"] for u in cur),
                           "words": sum(len(u["text"].split()) for u in cur)})
            cur.clear()

    for u in units:
        if cur and (u.get("page") != cur[-1].get("page") or u.get("section") != cur[-1].get("section")):
            flush()
        cur.append(u)
        if sum(len(x["text"].split()) for x in cur) >= BLOCK_WORDS:
            flush()
    flush()
    return blocks


def _lexical_vectors(texts: list[str]) -> np.ndarray:
    docs = [Counter(offline.stem(w) for w in offline.content_words(t)) for t in texts]
    vocab = {w: i for i, w in enumerate(sorted({w for d in docs for w in d}))}
    df = Counter(w for d in docs for w in d)
    n = len(docs)
    m = np.zeros((n, max(1, len(vocab))), dtype=np.float32)
    for i, d in enumerate(docs):
        for w, c in d.items():
            m[i, vocab[w]] = (1 + math.log(c)) * math.log(1 + n / df[w])
    return m


def _similarities(blocks: list[dict], embed) -> tuple[list[float], str]:
    """Cosine similarity between each block and the next."""
    if len(blocks) < 2:
        return [], "none"
    method, matrix = "lexical", None
    if embed is not None:
        try:
            matrix, method = np.asarray(embed([b["text"] for b in blocks]), dtype=np.float32), "embedding"
        except Exception:
            matrix = None
    if matrix is None:
        matrix = _lexical_vectors([b["text"] for b in blocks])
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    matrix = matrix / np.where(norms == 0, 1, norms)
    sims = [float(matrix[i] @ matrix[i + 1]) for i in range(len(blocks) - 1)]
    return sims, method


def _depths(sims: list[float]) -> list[float]:
    """TextTiling depth score of each gap: how far similarity falls from the peaks on either side."""
    out = []
    for i, s in enumerate(sims):
        left = s
        for v in reversed(sims[:i]):
            if v < left:
                break
            left = v
        right = s
        for v in sims[i + 1:]:
            if v < right:
                break
            right = v
        out.append((left - s) + (right - s))
    return out


def _cased(term: str, text: str) -> str:
    """The term as the material writes it most often ("TCP", "Bayes' theorem"), else capitalised."""
    import re

    forms = Counter(m.group(0) for m in re.finditer(r"\b" + r"\s+".join(map(re.escape, term.split())) + r"\b", text, re.I))
    best = forms.most_common(1)[0][0] if forms else term
    return best if best != best.lower() else best[0].upper() + best[1:]


def _title(units: list[dict]) -> tuple[str, list[str]]:
    """A working title from the terms the passage itself defines, then its most frequent keywords.
    (The local language model gives chapters their real titles when it runs.)"""
    text = " ".join(u["text"] for u in units)
    defined = [t for t, _ in offline.defined_terms(units).most_common(3)]
    terms = list(dict.fromkeys(defined + [t for t, _ in offline.keywords(units, n=6)]))
    picked = []
    for t in terms:
        if not any(t in p or p in t for p in picked):
            picked.append(t)
        if len(picked) == 2:
            break
    title = " & ".join(_cased(t, text) for t in picked) or "Overview"
    return title, terms[:6]


def _topics(blocks: list[dict], sims: list[float]) -> list[list[int]]:
    """Block-index ranges of topics, split at the deepest similarity dips."""
    total = sum(b["words"] for b in blocks)
    k = max(1, min(MAX_TOPICS, round(total / TOPIC_WORDS)))
    if k == 1 or len(blocks) < 4:
        return [list(range(len(blocks)))]
    depth = _depths(sims)
    min_gap = max(2, len(blocks) // (k * 2))
    chosen: list[int] = []
    for gap in sorted(range(len(depth)), key=lambda i: -depth[i]):
        if len(chosen) >= k - 1 or depth[gap] <= 0:
            break
        # Keep topics at least min_gap blocks long, including at the start and the end.
        if gap + 1 < min_gap or len(blocks) - gap - 1 < min_gap or any(abs(gap - c) < min_gap for c in chosen):
            continue
        chosen.append(gap)
    cuts = sorted(chosen)
    ranges, start = [], 0
    for c in cuts:
        ranges.append(list(range(start, c + 1)))
        start = c + 1
    ranges.append(list(range(start, len(blocks))))
    return ranges


def _span(units: list[dict]) -> dict:
    first, last = units[0], units[-1]
    pages = [u["page"] for u in units if u.get("page") is not None]
    return {"loc": first["loc"], "end_loc": last["loc"], "start": first.get("start"), "end": last.get("end"),
            "page_start": min(pages) if pages else None, "page_end": max(pages) if pages else None}


def analyse(segments: list[dict], source_type: str, lesson_id: int | None = None, document_id: str | None = None,
            embed=None, section_titles: dict | None = None) -> tuple[list[dict], dict]:
    """(chunks, structure) for a lesson's segments. embed: texts -> vectors, or None for lexical."""
    units = offline.build_units(segments)
    if not units:
        return [], {"method": "none", "sections": [], "chunks": 0}
    blocks = _blocks(units)
    sims, method = _similarities(blocks, embed)
    sim_after = {i: s for i, s in enumerate(sims)}

    # ---- structural segmentation
    headings = {s["section"]: s["text"] for s in segments if s.get("kind") == "heading" and s.get("section")}
    titles = {**headings, **(section_titles or {})}
    parents = {}
    if any(s.get("section") for s in segments):       # the document's own sections
        kind = "heading"
        order: list[str] = []
        groups: dict[str, list[int]] = {}
        for i, b in enumerate(blocks):
            sid = b["units"][0].get("section") or "s0"
            if sid not in groups:
                order.append(sid)
                groups[sid] = []
            groups[sid].append(i)
        for s in segments:
            if s.get("kind") == "heading" and s.get("section"):
                parents.setdefault(s["section"], s.get("parent"))
        ranges = [(sid, groups[sid]) for sid in order]
    else:                                              # topics found from the content
        kind = "topic"
        ranges = [(f"t{n}", r) for n, r in enumerate(_topics(blocks, sims), start=1)]

    levels = section_titles_levels(segments)
    sections = []
    for sid, idx in ranges:
        sec_units = [u for i in idx for u in blocks[i]["units"]]
        title, terms = _title(sec_units)
        sections.append({"id": sid, "kind": kind, "title": titles.get(sid) or ("Front matter" if sid == "s0" else title),
                         "level": levels.get(sid, 1), "parent": parents.get(sid),
                         "keywords": terms, "blocks": idx, **_span(sec_units), "words": sum(blocks[i]["words"] for i in idx)})

    # ---- semantic segmentation into chunks
    if sims:
        mean = sum(sims) / len(sims)
        std = math.sqrt(sum((s - mean) ** 2 for s in sims) / len(sims))
        threshold = mean - 0.5 * std
    else:
        threshold = -1
    level1 = _chapter_of_section(sections)
    chunks = []
    for sec in sections:
        current: list[int] = []

        def emit():
            if not current:
                return
            us = [u for i in current for u in blocks[i]["units"] if u.get("kind") != "heading"]  # the heading is the topic
            current.clear()
            if not us:
                return
            span = _span(us)
            chunks.append({
                "chunk_id": f"c{len(chunks) + 1}", "document_id": document_id, "lecture_id": lesson_id,
                "chapter_id": level1.get(sec["id"], sec["id"]), "section_id": sec["id"], "topic": sec["title"],
                "source_type": source_type, "page_number": span["page_start"], "page_end": span["page_end"],
                "timestamp_start": span["start"], "timestamp_end": span["end"],
                "loc": span["loc"], "end_loc": span["end_loc"], "page": span["page_start"],
                "text": " ".join(u["text"] for u in us), "words": sum(len(u["text"].split()) for u in us),
                "units": us,
            })

        for i in sec["blocks"]:
            if current:
                words = sum(blocks[j]["words"] for j in current)
                prev = current[-1]
                page_change = blocks[i]["units"][0].get("page") != blocks[prev]["units"][0].get("page")
                shift = sim_after.get(prev, 1.0) < threshold
                if page_change or words + blocks[i]["words"] > MAX_WORDS or (words >= MIN_WORDS and shift) or words >= TARGET_WORDS:
                    emit()
            current.append(i)
        emit()
        sec.pop("blocks")
    structure = {"method": method, "segmentation": kind, "sections": sections, "chunks": len(chunks),
                 "avg_chunk_words": round(sum(c["words"] for c in chunks) / len(chunks)) if chunks else 0,
                 "similarity_threshold": round(threshold, 3) if sims else None}
    return chunks, structure


def section_titles_levels(segments: list[dict]) -> dict[str, int]:
    return {s["section"]: s.get("level", 1) for s in segments if s.get("kind") == "heading" and s.get("section")}


def _chapter_of_section(sections: list[dict]) -> dict[str, str]:
    """Each section's chapter: the nearest chapter heading at or before it, chosen by the same rule
    as the lesson's chapters (chapters.skeleton), so a chunk's chapter_id names a real chapter."""
    from .chapters import _choose_sections

    if not sections or sections[0]["kind"] == "topic":
        return {s["id"]: s["id"] for s in sections}
    chosen = {s["id"] for s in _choose_sections(sections)}
    out, chapter = {}, None
    for s in sections:
        if s["id"] in chosen:
            chapter = s["id"]
        out[s["id"]] = chapter or s["id"]
    return out


def embedding_text(chunk: dict) -> str:
    """What gets embedded: the passage with its topic, so a heading's words help retrieval."""
    return f"{chunk['topic']}\n{chunk['text']}" if chunk.get("topic") else chunk["text"]


def public(chunk: dict) -> dict:
    """A chunk without its working units, as stored and returned."""
    return {k: v for k, v in chunk.items() if k != "units"}
