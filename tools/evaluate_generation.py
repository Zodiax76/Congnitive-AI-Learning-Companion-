"""Evaluate generated summaries against reference summaries (brief §14: ROUGE, BERTScore-style).

    python tools/evaluate_generation.py                  lead-3 baseline, offline engine and the local model
    python tools/evaluate_generation.py --engine offline baseline and offline engine only

For each material in evaluation/datasets/summaries.json, each system writes a summary:
    lead-3     the first three sentences of the material: the standard extractive baseline
    offline    the platform's offline engine (extractive heuristics)
    ollama     the local language model, prompted exactly as the platform prompts it (the outline step)
and each summary is scored against the reference:
    ROUGE-1, ROUGE-2, ROUGE-L    word overlap (precision, recall, F1)
    semantic                     BERTScore-style greedy matching of sentence embeddings (local model)
    faithfulness                 share of the summary's sentences the material itself supports
Results go to evaluation/results/gen-<date>.json and .md.
"""
import argparse
import json
import os
import platform
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))


def model_summary(title: str, segments: list[dict]) -> tuple[str, dict]:
    """The local model's summary, from the platform's own outline prompt and schema."""
    from companion import ai, chapters as chaptering, chunking
    from platform_core import models

    structure = chunking.analyse(segments, "")[1]
    skeleton = chaptering.skeleton(structure, segments)
    user = f"Title: {title}\n\n<material>\n{ai.render_material(segments)}\n</material>"
    t = time.time()
    outline = ai._complete("ollama", ai.OUTLINE_PROMPT, f"{ai._chapter_list(skeleton)}\n\n{user}",
                           schema=ai.outline_schema([c["id"] for c in skeleton]), max_tokens=4096)
    stats = dict(getattr(models.llm(), "last_stats", {}) or {}, seconds=round(time.time() - t, 1))
    return outline.get("summary", ""), stats


def run(args) -> dict:
    from companion import ai, evaluation as ev, offline, textmetrics as tm
    from evaluate_rag import load_material
    from platform_core import models

    if args.engine != "auto":
        os.environ["COMPANION_ENGINE"] = args.engine
    embedder = models.embedder()
    embed = embedder.embed if embedder.available() else None
    sim = ev.Similarity(embed)
    use_model = ai.engine_name() == "ollama"
    data = json.loads((ROOT / "evaluation" / "datasets" / "summaries.json").read_text(encoding="utf-8"))
    report = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "model": models.llm().name if use_model else None,
              "embedding_model": embedder.name if embed else None,
              "semantic_measure": "sentence-embedding greedy matching (BERTScore-style)" if embed else "stem F1 greedy matching",
              "machine": {"platform": platform.platform(), "processor": platform.processor()}, "materials": []}
    for m in data["materials"]:
        title, _kind, segs = load_material(m["source"])
        material = " ".join(s["text"] for s in segs)
        sentences = [s for s in tm._sentences(material)]
        systems = {"lead-3": (tm.lead_baseline(material, 3), {}),
                   "offline": (offline.study_pack(title, segs)["analysis"]["summary"], {})}
        if use_model:
            print(f"{m['name']}: asking {models.llm().name} for a summary (a few minutes on this CPU)…", flush=True)
            systems["ollama"] = model_summary(title, segs)
        rows = {}
        for name, (summary, stats) in systems.items():
            claims = tm._sentences(summary)
            support = sim.matrix(claims, sentences).max(axis=1) if claims else []
            rows[name] = {"summary": summary, "words": len(summary.split()), **tm.rouge(summary, m["reference"]),
                          "semantic": tm.embed_score(summary, m["reference"], sim),
                          "faithfulness": round(float(sum(s >= sim.threshold for s in support)) / len(claims), 4) if claims else None,
                          "model_stats": stats}
            print(f"  {name}: ROUGE-L F {rows[name]['rougeL']['f']} semantic F {rows[name]['semantic']['f']}", flush=True)
        report["materials"].append({"name": m["name"], "title": title, "reference_words": len(m["reference"].split()),
                                    "systems": rows})
    report["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    return report


def markdown(report: dict) -> str:
    lines = [f"# Summary evaluation — {report['started']}", "",
             f"Model: {report['model'] or 'not running'} · embedding model: {report['embedding_model'] or 'none'} · "
             f"semantic score: {report['semantic_measure']}", ""]
    for m in report["materials"]:
        lines += [f"## {m['name']} — {m['title']}", "", f"Reference: {m['reference_words']} words.", "",
                  "| System | Words | ROUGE-1 F | ROUGE-2 F | ROUGE-L F | ROUGE-L R | Semantic P | Semantic R | Semantic F | Faithfulness |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for name, r in m["systems"].items():
            lines.append(f"| {name} | {r['words']} | {r['rouge1']['f']} | {r['rouge2']['f']} | {r['rougeL']['f']} | {r['rougeL']['r']} | "
                         f"{r['semantic']['p']} | {r['semantic']['r']} | {r['semantic']['f']} | {r['faithfulness']} |")
        lines.append("")
        for name, r in m["systems"].items():
            lines += [f"**{name}:** {r['summary']}", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--engine", choices=["auto", "ollama", "offline"], default="auto")
    parser.add_argument("--out", default=str(ROOT / "evaluation" / "results"))
    args = parser.parse_args()
    report = run(args)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"gen-{time.strftime('%Y%m%d-%H%M')}"
    (out / f"{stem}.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / f"{stem}.md").write_text(markdown(report), encoding="utf-8")
    print(markdown(report))
    print(f"\nWritten: {out / stem}.json and .md")
