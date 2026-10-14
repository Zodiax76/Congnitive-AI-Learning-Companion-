"""The Companion's hooks and pipelines, on the Hook API in platform_core/hooks.py.

Two pipelines wrap every model call:

    lesson_chat    pre:   sanitise_prompt, input_guardrails (critical), route_intent, transform_query
                   tools: retrieve_passages, mastery_lookup, propose_review
                   post:  repair_quiz_schema, render_quiz, resolve_citations, verify_locators, check_hallucination
    generation     pre:   check_prompt_size
    (study kit,    post:  parse_json, check_schema
     grading ...)

Most hooks are existing logic given one place and a name: citation resolution (rag.resolve), the general-answer
rule (rag.strip_general_citations), locator checks (formerly the chat service's ground_citations), concept
expansion (graph.expand_query), quiz repair (practice.repair_questions with bloom.reconcile) and the
unsupported-specifics check from the evaluation (textmetrics.novel_specifics). New: prompt sanitising, the
guardrails, intent routing (explain, Socratic, quiz, review request, small talk), follow-up rewriting, the
learner's mastery as context, the schema check, and the tool registry.
"""
from __future__ import annotations

import json
import re

from platform_core import config
from platform_core.hooks import HookContext, ModelHookPipeline, Tool, ToolRegistry, hook

from . import practice

# ================================================================ pre-execution

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# Markers that open or close our own prompt structure, or a model's chat template. A learner's text containing
# them could close the <sources> block or fake a system turn.
_MARKERS = re.compile(r"</?sources>|<\|im_(?:start|end)\|>|<\|(?:system|user|assistant|endoftext)\|>|"
                      r"<(?:start|end)_of_turn>|\[/?INST\]|<</?SYS>>", re.I)
MAX_QUESTION = 4000


@hook()
def sanitise_prompt(ctx: HookContext):
    q = ctx.request.get("question", "")
    cleaned = _MARKERS.sub(" ", _CONTROL.sub("", q))
    cleaned = re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]{2,}", " ", cleaned)).strip()[:MAX_QUESTION]
    ctx.request["question"] = cleaned
    if cleaned != q.strip():
        return f"cleaned the question ({len(q)} → {len(cleaned)} characters)"


_INJECTION = re.compile(
    r"\b(?:ignore|disregard|forget|override)\b[^.?!]{0,40}\b(?:previous|prior|above|earlier|system|your)\b[^.?!]{0,20}"
    r"\b(?:instructions?|prompts?|rules)\b|\breveal\b[^.?!]{0,20}\b(?:system prompt|your prompt|your instructions)\b|"
    r"\bjailbreak\b|\bdeveloper mode\b|\bpretend (?:you are|to be) (?:not|no longer)\b", re.I)
REFUSAL = ("I can only help with this lesson's material. Ask me about something it covers, and I'll answer "
           "from the lecture with its timestamps or pages.")


@hook(critical=True)
def input_guardrails(ctx: HookContext):
    q = ctx.request.get("question", "")
    if not q:
        ctx.finish("Ask me something about the lesson.", "empty question")
        return "empty question"
    if _INJECTION.search(q):
        ctx.flag("a request to ignore or reveal the instructions was refused")
        ctx.state["intent"] = "refused"
        ctx.finish(REFUSAL, "prompt injection")
        return "refused: asked to ignore or reveal the instructions"


INTENTS = ("explain", "socratic", "quiz", "review", "smalltalk")
_QUIZ = re.compile(r"\b(?:quiz me|test me|test my (?:knowledge|understanding)|ask me (?:some |a few |\d+ )?questions|"
                   r"practi[cs]e questions|(?:give|make|write) (?:me )?(?:a |some |\d+ )?(?:quick )?(?:quiz|questions|mcqs?))\b", re.I)
