"""How a reply from the Companion's model is scored against the dataset's target.

Standard library only, so the Colab notebook carries this file verbatim (its builder
copies it in) and the notebook's before-and-after figures mean exactly what
eval_companion.py's figures on the PC mean. CITE and DECLINED are copies of
companion.rag's patterns; tests/test_finetune.py fails if they ever drift apart.

CHAT, material covers the question (target cites [Sn])
  cited       the reply cites at least one source, and every [Sn] it cites exists
  right       it cites exactly the sources the written answer cites
  no_decline  it does not claim the material fails to cover the question
  overlap     word-overlap F1 with the written answer (0-1), a rough content check

CHAT, material does not cover it (target declines)
  declined    the reply says so, in words the app's decline detector recognises,
              and cites nothing before saying so

GRADE (target is the marking JSON)
  json        the reply is a JSON object with every field the app's schema needs
  error       |score - target score|, in marks out of 100
  verdict     both scores fall on the same side of the app's 60-mark pass line

SOCRATIC, material covers the question (dataset v2; SOCRATIC_PROMPT)
  cited, right, no_decline   as for CHAT
  one_question  exactly one "?", and the reply ends with it
  short         at most three sentences
  withheld      none of the item's reveal words appears (whole words, case ignored)
  tutor_ok      all five of the above
SOCRATIC, material does not cover it: declined, as for CHAT

QUIZ (dataset v2; CHAT_QUIZ_PROMPT, target is {"quiz": [three questions]})
  json          a JSON object whose "quiz" holds exactly 3 questions with every field of CHAT_QUIZ_SCHEMA
  well_formed   each is mcq with a known Bloom level and difficulty, 4 distinct options and an answer letter A-D
  levels        at least two different Bloom levels
  cited         every explanation cites a source, and every [Sn] it cites exists
  right_sources every source cited is one the written quiz cites
QUIZ_KEYS, BLOOM and DIFFICULTY are copies of the app's; tests/test_finetune.py checks them too.
"""
from __future__ import annotations

import json
import re

CITE = re.compile(r"\[S(\d+)\]")
CITE_GROUP = re.compile(r"\[S\d+(?:\s*[,;]\s*S?\d+)+\]")
DECLINED = re.compile(r"(?:doesn['’]t|does not) (?:seem to )?(?:cover|contain|mention)|not covered", re.I)
SOURCE_LINE = re.compile(r"^\[S(\d+)\] \(", re.M)
GRADE_FIELDS = ("score", "strengths", "gaps", "feedback", "model_answer")
PASS_MARK = 60
QUIZ_KEYS = ("concept", "qtype", "bloom", "difficulty", "question", "options", "answer", "explanation")
BLOOM = ("remember", "understand", "apply", "analyze", "evaluate", "create")
DIFFICULTY = ("easy", "medium", "hard", "expert")
_WORD = re.compile(r"[a-z0-9]+")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def cited(text: str) -> list[int]:
    """Every source number cited, "[S1, S3]" counted as [S1] [S3] the way rag.resolve reads it."""
    text = CITE_GROUP.sub(lambda g: " ".join(f"[S{n}]" for n in re.findall(r"\d+", g.group(0))), text)
    return [int(n) for n in CITE.findall(text)]


def overlap(reply: str, target: str) -> float:
    """Unigram F1 between the two texts, citations and case ignored."""
    a, b = (_WORD.findall(CITE.sub(" ", t).lower()) for t in (reply, target))
    if not a or not b:
        return 0.0
    common = sum(min(a.count(w), b.count(w)) for w in set(a) & set(b))
    if not common:
        return 0.0
    p, r = common / len(a), common / len(b)
    return 2 * p * r / (p + r)


