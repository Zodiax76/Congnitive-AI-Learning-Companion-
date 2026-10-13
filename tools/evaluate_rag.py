"""Evaluate the RAG pipeline on the datasets in evaluation/datasets (brief §6).

    python tools/evaluate_rag.py                        local AI if it's running, else offline
    python tools/evaluate_rag.py --engine offline       retrieval and the extractive engine only
    python tools/evaluate_rag.py --no-embed             BM25 only, no embedding model
    python tools/evaluate_rag.py --judge                also have the local model judge each claim
    python tools/evaluate_rag.py --rerank none          leave out the re-ranked modes (default: both re-rankers)

Each dataset's material is chunked and embedded exactly as the RAG service does it, then:
1. retrieval is measured for each mode (bm25, dense, hybrid) on its own, independent of generation;
2. every question is answered by the full pipeline (hybrid retrieval → context → model → citations),
   and the answers are measured.
Results go to evaluation/results/rag-<engine>-<date>.json and a Markdown summary beside it.
"""
import argparse
import json
import os
import platform
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))


def load_material(source: str) -> tuple[str, str, list[dict]]:
    """(title, source_type, segments) for a dataset's source."""
    if source.startswith("sample:"):
        from services.learning.pipeline import sample_segments

        title, segs = sample_segments(source.split(":", 1)[1])
        return title, "sample", segs
    if source == "pdf:tests/sample_docs.py:lecture_notes_pdf":
        from companion import pdfdoc
        from sample_docs import lecture_notes_pdf

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "notes.pdf"
            path.write_bytes(lecture_notes_pdf())
            segs, _ = pdfdoc.extract(path)
        return "Computer Networks: Transport Layer", "pdf", segs
    raise SystemExit(f"unknown dataset source {source}")


def evidence_text(passages: list[dict], q: dict) -> str:
    """The source evidence for a question: every passage that contains one of its locators."""
    from companion import evaluation as ev
    return "\n".join(p["text"] for p in passages if any(ev.contains(p, e) for e in q.get("evidence", [])))


def summarise_answers(rows: list[dict]) -> dict:
    from companion import evaluation as ev, textmetrics
    scoped = [a for a in rows if a["kind"] != "out_of_scope"]
    oos = [a for a in rows if a["kind"] == "out_of_scope"]
    classes = [a.get("hallucination_class") for a in scoped]
    return {
        "faithfulness": ev.mean(a["faithfulness"] for a in scoped),
        "unsupported_sentence_rate": ev.mean(float(a["unsupported_sentence"]) for a in scoped),
        "correctness": ev.mean(a["correctness"] for a in scoped),
        "key_term_recall": ev.mean(a["key_term_recall"] for a in scoped),
        "context_recall": ev.mean(a.get("context_recall") for a in scoped),
        "citation_precision": ev.mean(a["citation_precision"] for a in scoped),
        "citation_support": ev.mean(a["citation_support"] for a in scoped),
        "false_abstention_rate": ev.mean(float(a["false_abstention"]) for a in scoped),
        "abstention_accuracy": ev.mean(float(a["correct_abstention"]) for a in oos),
        "general_answer_cited_rate": ev.mean(float(a.get("general_answer_cited", False)) for a in oos),
        "judge_supported": ev.mean(a.get("judge_supported") for a in scoped),
        "hallucination_classes": {c: classes.count(c) for c in textmetrics.CLASSES} | {"Declined": classes.count(None)},
        "mean_seconds": ev.mean(a.get("seconds") for a in rows),
        "mean_retrieval_seconds": ev.mean(a.get("retrieval_seconds") for a in rows),
        "mean_generation_seconds": ev.mean(a.get("generation_seconds") for a in rows),
    }


def hallucination_csv(report: dict) -> str:
    """The brief's hallucination dataset: Question, Expected Answer, Source Evidence, AI Answer, and its class."""
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["dataset", "id", "question", "expected_answer", "source_evidence", "ai_answer", "class", "faithfulness"])
    for d in report["datasets"]:
        for a in d["answer_rows"]:
            if a["kind"] == "out_of_scope":
                continue
            w.writerow([d["name"], a["id"], a["question"], a.get("expected", ""), a.get("evidence_text", ""), a["reply"],
                        a.get("hallucination_class") or "Declined", a.get("faithfulness")])
    return buf.getvalue()


