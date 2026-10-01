"""Benchmark a local LLM on the bundled lecture through the app's real study-kit pipeline.

    .venv\\Scripts\\python tools\\benchmark_models.py gemma3:4b [qwen3:4b ...]

Needs the project's Ollama running (start_ollama.bat) with the models pulled. For each model it
reports time per request, how many locators the model wrote and how many it invented, what the
repair step had to fix, and saves the full study kit to tools/benchmark-<model>.json for reading.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_one(model: str) -> dict:
    os.environ.update(COMPANION_LLM=model, COMPANION_ENGINE="ollama", COMPANION_EMBED_MODEL="",
                      COMPANION_DATA_DIR=tempfile.mkdtemp(prefix="companion-bench-"))
    sys.path.insert(0, str(ROOT))
    from companion import ai
    from services.learning.pipeline import sample_segments

    calls, raw = [], []
    real = ai._generate
    names = {id(v): k for k, v in vars(ai).items() if k.endswith("_SCHEMA")}

    def timed(messages, *, schema=None, max_tokens=4096):
        started = time.time()
        out = real(messages, schema=schema, max_tokens=max_tokens)
        calls.append({"request": names.get(id(schema), "text"), "seconds": round(time.time() - started, 1), "chars": len(out)})
        raw.append(out)
        return out

    ai._generate = timed
    title, segments = sample_segments()
    allowed = {ai.locator(s) for s in segments}
    started = time.time()
    pack, engine = ai.study_pack(title, segments)
    written = [loc for r in raw for loc in re.findall(r"\[\d+:\d{2}(?::\d{2})?\]", r)]
    a = pack["analysis"]
    return {
        "model": model, "engine": engine, "total_seconds": round(time.time() - started, 1), "calls": calls,
        "locators_written": len(written), "locators_invented": sum(1 for loc in written if loc not in allowed),
        "repairs": pack["provenance"].get("repairs"),
        "counts": {"concepts": len(a["concepts"]), "glossary": len(a["glossary"]), "relations": len(a["relations"]),
                   "chapters": len(a["sections"]), "quiz": len(pack["quiz"]), "flashcards": len(pack["flashcards"])},
        "study_kit": {"summary": a["summary"], "chapters": a["sections"], "key_points": a["key_takeaways"],
                      "concepts": a["concepts"], "relations": a["relations"],
                      "quiz": [{k: q[k] for k in ("bloom", "question", "options", "answer_index", "explanation")}
                               for q in pack["quiz"]]},
    }


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--one":
        result = run_one(sys.argv[2])
        out = ROOT / "tools" / f"benchmark-{sys.argv[2].replace(':', '_')}.json"
        out.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
        summary = {k: result[k] for k in ("model", "engine", "total_seconds", "locators_written", "locators_invented",
                                          "repairs", "counts")}
        print(json.dumps(summary, indent=1))
    else:
        # One process per model, so each starts from a clean import of the app.
        for model in sys.argv[1:] or ["gemma3:4b"]:
            subprocess.run([sys.executable, __file__, "--one", model], check=False)
