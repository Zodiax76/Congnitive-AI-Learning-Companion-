"""AI features (study kit, chat, grading, coaching) on top of the model abstraction layer.

Two engines, both local. Nothing ever leaves the machine.
- ollama  (default) the configured local language model (platform_core.models.llm()).
- offline heuristic engine in offline.py; used when the local model is unavailable.

Public functions return (result, engine). A failing model call degrades to the offline engine
rather than failing the request; the reason is logged and recorded in provenance.
"""
import hashlib
import json
import logging
import random
import re
import time
from typing import Callable

from platform_core import config, models

from . import chapters as chaptering, chunking, offline
from .ingest import locator

log = logging.getLogger("companion.ai")

PROMPT_VERSION = "2026-10-02.1"   # .1: summary levels; chapters given to the model when the structure is known
FULL_CONTEXT_CHARS = 24_000   # beyond this, chat sends retrieved passages instead of everything
LONG_MATERIAL_WORDS = 3_000   # beyond this, the study pack summarises part by part first


class AIError(Exception):
    pass


# ---------------------------------------------------------------- engine selection

def _llm_available() -> bool:
    return models.llm().available()


def engine_name() -> str:
    choice = (config.env("COMPANION_ENGINE", "auto") or "auto").lower()
    if choice in ("offline", "ollama"):
        return choice
    return "ollama" if _llm_available() else "offline"


def status() -> dict:
    llm, embedder = models.llm(), models.embedder()
    engine = engine_name()
    return {
        "engine": engine,
        "model": llm.name if engine == "ollama" else "heuristic",
        "provider": llm.provider,
        "ollama_host": config.ollama_host(),
        "llm_available": _llm_available(),
        "embedding_model": embedder.name,
        "embedding_available": embedder.available(),
        "local_only": True,
    }


def provenance(engine: str, **extra) -> dict:
    """What produced a result, so it can be explained and reproduced."""
    info = {"engine": engine, "prompt_version": PROMPT_VERSION, "generated_at": time.time()}
    if engine == "ollama":
        llm = models.llm()
        info.update(model=llm.name, model_digest=llm.version(), options=llm.settings())
    else:
        info.update(model="offline heuristics", options={})
    info.update(extra)
    return info


def _with_fallback(label, model_fn, offline_fn):
    engine = engine_name()
    if engine != "offline":
        try:
            return model_fn(engine), engine
        except Exception as exc:  # any model failure degrades to offline, never to an error page
            log.warning("%s: %s failed, using offline engine: %s", label, engine, exc)
    return offline_fn(), "offline"


# ---------------------------------------------------------------- model calls

def _generate(messages, *, schema=None, max_tokens=4096) -> str:
    try:
        return models.llm().chat(messages, schema=schema, max_tokens=max_tokens)
    except models.ModelError as exc:
        raise AIError(str(exc)) from exc


def _complete(engine: str, system: str, user: str, *, schema=None, max_tokens=4096, history=None):
    """One request to the chosen engine. Returns parsed JSON when a schema is given, else text."""
    history = history or []
    if engine != "ollama":
        raise AIError(f"engine {engine} cannot generate text")
    msgs = [{"role": "system", "content": system}, *history, {"role": "user", "content": user}]
    text = _generate(msgs, schema=schema, max_tokens=max_tokens)
    if schema is None:
        return text
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise AIError(f"model returned invalid JSON: {exc}") from exc


def render_material(segments: list[dict], words_per_line: int = 45) -> str:
    """Material as lines prefixed with their locator, e.g. "[3:05] text…" or "[p. 2] text…"."""
    lines, buf, loc = [], [], None
    for seg in segments:
        seg_loc = locator(seg)
        if buf and (seg_loc.startswith("[p.") and seg_loc != loc or len(" ".join(buf).split()) >= words_per_line):
            lines.append(f"{loc} {' '.join(buf)}".strip())
            buf = []
        if not buf:
            loc = seg_loc
        buf.append(seg["text"])
    if buf:
        lines.append(f"{loc} {' '.join(buf)}".strip())
    return "\n".join(lines)