_SOCRATIC = re.compile(r"\b(?:help me (?:understand|think|figure|work)|don'?t (?:just )?(?:tell|give) me|guide me|"
                       r"socratic|walk me through|step by step|(?:give me )?a hint|i(?:'m| am) (?:confused|stuck|lost))\b", re.I)
_REVIEW = re.compile(r"\b(?:remind me to (?:review|revise|study)|add [^.?!]{1,60} to (?:my )?(?:review|revision|flashcards)|"
                     r"schedule (?:a )?review|(?:review|revise) [^.?!]{1,60} (?:later|tomorrow))\b", re.I)
_SMALLTALK = re.compile(r"^(?:hi|hello|hey|hiya|thanks|thank you|thx|cheers|ok|okay|cool|great|nice|bye|"
                        r"good (?:morning|afternoon|evening))[\s!.,🙂😊👍]*$", re.I)
SMALLTALK_REPLY = "Hello! Ask me anything about this lesson, ask me to quiz you, or say \"help me understand …\" " \
                  "and I'll guide you with questions instead of just telling you."
THANKS_REPLY = "You're welcome! Ask me another question, or say \"quiz me\" to test yourself."
_THANKS = re.compile(r"^(?:thanks|thank you|thx|cheers|ok|okay|cool|great|nice)\b", re.I)


@hook()
def route_intent(ctx: HookContext):
    """Rules decide the intent; a mode the learner chose in the interface wins."""
    q, mode = ctx.request.get("question", ""), ctx.request.get("mode")
    if mode in INTENTS:
        intent, why = mode, "chosen by the learner"
    elif _SMALLTALK.match(q):
        intent, why = "smalltalk", "a greeting or thanks"
    elif _REVIEW.search(q):
        intent, why = "review", "asked to schedule a review"
    elif _QUIZ.search(q):
        intent, why = "quiz", "asked for questions"
    elif _SOCRATIC.search(q):
        intent, why = "socratic", "asked to be guided"
    else:
        intent, why = "explain", "default"
    ctx.state["intent"] = intent
    if intent == "smalltalk":
        ctx.finish(THANKS_REPLY if _THANKS.match(q) else SMALLTALK_REPLY, "small talk")
    return f"{intent} ({why})"


_FOLLOW_UP = re.compile(r"\b(?:it|its|that|this|these|those|they|them|he|she|the same|why|how so|example|more)\b", re.I)


@hook()
def transform_query(ctx: HookContext):
    """What retrieval searches for. A short follow-up ("why is that?") also carries the previous question,
    and, when graph retrieval is on, the keyword side adds the question's concepts' neighbours."""
    q = ctx.request.get("question", "")
    query, notes = q, []
    history = ctx.request.get("history") or []
    previous = next((m["content"] for m in reversed(history) if m.get("role") == "user"), "")
    if previous and len(q.split()) <= 8 and _FOLLOW_UP.search(q):
        query = f"{previous} {q}"
        notes.append("follow-up: added the previous question")
    graph, lexical, named, related = ctx.request.get("graph") or {}, None, [], []
    if graph.get("nodes"):
        from . import graph as kg
        expanded, named = kg.expand_query(query, graph)
        related = list(dict.fromkeys(t for n in named for t in kg.neighbours(graph, n, limit=4) if t not in named))[:6]
        expand = ctx.request.get("graph_expand")
        if expand is None:
            expand = config.flag("COMPANION_GRAPH_RETRIEVAL")
        if expand and expanded != query:
            lexical = expanded
            notes.append(f"graph terms: {expanded[len(query):].strip()}")
    ctx.state.update(retrieval_query=query, lexical_query=lexical, concepts=named, related=related,
                     follow_up=query != q)
    return "; ".join(notes) or None


REWRITE_PROMPT = ("Rewrite the student's follow-up question as one standalone search query about the lecture, using "
                  "the earlier question for what words like 'it' or 'that' refer to. Reply with the query only.")


