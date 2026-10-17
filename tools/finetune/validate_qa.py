r"""Validate authored Q/A (finetune/dataset/qa_authored.jsonl) against the source passages.

    .venv\Scripts\python tools\finetune\validate_qa.py finetune\dataset\qa_authored.jsonl

Checks: ids unique; every passage exists; every [P:id] citation is listed and every listed passage
cited; every number in an answer appears in a passage it cites; grades are complete and 0-100.
"""
import json, re, sys
src = {json.loads(l)["id"]: json.loads(l) for l in open("finetune/dataset/sources.jsonl", encoding="utf-8")}
path = sys.argv[1]
problems, n, g, ids = [], 0, 0, set()
for line in open(path, encoding="utf-8"):
    if not line.strip():
        continue
    q = json.loads(line); n += 1; g += len(q["grades"])
    if q["id"] in ids: problems.append((q["id"], "duplicate id"))
    ids.add(q["id"])
    for p in q["passages"]:
        if p not in src: problems.append((q["id"], "unknown passage", p))
    cited = re.findall(r"\[P:([a-z0-9-]+)\]", q["answer"])
    if not cited: problems.append((q["id"], "answer cites nothing"))
    for c in cited:
        if c not in q["passages"]: problems.append((q["id"], "cites unlisted", c))
    for p in q["passages"]:
        if p not in cited: problems.append((q["id"], "listed but not cited", p))
    text = " ".join(src[p]["text"] for p in q["passages"] if p in src).replace(",", "")
    for num in re.findall(r"\d[\d,.]*\d|\d", re.sub(r"\[P:[^\]]+\]", "", q["answer"])):
        if num.replace(",", "") not in text:
            problems.append((q["id"], "number not in its passages", num))
    for gr in q["grades"]:
        if not (0 <= gr["score"] <= 100): problems.append((q["id"], "score out of range"))
        for k in ("response", "strengths", "gaps", "feedback"):
            if k not in gr: problems.append((q["id"], "grade missing", k))
    for k in ("question", "answer", "model_answer", "topic"):
        if not q.get(k): problems.append((q["id"], "missing", k))
print(f"{n} questions, {g} graded responses; problems: {problems or 'none'}")