# ---------------------------------------------------------------- schemas

def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


_STR = {"type": "string"}
_STRS = {"type": "array", "items": _STR}
_INT = {"type": "integer"}
BLOOM = ["remember", "understand", "apply", "analyze"]
RELATIONS = ["is a", "part of", "causes", "involves", "example of", "contrasts with", "related to"]

OUTLINE_SCHEMA = _obj({
    "executive_summary": _STR,
    "summary": _STR,
    "detailed_summary": {"type": "array", "items": _obj({"concept": _STR, "text": _STR})},
    "topics": _STRS,
    "sections": {"type": "array", "items": _obj({"title": _STR, "loc": _STR, "end_loc": _STR, "summary": _STR, "points": _STRS})},
    "key_takeaways": _STRS,
    "prerequisites": _STRS,
    "difficulty": {"type": "string", "enum": ["beginner", "intermediate", "advanced"]},
    "difficulty_reason": _STR,
    "study_minutes": _INT,
})
CONCEPTS_SCHEMA = _obj({
    "concepts": {"type": "array", "items": _obj({"term": _STR, "definition": _STR, "loc": _STR, "importance": _INT})},
    "glossary": {"type": "array", "items": _obj({"term": _STR, "definition": _STR, "loc": _STR})},
    "relations": {"type": "array", "items": _obj({"source": _STR, "relation": {"type": "string", "enum": RELATIONS},
                                                  "target": _STR})},
})
QUIZ_SCHEMA = _obj({"quiz": {"type": "array", "items": _obj({
    "concept": _STR, "bloom": {"type": "string", "enum": BLOOM}, "question": _STR, "options": _STRS,
    "answer": {"type": "string", "enum": ["A", "B", "C", "D"]}, "explanation": _STR})}})
PART_SCHEMA = _obj({"title": _STR, "summary": _STR, "points": _STRS,
                    "terms": {"type": "array", "items": _obj({"term": _STR, "definition": _STR, "loc": _STR})}})
EXPLANATION_SCHEMA = _obj({"score": _INT, "strengths": _STRS, "gaps": _STRS, "feedback": _STR, "model_answer": _STR})
REPORT_SCHEMA = _obj({"headline": _STR, "strengths": _STRS, "weak_areas": _STRS, "recommendations": _STRS})

GROUNDING = """Use only the material provided. Each line starts with a locator such as [12:30] (a video \
timestamp) or [p. 4] (a PDF page). Whenever you give a `loc`, copy the locator of the line the \
information comes from exactly as written, and end each point with its locator. If the material has no \
locators, use ""."""

OUTLINE_PROMPT = f"""You turn lecture material into study notes. {GROUNDING}
Return:
- executive_summary: a short overview in 1-2 sentences (at most 50 words).
- summary: one paragraph of 4-6 sentences.
- detailed_summary: a concept-oriented explanation: for each of the 3-6 main concepts, 2-4 sentences \
saying what it is and how it connects to the rest of the material, each sentence ending with a locator.
- topics: 3-8 short topic names in order.
- sections: the chapters of the material in order (3-8). loc is where the chapter starts, end_loc where \
it ends, summary is 2-3 sentences, points are 2-4 short key points each ending with a locator.
- key_takeaways: 3-6 key points a student must remember.
- prerequisites: prior knowledge assumed (may be empty).
- difficulty, difficulty_reason (one sentence), study_minutes (to learn it properly)."""

CONCEPTS_PROMPT = f"""You extract the concepts a student must learn from lecture material. {GROUNDING}
Return:
- concepts: the 6-12 most important concepts. term in lower case unless it is a name; definition in one \
plain sentence (at most 25 words) based on the material; importance 1-5.
- glossary: up to 20 OTHER technical terms the material explains (do not repeat the concepts), each with \
a one-sentence definition of at most 20 words.
- relations: 10-20 links for a knowledge graph between terms from your concepts and glossary; relation \
is one of: {", ".join(RELATIONS)}."""

