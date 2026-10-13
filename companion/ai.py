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
import re
import time
from typing import Callable

from platform_core import config, models

from . import chapters as chaptering, offline, practice
from .ingest import locator

log = logging.getLogger("companion.ai")

PROMPT_VERSION = "2026-10-02.1"
LONG_MATERIAL_WORDS = 3_000   # beyond this, the study pack summarises part by part first


class AIError(Exception):
    pass


class GenerationCancelled(Exception):
    """The learner stopped the answer (or closed the page): never a reason to fall back to the offline engine."""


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
        except GenerationCancelled:
            raise
        except Exception as exc:  # any model failure degrades to offline, never to an error page
            log.warning("%s: %s failed, using offline engine: %s", label, engine, exc)
    return offline_fn(), "offline"


# ---------------------------------------------------------------- model calls

def _generate(messages, *, schema=None, max_tokens=4096) -> str:
    try:
        return models.llm().chat(messages, schema=schema, max_tokens=max_tokens)
    except models.ModelError as exc:
        raise AIError(str(exc)) from exc


def _generate_stream(messages, *, schema=None, max_tokens=4096, on_token, should_stop) -> str:
    """Stream the reply to on_token(piece) and return it whole; GenerationCancelled if should_stop() turned true."""
    llm, pieces = models.llm(), []
    stream = getattr(llm, "chat_stream", None)
    try:
        if stream is None:                     # a model without streaming answers in one piece
            pieces.append(llm.chat(messages, schema=schema, max_tokens=max_tokens))
            on_token(pieces[-1])
        else:
            for piece in stream(messages, schema=schema, max_tokens=max_tokens, should_stop=should_stop):
                pieces.append(piece)
                on_token(piece)
    except models.ModelError as exc:
        raise AIError(str(exc)) from exc
    if should_stop():
        raise GenerationCancelled("stopped by the learner")
    return "".join(pieces).strip()


def _complete(engine: str, system: str, user: str, *, schema=None, max_tokens=4096, history=None, task: str = "text",
              on_token=None, should_stop=None):
    """One request to the chosen engine, through the generation hook pipeline (companion/hooks.py): the prompt's
    size is checked first; a schema reply is parsed, mended if it can be, and conformed to its schema. Returns
    parsed JSON when a schema is given, else text. With on_token, the reply streams to it as it is generated, and
    should_stop() can end it early (GenerationCancelled)."""
    from platform_core.hooks import HookContext

    from . import hooks as model_hooks

    history = history or []
    if engine != "ollama":
        raise AIError(f"engine {engine} cannot generate text")
    msgs = [{"role": "system", "content": system}, *history, {"role": "user", "content": user}]
    ctx = HookContext(f"generation.{task}", request={"messages": msgs, "schema": schema})

    def model(c):
        c.engine = "ollama"
        if on_token is not None:
            return _generate_stream(msgs, schema=schema, max_tokens=max_tokens, on_token=on_token,
                                    should_stop=should_stop or (lambda: False))
        return _generate(msgs, schema=schema, max_tokens=max_tokens)

    model_hooks.generation_pipeline(task).run(ctx, model)
    if schema is not None and isinstance(ctx.output, str):   # parse_json couldn't mend it
        try:
            return json.loads(ctx.output)
        except json.JSONDecodeError as exc:
            raise AIError(f"model returned invalid JSON: {exc}") from exc
    return ctx.output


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


# Bounds matter: under constrained decoding a small model can loop (re-emitting array items, or one
# endless string) until Ollama aborts with "token repeat limit reached". Every array and long string
# below has a ceiling the decoder enforces.
def _text(max_chars: int) -> dict:
    return {"type": "string", "maxLength": max_chars}


def _list(items: dict, most: int, least: int = 0) -> dict:
    return {"type": "array", "items": items, "minItems": least, "maxItems": most}
BLOOM = practice.BLOOM
RELATIONS = ["related to", "depends on", "part of", "example of", "prerequisite of", "contrasts with"]   # brief section 9


