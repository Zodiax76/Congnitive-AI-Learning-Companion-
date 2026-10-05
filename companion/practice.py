"""Practice material: quiz questions of seven types and flashcards at five cognitive levels.

Question types (brief §5.5):
    mcq           four options, one right
    true_false    a statement to judge
    fill_blank    type the missing term
    short_answer  explain in your own words (graded against a model answer)
    scenario      a situation from the material: which concept applies?
    conceptual    which statement best describes a concept?
    application   an example from the material: which concept does it illustrate?
Each has a Bloom level and a difficulty (easy · medium · hard · expert).

Flashcards (brief §5.4) are remember · understand · apply · analyze · evaluate, and every card's
back ends with the locator it comes from, so the answer can be traced to the lecture.

This module has three jobs: the offline engine's generators, the repair that makes model-written
questions and cards safe to use, and grading of typed answers.
"""
import difflib
import random
import re

from . import bloom as taxonomy, offline

QTYPES = ["mcq", "true_false", "fill_blank", "short_answer", "scenario", "conceptual", "application"]
CHOICE = {"mcq", "scenario", "conceptual", "application"}
TEXT = {"fill_blank", "short_answer"}
BLOOM = ["remember", "understand", "apply", "analyze", "evaluate", "create"]
CARD_BLOOM = ["remember", "understand", "apply", "analyze", "evaluate"]
DIFFICULTY = ["easy", "medium", "hard", "expert"]
QTYPE_LABEL = {"mcq": "Multiple choice", "true_false": "True / false", "fill_blank": "Fill in the blank",
               "short_answer": "Short answer", "scenario": "Scenario", "conceptual": "Conceptual",
               "application": "Application"}
EXAMPLE_CUE = re.compile(r"\b(for example|for instance|e\.g\.|such as|imagine|suppose|consider|say you)\b", re.I)
CONTRAST_CUE = re.compile(r"\b(unlike|whereas|while|versus|vs\.?|compared (?:to|with)|instead of|rather than|but)\b", re.I)
BLANK = "_____"


def default_difficulty(bloom: str, qtype: str) -> str:
    """Harder as the cognitive level rises; judging a statement is easier, writing an answer harder."""
    level = {"remember": 0, "understand": 1, "apply": 2, "analyze": 2, "evaluate": 3, "create": 3}.get(bloom, 1)
    level += {"true_false": -1, "short_answer": 1}.get(qtype, 0)
    return DIFFICULTY[max(0, min(3, level))]


def _q(concept, qtype, bloom, question, options, answer_index, explanation, answer_text="", accept=None, difficulty=None):
    return {"concept": concept, "qtype": qtype, "bloom": bloom, "difficulty": difficulty or default_difficulty(bloom, qtype),
            "question": question, "options": options, "answer_index": answer_index, "answer_text": answer_text,
            "accept": accept or [], "explanation": explanation}


def _variants(term: str) -> list[str]:
    forms = {term, term.lower()}
    forms.add(term[:-1] if term.endswith("s") and len(term) > 3 else term + "s")
    return sorted(forms)


# ---------------------------------------------------------------- offline generators