QUIZ_PROMPT = f"""You write multiple-choice questions that test understanding of lecture material. {GROUNDING}
Write 8 questions: about 3 remember, 3 understand, 2 apply (a new scenario that uses a concept). Each has \
exactly 4 options (plain text, without "A)" labels), one correct; answer is the letter of the correct \
option, where the first option is A. Wrong options must be plausible. concept is the concept tested. \
explanation says why the correct option is right and ends with a locator."""

CHAPTERS_NOTE = """The chapters of this material are already known from its structure; lines starting with \
"## Chapter" mark where each begins. Return `sections` for exactly these chapters, in this order, with \
the loc and end_loc shown here:
{chapters}
{titles}"""
KEEP_TITLES = "Keep each chapter's title exactly as written."
BETTER_TITLES = ("These titles are only keywords: give each chapter a short descriptive title (at most 8 words) "
                 "for what it teaches.")

PART_PROMPT = f"""You summarise one part of a longer lecture. {GROUNDING}
Return a short title, a 2-3 sentence summary, 3-6 key points each ending with a locator, and the \
technical terms explained in this part with definitions and locators."""


# ---------------------------------------------------------------- study pack

def _material(segments: list[dict], chapters: list[dict]) -> str:
    """The material as locator lines; when its chapters are known, each opens with a "## Chapter" line."""
    if len(chapters) < 2:
        return render_material(segments)
    out = []
    for ch in chapters:
        body = render_material(chaptering.chapter_segments(segments, ch))
        if body:
            out += [f"## Chapter {ch['no']}: {ch['title']}", body]
    return "\n".join(out)


def _condense(engine: str, title: str, material: str) -> str:
    """Map step for long material: summarise ~2,500-word parts, return the notes as new "material".
    Chapter marker lines are kept, so the model still sees where each chapter begins."""
    lines = material.splitlines()
    parts, buf, words = [], [], 0
    for line in lines:
        buf.append(line)
        words += len(line.split())
        if words >= 2500:
            parts.append("\n".join(buf))
            buf, words = [], 0
    if buf:
        parts.append("\n".join(buf))
    notes = []
    for n, part in enumerate(parts, 1):
        p = _complete(engine, PART_PROMPT, f"Lecture: {title} (part {n} of {len(parts)})\n\n<material>\n{part}\n</material>",
                      schema=PART_SCHEMA, max_tokens=2048)
        notes += [line for line in part.splitlines() if line.startswith("## Chapter")]
        first = next((line for line in part.splitlines() if line.startswith("[")), "")
        first_loc = first.split("]", 1)[0] + "]" if first else ""
        notes.append(f"{first_loc} PART {n}: {p['title']}. {p['summary']}")
        notes += [pt for pt in p["points"]]
        notes += [f"{t['loc']} {t['term']}: {t['definition']}".strip() for t in p["terms"]]
    return "\n".join(notes)


_OPTION_LABEL = re.compile(r"^\s*(?:\(?[A-Da-d][).:]|[A-Da-d]\s*[-–])\s+")


def _is_echo(text: str) -> bool:
    """True when the "content" is really the prompt's own wording (a small-model failure mode)."""
    body = re.sub(r"\[[^\]]*\]", "", text).strip(" .").lower()
    prompts = (OUTLINE_PROMPT + CONCEPTS_PROMPT + QUIZ_PROMPT).lower()
    return len(body) >= 8 and body in prompts or body in {"chapter title", "title", "summary", "point", "key point"}


def _check_answer(options: list[str], explanation: str, chosen: int) -> int:
    """Trust the explanation over the letter when it clearly describes a different option."""
    why = offline.stems(explanation)
    overlap = [len(why & offline.stems(o)) for o in options]
    best = max(range(len(options)), key=lambda i: overlap[i])
    if best != chosen and overlap[best] >= 3 and overlap[best] >= overlap[chosen] + 2:
        return best
    return chosen


LOCATOR_END = re.compile(r"\[[^\]]+\]\s*$")


