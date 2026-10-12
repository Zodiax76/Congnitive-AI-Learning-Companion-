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
_WORD = re.compile(r"[a-z0-9]+")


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


def score_row(row: dict, reply: str) -> dict:
    target = row["messages"][-1]["content"]
    if row["task"] == "grade":
        return score_grade(reply, target)
    return score_chat(row["messages"][0]["content"], reply, target)


def summarise(results: list[dict]) -> dict:
    """Percentages per measure (grade error as a mean in marks), with how many rows each covers."""
    def pct(rows, key):
        return round(100 * sum(bool(r[key]) for r in rows) / len(rows), 1) if rows else None

    cov = [r for r in results if r["kind"] == "covered"]
    unc = [r for r in results if r["kind"] == "not_covered"]
    gra = [r for r in results if r["kind"] == "grade"]
    errors = [r["error"] for r in gra if r["error"] is not None]
    return {
        "chat_covered": {"n": len(cov), "cited": pct(cov, "cited"), "right_sources": pct(cov, "right"),
                         "no_wrong_decline": pct(cov, "no_decline"),
                         "overlap": round(sum(r["overlap"] for r in cov) / len(cov), 3) if cov else None},
        "chat_not_covered": {"n": len(unc), "declined": pct(unc, "declined")},
        "grade": {"n": len(gra), "valid_json": pct(gra, "json"), "verdict_agrees": pct(gra, "verdict"),
                  "mean_score_error": round(sum(errors) / len(errors), 1) if errors else None},
    }


def report(summary: dict, label: str) -> str:
    c, u, g = summary["chat_covered"], summary["chat_not_covered"], summary["grade"]
    return (f"{label}\n"
            f"  answers ({c['n']}):   cited {c['cited']}%  right sources {c['right_sources']}%  "
            f"no wrong decline {c['no_wrong_decline']}%  word overlap {c['overlap']}\n"
            f"  not covered ({u['n']}): declined {u['declined']}%\n"
            f"  grading ({g['n']}):   valid JSON {g['valid_json']}%  pass/fail agrees {g['verdict_agrees']}%  "
            f"mean score error {g['mean_score_error']} marks")