@hook()
def rewrite_query(ctx: HookContext):
    """Opt-in (COMPANION_QUERY_REWRITE=1): the local model turns a follow-up into a standalone query, which reads
    better than the rule's "previous question + follow-up". Off by default: on this CPU it adds a model call
    (about a minute) to every follow-up, and the rule covers the common case."""
    from . import ai

    if not (ctx.state.get("follow_up") and config.flag("COMPANION_QUERY_REWRITE") and ai.engine_name() == "ollama"):
        return None
    history = ctx.request.get("history") or []
    previous = next((m["content"] for m in reversed(history) if m.get("role") == "user"), "")
    try:
        text = ai._complete("ollama", REWRITE_PROMPT, f"Earlier question: {previous}\nFollow-up: {ctx.request['question']}",
                            max_tokens=60, task="rewrite")
    except Exception as exc:          # the rule's query stands
        return f"kept the rule's query ({type(exc).__name__})"
    rewritten = " ".join(str(text).split())[:300].strip("\"' ")
    if rewritten:
        ctx.state["retrieval_query"] = rewritten
        return f"rewritten: {rewritten}"
    return None


# ================================================================ tools

def _reranker(ctx: HookContext):
    if "reranker" in ctx.request:          # the caller chose (the evaluation, tests)
        return ctx.request["reranker"]
    from platform_core import models
    return models.reranker()


@hook()
def retrieve_passages(ctx: HookContext):
    """Hybrid retrieval; with a re-ranker on, a wider net (retrieval.CANDIDATES) for it to choose from."""
    from . import ai, retrieval

    retrieve, k = ctx.request.get("retrieve"), ctx.request.get("k", ai.RAG_K)
    n = max(k, retrieval.CANDIDATES) if _reranker(ctx) else k
    query, lexical = ctx.state["retrieval_query"], ctx.state.get("lexical_query")
    hits = retrieve(query, n, lexical) if retrieve else ai._keyword_retrieve(query, ctx.request["sources"], n, lexical)
    ctx.state.update(candidates=hits, hits=hits[:k])
    return f"{len(hits)} candidates"


@hook()
def rerank_passages(ctx: HookContext):
    """A cross-encoder reads the question with each candidate and keeps the best k (retrieval.rerank); if the
    model can't run, retrieval's order stands."""
    from platform_core.models import ModelError

    from . import ai, retrieval

    reranker, k = _reranker(ctx), ctx.request.get("k", ai.RAG_K)
    if reranker is None:
        return "off"
    try:
        kept, info = retrieval.rerank(ctx.state["retrieval_query"], ctx.state["candidates"], k, reranker)
    except ModelError as exc:
        ctx.state["rerank"] = {"error": str(exc)[:200]}
        return f"skipped: {exc}"
    ctx.state.update(hits=kept, rerank=info)
    return f"{info['reranker']}: kept {info['kept']} of {info['candidates']}, {info['promoted']} from beyond the top {k}"


@hook()
def build_context(ctx: HookContext):
    """The kept passages numbered [S1]… in reading order (rag.build_context). Whether the material covers the
    question is judged on every candidate, so a re-ranker dropping the closest passage can't turn a covered
    question into "not covered"."""
    from . import rag

    hits = ctx.state.get("hits", [])
    context, numbered = rag.build_context(hits)
    covered = rag.covered(ctx.state.get("candidates", hits))
    ctx.state.update(context=context, numbered=numbered, covered=covered)
    ctx.emit("sources", sources=[{key: v for key, v in s.items() if key != "text"} for s in numbered])
    return f"{len(numbered)} passages" + ("" if covered else ", none close to the question")