def _same_title(a: str, b: str) -> bool:
    norm = lambda t: " ".join(offline.words(chaptering.plain_title(t)))   # noqa: E731
    return bool(norm(a)) and norm(a) == norm(b)


def _merge_chapters(chapters: list[dict], proposed: list[dict], fallback: list[dict], repairs: dict) -> list[dict]:
    """Known chapters keep their structure (title, range, times, pages); the model writes their
    summaries and points. A model section is matched to a chapter by position when it returned one per
    chapter, else by title. A chapter the model skipped keeps the extractive summary."""
    by_position = len(proposed) == len(chapters)
    sections = []
    for i, (ch, fb) in enumerate(zip(chapters, fallback)):
        match = proposed[i] if by_position else next((p for p in proposed if _same_title(p["title"], ch["title"])), None)
        if ch["references"]:
            sections.append(fb)
            continue
        title = fb["title"]
        if ch["method"] == "lexical" and match and by_position and 0 < len(match["title"].split()) <= 10:
            title = match["title"]   # TextTiling titles are keywords; a model's name for the chapter reads better
        filled = not (match and match["summary"])
        repairs["chapters_filled"] += filled
        # A point whose locator couldn't be traced still points into its own chapter.
        points = [p if LOCATOR_END.search(p) or not ch["loc"] else f"{p} {ch['loc']}"
                  for p in (match["points"] if match and match["points"] else fb["points"])]
        sections.append({**fb, "title": title, "summary": fb["summary"] if filled else match["summary"], "points": points})
    return sections