def score_chat(system: str, reply: str, target: str) -> dict:
    sources = {int(n) for n in SOURCE_LINE.findall(system)}
    want = set(cited(target))
    got = cited(reply)
    if want:                                    # the material covers it
        ok = bool(got) and all(n in sources for n in got)
        return {"kind": "covered", "cited": ok, "right": ok and set(got) == want,
                "no_decline": not DECLINED.search(reply), "overlap": round(overlap(reply, target), 3)}
    decline = DECLINED.search(reply)
    before = reply[:decline.start()] if decline else reply
    return {"kind": "not_covered", "declined": bool(decline) and not cited(before)}


def first_json(text: str):
    """The first {...} in the text that parses as a JSON object, or None."""
    for m in re.finditer(r"\{", text):
        depth = 0
        for j in range(m.start(), len(text)):
            depth += {"{": 1, "}": -1}.get(text[j], 0)
            if depth == 0:
                try:
                    value = json.loads(text[m.start():j + 1])
                except json.JSONDecodeError:
                    break
                if isinstance(value, dict):
                    return value
                break
    return None


def score_grade(reply: str, target: str) -> dict:
    want = json.loads(target)
    got = first_json(reply)
    if got is None or any(k not in got for k in GRADE_FIELDS) or not isinstance(got["score"], (int, float)):
        return {"kind": "grade", "json": False, "error": None, "verdict": False}
    error = abs(float(got["score"]) - want["score"])
    return {"kind": "grade", "json": True, "error": error,
            "verdict": (got["score"] >= PASS_MARK) == (want["score"] >= PASS_MARK)}


def _words(text: str) -> str:
    """Lower-case words separated by single spaces, padded with spaces so " word " matches whole words only."""
    return " " + " ".join(re.findall(r"[\w%']+", text.lower().replace("\u2019", "'"))) + " "


def score_socratic(row: dict, reply: str, target: str) -> dict:
    result = score_chat(row["messages"][0]["content"], reply, target)
    if result["kind"] == "not_covered":
        return {**result, "kind": "socratic_not_covered"}
    plain = CITE.sub(" ", CITE_GROUP.sub(" ", reply)).strip()
    said = _words(plain)
    result = {"kind": "socratic", "cited": result["cited"], "right": result["right"],
              "one_question": reply.count("?") == 1 and plain.rstrip().endswith("?"),
              "short": len([s for s in _SENTENCE.split(plain) if s.strip()]) <= 3,
              "withheld": not any(_words(w).strip() and _words(w) in said for w in row.get("reveal") or []),
              "no_decline": result["no_decline"]}
    result["tutor_ok"] = all(result[k] for k in ("cited", "one_question", "short", "withheld", "no_decline"))
    return result


def score_quiz(system: str, reply: str, target: str) -> dict:
    sources = {int(n) for n in SOURCE_LINE.findall(system)}
    want = {n for q in json.loads(target)["quiz"] for n in cited(q["explanation"])}
    got = first_json(reply)
    items = got.get("quiz") if got else None
    if not (isinstance(items, list) and len(items) == 3
            and all(isinstance(q, dict) and all(k in q for k in QUIZ_KEYS) for q in items)):
        return {"kind": "quiz", "json": False, "well_formed": False, "levels": False, "cited": False,
                "right_sources": False}
    well = all(q["qtype"] == "mcq" and q["bloom"] in BLOOM and q["difficulty"] in DIFFICULTY
               and isinstance(q["options"], list) and len(q["options"]) == 4
               and len({str(o).strip().lower() for o in q["options"]}) == 4
               and str(q["answer"]).strip().upper() in ("A", "B", "C", "D") for q in items)
    cites = [cited(str(q["explanation"])) for q in items]
    ok = all(c and all(n in sources for n in c) for c in cites)
    return {"kind": "quiz", "json": True, "well_formed": well, "levels": len({q["bloom"] for q in items}) >= 2,
            "cited": ok, "right_sources": ok and all(set(c) <= want for c in cites)}


def score_row(row: dict, reply: str) -> dict:
    target = row["messages"][-1]["content"]
    if row["task"] == "grade":
        return score_grade(reply, target)
    if row["task"] == "socratic":
        return score_socratic(row, reply, target)
    if row["task"] == "quiz":
        return score_quiz(row["messages"][0]["content"], reply, target)
    return score_chat(row["messages"][0]["content"], reply, target)