@hook()
def mastery_lookup(ctx: HookContext):
    """For guided and quiz answers: the learner's weakest concepts that this material covers become the focus."""
    mastery = ctx.request.get("mastery") or {}
    if ctx.state.get("intent") not in ("socratic", "quiz") or not mastery:
        return None
    text = " ".join(s["text"].lower() for s in ctx.state.get("numbered", []))

    def mentioned(term: str) -> bool:      # whole words: "hype" is not in "hyperparameter"
        return re.search(rf"(?<!\w){re.escape(term.lower())}(?!\w)", text) is not None

    weak = sorted(((m["mastery"] if m.get("mastery") is not None else -1, m["term"]) for m in mastery.values()
                   if m.get("term") and mentioned(m["term"]) and (m.get("mastery") is None or m["mastery"] < 70)))
    ctx.state["focus"] = [term for _, term in weak[:3]]
    return f"focus on {', '.join(ctx.state['focus'])}" if ctx.state["focus"] else "no weak concepts here"


def _concept_in(text: str, concepts: list[str]) -> str | None:
    low = text.lower()
    return next((c for c in sorted(concepts, key=len, reverse=True) if c.lower() in low), None)


@hook()
def propose_review(ctx: HookContext):
    """"Remind me to review overfitting" becomes a proposal the learner confirms; the pipeline never changes the
    schedule itself."""
    if ctx.state.get("intent") != "review":
        return None
    terms = [m["term"] for m in (ctx.request.get("mastery") or {}).values() if m.get("term")]
    concept = _concept_in(ctx.request["question"], terms) or (ctx.state.get("concepts") or [None])[0]
    if not concept:
        ctx.finish("Which concept should I add to your reviews? Name one from the lesson's key concepts.", "review: no concept")
        return "no concept named"
    ctx.state.setdefault("proposed_actions", []).append({"tool": "schedule_review", "args": {"concept": concept}})
    ctx.finish(f"I can put **{concept}** back into today's flashcard reviews. Confirm below and its cards will be due now.",
               "review proposed")
    return f"proposed schedule_review({concept})"


def _search_tool(ctx: HookContext, args: dict):
    from . import ai, rag
    query = str(args.get("query", ""))[:300]
    retrieve = ctx.request.get("retrieve")
    hits = retrieve(query, 4, None) if retrieve else ai._keyword_retrieve(query, ctx.request["sources"], 4)
    start = len(ctx.state.get("numbered", []))
    extra = rag.build_context(hits)[1]
    for i, s in enumerate(extra, start=start + 1):     # continue the numbering so [Sn] stays unambiguous
        s["n"] = i
    ctx.state["numbered"] = ctx.state.get("numbered", []) + extra
    return [{"source": f"S{s['n']}", "where": s["span"], "text": s["text"][:800]} for s in extra]


def _mastery_tool(ctx: HookContext, args: dict):
    return [{"concept": m["term"], "mastery": m.get("mastery")} for m in (ctx.request.get("mastery") or {}).values()][:20]


TOOLS = ToolRegistry(
    Tool("search_material", "Search the lesson for passages about a topic, to cite them.",
         {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}, _search_tool),
    Tool("learner_mastery", "The learner's mastery (0-100) of this lesson's concepts.",
         {"type": "object", "properties": {}}, _mastery_tool),
    Tool("schedule_review", "Put a concept's flashcards back into today's reviews (the learner confirms).",
         {"type": "object", "properties": {"concept": {"type": "string"}}, "required": ["concept"]}, lambda ctx, a: None,
         writes=True),
)


# ================================================================ post-execution

_THINK = re.compile(r"<think>.*?(?:</think>|$)\s*", re.S | re.I)


@hook()
def strip_reasoning(ctx: HookContext):
    """A reasoning model may return its thinking inline as <think>…</think>; the learner gets only the answer."""
    if not isinstance(ctx.output, str) or "<think>" not in ctx.output.lower():
        return None
    before = len(ctx.output)
    ctx.output = _THINK.sub("", ctx.output).strip()
    return f"removed {before - len(ctx.output)} characters of reasoning"


