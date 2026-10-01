"""AI layer: one interface, two local engines. Nothing ever leaves the machine.

- ollama  (default) the project's own Ollama instance running a local LLM.
- offline heuristic engine in offline.py; used when the local model is unreachable.

Public functions return (result, engine). A failing model call degrades to the offline
engine rather than failing the request; the reason is logged and recorded in provenance.
"""
import hashlib
import json
import logging
import os
import random
import re
import time

import httpx

from . import offline, rag
from .ingest import locator

log = logging.getLogger("companion.ai")

OLLAMA_HOST = os.environ.get("COMPANION_OLLAMA_HOST", "http://127.0.0.1:11435")
LLM_MODEL = os.environ.get("COMPANION_LLM", "gemma3:4b")  # chosen by benchmark: docs/phase-1/model-benchmark.md
SEED = 42              # fixed seed + low temperature: the same input gives the same output
TEMPERATURE = 0.2
PROMPT_VERSION = "2026-09-30.1"
FULL_CONTEXT_CHARS = 24_000   # beyond this, chat sends retrieved passages instead of everything
LONG_MATERIAL_WORDS = 3_000   # beyond this, the study pack summarises part by part first

class AIError(Exception):
    pass


# ---------------------------------------------------------------- engine selection

_models_cache: tuple[float, dict] = (0.0, {})


def _ollama_models() -> dict[str, str]:
    """{model name: digest} available on the project's Ollama, or {} if it isn't running (cached 10 s)."""
    global _models_cache
    if time.time() - _models_cache[0] < 10:
        return _models_cache[1]
    try:
        r = httpx.get(f"{OLLAMA_HOST}/api/tags", timeout=2)
        r.raise_for_status()
        models = {m["name"]: m.get("digest", "") for m in r.json().get("models", [])}
    except Exception:
        models = {}
    _models_cache = (time.time(), models)
    return models


def engine_name() -> str:
    choice = os.environ.get("COMPANION_ENGINE", "auto").lower()
    if choice in ("offline", "ollama"):
        return choice
    return "ollama" if LLM_MODEL in _ollama_models() else "offline"


def status() -> dict:
    models = _ollama_models()
    engine = engine_name()
    return {
        "engine": engine,
        "model": LLM_MODEL if engine == "ollama" else "heuristic",
        "ollama_host": OLLAMA_HOST,
        "ollama_running": bool(models),
        "llm_available": LLM_MODEL in models,
        "embedding_model": rag.EMBED_MODEL,
        "embedding_available": rag.EMBED_MODEL in models,
        "local_only": True,
    }


def provenance(engine: str, **extra) -> dict:
    """What produced a result, so it can be explained and reproduced."""
    info = {"engine": engine, "prompt_version": PROMPT_VERSION, "generated_at": time.time()}
    if engine == "ollama":
        info.update(model=LLM_MODEL, model_digest=_ollama_models().get(LLM_MODEL, ""),
                    options={"temperature": TEMPERATURE, "seed": SEED})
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

def _ollama(messages, *, schema=None, max_tokens=4096) -> str:
    prompt_chars = sum(len(m["content"]) for m in messages)
    num_ctx = 8192
    while num_ctx < prompt_chars / 3 + max_tokens and num_ctx < 32768:
        num_ctx *= 2
    body = {
        "model": LLM_MODEL, "messages": messages, "stream": False, "think": False, "keep_alive": "30m",
        "options": {"temperature": TEMPERATURE, "seed": SEED, "num_ctx": num_ctx, "num_predict": max_tokens},
    }
    if schema:
        body["format"] = schema  # Ollama constrains decoding to this JSON schema
    try:
        r = httpx.post(f"{OLLAMA_HOST}/api/chat", json=body, timeout=httpx.Timeout(1800, connect=5))
        r.raise_for_status()
    except httpx.HTTPError as exc:
        raise AIError(f"Ollama request failed: {exc}") from exc
    data = r.json()
    if data.get("done_reason") == "length":
        raise AIError("the local model's answer was cut off (num_predict)")
    text = data.get("message", {}).get("content", "").strip()
    if not text:
        raise AIError("the local model returned no text")
    return text


def _complete(engine: str, system: str, user: str, *, schema=None, max_tokens=4096, history=None):
    """One request to the chosen engine. Returns parsed JSON when a schema is given, else text."""
    history = history or []
    if engine != "ollama":
        raise AIError(f"engine {engine} cannot generate text")
    msgs = [{"role": "system", "content": system}, *history, {"role": "user", "content": user}]
    text = _ollama(msgs, schema=schema, max_tokens=max_tokens)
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
    "summary": _STR,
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
- summary: one paragraph of 4-6 sentences.
- topics: 3-8 short topic names in order.
- sections: the chapters of the material in order (3-8). loc is where the chapter starts, end_loc where \
it ends, summary is one sentence, points are 2-4 short key points each ending with a locator.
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

PART_PROMPT = f"""You summarise one part of a longer lecture. {GROUNDING}
Return a short title, a 2-3 sentence summary, 3-6 key points each ending with a locator, and the \
technical terms explained in this part with definitions and locators."""


# ---------------------------------------------------------------- study pack