def summarise(results: list[dict]) -> dict:
    """Percentages per measure (grade error as a mean in marks), with how many rows each covers."""
    def pct(rows, key):
        return round(100 * sum(bool(r[key]) for r in rows) / len(rows), 1) if rows else None

    cov = [r for r in results if r["kind"] == "covered"]
    unc = [r for r in results if r["kind"] == "not_covered"]
    gra = [r for r in results if r["kind"] == "grade"]
    errors = [r["error"] for r in gra if r["error"] is not None]
    soc = [r for r in results if r["kind"] == "socratic"]
    sun = [r for r in results if r["kind"] == "socratic_not_covered"]
    qui = [r for r in results if r["kind"] == "quiz"]
    tasks = {}
    if soc or sun:                              # dataset v2 only, so v1's summaries keep their shape
        tasks["socratic"] = {"n": len(soc), "tutor_ok": pct(soc, "tutor_ok"), "cited": pct(soc, "cited"),
                             "right_sources": pct(soc, "right"), "one_question": pct(soc, "one_question"),
                             "short": pct(soc, "short"), "withheld": pct(soc, "withheld"),
                             "no_wrong_decline": pct(soc, "no_decline")}
        tasks["socratic_not_covered"] = {"n": len(sun), "declined": pct(sun, "declined")}
    if qui:
        tasks["quiz"] = {"n": len(qui), "valid_json": pct(qui, "json"), "well_formed": pct(qui, "well_formed"),
                         "two_levels": pct(qui, "levels"), "cited": pct(qui, "cited"),
                         "right_sources": pct(qui, "right_sources")}
    return {
        "chat_covered": {"n": len(cov), "cited": pct(cov, "cited"), "right_sources": pct(cov, "right"),
                         "no_wrong_decline": pct(cov, "no_decline"),
                         "overlap": round(sum(r["overlap"] for r in cov) / len(cov), 3) if cov else None},
        "chat_not_covered": {"n": len(unc), "declined": pct(unc, "declined")},
        "grade": {"n": len(gra), "valid_json": pct(gra, "json"), "verdict_agrees": pct(gra, "verdict"),
                  "mean_score_error": round(sum(errors) / len(errors), 1) if errors else None},
        **tasks,
    }


def report(summary: dict, label: str) -> str:
    c, u, g = summary["chat_covered"], summary["chat_not_covered"], summary["grade"]
    return (f"{label}\n"
            f"  answers ({c['n']}):   cited {c['cited']}%  right sources {c['right_sources']}%  "
            f"no wrong decline {c['no_wrong_decline']}%  word overlap {c['overlap']}\n"
            f"  not covered ({u['n']}): declined {u['declined']}%\n"
            f"  grading ({g['n']}):   valid JSON {g['valid_json']}%  pass/fail agrees {g['verdict_agrees']}%  "
            f"mean score error {g['mean_score_error']} marks"
            + (f"\n  socratic ({summary['socratic']['n']}):   tutor OK {summary['socratic']['tutor_ok']}%  "
               f"cited {summary['socratic']['cited']}%  one question {summary['socratic']['one_question']}%  "
               f"short {summary['socratic']['short']}%  answer withheld {summary['socratic']['withheld']}%"
               f"\n  socratic, not covered ({summary['socratic_not_covered']['n']}): "
               f"declined {summary['socratic_not_covered']['declined']}%" if "socratic" in summary else "")
            + (f"\n  quizzes ({summary['quiz']['n']}):   valid JSON {summary['quiz']['valid_json']}%  "
               f"well formed {summary['quiz']['well_formed']}%  two Bloom levels {summary['quiz']['two_levels']}%  "
               f"cited {summary['quiz']['cited']}%  right sources {summary['quiz']['right_sources']}%"
               if "quiz" in summary else ""))