@hook()
def repair_quiz_schema(ctx: HookContext):
    """Model-written questions validated type by type (practice.repair_questions, with Bloom levels reconciled);
    what can't be made sound is dropped."""
    out = ctx.output
    if not (isinstance(out, dict) and isinstance(out.get("quiz"), list)) or ctx.state.get("intent") not in (None, "quiz"):
        return None
    repairs = {"questions_dropped": 0, "answers_corrected": 0}
    material = ctx.state.get("context") or ctx.request.get("material", "")
    raw = out["quiz"]
    out["quiz"] = practice.repair_questions(raw, material, lambda text: text, repairs)
    ctx.state["quiz_repairs"] = repairs
    return f"{len(out['quiz'])}/{len(raw)} questions kept" + "".join(
        f", {k.replace('_', ' ')} {v}" for k, v in repairs.items() if v)


@hook()
def render_quiz(ctx: HookContext):
    """A chat quiz becomes a message: the questions, then the answers with their sources."""
    if ctx.state.get("intent") != "quiz" or not isinstance(ctx.output, dict):
        return None
    quiz = ctx.output.get("quiz") or []
    if not quiz:
        ctx.output = "I couldn't write good questions from these passages. Try the Quiz tab, or ask about one concept."
        return "no question survived the repair"
    lines, answers = [f"Here are {len(quiz)} questions on this:", ""], []
    for i, q in enumerate(quiz, 1):
        lines.append(f"**{i}. {q['question']}**")
        if q["options"]:
            lines += [f"   {'ABCD'[j]}) {o}" for j, o in enumerate(q["options"][:4])]
            answer = f"{'ABCD'[q['answer_index']]} ({q['options'][q['answer_index']]})"
        else:
            answer = q.get("answer_text") or ""
        answers.append(f"{i}. {answer}. {q.get('explanation', '')}".strip())
        lines.append("")
    ctx.output = "\n".join(lines + ["**Answers** (try first!)"] + answers)
    return f"{len(quiz)} questions rendered"


@hook()
def resolve_citations(ctx: HookContext):
    """[S1] becomes the passage's locator; a number that matches no passage is removed; a general answer
    after "the material doesn't cover it" keeps no citation (rag.resolve, rag.strip_general_citations)."""
    from . import evaluation, rag

    numbered = ctx.state.get("numbered", [])
    reply, used, invalid = rag.resolve(str(ctx.output or ""), numbered)
    reply, uncited = rag.strip_general_citations(reply)
    if uncited:
        used = [u for u in used if u["loc"] in reply]
    retrieved = [{k: v for k, v in s.items() if k != "text"} for s in numbered]
    if not used and ctx.engine == "offline" and ctx.state.get("covered"):   # the offline engine cites lines, not numbers
        cited = re.findall(r"\[[^\]]+\]", reply)
        used = [{**r, "cited": True} for r in retrieved if any(evaluation.contains(r, c) for c in cited)]
    ctx.output = reply
    ctx.state.update(used=used, invalid_citations=invalid)
    ctx.emit("citations", sources=used, invalid=invalid)
    return f"{len(used)} sources cited" + (f", {invalid} invalid removed" if invalid else "") + \
        (f", {uncited} removed from a general answer" if uncited else "")


@hook()
def verify_locators(ctx: HookContext):
    """Every [12:30] or [p. 4] left in the answer must exist in the material, so a click never leads nowhere."""
    from . import rag

    segments = [s for src in ctx.request.get("sources", []) for s in src.get("segments", [])]
    if not segments:
        return None
    ctx.output, removed = rag.verify_locators(str(ctx.output), segments)
    ctx.state["locators_removed"] = removed
    return f"{removed} locator(s) not in the material removed" if removed else None