def _repair(title: str, segments: list[dict], outline: dict, concepts: dict, quiz: list[dict],
            chapters: list[dict] | None = None) -> tuple[dict, list[dict], dict]:
    """Make model output safe to use: real locators, consistent terms, valid questions, and chapters
    that follow the material's structure when it is known.

    Returns (analysis, quiz, repairs) where repairs counts what had to be corrected.
    """
    chapters = chapters if chapters is not None else chaptering.detect(segments)
    repairs = {"locators_replaced": 0, "locators_added": 0, "answers_corrected": 0, "questions_dropped": 0,
               "echoes_removed": 0, "chapters_filled": 0, "topped_up": []}

    def real(text: str) -> bool:
        if not text.strip():
            return False
        if _is_echo(text):
            repairs["echoes_removed"] += 1
            return False
        return True
    units = offline.build_units(segments)
    allowed = {locator(s) for s in segments} - {""}
    bm = offline.BM25([u["text"] for u in units]) if units else None

    def fix_loc(loc: str, hint: str) -> str:
        loc = (loc or "").strip()
        if loc in allowed or not allowed:
            return loc if loc in allowed else ""
        repairs["locators_replaced" if loc else "locators_added"] += 1
        if bm and hint:
            top = bm.top(hint, 1)
            if top:
                return units[top[0]]["loc"]
        return ""

    def fix_point(text: str) -> str:
        """Points end with a locator; replace an invented one with the passage it came from."""
        m = re.search(r"\s*(\[[^\]]+\])\s*$", text)
        body = text[: m.start()] if m else text
        loc = fix_loc(m.group(1) if m else "", body)
        return f"{body.strip()} {loc}".strip()

    def fix_text(text: str) -> str:
        """Every locator inside a paragraph must be real; an invented one becomes the passage it came from."""
        return re.sub(r"\[[^\]]+\]", lambda m: fix_loc(m.group(0), text[max(0, m.start() - 200):m.start()]) or "",
                      text).replace("  ", " ").strip()

    seen, clean = set(), []
    for c in concepts.get("concepts", []):
        term = c["term"].strip()
        if term and c["definition"].strip() and term.lower() not in seen:
            seen.add(term.lower())
            clean.append({"term": term, "definition": c["definition"].strip(),
                          "loc": fix_loc(c["loc"], f"{term} {c['definition']}"),
                          "importance": max(1, min(5, int(c.get("importance") or 3)))})
    fallback = offline.study_pack(title, segments, chapters)
    if len(clean) < 4:  # a small model can under-deliver; top up with the extractive engine
        repairs["topped_up"].append("concepts")
        clean += [c for c in fallback["analysis"]["concepts"] if c["term"].lower() not in seen][: 8 - len(clean)]
        seen = {c["term"].lower() for c in clean}

    glossary = {c["term"].lower(): {k: c[k] for k in ("term", "definition", "loc")} for c in clean}
    for g in concepts.get("glossary", []):
        key = g["term"].strip().lower()
        if key and key not in glossary and g["definition"].strip():
            glossary[key] = {"term": g["term"].strip(), "definition": g["definition"].strip(),
                             "loc": fix_loc(g["loc"], f"{g['term']} {g['definition']}")}
    relations, pairs = [], set()
    for r in concepts.get("relations", []):
        a, b = r["source"].strip().lower(), r["target"].strip().lower()
        if a in glossary and b in glossary and a != b and (a, b) not in pairs:
            pairs.add((a, b))
            relations.append({"source": glossary[a]["term"], "target": glossary[b]["term"], "relation": r["relation"]})
    if len(relations) < 3:  # too sparse for a useful graph: add the extractive engine's edges
        repairs["topped_up"].append("relations")
        for r in offline.find_relations(list(glossary.values()), units):
            if (r["source"].lower(), r["target"].lower()) not in pairs and (r["target"].lower(), r["source"].lower()) not in pairs:
                relations.append(r)

    proposed = [{"title": s["title"].strip(),
                 "loc": fix_loc(s["loc"], s["title"] + " " + s["summary"]),
                 "end_loc": fix_loc(s.get("end_loc", ""), " ".join(s["points"][-1:]) or s["summary"]),
                 "summary": s["summary"].strip() if real(s["summary"]) else "",
                 "points": [fix_point(p) for p in s["points"] if real(p)]}
                for s in outline.get("sections", []) if real(s["title"])]
    sections = []
    if len(chapters) >= 2:      # the structure is known: it decides the chapters
        sections = _merge_chapters(chapters, proposed, fallback["analysis"]["sections"], repairs)
    elif len(proposed) >= 2:    # nothing to go on but the model's own topic boundaries
        found, kept = chaptering.from_locators(segments, proposed)
        if len(found) >= 2:
            sections = [{**{k: f[k] for k in ("no", "method", "segments", "start", "end", "page", "end_page", "words",
                                               "references")},
                         "title": k["title"], "loc": f["loc"], "end_loc": f["end_loc"], "summary": k["summary"],
                         "points": k["points"]} for f, k in zip(found, kept)]
    if not sections:
        repairs["topped_up"].append("chapters")
        sections = fallback["analysis"]["sections"]

    summary = outline["summary"].strip()
    if not real(summary) or len(summary.split()) < 25:
        repairs["topped_up"].append("summary")
        summary = fallback["analysis"]["summary"]
    executive = (outline.get("executive_summary") or "").strip()
    if not real(executive) or not 5 <= len(executive.split()) <= 80:
        repairs["topped_up"].append("executive_summary")
        executive = fallback["analysis"]["executive_summary"]
    detailed = [{"concept": d["concept"].strip(), "text": fix_text(d["text"])} for d in outline.get("detailed_summary") or []
                if real(d.get("concept", "")) and real(d.get("text", "")) and len(d["text"].split()) >= 6]
    if not detailed:
        repairs["topped_up"].append("detailed_summary")
        detailed = fallback["analysis"]["detailed_summary"]
    points = [fix_point(t) for t in outline["key_takeaways"] if real(t) and len(t.split()) >= 4]
    if not points:
        repairs["topped_up"].append("key_points")
        points = fallback["analysis"]["key_takeaways"]

    analysis = {
        "executive_summary": executive,
        "summary": summary,
        "detailed_summary": detailed,
        "topics": [t for t in outline["topics"] if real(t)] or [s["title"] for s in sections],
        "concepts": clean, "sections": sections, "chapter_method": sections[0]["method"],
        "key_takeaways": points,
        "prerequisites": [p for p in outline["prerequisites"] if real(p)],
        "difficulty": outline["difficulty"], "difficulty_reason": outline["difficulty_reason"],
        "study_minutes": max(5, min(600, int(outline.get("study_minutes") or fallback["analysis"]["study_minutes"]))),
        "glossary": sorted(glossary.values(), key=lambda g: g["term"].lower()),
        "relations": relations,
    }

    valid = []
    for q in quiz:
        options = [_OPTION_LABEL.sub("", o).strip() for o in q["options"] if o.strip()]
        if len(options) != 4 or len({o.lower() for o in options}) != 4 or q.get("answer") not in ("A", "B", "C", "D"):
            repairs["questions_dropped"] += 1
            continue
        chosen = "ABCD".index(q["answer"])
        answer = _check_answer(options, q["explanation"], chosen)
        repairs["answers_corrected"] += answer != chosen
        # Small models put the right answer in the same position most of the time; shuffle with a seed
        # derived from the question so the order is still reproducible.
        order = list(range(4))
        random.Random(q["question"]).shuffle(order)
        valid.append({"concept": q["concept"], "bloom": q["bloom"], "question": q["question"].strip(),
                      "options": [options[i] for i in order], "answer_index": order.index(answer),
                      "explanation": fix_point(q["explanation"])})
    if len(valid) < 4:
        repairs["topped_up"].append("quiz")
        valid += [q for q in fallback["quiz"] if q["bloom"] != "analyze"][: 8 - len(valid)]
    return analysis, valid, repairs