def outline_schema(chapter_ids: list[str]) -> dict:
    """The outline, with chapter ids constrained to the chapters found in the material."""
    n = len(chapter_ids)
    return _obj({
        "executive_summary": _text(600),
        "summary": _text(1200),
        "detailed_summary": _list(_obj({"concept": _text(80), "text": _text(700), "loc": _text(16)}), 6, 2),
        "topics": _list(_text(80), 8, 1),
        "chapters": _list(_obj({"id": {"type": "string", "enum": chapter_ids}, "title": _text(80),
                                "summary": _text(600), "points": _list(_text(300), 4, 1)}), n, n),
        "key_takeaways": _list(_text(300), 6, 1),
        "prerequisites": _list(_text(160), 5),
        "difficulty": {"type": "string", "enum": ["beginner", "intermediate", "advanced"]},
        "difficulty_reason": _text(300),
        "study_minutes": _INT,
    })


OUTLINE_SCHEMA = outline_schema(["c1"])   # the shape, for documentation and schema tests
CONCEPTS_SCHEMA = _obj({
    "concepts": _list(_obj({"term": _text(80), "definition": _text(300), "loc": _text(16), "importance": _INT}), 14, 1),
    "glossary": _list(_obj({"term": _text(80), "definition": _text(260), "loc": _text(16)}), 22),
    "relations": _list(_obj({"source": _text(80), "relation": {"type": "string", "enum": RELATIONS}, "target": _text(80)}), 24),
})
QUIZ_SCHEMA = _obj({"quiz": _list(_obj({
    "concept": _text(80), "qtype": {"type": "string", "enum": practice.QTYPES}, "bloom": {"type": "string", "enum": BLOOM},
    "difficulty": {"type": "string", "enum": practice.DIFFICULTY}, "question": _text(700), "options": _list(_text(240), 4),
    "answer": _text(500), "explanation": _text(500)}), 16, 1)})
CARDS_SCHEMA = _obj({"cards": _list(_obj({
    "concept": _text(80), "bloom": {"type": "string", "enum": practice.CARD_BLOOM}, "front": _text(300),
    "back": _text(500)}), 14, 1)})
PART_SCHEMA = _obj({"title": _STR, "summary": _STR, "points": _STRS,
                    "terms": {"type": "array", "items": _obj({"term": _STR, "definition": _STR, "loc": _STR})}})
EXPLANATION_SCHEMA = _obj({"score": _INT, "strengths": _STRS, "gaps": _STRS, "feedback": _STR, "model_answer": _STR})
REPORT_SCHEMA = _obj({"headline": _STR, "strengths": _STRS, "weak_areas": _STRS, "recommendations": _STRS})

GROUNDING = """Use only the material provided. Each line starts with a locator such as [12:30] (a video \
timestamp) or [p. 4] (a PDF page). Whenever you give a `loc`, copy the locator of the line the \
information comes from exactly as written, and end each point with exactly one locator (never a list of \
locators). If the material has no locators, use ""."""

OUTLINE_PROMPT = f"""You turn lecture material into study notes. {GROUNDING}
The material has already been divided into chapters where its topic changes; they are listed with \
their id and where each starts and ends. Return:
- executive_summary: 2-3 sentences: what the material covers and why it matters, for someone deciding \
whether to study it.
- summary: one overview paragraph of 4-6 sentences.
- detailed_summary: 3-6 entries, one per major concept, in order: concept is its name, text explains it \
in 2-4 sentences (what it is, how it works, why it matters), loc is the one locator where it is explained.
- topics: 3-8 short topic names in order.
- chapters: one entry per listed chapter, using its id: a short title (at most 8 words) naming what the \
chapter is about, a 2-3 sentence summary, and 2-4 key points each ending with a locator.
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
is one of: {", ".join(RELATIONS)}. "A prerequisite of B" means B can't be understood without A; "A depends on \
B" means A needs B to work; "A part of B" and "A example of B" read left to right."""