def offline_questions(concepts: list[dict], units: list[dict], vocabulary: list[str]) -> list[dict]:
    """Questions of every type the material supports, from the concepts the offline engine found."""
    terms = [c["term"] for c in concepts]
    pool = terms + [v for v in vocabulary if v not in terms]
    out = []
    for n, c in enumerate(concepts[:10]):
        rng = random.Random(c["term"])
        term, definition, where = c["term"], c["definition"], c.get("loc", "")
        explanation = f"{definition} {where}".strip()
        others = [t for t in pool if t.lower() != term.lower()]
        names_term = bool(offline._term_pattern(term).search(definition))
        if len(others) < 3:
            continue
        kind = n % 4
        if kind == 0 and names_term:                          # remember: which term completes the definition
            options = rng.sample(others, 3) + [term]
            rng.shuffle(options)
            out.append(_q(term, "mcq", "remember", f'Which term completes the definition? "{offline._mask(definition, term)}"',
                          options, options.index(term), explanation))
        elif kind == 1 and len(concepts) >= 4:                 # understand: which statement describes it
            rivals = rng.sample([x for x in concepts if x is not c], 3)
            options = [offline._mask(offline._describe(x["definition"], x["term"]), term, "____") for x in rivals + [c]]
            answer = options[-1]
            rng.shuffle(options)
            out.append(_q(term, "conceptual", "understand", f"Which statement best describes {term}?",
                          options, options.index(answer), explanation))
        elif kind == 2 and names_term:                         # remember: type the term
            out.append(_q(term, "fill_blank", "remember", f'Fill in the blank: "{offline._mask(definition, term, BLANK)}"',
                          [], -1, explanation, answer_text=term, accept=_variants(term)))
        elif names_term:                                       # judge a statement, true or swapped
            rival = rng.choice([t for t in terms if t.lower() != term.lower()] or others)
            true = rng.random() < 0.5
            statement = definition if true else offline._term_pattern(term).sub(rival, definition, count=1)
            out.append(_q(term, "true_false", "understand", f'True or false? "{statement}"', ["True", "False"],
                          0 if true else 1, explanation if true else f"False: that describes {term}, not {rival}. {explanation}"))
    for c in sorted(concepts, key=lambda c: -c.get("importance", 0))[:2]:
        context = _context(c, units)
        out.append(_q(c["term"], "short_answer", "understand", f"In one or two sentences, explain {c['term']} as the material does.",
                      [], -1, f"{c['definition']} {c.get('loc', '')}".strip(), answer_text=f"{c['definition']} {context}".strip()))
    out += _situations(concepts, units, pool)
    out += _higher_order(concepts, units)
    return out


TRADE_OFF = re.compile(r"\b(trade-?off|balance[sd]?|too (?:large|small|big|simple|complex|high|low)|better|worse|"
                       r"misleading|instead|rather than|on the other hand|drawback|downside|advantage)\b", re.I)


EXTREMES = re.compile(r"\btoo (?:large|small|big|simple|complex|high|low|many|few|fast|slow)\b", re.I)


def _higher_order(concepts: list[dict], units: list[dict]) -> list[dict]:
    """Evaluate and create tasks (Bloom's top two levels), answered in writing against a model answer.

    evaluate: the concept whose trade-off the material states most sharply ("if the learning rate is
              too large… too small…"): judge the extremes and how to choose well.
    create:   a short plan that puts two concepts the material discusses together to work, avoiding
              terms so general they appear everywhere ("model")."""
    out = []
    n = max(len(units), 1)
    share = {c["term"]: sum(1 for u in units if offline._term_pattern(c["term"]).search(u["text"])) / n for c in concepts}
    specific = [c for c in concepts if share[c["term"]] <= 0.25] or concepts

    def judged(c):
        pat = offline._term_pattern(c["term"])
        return [u for u in units if pat.search(u["text"]) and TRADE_OFF.search(u["text"])]

    def sharpness(c):
        hits = judged(c)
        return (sum(2 for u in hits if EXTREMES.search(u["text"])) + len(hits), c.get("importance", 0))

    ranked = sorted(specific, key=sharpness, reverse=True)
    if ranked and judged(ranked[0]):
        c, hits = ranked[0], judged(ranked[0])
        evidence = " ".join(u["text"] for u in hits[:3])
        extremes = any(EXTREMES.search(u["text"]) for u in hits)
        question = (f"Judge, using the material: what goes wrong at either extreme of {c['term']}, and how would you "
                    f"choose it well?" if extremes else
                    f"Judge, using the material: what can go wrong with {c['term']}, and how would you decide what is right?")
        out.append(_q(c["term"], "short_answer", "evaluate", question, [], -1, f"{evidence} {hits[0]['loc']}".strip(),
                      answer_text=f"{c['definition']} {evidence}", difficulty="expert"))
    pairs = []
    top = sorted(specific, key=lambda c: -c.get("importance", 0))[:8]
    for i, a in enumerate(top):
        for b in top[i + 1:]:
            pa, pb = offline._term_pattern(a["term"]), offline._term_pattern(b["term"])
            together = [u for u in units if pa.search(u["text"]) and pb.search(u["text"])]
            if together and a["term"].lower() not in b["term"].lower() and b["term"].lower() not in a["term"].lower():
                pairs.append((len(together), a.get("importance", 0) + b.get("importance", 0), a, b, together[0]))
    if pairs:
        _, _, a, b, together = max(pairs, key=lambda p: (p[0], p[1]))
        out.append(_q(a["term"], "short_answer", "create",
                      f"Design a short plan (two or three steps) that uses {a['term']} and {b['term']} together, "
                      f"based on the material.", [], -1, f"{together['text']} {together['loc']}".strip(),
                      answer_text=f"{a['definition']} {b['definition']} {together['text']}", difficulty="expert"))
    return out