def _chapters_note(chapters: list[dict]) -> str:
    listing = "\n".join(f"{c['no']}. {c['title']} {c['loc']}" + (f" – {c['end_loc']}" if c["end_loc"] != c["loc"] else "")
                        for c in chapters)
    return CHAPTERS_NOTE.format(chapters=listing.rstrip(),
                                titles=BETTER_TITLES if chapters[0]["method"] == "lexical" else KEEP_TITLES)


def study_pack(title: str, segments: list[dict], outline: list[dict] | None = None):
    """The study kit. outline: the speech outline of a timed transcript (source_meta.speech.outline),
    which with a PDF's headings decides the chapters."""
    started = time.time()
    chapters = chaptering.detect(segments, outline)

    def model(engine):
        words = sum(len(s["text"].split()) for s in segments)
        material = _material(segments, chapters)
        if words > LONG_MATERIAL_WORDS:
            material = _condense(engine, title, material)
        user = f"Title: {title}\n\n<material>\n{material}\n</material>"
        system = OUTLINE_PROMPT + ("\n" + _chapters_note(chapters) if len(chapters) >= 2 else "")
        outline_reply = _complete(engine, system, user, schema=OUTLINE_SCHEMA, max_tokens=4096)
        concepts = _complete(engine, CONCEPTS_PROMPT, user, schema=CONCEPTS_SCHEMA, max_tokens=6144)
        terms = ", ".join(c["term"] for c in concepts.get("concepts", []))
        quiz = _complete(engine, QUIZ_PROMPT, f"Concepts to test: {terms}\n\n{user}", schema=QUIZ_SCHEMA,
                         max_tokens=4096)["quiz"]
        analysis, quiz, repairs = _repair(title, segments, outline_reply, concepts, quiz, chapters)
        label = f"local AI ({models.llm().name})"
        pack = offline.finish_pack(title, analysis, quiz, label, segments)
        pack["repairs"] = repairs
        return pack

    pack, engine = _with_fallback("study_pack", model, lambda: offline.study_pack(title, segments, chapters))
    input_hash = hashlib.sha256(json.dumps(segments, sort_keys=True).encode()).hexdigest()
    pack["provenance"] = provenance(engine, input_sha256=input_hash, seconds=round(time.time() - started, 1),
                                    words=sum(len(s["text"].split()) for s in segments),
                                    chapters=len(pack["analysis"]["sections"]),
                                    chapter_method=pack["analysis"].get("chapter_method"),
                                    repairs=pack.pop("repairs", None))
    return pack, engine