QUIZ_PROMPT = f"""You write quiz questions that test understanding of lecture material. {GROUNDING}
Write 14 questions of these types (qtype):
- 3 mcq: 4 options, one correct.
- 2 true_false: a statement to judge; options ["True", "False"]; answer "True" or "False". Make about half false.
- 2 fill_blank: a sentence from the material with the key term replaced by _____; options []; answer is the \
missing word or phrase exactly as the material writes it.
- 3 short_answer: options []; answer is a model answer of 1-3 sentences. One asks the student to explain \
something (bloom understand); one asks them to judge or choose between approaches and justify it, using the \
material (bloom evaluate); one asks them to design or propose something new that combines ideas from the \
material (bloom create).
- 2 scenario: describe a short realistic situation and ask which concept applies or what happens; 4 options.
- 1 conceptual: which statement best describes a concept, or why something is true; 4 options.
- 1 application: ask how to use a concept to solve a small problem; 4 options.
For questions with 4 options: each option is its own string in the options list, plain text without "A)" \
labels; wrong options are plausible; answer is the letter of the correct option (the first option is A).
bloom is the cognitive level tested (remember, understand, apply, analyze, evaluate or create); together the \
questions must use all six levels. difficulty \
is easy, medium, hard or expert; include some of each. concept is the concept tested. explanation says why the \
answer is right and ends with a locator."""

CARDS_PROMPT = f"""You write flashcards for spaced repetition from lecture material. {GROUNDING}
Write 12 cards at five cognitive levels (bloom): 3 remember (a term or fact), 3 understand (explain why or \
how), 2 apply (use a concept in a small example), 2 analyze (how two concepts relate or differ), 2 evaluate \
(judge when one approach is better than another). front is a question; back is a short answer of 1-3 \
sentences that ends with the locator it comes from. concept is the concept the card is about."""

PART_PROMPT = f"""You summarise one part of a longer lecture. {GROUNDING}
Return a short title, a 2-3 sentence summary, 3-6 key points each ending with a locator, and the \
technical terms explained in this part with definitions and locators."""


# ---------------------------------------------------------------- study pack

def _condense(engine: str, title: str, segments: list[dict], progress=lambda message: None) -> str:
    """Map step for long material: summarise ~2,500-word parts into notes, and the notes again while they're still
    long (a 10-hour course gives ~11,000 words of notes), so the final prompts stay small enough for a local model."""
    material, round_ = render_material(segments), 1
    while len(material.split()) > LONG_MATERIAL_WORDS:
        notes = _condense_once(engine, title, material.splitlines(), progress, round_)
        if len(notes.split()) >= len(material.split()) * 0.9:   # not shrinking: stop rather than loop
            return notes
        material, round_ = notes, round_ + 1
    return material


def _condense_once(engine: str, title: str, lines: list[str], progress, round_: int) -> str:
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
        progress(f"Summarising {'the summaries, ' if round_ > 1 else ''}part {n} of {len(parts)}")
        p = _complete(engine, PART_PROMPT, f"Lecture: {title} (part {n} of {len(parts)})\n\n<material>\n{part}\n</material>",
                      schema=PART_SCHEMA, max_tokens=2048, task="condense")
        first_loc = part.split("]", 1)[0] + "]" if part.startswith("[") else ""
        notes.append(f"{first_loc} PART {n}: {p['title']}. {p['summary']}")
        notes += [pt for pt in p["points"]]
        notes += [f"{t['loc']} {t['term']}: {t['definition']}".strip() for t in p["terms"]]
    return "\n".join(notes)


def _is_echo(text: str) -> bool:
    """True when the "content" is really the prompt's own wording (a small-model failure mode)."""
    body = re.sub(r"\[[^\]]*\]", "", text).strip(" .").lower()
    prompts = (OUTLINE_PROMPT + CONCEPTS_PROMPT + QUIZ_PROMPT + CARDS_PROMPT).lower()
    return len(body) >= 8 and body in prompts or body in {"chapter title", "title", "summary", "point", "key point"}


