r"""Check the Socratic and chat-quiz content (finetune/dataset/AUTHORING-v2.md) before it is built.

    .venv\Scripts\python -m tools.finetune.validate_tutoring [file ...]

Uses the app's own code where the app checks: the quiz items go through practice.repair_questions, exactly as the
repair_quiz_schema hook runs them, and must come out with nothing dropped and no answer "corrected". Prints one line
per problem and a summary; exits 1 when there is any problem.
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from companion import offline, practice, rag                     # noqa: E402

DATA = ROOT / "finetune" / "dataset"
CITE = re.compile(r"\[P:([a-z0-9-]+)\]")
LEVELS = set(practice.BLOOM)


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w%' ]", " ", s.lower().replace("’", "'"))).strip()


def sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", CITE.sub("", text).strip()) if s.strip()]


def check_socratic(item, sources, qa) -> list[str]:
    p = []
    q = qa.get(item.get("question_id"))
    if q is None:
        return [f"unknown question_id {item.get('question_id')}"]
    tutor = item.get("tutor", "").strip()
    if not item.get("learner", "").strip():
        p.append("no learner message")
    if not tutor.endswith("?"):
        p.append("the tutor turn doesn't end with its guiding question")
    if tutor.count("?") != 1:
        p.append(f"the tutor turn has {tutor.count('?')} question marks; exactly one")
    if rag._DECLINED.search(CITE.sub("", tutor)):
        p.append("the app reads this as a decline (rag._DECLINED, e.g. \"doesn't mention\"); reword it")
    if len(sentences(tutor)) > 3:
        p.append(f"{len(sentences(tutor))} sentences; at most three")
    cited = CITE.findall(tutor)
    if not cited:
        p.append("no [P:id] citation")
    for c in cited:
        if c not in q["passages"]:
            p.append(f"cites {c}, which isn't one of the question's passages {q['passages']}")
    reveal = item.get("reveal") or []
    if not reveal:
        p.append("no reveal words")
    for r in reveal:
        if norm(r) and norm(r) in norm(CITE.sub("", tutor)):
            p.append(f"gives the answer away: {r!r}")
    return p


def check_quiz(item, sources) -> list[str]:
    p = []
    ids = item.get("passages") or []
    if not 1 <= len(ids) <= 3:
        p.append("1-3 passages")
    if any(i not in sources for i in ids):
        return p + [f"unknown passage in {ids}"]
    if len({sources[i]["article"] for i in ids}) != 1:
        p.append("passages must come from one article")
    if not item.get("request", "").strip():
        p.append("no request")
    quiz = item.get("quiz") or []
    if len(quiz) != 3:
        return p + [f"{len(quiz)} questions; exactly 3"]
    if len({q.get("bloom") for q in quiz}) < 2:
        p.append("use at least two Bloom levels")
    for n, q in enumerate(quiz, 1):
        if q.get("qtype") != "mcq":
            p.append(f"q{n}: qtype must be mcq")
        if q.get("bloom") not in LEVELS:
            p.append(f"q{n}: bloom {q.get('bloom')!r}")
        if q.get("difficulty") not in practice.DIFFICULTY:
            p.append(f"q{n}: difficulty {q.get('difficulty')!r}")
        if str(q.get("answer", "")).upper() not in ("A", "B", "C", "D"):
            p.append(f"q{n}: answer must be a letter A-D")
        exp = q.get("explanation", "").strip()
        # Stricter than the app's repair (which needs a margin of 3 stems): in training data the keyed option must
        # match the explanation at least as well as any other option, so the model never learns a mismatch.
        opts = q.get("options") or []
        letter = str(q.get("answer", "")).upper()
        if len(opts) == 4 and letter in ("A", "B", "C", "D"):
            why = offline.stems(CITE.sub("", exp))
            overlap = [len(why & offline.stems(o)) for o in opts]
            if overlap["ABCD".index(letter)] < max(overlap):
                p.append(f"q{n}: the explanation matches option {'ABCD'[overlap.index(max(overlap))]} better than the keyed {letter}")
        m = re.search(r"\[P:([a-z0-9-]+)\]\.?$", exp)
        if not m:
            p.append(f"q{n}: the explanation must end with [P:id]")
        elif m.group(1) not in ids:
            p.append(f"q{n}: explanation cites {m.group(1)}, not one of this set's passages")
    # The app's own repair, as the repair_quiz_schema hook runs it: nothing may be dropped or "corrected".
    material = "\n".join(sources[i]["text"] for i in ids)
    raw = [{**q, "explanation": CITE.sub("", q.get("explanation", "")).strip()} for q in quiz]
    repairs = {"questions_dropped": 0, "answers_corrected": 0}
    kept = practice.repair_questions(raw, material, lambda t: t, repairs)
    if repairs["questions_dropped"] or len(kept) != 3:
        p.append(f"practice.repair_questions dropped {3 - len(kept)} question(s)")
    if repairs["answers_corrected"]:
        p.append(f"practice.repair_questions changed {repairs['answers_corrected']} keyed answer(s): "
                 "the explanation matches another option better")
    return p


def main(argv) -> int:
    sources = {r["id"]: r for r in map(json.loads, (DATA / "sources.jsonl").read_text(encoding="utf-8").splitlines()) if r}
    qa = {q["id"]: q for q in map(json.loads, (DATA / "qa_authored.jsonl").read_text(encoding="utf-8").splitlines()) if q}
    files = [pathlib.Path(a) for a in argv] or [DATA / "socratic_authored.jsonl", DATA / "quiz_authored.jsonl"]
    problems = total = 0
    seen: set = set()
    for f in files:
        if not f.exists():
            continue
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            total += 1
            try:
                item = json.loads(line)
            except json.JSONDecodeError as e:
                print(f"{f.name}:{n}: not JSON ({e})"); problems += 1; continue
            msgs = []
            if item.get("id") in seen:
                msgs.append("duplicate id")
            seen.add(item.get("id"))
            msgs += check_quiz(item, sources) if "quiz" in item else check_socratic(item, sources, qa)
            for m in msgs:
                print(f"{f.name}:{n} {item.get('id', '?')}: {m}")
            problems += len(msgs)
    print(f"\n{total} items; {problems} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
