r"""Score a model on the Companion's fine-tuning test set, through the Companion's own Ollama.

    .venv\Scripts\python -m tools.finetune.eval_companion --model gemma3:4b
    .venv\Scripts\python -m tools.finetune.eval_companion --model companion-gemma3:4b-ft
    .venv\Scripts\python -m tools.finetune.eval_companion --model gemma3:4b --limit 30
    .venv\Scripts\python -m tools.finetune.eval_companion --model companion-gemma3:4b-ft --probe-only

Every example in finetune/dataset/companion_test.jsonl goes to the model the way
the app sends it: the same messages, through the app's own OllamaLLM client (so
its temperature, seed and context size), and for marking with the app's JSON
schema constraining the reply, as grade_answer does. Each reply is scored by
score_companion, the same code the Colab notebook uses for its before-and-after
figures.

Before scoring it reports how Ollama tokenises text for this model: Ollama 0.34.3
adds SentencePiece's leading-space marker to each piece of text for the stock
gemma3 file, which the notebook's training does not (see the notebook, step 6).

Writes finetune/results/companion-<model>-<date>.json (every reply, for
inspection) and prints a summary. On this PC's CPU each example takes 30-90 s, so
all 124 take one to three hours; --limit scores the first N.

Only the Companion's Ollama (port 11435 by default, COMPANION_OLLAMA_HOST) is used,
never another project's.
"""
from __future__ import annotations

import argparse
import datetime
import json
import pathlib
import statistics
import sys
import time

import httpx

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from companion import ai                                        # noqa: E402
from platform_core import config                                 # noqa: E402
from platform_core.models.base import ModelError                 # noqa: E402
from platform_core.models.ollama import OllamaLLM                # noqa: E402
from tools.finetune import score_companion as sc                 # noqa: E402

DATA = ROOT / "finetune" / "dataset" / "companion_test.jsonl"
RESULTS = ROOT / "finetune" / "results"
MAX_TOKENS = {"chat": 1500, "grade": 600, "socratic": 1500, "quiz": 1800}   # what the app allows each call
SCHEMAS = {"grade": ai.EXPLANATION_SCHEMA, "quiz": ai.CHAT_QUIZ_SCHEMA}        # and the JSON it asks for


def space_prefix(host: str, model: str) -> bool:
    """Does Ollama add a leading-space marker to text for this model? "\\nThe" is 3 tokens with Gemma's
    own tokeniser (<bos>, "\\n", "The") and 4 with the marker ("▁" does not merge with "\\n")."""
    r = httpx.post(f"{host}/api/generate", json={"model": model, "prompt": "\nThe", "raw": True, "stream": False,
                                                  "options": {"num_predict": 1}}, timeout=600)
    r.raise_for_status()
    return r.json()["prompt_eval_count"] == 4


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model", required=True)
    ap.add_argument("--limit", type=int, default=0, help="score only the first N examples")
    ap.add_argument("--probe-only", action="store_true", help="only report the tokeniser check")
    ap.add_argument("--data", type=pathlib.Path, default=DATA,
                    help="test file (default v1's companion_test.jsonl; v2 is finetune/dataset/companion2_test.jsonl)")
    a = ap.parse_args(argv)

    host = config.ollama_host()
    llm = OllamaLLM(host, a.model)
    if not llm.available():
        print(f"{a.model} is not installed in the Companion's Ollama at {host} (is start_ollama.bat running?)")
        return 1
    prefix = space_prefix(host, a.model)
    print(f"{a.model} at {host}: Ollama {'ADDS' if prefix else 'does not add'} a leading-space marker to text "
          f"({'differs from' if prefix else 'same as'} the notebook's training tokenisation)")
    if a.probe_only:
        return 0

    rows = [json.loads(l) for l in a.data.read_text(encoding="utf-8").splitlines() if l.strip()]
    rows = rows[:a.limit] if a.limit else rows
    results, records, seconds = [], [], []
    for i, row in enumerate(rows, 1):
        started = time.time()
        schema = SCHEMAS.get(row["task"])
        try:
            reply, error = llm.chat(row["messages"][:-1], schema=schema, max_tokens=MAX_TOKENS[row["task"]]), ""
        except ModelError as exc:
            reply, error = "", str(exc)
        seconds.append(time.time() - started)
        result = sc.score_row(row, reply)
        results.append(result)
        records.append({"question_id": row["question_id"], "task": row["task"], "covered": row.get("covered"),
                        "reply": reply, "error": error, "target": row["messages"][-1]["content"],
                        "score": result, "seconds": round(seconds[-1], 1), "stats": llm.last_stats})
        print(f"  {i}/{len(rows)} {row['task']:8s} {seconds[-1]:5.1f}s {json.dumps(result)}")

    summary = sc.summarise(results)
    summary["median_seconds"] = round(statistics.median(seconds), 2)
    print(sc.report(summary, f"{a.model} on {len(rows)} test examples (median {summary['median_seconds']} s each)"))

    RESULTS.mkdir(parents=True, exist_ok=True)
    data = "" if a.data.resolve() == DATA.resolve() else f"-{a.data.stem}"       # v1's reports keep their names
    out = RESULTS / f"companion-{a.model.replace(':', '_').replace('/', '_')}{data}-{datetime.date.today()}.json"
    out.write_text(json.dumps({"model": a.model, "host": host, "date": str(datetime.date.today()),
                               "data": a.data.resolve().relative_to(ROOT).as_posix(),
                               "examples": len(rows), "space_prefix": prefix, "summary": summary,
                               "settings": llm.settings(), "replies": records}, indent=1, ensure_ascii=False),
                   encoding="utf-8")
    print("wrote", out.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