def _repair(title: str, segments: list[dict], outline: dict, concepts: dict, quiz: list[dict], cards: list[dict],
            skeleton: list[dict], structure: dict) -> tuple[dict, list[dict], list[dict], dict]:
    """Make model output safe to use: real locators, consistent terms, the material's own chapters,
    valid questions of every type, valid flashcards.

    Returns (analysis, quiz, cards, repairs) where repairs counts what had to be corrected.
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
        """Points end with a locator; replace an invented one with the passage it came from. A locator the
        model put at the start ("[2:15] Loss functions…") moves to the end."""
        text = _LOC_LIST.sub("", text)
        # "… true labels [2:20]." and "… labels [2:20]. ”": the locator already ends the point.
        text = re.sub(r"(\[[^\]]+\])\s*[.。”\"'’\s\ufffd]+$", r"\1", text.strip())
        lead = re.match(r"^\s*(\[[^\]]+\])\s*", text)
        if lead and not re.search(r"\[[^\]]+\]\s*$", text):
            text = f"{text[lead.end():]} {lead.group(1)}"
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
    fallback = offline.study_pack(title, segments, structure)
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

    # Chapters: the material's own, titled and summarised by the model where it did so soundly.
    written = {c["id"]: c for c in outline.get("chapters", []) if c.get("id")}
    offline_chapters = {s["id"]: s for s in fallback["analysis"]["sections"]}
    sections, missing = [], 0
    for ch in skeleton:
        w = written.get(ch["id"])
        base = offline_chapters.get(ch["id"], {})
        if w and real(w.get("title", "")):
            points = [fix_point(p) for p in w.get("points", []) if real(p)]
            sections.append({**_span(ch), "title": w["title"].strip(),
                             "summary": w["summary"].strip() if real(w.get("summary", "")) else base.get("summary", ""),
                             "points": points or base.get("points", [])})
        else:
            missing += 1
            sections.append({**_span(ch), "title": base.get("title", ch["title"]), "summary": base.get("summary", ""),
                             "points": base.get("points", [])})
    if missing:
        repairs["topped_up"].append(f"chapters: {missing} of {len(skeleton)}")

    summary = outline.get("summary", "").strip()
    if not real(summary) or len(summary.split()) < 25:
        repairs["topped_up"].append("summary")
        summary = fallback["analysis"]["summary"]
    executive = outline.get("executive_summary", "").strip()
    if not real(executive) or len(executive.split()) < 10:
        repairs["topped_up"].append("executive_summary")
        executive = fallback["analysis"]["executive_summary"]
    detailed = [{"concept": d["concept"].strip(),
                 "text": fix_point(f"{_LOC_LIST.sub('', d['text']).strip()} {d.get('loc', '')}".strip())}
                for d in outline.get("detailed_summary", [])
                if real(d.get("text", "")) and len(d["text"].split()) >= 12 and d.get("concept", "").strip()]
    if len(detailed) < 2:
        repairs["topped_up"].append("detailed_summary")
        detailed = fallback["analysis"]["detailed_summary"]
    points = [fix_point(t) for t in outline.get("key_takeaways", []) if real(t) and len(t.split()) >= 4]
    if not points:
        repairs["topped_up"].append("key_points")
        points = fallback["analysis"]["key_takeaways"]

    analysis = {
        "executive_summary": executive, "summary": summary, "detailed_summary": detailed,
        "topics": [t for t in outline.get("topics", []) if real(t)] or [s["title"] for s in sections],
        "concepts": clean, "sections": sections,
        "key_takeaways": points,
        "prerequisites": [p for p in outline.get("prerequisites", []) if real(p)],
        "difficulty": outline.get("difficulty") or fallback["analysis"]["difficulty"],
        "difficulty_reason": outline.get("difficulty_reason") or fallback["analysis"]["difficulty_reason"],
        "study_minutes": max(5, min(600, int(outline.get("study_minutes") or fallback["analysis"]["study_minutes"]))),
        "glossary": sorted(glossary.values(), key=lambda g: g["term"].lower()),
        "relations": relations,
    }

    material = " ".join(s["text"] for s in segments)
    valid = practice.repair_questions(quiz, material, fix_point, repairs)
    if len(valid) < 4:
        repairs["topped_up"].append("quiz")
        valid += [q for q in fallback["quiz"] if q["bloom"] != "analyze"][: 8 - len(valid)]
    valid = practice.top_up(valid, fallback["quiz"], "qtype", practice.QTYPES, repairs, "question types")
    valid = practice.top_up(valid, fallback["quiz"], "bloom", practice.BLOOM, repairs, "Bloom levels")
    good_cards = practice.repair_cards(cards, fix_point, repairs)
    if len(good_cards) < 4:
        repairs["topped_up"].append("flashcards")
        good_cards = fallback["flashcards"]
    else:
        good_cards = practice.top_up(good_cards, fallback["flashcards"], "bloom", practice.CARD_BLOOM, repairs, "card levels")
    return analysis, valid, good_cards, repairs


_LOC_LIST = re.compile(r"\s*\[[^\]]*,[^\]]*\]")   # "[0:00, 0:22]": a list where one locator belongs


def _span(ch: dict) -> dict:
    return {k: ch.get(k) for k in ("id", "loc", "end_loc", "start", "end", "page_start", "page_end")}


def _chapter_list(skeleton: list[dict]) -> str:
    lines = []
    for ch in skeleton:
        span = f"{ch['loc']} to {ch['end_loc']}" if ch["end_loc"] and ch["end_loc"] != ch["loc"] else ch["loc"]
        hint = f" (keywords: {', '.join(ch['keywords'][:5])})" if ch.get("keywords") else ""
        lines.append(f"- {ch['id']}: {span}{hint}")
    return "Chapters (use these ids, in this order):\n" + "\n".join(lines)


def study_pack(title: str, segments: list[dict], structure: dict | None = None, progress=lambda message: None):
    started = time.time()
    if not (structure or {}).get("sections"):
        from . import chunking
        structure = chunking.analyse(segments, "")[1]
    skeleton = chaptering.skeleton(structure, segments)

    def model(engine):
        words = sum(len(s["text"].split()) for s in segments)
        material = _condense(engine, title, segments, progress) if words > LONG_MATERIAL_WORDS else render_material(segments)
        user = f"Title: {title}\n\n<material>\n{material}\n</material>"
        failed = {}

        def call(name, system, prompt, schema, max_tokens, task):
            """One part of the kit. A failed part is filled in by the offline engine; the others are kept."""
            try:
                return _complete(engine, system, prompt, schema=schema, max_tokens=max_tokens, task=task)
            except AIError as exc:
                failed[name] = str(exc)[:200]
                log.warning("study_pack %s: the model failed, that part comes from the offline engine: %s", name, exc)
                return {}

        outline = call("outline", OUTLINE_PROMPT, f"{_chapter_list(skeleton)}\n\n{user}",
                       outline_schema([c["id"] for c in skeleton]), 4096, "outline")
        concepts = call("concepts", CONCEPTS_PROMPT, user, CONCEPTS_SCHEMA, 6144, "concepts")
        if not outline and not concepts:
            raise AIError(f"the model produced nothing usable: {failed}")
        terms = ", ".join(c["term"] for c in concepts.get("concepts", []))
        quiz = call("quiz", QUIZ_PROMPT, f"Concepts to test: {terms}\n\n{user}", QUIZ_SCHEMA, 6144, "quiz").get("quiz", [])
        cards = call("cards", CARDS_PROMPT, f"Concepts: {terms}\n\n{user}", CARDS_SCHEMA, 4096, "cards").get("cards", [])
        analysis, quiz, cards, repairs = _repair(title, segments, outline, concepts, quiz, cards, skeleton, structure)
        if failed:
            repairs["model_failures"] = failed
        label = f"local AI ({models.llm().name})"
        pack = offline.finish_pack(title, analysis, quiz, label, cards=cards, segments=segments, skeleton=skeleton)
        pack["repairs"] = repairs
        return pack

    pack, engine = _with_fallback("study_pack", model, lambda: offline.study_pack(title, segments, structure))
    input_hash = hashlib.sha256(json.dumps(segments, sort_keys=True).encode()).hexdigest()
    pack["provenance"] = provenance(engine, input_sha256=input_hash, seconds=round(time.time() - started, 1),
                                    words=sum(len(s["text"].split()) for s in segments),
                                    chapters_from=structure.get("segmentation"),
                                    repairs=pack.pop("repairs", None))
    return pack, engine


# ---------------------------------------------------------------- chat, grading, report

CHAT_PROMPT = """You are a patient tutor helping a student understand their study material. Answer only \
from the numbered sources below, which were retrieved from the material for this question. After each \
claim, cite its source as [S1], [S2] (one number per bracket). If the sources don't cover the question, \
say plainly that the material doesn't cover it; you may then add a brief general answer, clearly \
labelled as going beyond the material, with no citation. Keep answers short, use an example when it \
helps, and ask a follow-up question to check understanding when useful."""

NOT_COVERED = ("The material doesn't seem to cover that: nothing in it is close to your question. Try asking "
               "with words the lecture uses, or about one of its key concepts.")
RAG_K = 6


Retriever = Callable[..., list[dict]]  # (question, k, lexical_query=None) -> hits with text, loc and chunk metadata


def _keyword_retrieve(question: str, sources: list[dict], k: int, lexical_query: str | None = None) -> list[dict]:
    """BM25 over the sources' chunks: the fallback when no semantic retriever is available."""
    from . import chunking, retrieval

    chunks = [{"title": s["title"], "lesson_id": s.get("lesson_id"), **chunking.public(c)}
              for s in sources for c in chunking.analyse(s["segments"], "", s.get("lesson_id"))[0]]
    return retrieval.rank(lexical_query or question, chunks, [None] * len(chunks), None, k=k, mode="bm25")[0]