def _context(concept: dict, units: list[dict]) -> str:
    """The sentence after a concept's definition, when it continues the same idea."""
    unit = offline.definition_unit(concept["term"], units)
    if unit and unit["i"] + 1 < len(units):
        nxt = units[unit["i"] + 1]
        if offline.stems(nxt["text"]) & offline.stems(concept["term"] + " " + concept["definition"]):
            return nxt["text"]
    return ""


def _situations(concepts: list[dict], units: list[dict], pool: list[str], limit: int = 4) -> list[dict]:
    """Scenario and application questions from the material's own usage and examples of a concept."""
    out, used = [], set()
    for c in concepts:
        if len(out) >= limit:
            break
        pat = offline._term_pattern(c["term"])
        defining = offline.definition_unit(c["term"], units)
        for u in units:
            if u is defining or not pat.search(u["text"]) or len(u["text"].split()) < 10 or u["i"] in used:
                continue
            others = [t for t in pool if t.lower() != c["term"].lower() and not offline._term_pattern(t).search(u["text"])]
            if len(others) < 3:
                continue
            rng = random.Random(c["term"] + u["text"])
            options = rng.sample(others, 3) + [c["term"]]
            rng.shuffle(options)
            masked = offline._mask(u["text"], c["term"], "____")
            if EXAMPLE_CUE.search(u["text"]):
                out.append(_q(c["term"], "application", "apply", f'Which concept does this example from the material illustrate? "{masked}"',
                              options, options.index(c["term"]), f"{u['text']} {u['loc']}".strip()))
            else:
                out.append(_q(c["term"], "scenario", "apply", f'In this situation from the material, which concept fills the gap? "{masked}"',
                              options, options.index(c["term"]), f"{u['text']} {u['loc']}".strip()))
            used.add(u["i"])
            break
    return out


def offline_cards(analysis: dict, units: list[dict], limit: int = 40) -> list[dict]:
    """Cards at five levels: define it, explain it, find an example, relate it, compare it."""
    concepts = analysis.get("concepts", [])
    cards = []
    for c in concepts:
        cards.append({"concept": c["term"], "bloom": "remember", "front": f"What is {c['term']}?",
                      "back": f"{c['definition']} {c.get('loc', '')}".strip()})
    known = {c["term"].lower() for c in concepts}
    for g in [g for g in analysis.get("glossary", []) if g["term"].lower() not in known][:10]:
        cards.append({"concept": g["term"], "bloom": "remember", "front": f"Define: {g['term']}",
                      "back": f"{g['definition']} {g.get('loc', '')}".strip()})
    for c in sorted(concepts, key=lambda c: -c.get("importance", 0))[:4]:
        context = _context(c, units)
        if context:
            cards.append({"concept": c["term"], "bloom": "understand", "front": f"Explain {c['term']} in your own words: what does it do, and why does it matter?",
                          "back": f"{c['definition']} {context} {c.get('loc', '')}".strip()})
    for q in _situations(concepts, units, [c["term"] for c in concepts] * 2, limit=3):
        unit_text = q["explanation"]
        cards.append({"concept": q["concept"], "bloom": "apply", "front": f"Give an example of {q['concept']} from the material.",
                      "back": unit_text})
    by_term = {c["term"].lower(): c for c in concepts}
    for r in analysis.get("relations", [])[:12]:
        a, b = by_term.get(r["source"].lower()), by_term.get(r["target"].lower())
        if a and b and sum(1 for x in cards if x["bloom"] == "analyze") < 4:
            cards.append({"concept": a["term"], "bloom": "analyze", "front": f"How is {a['term']} related to {b['term']}?",
                          "back": f"{a['term']} {r['relation']} {b['term']}. {a['definition']} {b['definition']} {a.get('loc', '')}".strip()})
    for u in units:
        present = [c for c in concepts if offline._term_pattern(c["term"]).search(u["text"])]
        if len(present) >= 2 and CONTRAST_CUE.search(u["text"]) and sum(1 for x in cards if x["bloom"] == "evaluate") < 3:
            a, b = present[0], present[1]
            cards.append({"concept": a["term"], "bloom": "evaluate",
                          "front": f"Compare {a['term']} and {b['term']}: when does each one apply?",
                          "back": f"{u['text']} {u['loc']}".strip()})
    return cards[:limit]