# ---------------------------------------------------------------- chat, grading, report

CHAT_PROMPT = """You are a patient tutor helping a student understand their study material. Answer from \
the material below. Cite the locator ([12:30] or [p. 4]) for each claim so the student can jump to it. \
If the material doesn't cover the question, say so plainly, then give a brief general answer clearly \
labelled as going beyond the material. Keep answers short, use an example when it helps, and ask a \
follow-up question to check understanding when useful."""


Retriever = Callable[[str, int], list[dict]]  # (question, k) -> [{"title", "loc", "text"}]


def _keyword_retrieve(question: str, sources: list[dict], k: int) -> list[dict]:
    """BM25 over the sources' chunks: the fallback when no semantic retriever is available."""
    chunks = [{"title": s["title"], **c} for s in sources for c in chunking.chunk(s["segments"], {"lecture_id": s.get("lesson_id")})]
    if not chunks:
        return []
    top = offline.BM25([c["text"] for c in chunks]).top(question, k)
    return [{"title": chunks[i]["title"], "loc": chunks[i]["loc"], "text": chunks[i]["text"], "topic": chunks[i]["topic"]}
            for i in top]


def _attr(value: str) -> str:
    return " ".join(str(value).split()).replace('"', "'")[:120]


def _chat_material(question: str, sources: list[dict], retrieve: Retriever | None) -> str:
    """Whole material when it is small; otherwise the passages retrieval finds most relevant."""
    full = "\n\n".join(f'<material title="{s["title"]}">\n{render_material(s["segments"])}\n</material>' for s in sources)
    if len(full) <= FULL_CONTEXT_CHARS:
        return full
    hits = retrieve(question, 8) if retrieve else _keyword_retrieve(question, sources, 8)
    def topic(hit):   # the section a passage comes from, so the model knows what it is about
        return f' topic="{_attr(hit["topic"])}"' if hit.get("topic") else ""
    return "\n\n".join(f'<passage title="{h["title"]}"{topic(h)}>\n{h["loc"]} {h["text"]}\n</passage>' for h in hits)


def chat(question: str, sources: list[dict], history: list[dict], retrieve: Retriever | None = None):
    """sources: [{"title", "segments"}]; history: prior [{"role", "content"}] turns, oldest first;
    retrieve: semantic search over the sources, used when they are too large to send whole."""
    def model(engine):
        system = f"{CHAT_PROMPT}\n\n{_chat_material(question, sources, retrieve)}"
        prior = [{"role": m["role"], "content": m["content"]} for m in history[-10:]]
        return _complete(engine, system, question, history=prior, max_tokens=1500)

    return _with_fallback("chat", model, lambda: offline.answer(question, sources))


def evaluate_explanation(term: str, definition: str, context: str, text: str):
    def model(engine):
        prompt = (f"Concept: {term}\nReference definition: {definition}\nSurrounding material:\n{context}\n\n"
                  f"Student's explanation, in their own words:\n{text}\n\n"
                  "Grade this explanation from 0 to 100 for accuracy, completeness and clarity. strengths and "
                  "gaps are short phrases. feedback is 2-3 encouraging, specific sentences. model_answer is a "
                  "simple explanation a beginner would understand.")
        return _complete(engine, "You are a fair, encouraging tutor grading a student's explanation.", prompt,
                         schema=EXPLANATION_SCHEMA, max_tokens=1024)

    return _with_fallback("evaluate", model, lambda: offline.evaluate_explanation(term, definition, context, text))


def learning_report(stats: dict):
    def model(engine):
        prompt = ("Here is a student's learning data as JSON. Mastery is 0-100 per concept.\n\n"
                  f"{json.dumps(stats, indent=1)}\n\nWrite a short learning report: a one-sentence headline, "
                  "strengths, weak areas, and 3-5 concrete recommendations for their next study session.")
        return _complete(engine, "You are a learning coach who gives specific, actionable advice.", prompt,
                         schema=REPORT_SCHEMA, max_tokens=1024)

    return _with_fallback("report", model, lambda: offline.learning_report(stats))