SOCRATIC_PROMPT = """You are a Socratic tutor. The student wants to work the answer out, not be told it. Use only \
the numbered sources below, retrieved from their material. Don't state the full answer, and don't list the \
facts that make it up. Reply in at most three sentences: one naming the idea the question rests on, citing its \
source as [S1]; at most one small hint from the sources if they seem stuck; then ONE guiding question that moves \
them a step closer. Reveal the answer only if they ask for it outright or have already tried twice. If the \
sources don't cover the question, say so plainly."""

CHAT_QUIZ_PROMPT = """You write practice questions from the numbered sources below, which were retrieved from the \
student's material. Write 3 multiple-choice questions (qtype mcq) that test understanding, not trivia: \
4 options each, plain text without "A)" labels, wrong options plausible, answer is the letter of the correct \
option. bloom is the level tested; use at least two different levels. The explanation says why the answer is \
right and ends with the source it comes from, as [S1]. Use only what the sources say."""

CHAT_QUIZ_SCHEMA = _obj({"quiz": _list(_obj({
    "concept": _text(80), "qtype": {"type": "string", "enum": ["mcq"]}, "bloom": {"type": "string", "enum": BLOOM},
    "difficulty": {"type": "string", "enum": practice.DIFFICULTY}, "question": _text(400),
    "options": _list(_text(160), 4, 4), "answer": _text(4), "explanation": _text(400)}), 3, 1)})