@hook()
def check_hallucination(ctx: HookContext):
    """Numbers and named terms the answer states that neither the passages nor the question contain
    (textmetrics.novel_specifics, the evaluation's hallucination test). Flagged, not deleted: the learner sees
    which specifics to check."""
    from . import textmetrics

    evidence = ctx.state.get("context", "")
    if not evidence or ctx.state.get("intent") == "quiz":
        return None
    if ctx.engine == "offline":   # it quotes the passages; its one addition is its own note about offline mode
        return "offline engine: quoted from the passages"
    reply = re.sub(r"\[[^\]]+\]", " ", str(ctx.output))
    beyond = re.compile(r"\b(?:generally|in general|outside the material|beyond the material)\b", re.I)
    found = []
    for sentence in re.split(r"(?<=[.!?])\s+", reply):
        if not beyond.search(sentence):          # a labelled general answer is allowed to go beyond the passages
            found += textmetrics.novel_specifics(sentence, evidence, ctx.request.get("question", ""))
    ctx.state["unsupported"] = list(dict.fromkeys(found))
    if found:
        ctx.flag("check: " + ", ".join(ctx.state["unsupported"][:6]) + " — not found in the passages")
    return f"unsupported specifics: {', '.join(ctx.state['unsupported'][:6])}" if found else "all specifics supported"


_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_LOC_ANY = re.compile(r"\[(?:\d{1,2}:\d{2}(?::\d{2})?|p\. ?\d+)\]")


@hook()
def rag_metrics(ctx: HookContext):
    """Per-answer retrieval and grounding numbers, returned with the answer and logged: how close the passages
    were, what re-ranking changed, and how much of the answer is cited."""
    numbered = ctx.state.get("numbered", [])
    cosines = [s["cosine"] for s in numbered if s.get("cosine") is not None]
    claims = [x for x in _SENTENCE.split(re.sub(r"\*\*Answers\*\*.*", "", str(ctx.output or ""), flags=re.S))
              if len(x.split()) >= 4 and not x.rstrip().endswith("?")]
    cited = [x for x in claims if _LOC_ANY.search(x)]
    used = ctx.state.get("used", [])
    metrics = {"passages": len(numbered), "candidates": len(ctx.state.get("candidates", numbered)),
               "best_cosine": round(max(cosines), 3) if cosines else None,
               "mean_cosine": round(sum(cosines) / len(cosines), 3) if cosines else None,
               "reranked": bool(ctx.state.get("rerank", {}).get("reranker")),
               "promoted": ctx.state.get("rerank", {}).get("promoted", 0),
               "claims": len(claims), "citation_coverage": round(len(cited) / len(claims), 3) if claims else None,
               "sources_cited": len(used), "sources_used_share": round(len(used) / len(numbered), 3) if numbered else None,
               "invalid_citations": ctx.state.get("invalid_citations", 0) + ctx.state.get("locators_removed", 0),
               "unsupported_specifics": len(ctx.state.get("unsupported", []))}
    ctx.state["rag_metrics"] = metrics
    return (f"{metrics['sources_cited']}/{metrics['passages']} sources cited, "
            f"citation coverage {metrics['citation_coverage']}" if claims else "no claims to measure")


# ---------------------------------------------------------------- generation (study kit, grading, reports)

@hook()
def check_prompt_size(ctx: HookContext):
    chars = sum(len(m["content"]) for m in ctx.request.get("messages", []))
    ctx.state["prompt_chars"] = chars
    if chars / 3 > 30000:
        ctx.flag("prompt is near the model's context limit")
    return f"~{chars // 3:,} tokens"


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$")


@hook()
def parse_json(ctx: HookContext):
    """Schema-constrained output is JSON; a stray code fence or a trailing comma is mended before giving up."""
    if ctx.request.get("schema") is None or not isinstance(ctx.output, str):
        return None
    text = ctx.output.strip()
    try:
        ctx.output = json.loads(text)
        return None
    except json.JSONDecodeError:
        mended = re.sub(r",\s*([}\]])", r"\1", _FENCE.sub("", text))
        ctx.output = json.loads(mended)          # still invalid: the caller's error path takes over
        return "mended the JSON"