def run(args) -> dict:
    from companion import ai, chunking, evaluation as ev, graph as kg, offline, retrieval
    from platform_core import models

    if args.engine != "auto":
        os.environ["COMPANION_ENGINE"] = args.engine
    embedder = models.embedder()
    embed = embedder.embed if (not args.no_embed and embedder.available()) else None
    from platform_core.models import rerank as rr
    rerankers = {}
    if args.rerank in ("both", "ce") and rr.installed():
        rerankers["ce"] = rr.CrossEncoderReranker()
    if args.rerank in ("both", "lex"):
        rerankers["lex"] = rr.LexicalReranker()
    engine = ai.engine_name()
    sim = ev.Similarity(embed)
    report = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "engine": engine,
              "model": models.llm().name if engine == "ollama" else "offline heuristics",
              "embedding_model": embedder.name if embed else None, "k": args.k,
              "rerankers": {tag: r.name for tag, r in rerankers.items()}, "rerank_candidates": retrieval.CANDIDATES,
              "support_measure": "embedding cosine >= %.2f" % ev.SUPPORT_COSINE if embed else "stem F1 >= %.2f" % ev.SUPPORT_F1,
              "machine": {"platform": platform.platform(), "processor": platform.processor(), "python": platform.python_version()},
              "datasets": []}
    files = sorted((ROOT / "evaluation" / "datasets").glob("*.json"))
    for f in files:
        data = json.loads(f.read_text(encoding="utf-8"))
        if args.only and data["name"] not in args.only:
            continue
        if "source" not in data or "questions" not in data:   # e.g. summaries.json, for evaluate_generation.py
            continue
        title, source_type, segs = load_material(data["source"])
        t0 = time.time()
        chunks, structure = chunking.analyse(segs, source_type, 1, f"doc-{data['name']}", embed=embed)
        passages = [{"title": title, "lesson_id": 1, **chunking.public(c)} for c in chunks]
        vectors = list(embed([chunking.embedding_text(c) for c in chunks])) if embed else [None] * len(chunks)
        index_seconds = time.time() - t0
        print(f"{data['name']}: {len(passages)} passages ({structure['segmentation']}, {structure['method']}) "
              f"in {index_seconds:.1f}s", flush=True)
        questions = data["questions"]
        in_scope = [q for q in questions if q["kind"] != "out_of_scope"]
        # The lesson's knowledge graph, as the platform builds it (brief section 9), for graph-aided retrieval.
        lesson_graph = offline.study_pack(title, segs, structure)["analysis"]["graph"]

        # 1. retrieval on its own; "+ce" / "+lex": the top retrieval.CANDIDATES re-ranked to k (phase 17)
        modes = ["bm25", "bm25+graph"] + (["dense", "hybrid", "hybrid+graph"] if embed else [])
        bases = ["bm25"] + (["hybrid"] if embed else [])
        modes += [f"{b}+{tag}" for b in bases for tag in rerankers]
        retrieval_rows = {m: [] for m in modes}
        for q in in_scope:
            qv = embed([q["question"]])[0] if embed else None
            expanded, _named = kg.expand_query(q["question"], lesson_graph)
            for m in modes:
                t = time.time()
                base, extra = m.split("+")[0], (m.split("+") + [""])[1]
                if extra in rerankers:
                    candidates, _ = retrieval.rank(q["question"], passages, vectors, qv, k=retrieval.CANDIDATES, mode=base)
                    hits, _info = retrieval.rerank(q["question"], candidates, args.k, rerankers[extra])
                else:
                    hits, _ = retrieval.rank(q["question"], passages, vectors, qv, k=args.k, mode=base,
                                             lexical_query=expanded if extra == "graph" else None)
                row = ev.retrieval_metrics(hits, q["evidence"], args.k)
                for cut in (1, 3):   # small documents have few passages: precision at k=6 mostly measures k
                    m1 = ev.retrieval_metrics(hits, q["evidence"], cut)
                    row[f"precision@{cut}"], row[f"recall@{cut}"] = m1["precision"], m1["recall"]
                row.update(id=q["id"], kind=q["kind"], seconds=time.time() - t,
                           context_relevance=ev.context_relevance(q["question"], hits, sim))
                retrieval_rows[m].append(row)
        summary_retrieval = {m: {k: ev.mean(r[k] for r in rows) for k in
                                 ("precision@1", "precision@3", "precision", "recall@1", "recall@3", "recall", "hit", "mrr",
                                  "context_precision", "context_relevance")}
                             | {"paraphrase_recall": ev.mean(r["recall"] for r in rows if r["kind"] == "paraphrase")}
                             for m, rows in retrieval_rows.items()}

        # 2. the full pipeline
        mode = "hybrid" if embed else "bm25"

        def retriever(question, k, lexical_query=None):
            qv = embed([question])[0] if embed else None
            return retrieval.rank(question, passages, vectors, qv, k=k, mode=mode, lexical_query=lexical_query)[0]

        answers = []
        sources = [{"lesson_id": 1, "title": title, "segments": segs}]
        for q in questions:
            t = time.time()
            result = ai.answer_question(q["question"], sources, [], retrieve=retriever, k=args.k, with_text=True,
                                        graph=lesson_graph, graph_expand=args.graph,
                                        reranker=rerankers.get(args.pipeline_rerank) if args.pipeline_rerank else None)
            row = ev.answer_metrics(result, q, sim, evidence_text(passages, q))
            row.update(id=q["id"], kind=q["kind"], question=q["question"], reply=result["reply"], engine=result["engine"],
                       expected=q.get("expected", ""), evidence_text=evidence_text(passages, q),
                       seconds=round(time.time() - t, 2), retrieval_seconds=result["seconds"]["retrieval"],
                       generation_seconds=result["seconds"]["generation"],
                       cited=[s["loc"] for s in result["sources"]], invalid_citations=result["invalid_citations"])
            if args.judge and q["kind"] != "out_of_scope" and engine == "ollama":
                context = "\n\n".join(p["text"] for p in result["retrieved"])
                verdicts = ev.judge_claims(q["question"], result["reply"], context)
                row["judge"] = verdicts
                row["judge_supported"] = (sum(v["verdict"] == "supported" for v in verdicts) / len(verdicts)) if verdicts else None
            answers.append(row)
            print(f"  {q['id']} {row.get('faithfulness')} {row['seconds']}s", flush=True)
        oos = [a for a in answers if a["kind"] == "out_of_scope"]
        summary_answers = summarise_answers(answers)
        report["datasets"].append({"name": data["name"], "title": title, "passages": len(passages),
                                   "segmentation": structure["segmentation"], "index_seconds": round(index_seconds, 2),
                                   "questions": len(questions), "in_scope": len(in_scope), "out_of_scope": len(oos),
                                   "retrieval": summary_retrieval, "pipeline_mode": mode, "answers": summary_answers,
                                   "retrieval_rows": retrieval_rows, "answer_rows": answers})
    report["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    return report


def rescore(args) -> dict:
    """Recompute the answer metrics of a saved run with the current metric code. Retrieval is
    deterministic, so each answer's context is rebuilt exactly; the saved replies are reused."""
    from companion import chunking, evaluation as ev, rag, retrieval
    from platform_core import models

    old = json.loads(Path(args.rescore).read_text(encoding="utf-8"))
    embedder = models.embedder()
    embed = embedder.embed if (old.get("embedding_model") and embedder.available()) else None
    sim = ev.Similarity(embed)
    for d in old["datasets"]:
        data = json.loads((ROOT / "evaluation" / "datasets" / f"{d['name']}.json").read_text(encoding="utf-8"))
        questions = {q["id"]: q for q in data["questions"]}
        title, source_type, segs = load_material(data["source"])
        chunks, _ = chunking.analyse(segs, source_type, 1, f"doc-{d['name']}", embed=embed)
        passages = [{"title": title, "lesson_id": 1, **chunking.public(c)} for c in chunks]
        vectors = list(embed([chunking.embedding_text(c) for c in chunks])) if embed else [None] * len(chunks)
        for row in d["answer_rows"]:
            q = questions[row["id"]]
            qv = embed([q["question"]])[0] if embed else None
            hits = retrieval.rank(q["question"], passages, vectors, qv, k=old["k"], mode=d["pipeline_mode"])[0]
            _context, numbered = rag.build_context(hits)
            result = {"reply": row["reply"], "retrieved": numbered, "covered": not ev.ABSTAIN.search(row["reply"]) or None,
                      "sources": [n for n in numbered if n["loc"] in row.get("cited", [])]}
            row.update(ev.answer_metrics(result, q, sim, evidence_text(passages, q)))
            row.update(expected=q.get("expected", ""), evidence_text=evidence_text(passages, q))
        d["answers"].update({k: v for k, v in summarise_answers(d["answer_rows"]).items()
                             if not k.startswith("mean_") and (k != "judge_supported" or v is not None)})
    old["rescored"] = time.strftime("%Y-%m-%d %H:%M:%S")
    return old


def markdown(report: dict) -> str:
    lines = [f"# RAG evaluation — {report['engine']} ({report['model']})", "",
             f"{report['started']} · embedding model: {report['embedding_model'] or 'none (BM25 only)'} · k = {report['k']} · "
             f"support measured by {report['support_measure']}", ""]
    for d in report["datasets"]:
        lines += [f"## {d['name']} — {d['title']}", "",
                  f"{d['passages']} passages ({d['segmentation']} segmentation), {d['in_scope']} questions with evidence, "
                  f"{d['out_of_scope']} out of scope.", "", "### Retrieval (independent of generation)", "",
                  "| Mode | P@1 | P@3 | P@k | R@1 | R@3 | R@k | MRR | Context precision | Context relevance | Paraphrase recall |",
                  "|---|---|---|---|---|---|---|---|---|---|---|"]
        for m, r in d["retrieval"].items():
            lines.append(f"| {m} | {r['precision@1']} | {r['precision@3']} | {r['precision']} | {r['recall@1']} | {r['recall@3']} | "
                         f"{r['recall']} | {r['mrr']} | {r['context_precision']} | {r['context_relevance']} | {r['paraphrase_recall']} |")
        a = d["answers"]
        lines += ["", f"### Answers (full pipeline, {d['pipeline_mode']} retrieval)", "", "| Metric | Value |", "|---|---|"]
        for k, v in a.items():
            if k != "hallucination_classes":
                lines.append(f"| {k.replace('_', ' ')} | {v} |")
        if a.get("hallucination_classes"):
            lines += ["", "### Hallucination classes (brief §14)", "", "| Class | Answers |", "|---|---|"]
            lines += [f"| {c} | {n} |" for c, n in a["hallucination_classes"].items()]
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--engine", choices=["auto", "ollama", "offline"], default="auto")
    parser.add_argument("--no-embed", action="store_true")
    parser.add_argument("--judge", action="store_true")
    parser.add_argument("--graph", action="store_true", help="graph-aided retrieval in the full pipeline")
    parser.add_argument("--rescore", help="re-measure the answers of a previous results JSON (no generation)")
    parser.add_argument("--k", type=int, default=6)
    parser.add_argument("--rerank", choices=["both", "ce", "lex", "none"], default="both",
                        help="re-ranked retrieval modes to measure (ce needs the model in models/)")
    parser.add_argument("--pipeline-rerank", choices=["ce", "lex"], help="re-rank in the full pipeline too")
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--out", default=str(ROOT / "evaluation" / "results"))
    args = parser.parse_args()
    report = rescore(args) if args.rescore else run(args)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"rag-{report['engine']}-{'embed' if report['embedding_model'] else 'bm25'}-{time.strftime('%Y%m%d-%H%M')}"
    (out / f"{stem}.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / f"{stem}.md").write_text(markdown(report), encoding="utf-8")
    (out / f"{stem}-hallucination.csv").write_text(hallucination_csv(report), encoding="utf-8")
    print(markdown(report))
    print(f"\nWritten: {out / stem}.json and .md")