def _chat_model(ctx) -> str | dict:
    """The model stage of the chat pipeline: the prompt for the intent, the local model, the offline fallback,
    and tool calls when the model supports them."""
    from . import hooks as model_hooks

    question, intent = ctx.request["question"], ctx.state.get("intent", "explain")
    numbered, covered, context = ctx.state["numbered"], ctx.state["covered"], ctx.state["context"]
    if not covered and engine_name() == "offline":
        ctx.engine = "offline"
        return NOT_COVERED
    sources_block = f"<sources>\n{context}\n</sources>" if numbered else "<sources>\n(no passages were found)\n</sources>"
    focus = ctx.state.get("focus") or []
    focus_line = f"\nThe student is weakest on: {', '.join(focus)}. Prefer these where the sources allow." if focus else ""
    prior = [{"role": m["role"], "content": m["content"]} for m in (ctx.request.get("history") or [])[-10:]]

    if intent == "quiz":
        def quiz_model(engine):
            return _complete(engine, f"{CHAT_QUIZ_PROMPT}{focus_line}\n\n{sources_block}", question,
                             schema=CHAT_QUIZ_SCHEMA, max_tokens=1800, task="chat_quiz")

        def quiz_fallback():
            if not covered:
                return NOT_COVERED
            return (offline.answer_from(question, numbered, ctx.request["sources"]) + "\n\n(The local model isn't "
                    "running, so I can't write new questions now; the Quiz tab has this lesson's questions.)")

        result, ctx.engine = _with_fallback("chat.quiz", quiz_model, quiz_fallback)
        return result

    system = f"{SOCRATIC_PROMPT if intent == 'socratic' else CHAT_PROMPT}{focus_line}\n\n{sources_block}"

    cancel = ctx.request.get("cancel")
    streaming = dict(on_token=lambda piece: ctx.emit("token", text=piece),
                     should_stop=cancel.is_set if cancel is not None else None) if ctx.request.get("stream") else {}

    def model(engine):
        llm = models.llm()
        # Opt-in: on this CPU a tool-calling model (qwen3:4b) took ~8 minutes an answer and called no tool, and the
        # retrieval and mastery hooks already give the model what the tools would.
        if config.flag("COMPANION_TOOL_CALLING") and llm.supports_tools():
            return _tool_loop(ctx, llm, [{"role": "system", "content": system}, *prior,
                                         {"role": "user", "content": question}], model_hooks.TOOLS)
        return _complete(engine, system, question, history=prior, max_tokens=1500, task="chat", **streaming)

    def fallback():
        reply = offline.answer_from(question, numbered, ctx.request["sources"]) if covered else NOT_COVERED
        if intent == "socratic" and covered:
            reply += "\n\nWhat do you think the key idea here is? Try putting it in your own words."
        return reply

    reply, ctx.engine = _with_fallback("chat", model, fallback)
    if streaming and ctx.engine == "offline":   # the offline engine answers at once: one piece
        ctx.emit("token", text=reply)
    return reply