def _condense(engine: str, title: str, segments: list[dict]) -> str:
    """Map step for long material: summarise ~2,500-word parts, return the notes as new "material"."""
    lines = render_material(segments).splitlines()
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
        first_loc = part.split("]", 1)[0] + "]" if part.startswith("[") else ""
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


def _repair(title: str, segments: list[dict], outline: dict, concepts: dict, quiz: list[dict]) -> tuple[dict, list[dict], dict]:
    """Make model output safe to use: real locators, consistent terms, valid questions.

    Returns (analysis, quiz, repairs) where repairs counts what had to be corrected.
    """
    repairs = {"locators_replaced": 0, "locators_added": 0, "answers_corrected": 0, "questions_dropped": 0,
               "echoes_removed": 0, "topped_up": []}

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

    seen, clean = set(), []
    for c in concepts.get("concepts", []):
        term = c["term"].strip()
        if term and c["definition"].strip() and term.lower() not in seen:
            seen.add(term.lower())
            clean.append({"term": term, "definition": c["definition"].strip(),
                          "loc": fix_loc(c["loc"], f"{term} {c['definition']}"),
                          "importance": max(1, min(5, int(c.get("importance") or 3)))})
    fallback = offline.study_pack(title, segments)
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

    sections = [{"title": s["title"].strip(),
                 "loc": fix_loc(s["loc"], s["title"] + " " + s["summary"]),
                 "end_loc": fix_loc(s.get("end_loc", ""), " ".join(s["points"][-1:]) or s["summary"]),
                 "summary": s["summary"].strip() if real(s["summary"]) else "",
                 "points": [fix_point(p) for p in s["points"] if real(p)]}
                for s in outline.get("sections", []) if real(s["title"])]
    if len(sections) < 2:
        repairs["topped_up"].append("chapters")
        sections = fallback["analysis"]["sections"]

    summary = outline["summary"].strip()
    if not real(summary) or len(summary.split()) < 25:
        repairs["topped_up"].append("summary")
        summary = fallback["analysis"]["summary"]
    points = [fix_point(t) for t in outline["key_takeaways"] if real(t) and len(t.split()) >= 4]
    if not points:
        repairs["topped_up"].append("key_points")
        points = fallback["analysis"]["key_takeaways"]

    analysis = {
        "summary": summary,
        "topics": [t for t in outline["topics"] if real(t)] or [s["title"] for s in sections],
        "concepts": clean, "sections": sections,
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


def study_pack(title: str, segments: list[dict]):
    started = time.time()

    def model(engine):
        words = sum(len(s["text"].split()) for s in segments)
        material = _condense(engine, title, segments) if words > LONG_MATERIAL_WORDS else render_material(segments)
        user = f"Title: {title}\n\n<material>\n{material}\n</material>"
        outline = _complete(engine, OUTLINE_PROMPT, user, schema=OUTLINE_SCHEMA, max_tokens=4096)
        concepts = _complete(engine, CONCEPTS_PROMPT, user, schema=CONCEPTS_SCHEMA, max_tokens=6144)
        terms = ", ".join(c["term"] for c in concepts.get("concepts", []))
        quiz = _complete(engine, QUIZ_PROMPT, f"Concepts to test: {terms}\n\n{user}", schema=QUIZ_SCHEMA,
                         max_tokens=4096)["quiz"]
        analysis, quiz, repairs = _repair(title, segments, outline, concepts, quiz)
        label = f"local AI ({LLM_MODEL})"
        pack = offline.finish_pack(title, analysis, quiz, label)
        pack["repairs"] = repairs
        return pack

    pack, engine = _with_fallback("study_pack", model, lambda: offline.study_pack(title, segments))
    input_hash = hashlib.sha256(json.dumps(segments, sort_keys=True).encode()).hexdigest()
    pack["provenance"] = provenance(engine, input_sha256=input_hash, seconds=round(time.time() - started, 1),
                                    words=sum(len(s["text"].split()) for s in segments),
                                    repairs=pack.pop("repairs", None))
    return pack, engine


# ---------------------------------------------------------------- chat, grading, report

CHAT_PROMPT = """You are a patient tutor helping a student understand their study material. Answer from \
the material below. Cite the locator ([12:30] or [p. 4]) for each claim so the student can jump to it. \
If the material doesn't cover the question, say so plainly, then give a brief general answer clearly \
labelled as going beyond the material. Keep answers short, use an example when it helps, and ask a \
follow-up question to check understanding when useful."""


def _chat_material(question: str, sources: list[dict]) -> str:
    """Whole material when it is small; otherwise the passages retrieval finds most relevant."""
    full = "\n\n".join(f'<material title="{s["title"]}">\n{render_material(s["segments"])}\n</material>' for s in sources)
    if len(full) <= FULL_CONTEXT_CHARS:
        return full
    hits = rag.search(question, sources, k=8)
    return "\n\n".join(f'<passage title="{h["title"]}">\n{h["loc"]} {h["text"]}\n</passage>' for h in hits)


def chat(question: str, sources: list[dict], history: list[dict]):
    """sources: [{"title", "segments", "lesson_id"?}]; history: prior [{"role", "content"}] turns, oldest first."""
    def model(engine):
        system = f"{CHAT_PROMPT}\n\n{_chat_material(question, sources)}"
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
