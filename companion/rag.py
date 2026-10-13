"""Retrieval-augmented answering: question → retrieval → context construction → model → grounded
answer → source references.

    build_context(hits)            numbered sources [S1]… with their spans, in reading order
    resolve(reply, sources)        [S2] → the source's own locator, and which sources were used
    covered(hits)                  whether retrieval found anything the question is about

The model is asked to cite sources as [S1], [S2]. Numbers are easy for a small model to copy; the
code then turns each into the passage's real locator ("[12:32]" or "[p. 14]"), which the browser
makes clickable, and returns the list of sources the answer rests on:

    Sources: ▶ 12:32–13:40 · ▶ 15:12–16:05            (a lecture)
    Sources: Page 14 · Page 16                         (a PDF)

A citation of a source that wasn't in the context ([S9] of 6) is removed and counted: it can only
be invented.
"""
import re

from .ingest import fmt_time, locator

MAX_CONTEXT_CHARS = 12_000
MIN_COSINE = 0.30        # below this best semantic match, the material doesn't cover the question
CITE = re.compile(r"\[S(\d+)\]")
CITE_GROUP = re.compile(r"\[S\d+(?:\s*[,;]\s*S?\d+)+\]")      # "[S1, S3]" or "[S1; 3]"
LOCATOR = re.compile(r"\[(?:\d{1,2}:\d{2}(?::\d{2})?|p\. ?\d+)\]")


def span_label(hit: dict) -> str:
    """12:32–13:40 for speech, p. 14 or pp. 14–15 for a document."""
    start, end = hit.get("timestamp_start"), hit.get("timestamp_end")
    if start is not None:
        return f"{fmt_time(start)}–{fmt_time(end)}" if end is not None and end - start >= 1 else fmt_time(start)
    first, last = hit.get("page_number") or hit.get("page"), hit.get("page_end")
    if first is not None:
        return f"pp. {first}–{last}" if last and last != first else f"p. {first}"
    return hit.get("loc", "").strip("[]")


def build_context(hits: list[dict], max_chars: int = MAX_CONTEXT_CHARS) -> tuple[str, list[dict]]:
    """The passages, numbered by rank and shown in reading order, within a character budget."""
    sources, used = [], 0
    for rank, h in enumerate(hits, start=1):
        size = len(h["text"]) + 80
        if sources and used + size > max_chars:
            break
        used += size
        sources.append({"n": rank, "title": h.get("title", ""), "lesson_id": h.get("lesson_id"), "loc": h.get("loc", ""),
                        "end_loc": h.get("end_loc") or h.get("loc", ""), "span": span_label(h), "topic": h.get("topic"),
                        "chunk_id": h.get("chunk_id"), "chapter_id": h.get("chapter_id"),
                        "timestamp_start": h.get("timestamp_start"), "timestamp_end": h.get("timestamp_end"),
                        "page": h.get("page_number") or h.get("page"), "score": h.get("score"),
                        "cosine": h.get("cosine"), "rerank_score": h.get("rerank_score"),
                        "retrieval_rank": h.get("retrieval_rank"), "text": h["text"]})
    many = len({s["title"] for s in sources}) > 1
    ordered = sorted(sources, key=lambda s: (s["title"], s["timestamp_start"] if s["timestamp_start"] is not None
                                             else (s["page"] or 0), s["n"]))
    blocks = []
    for s in ordered:
        where = " · ".join(filter(None, [s["title"] if many else "", s["span"], s["topic"]]))
        blocks.append(f"[S{s['n']}] ({where})\n{s['text']}")
    return "\n\n".join(blocks), sources


def resolve(reply: str, sources: list[dict]) -> tuple[str, list[dict], int]:
    """(reply with [Sn] replaced by locators, the sources cited, how many citations were invalid)."""
    by_n = {s["n"]: s for s in sources}
    invalid = 0

    def expand(group):          # "[S1, S3]" → "[S1] [S3]"
        return " ".join(f"[S{n}]" for n in re.findall(r"\d+", group.group(0)))

    reply = CITE_GROUP.sub(expand, reply)
    cited: list[int] = []

    def swap(match):
        nonlocal invalid
        n = int(match.group(1))
        if n not in by_n:
            invalid += 1
            return ""
        if n not in cited:
            cited.append(n)
        # Plain text has no moment or page to point to: the marker goes, the source stays in the list.
        return by_n[n]["loc"] or (f"[{by_n[n]['span']}]" if by_n[n]["span"] else "")

    reply = CITE.sub(swap, reply)
    reply = re.sub(r"[ \t]+([.,;:])", r"\1", re.sub(r"[ \t]{2,}", " ", reply)).strip()
    used = [{**{k: v for k, v in by_n[n].items() if k != "text"}, "cited": True} for n in cited]
    return reply, used, invalid


_DECLINED = re.compile(r"(?:doesn['’]t|does not) (?:seem to )?(?:cover|contain|mention)|not covered", re.I)
_GENERAL = re.compile(r"(?:^|(?<=[.!?]\s))\s*((?:Generally|In general|Outside the material|Beyond the material)\b[^\n]*?)(?=(?<=[.!?])\s|\n|$)")


def strip_general_citations(reply: str) -> tuple[str, int]:
    """After saying the material doesn't cover a question, the model may add a general answer, which
    the prompt allows, clearly labelled. It must not carry a citation: the material can't support it.
    (The section 6 evaluation caught "Generally, a CNN is … [0:00]".) Returns (reply, citations removed)."""
    if not _DECLINED.search(reply):
        return reply, 0
    removed = 0

    def clean(match):
        nonlocal removed
        text, n = re.subn(r"\s*\[[^\]]+\]", "", match.group(1))
        removed += n
        return match.group(0).replace(match.group(1), text)

    return _GENERAL.sub(clean, reply), removed


def covered(hits: list[dict]) -> bool:
    """Did retrieval find something about the question? With embeddings, the best passage must be at
    least somewhat similar in meaning; without them, some words must match."""
    if not hits:
        return False
    cosines = [h["cosine"] for h in hits if h.get("cosine") is not None]
    if cosines:
        return max(cosines) >= MIN_COSINE
    return any((h.get("bm25") or 0) > 0 for h in hits) or any((h.get("score") or 0) > 0 for h in hits)


def verify_locators(reply: str, segments: list[dict]) -> tuple[str, int]:
    """Remove locators the material doesn't contain, so a click never leads nowhere. Returns (text, removed)."""
    allowed = {locator(s) for s in segments} | {locator(s).replace("p. ", "p.") for s in segments}
    removed = 0

    def check(match):
        nonlocal removed
        if match.group(0) in allowed:
            return match.group(0)
        removed += 1
        return ""

    return LOCATOR.sub(check, reply), removed