# ---------------------------------------------------------------- repair of model output

_OPTION_LABEL = re.compile(r"^\s*(?:\(?[A-Da-d][).:]|[A-Da-d]\s*[-–])\s+")


def _check_answer(options: list[str], explanation: str, chosen: int) -> int:
    """Trust the explanation over the letter when it clearly describes a different option."""
    why = offline.stems(explanation)
    overlap = [len(why & offline.stems(o)) for o in options]
    best = max(range(len(options)), key=lambda i: overlap[i])
    if best != chosen and overlap[best] >= 3 and overlap[best] >= overlap[chosen] + 2:
        return best
    return chosen


_PACKED = re.compile(r'\s*[\u201d"]\s*,\s*[\u201c"]\s*')               # '”, “' between options in one string
_LEAKED_KEY = re.compile(r'(?:^|\s)(?:explanation|answer|concept|bloom|qtype|difficulty)\s*[\u201d"]\s*:', re.I)


def unpack_options(options: list[str]) -> list[str]:
    """gemma3 sometimes writes all four options into one string, separated by typographic quotes
    ("A) …”, “B) …”, “C) …"), which JSON doesn't treat as delimiters; occasionally the next key leaks in
    too. Split such a list back into its options."""
    if len(options) >= 4:
        return options
    parts = [x.strip(' "\u201c\u201d') for x in _PACKED.split(" ".join(options))]
    if any(_LEAKED_KEY.search(x) for x in parts):
        return []           # the next key leaked into an option: that output is cut off, so the question can't be trusted
    parts = [x for x in parts if x]
    return parts if len(parts) >= len(options) else options