@hook()
def check_schema(ctx: HookContext):
    schema = ctx.request.get("schema")
    if schema is None or not isinstance(ctx.output, (dict, list)):
        return None
    repairs = []
    ctx.output = conform(ctx.output, schema, repairs, "$")
    ctx.state["schema_repairs"] = repairs
    return f"{len(repairs)} repair(s): {'; '.join(repairs[:4])}" if repairs else None


class _Invalid(Exception):
    pass


def conform(value, schema: dict, repairs: list, path: str):
    """`value` made to fit `schema` (the subset Ollama's constrained decoding uses), or _Invalid. Strings are
    trimmed to maxLength, numbers in strings converted, arrays cut to maxItems, and array items that can't be
    made valid dropped, so one bad question doesn't cost the whole quiz."""
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict):
            raise _Invalid(f"{path} is not an object")
        out = {}
        for key, sub in schema.get("properties", {}).items():
            if key in value:
                out[key] = conform(value[key], sub, repairs, f"{path}.{key}")
            elif key in schema.get("required", []):
                raise _Invalid(f"{path}.{key} is missing")
        dropped = set(value) - set(out)
        if dropped and schema.get("additionalProperties") is False:
            repairs.append(f"{path}: dropped {', '.join(sorted(dropped))}")
        return out
    if kind == "array":
        if not isinstance(value, list):
            raise _Invalid(f"{path} is not a list")
        items, out = schema.get("items", {}), []
        for i, item in enumerate(value):
            try:
                out.append(conform(item, items, repairs, f"{path}[{i}]"))
            except _Invalid as exc:
                repairs.append(f"dropped {path}[{i}] ({exc})")
        most = schema.get("maxItems")
        if most is not None and len(out) > most:
            repairs.append(f"{path}: cut to {most} items")
            out = out[:most]
        if len(out) < schema.get("minItems", 0):
            raise _Invalid(f"{path} has {len(out)} valid items, needs {schema['minItems']}")
        return out
    if kind == "string":
        if not isinstance(value, str):
            if isinstance(value, (int, float)):
                value = str(value)
            else:
                raise _Invalid(f"{path} is not text")
        if "enum" in schema and value not in schema["enum"]:
            match = next((e for e in schema["enum"] if e.lower() == value.strip().lower()), None)
            if match is None:
                raise _Invalid(f"{path} {value!r} is not one of {schema['enum']}")
            repairs.append(f"{path}: {value!r} → {match!r}")
            value = match
        if schema.get("maxLength") and len(value) > schema["maxLength"]:
            repairs.append(f"{path}: trimmed to {schema['maxLength']} characters")
            value = value[:schema["maxLength"]]
        return value
    if kind in ("integer", "number"):
        if isinstance(value, bool):
            raise _Invalid(f"{path} is not a number")
        if isinstance(value, str):
            try:
                value = float(value.strip())
            except ValueError:
                raise _Invalid(f"{path} is not a number") from None
            repairs.append(f"{path}: number from text")
        if not isinstance(value, (int, float)):
            raise _Invalid(f"{path} is not a number")
        return int(round(value)) if kind == "integer" else value
    return value


# ================================================================ the pipelines

def chat_pipeline() -> ModelHookPipeline:
    return (ModelHookPipeline("lesson_chat")
            .pre(sanitise_prompt, input_guardrails, route_intent, transform_query, rewrite_query)
            .tools(retrieve_passages, rerank_passages, build_context, mastery_lookup, propose_review)
            .post(strip_reasoning, repair_quiz_schema, render_quiz, resolve_citations, verify_locators,
                  check_hallucination, rag_metrics))


def generation_pipeline(task: str) -> ModelHookPipeline:
    """Every other model call. The study kit's content repair (quiz answers, Bloom levels, locators) needs all
    four of its outputs together, so it stays in ai._repair after them; here each output is made valid JSON of
    its schema."""
    return ModelHookPipeline(f"generation.{task}").pre(check_prompt_size).post(strip_reasoning, parse_json, check_schema)