def _tool_loop(ctx, llm, messages: list[dict], registry, rounds: int = 3) -> str:
    """Let a tool-calling model ask for allow-listed tools (at most `rounds` times) before it answers."""
    from platform_core.hooks import ToolNotAllowed

    for _ in range(rounds):
        try:
            turn = llm.chat_tools(messages, registry.schemas())
        except models.ModelError as exc:
            raise AIError(str(exc)) from exc
        if not turn["tool_calls"]:
            if not turn["content"]:
                raise AIError("the local model returned no text")
            return turn["content"]
        messages.append({"role": "assistant", "content": turn["content"],
                         "tool_calls": [{"function": {"name": c["name"], "arguments": c["arguments"]}}
                                        for c in turn["tool_calls"]]})
        for call in turn["tool_calls"]:
            try:
                result = registry.call(ctx, call["name"], call["arguments"] or {})
            except ToolNotAllowed as exc:
                result = {"error": str(exc)}
            messages.append({"role": "tool", "tool_name": call["name"], "content": json.dumps(result)[:4000]})
    raise AIError("the model kept asking for tools without answering")


def answer_question(question: str, sources: list[dict], history: list[dict], retrieve: Retriever | None = None,
                    k: int = RAG_K, with_text: bool = False, graph: dict | None = None,
                    graph_expand: bool | None = None, mode: str | None = None, mastery: dict | None = None,
                    listeners: list | None = None, reranker=..., stream: bool = False, cancel=None) -> dict:
    """The RAG pipeline, as the lesson_chat hook pipeline (companion/hooks.py): sanitise → guard → route the
    intent → transform the query → retrieve → (mastery) → generate → repair a quiz → resolve and verify
    citations → check unsupported specifics.

    Returns {"reply", "sources" (the passages the answer cites), "retrieved" (all passages given to the
    model), "engine", "covered", "invalid_citations", "seconds": {"retrieval", "generation"}, "intent",
    "hooks" (the trace), "flags", "unsupported", "proposed_actions", "citations_removed", "metrics" (per-answer RAG
    numbers), "rerank" (what re-ranking did)}."""
    from platform_core.hooks import HookContext

    from . import hooks as model_hooks

    t0 = time.time()
    request = {"question": question, "sources": sources, "history": history, "retrieve": retrieve, "k": k,
               "graph": graph, "graph_expand": graph_expand, "mode": mode, "mastery": mastery,
               "stream": stream, "cancel": cancel}
    if reranker is not ...:            # the evaluation chooses (None = off); otherwise COMPANION_RERANKER decides
        request["reranker"] = reranker
    ctx = HookContext("lesson_chat", request=request, listeners=list(listeners or []))
    marks: dict[str, float] = {}
    ctx.listeners.append(lambda event, data: marks.setdefault(event, time.time()))
    model_hooks.chat_pipeline().run(ctx, _chat_model)
    numbered = ctx.state.get("numbered", [])
    retrieved = [{key: v for key, v in s.items() if key != "text" or with_text} for s in numbered]
    t1 = marks.get("status", time.time())
    expanded, query = ctx.state.get("lexical_query") or "", ctx.state.get("retrieval_query", "")
    return {"reply": ctx.output if isinstance(ctx.output, str) else str(ctx.output or ""),
            "sources": ctx.state.get("used", []), "retrieved": retrieved, "engine": ctx.engine or "rules",
            "covered": ctx.state.get("covered", False), "invalid_citations": ctx.state.get("invalid_citations", 0),
            "citations_removed": ctx.state.get("invalid_citations", 0) + ctx.state.get("locators_removed", 0),
            "graph_terms": expanded[len(query):].split() if expanded else [],
            "concepts": ctx.state.get("concepts", []), "related": ctx.state.get("related", []),
            "intent": ctx.state.get("intent", "explain"), "hooks": ctx.trace, "flags": ctx.flags,
            "unsupported": ctx.state.get("unsupported", []), "proposed_actions": ctx.state.get("proposed_actions", []),
            "metrics": ctx.state.get("rag_metrics", {}), "rerank": ctx.state.get("rerank", {}),
            "seconds": {"retrieval": round(t1 - t0, 3), "generation": round(time.time() - t1, 3)}}