def repair_questions(raw: list[dict], material: str, fix_point, repairs: dict) -> list[dict]:
    """Validate model-written questions type by type; drop what can't be made sound."""
    text = material.lower()
    out = []
    for q in raw:
        qtype = q.get("qtype") if q.get("qtype") in QTYPES else "mcq"
        bloom, relabelled = taxonomy.reconcile(q.get("bloom", ""), q.get("question", ""))
        repairs["bloom_relabelled"] = repairs.get("bloom_relabelled", 0) + relabelled
        difficulty = q.get("difficulty") if q.get("difficulty") in DIFFICULTY else default_difficulty(bloom, qtype)
        question, answer = q.get("question", "").strip(), str(q.get("answer", "")).strip()
        explanation = fix_point(q.get("explanation", ""))
        if not question:
            repairs["questions_dropped"] += 1
            continue
        base = {"concept": q.get("concept", "").strip(), "qtype": qtype, "bloom": bloom, "difficulty": difficulty,
                "question": question, "explanation": explanation, "accept": []}
        if qtype in CHOICE:
            raw_options = q.get("options", [])
            unpacked = unpack_options(raw_options)
            repairs["options_unpacked"] = repairs.get("options_unpacked", 0) + (unpacked is not raw_options)
            options = [_OPTION_LABEL.sub("", o).strip() for o in unpacked if o.strip()]
            if len(options) != 4 or len({o.lower() for o in options}) != 4:
                repairs["questions_dropped"] += 1
                continue
            if answer.upper() in ("A", "B", "C", "D"):
                chosen = "ABCD".index(answer.upper())
            elif answer.lower() in [o.lower() for o in options]:
                chosen = [o.lower() for o in options].index(answer.lower())
            else:
                repairs["questions_dropped"] += 1
                continue
            fixed = _check_answer(options, explanation, chosen)
            repairs["answers_corrected"] += fixed != chosen
            # Small models put the right answer in the same position most of the time; shuffle with a seed
            # derived from the question so the order is still reproducible.
            order = list(range(4))
            random.Random(question).shuffle(order)
            out.append({**base, "options": [options[i] for i in order], "answer_index": order.index(fixed), "answer_text": ""})
        elif qtype == "true_false":
            verdict = {"true": 0, "t": 0, "a": 0, "yes": 0, "false": 1, "f": 1, "b": 1, "no": 1}.get(answer.lower())
            if verdict is None:
                repairs["questions_dropped"] += 1
                continue
            out.append({**base, "options": ["True", "False"], "answer_index": verdict, "answer_text": ""})
        elif qtype == "fill_blank":
            if not answer or len(answer.split()) > 5 or answer.lower() not in text:   # the answer must be in the material
                repairs["questions_dropped"] += 1
                continue
            if "___" not in question:
                pattern = offline._term_pattern(answer)
                if not pattern.search(question):
                    repairs["questions_dropped"] += 1
                    continue
                question = pattern.sub(BLANK, question)
                repairs["blanks_added"] = repairs.get("blanks_added", 0) + 1
            filled = re.sub(r"_{3,}", answer, question, count=1)
            if re.search(r"\b(\w+)\s+\1\b", filled, re.I) and not re.search(r"\b(\w+)\s+\1\b", question, re.I):
                repairs["questions_dropped"] += 1          # "a penalty for model model complexity": the blank is misplaced
                continue
            out.append({**base, "question": question, "options": [], "answer_index": -1, "answer_text": answer,
                        "accept": _variants(answer)})
        else:  # short_answer
            if len(answer.split()) < 5:
                repairs["questions_dropped"] += 1
                continue
            out.append({**base, "options": [], "answer_index": -1, "answer_text": answer})
    return out


def repair_cards(raw: list[dict], fix_point, repairs: dict) -> list[dict]:
    out, seen = [], set()
    for c in raw:
        front, back = c.get("front", "").strip(), c.get("back", "").strip()
        if not front or not back or front.lower() in seen:
            repairs["cards_dropped"] = repairs.get("cards_dropped", 0) + 1
            continue
        seen.add(front.lower())
        out.append({"concept": c.get("concept", "").strip() or front[:60], "front": front, "back": fix_point(back),
                    "bloom": c.get("bloom") if c.get("bloom") in CARD_BLOOM else "remember"})
    return out


def top_up(model: list[dict], fallback: list[dict], key: str, kinds: list[str], repairs: dict, label: str) -> list[dict]:
    """Add offline items for any kind (question type or card level) the model left out."""
    have = {m[key] for m in model}
    missing = [f for f in fallback if f[key] in kinds and f[key] not in have]
    added, kinds_added = [], set()
    for f in missing:
        if f[key] not in kinds_added:
            added.append(f)
            kinds_added.add(f[key])
    if added:
        repairs["topped_up"].append(f"{label}: {', '.join(sorted(kinds_added))}")
    return model + added


# ---------------------------------------------------------------- grading typed answers

def _norm(text: str) -> str:
    text = re.sub(r"[^\w\s'-]", " ", text.lower())
    words = [offline.stem(w) for w in text.split() if w not in ("a", "an", "the")]
    return " ".join(words)


def grade_blank(response: str, answer: str, accept: list[str]) -> tuple[bool, int]:
    """Exact after normalising (case, articles, punctuation, plurals), or a near miss in spelling."""
    given = _norm(response)
    if not given:
        return False, 0
    targets = {_norm(a) for a in [answer, *accept] if a}
    if given in targets:
        return True, 100
    best = max((difflib.SequenceMatcher(None, given, t).ratio() for t in targets), default=0)
    return best >= 0.85, round(100 * best) if best >= 0.85 else 0