def chat(question: str, sources: list[dict], history: list[dict], retrieve: Retriever | None = None):
    """(reply, engine): answer_question without the details, for callers that only show the text."""
    result = answer_question(question, sources, history, retrieve)
    return result["reply"], result["engine"]


def evaluate_explanation(term: str, definition: str, context: str, text: str):
    def model(engine):
        prompt = (f"Concept: {term}\nReference definition: {definition}\nSurrounding material:\n{context}\n\n"
                  f"Student's explanation, in their own words:\n{text}\n\n"
                  "Grade this explanation from 0 to 100 for accuracy, completeness and clarity. strengths and "
                  "gaps are short phrases. feedback is 2-3 encouraging, specific sentences. model_answer is a "
                  "simple explanation a beginner would understand.")
        return _complete(engine, "You are a fair, encouraging tutor grading a student's explanation.", prompt,
                         schema=EXPLANATION_SCHEMA, max_tokens=1024, task="explain_back")

    return _with_fallback("evaluate", model, lambda: offline.evaluate_explanation(term, definition, context, text))


def learning_report(stats: dict):
    def model(engine):
        prompt = ("Here is a student's learning data as JSON. Mastery is 0-100 per concept.\n\n"
                  f"{json.dumps(stats, indent=1)}\n\nWrite a short learning report: a one-sentence headline, "
                  "strengths, weak areas, and 3-5 concrete recommendations for their next study session.")
        return _complete(engine, "You are a learning coach who gives specific, actionable advice.", prompt,
                         schema=REPORT_SCHEMA, max_tokens=1024, task="report")

    return _with_fallback("report", model, lambda: offline.learning_report(stats))


def grade_answer(question: str, model_answer: str, response: str):
    """A typed short answer, graded 0-100 against the model answer (correct at 60 or more)."""
    def model(engine):
        prompt = (f"Question: {question}\nModel answer: {model_answer}\n\nStudent's answer:\n{response}\n\n"
                  "Grade the student's answer from 0 to 100 for how much of the model answer's meaning it gets "
                  "right; wording doesn't matter, wrong statements cost points. strengths and gaps are short "
                  "phrases. feedback is 1-2 specific sentences. model_answer repeats the model answer.")
        return _complete(engine, "You are a fair tutor marking a short answer.", prompt, schema=EXPLANATION_SCHEMA,
                         max_tokens=600, task="grade")

    return _with_fallback("grade", model, lambda: offline.evaluate_explanation("", model_answer, "", response))
