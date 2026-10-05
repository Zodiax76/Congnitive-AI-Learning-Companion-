"""Performance, hardware and model benchmark (brief §14).

    python tools/benchmark.py                 every stage, with the local models
    python tools/benchmark.py --questions 3   fewer RAG questions (each takes ~20-60 s on this CPU)
    python tools/benchmark.py --skip-whisper  leave out speech-to-text

Stages, each timed on its own while a sampler records the hardware every second:
    transcription    faster-whisper on an 8-minute lecture recording (synthesised from the sample lecture's
                     script by Windows' speech synthesiser, so the word error rate can be measured against it)
    pdf_extraction   the PDF layout analysis on the sample lecture notes
    chunk_embed      segmentation, chunking and embedding of the lecture, as the RAG service indexes it
    retrieval        hybrid retrieval for each evaluation question (with and without embedding the query)
    rag_answer       the full answer: retrieval → context → the local model → citations
Hardware: CPU %, system and process RAM (this process and Ollama's), GPU utilisation and VRAM
(nvidia-smi), disk used by the models and data. Model: tokens/s, time to first token, prompt and
output tokens, total generation time, from Ollama's own counters.
Results go to evaluation/results/bench-<date>.json and .md.
"""
import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
ASSETS = ROOT / "evaluation" / "bench-assets"


# ---------------------------------------------------------------- hardware

def gpu_reading() -> dict | None:
    if not shutil.which("nvidia-smi"):
        return None
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total,name",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5).stdout
        util, used, total, name = [x.strip() for x in out.splitlines()[0].split(",")]
        num = lambda v: float(v) if v.replace(".", "", 1).isdigit() else None  # noqa: E731  (old cards report [N/A])
        return {"util": num(util), "vram_mb": num(used), "vram_total_mb": num(total), "name": name}
    except Exception:
        return None


def ollama_rss_mb() -> float:
    """Ollama and its model runners (llama-server child processes), which hold the models in memory."""
    seen, total = set(), 0.0
    for p in psutil.process_iter(["name"]):
        if "ollama" in (p.info["name"] or "").lower():
            try:
                for q in [p, *p.children(recursive=True)]:
                    if q.pid not in seen:
                        seen.add(q.pid)
                        total += q.memory_info().rss
            except psutil.Error:
                continue
    return total / 2**20


class Sampler(threading.Thread):
    """One reading a second, tagged with the stage that was running."""

    def __init__(self):
        super().__init__(daemon=True)
        self.stage, self.samples, self.stop = "idle", [], threading.Event()
        self.me = psutil.Process()
        psutil.cpu_percent(None)

    def run(self):
        while not self.stop.wait(1.0):
            gpu = gpu_reading()
            self.samples.append({"stage": self.stage, "t": time.time(), "cpu": psutil.cpu_percent(None),
                                 "ram_used_mb": (psutil.virtual_memory().total - psutil.virtual_memory().available) / 2**20,
                                 "process_mb": self.me.memory_info().rss / 2**20, "ollama_mb": ollama_rss_mb(),
                                 "gpu_util": gpu["util"] if gpu else None, "vram_mb": gpu["vram_mb"] if gpu else None})

    def summary(self, stage: str) -> dict:
        rows = [s for s in self.samples if s["stage"] == stage]
        if not rows:
            return {}

        def stat(key, fn):
            vals = [r[key] for r in rows if r[key] is not None]
            return round(fn(vals), 1) if vals else None
        mean = lambda v: sum(v) / len(v)  # noqa: E731
        return {"samples": len(rows), "cpu_mean": stat("cpu", mean), "cpu_max": stat("cpu", max),
                "ram_used_max_mb": stat("ram_used_mb", max), "process_max_mb": stat("process_mb", max),
                "ollama_max_mb": stat("ollama_mb", max), "gpu_util_mean": stat("gpu_util", mean),
                "gpu_util_max": stat("gpu_util", max), "vram_max_mb": stat("vram_mb", max)}


def dir_mb(path: Path) -> float | None:
    if not path.exists():
        return None
    return round(sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) / 2**20, 1)


def machine() -> dict:
    gpu = gpu_reading()
    cpu_name = platform.processor()
    try:
        cpu_name = subprocess.run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"],
                                  capture_output=True, text=True, timeout=15).stdout.strip() or cpu_name
    except Exception:
        pass
    return {"os": platform.platform(), "cpu": cpu_name, "cores": psutil.cpu_count(logical=False),
            "threads": psutil.cpu_count(), "ram_gb": round(psutil.virtual_memory().total / 2**30, 1),
            "gpu": gpu["name"] if gpu else None, "vram_gb": round(gpu["vram_total_mb"] / 1024, 1) if gpu and gpu["vram_total_mb"] else None,
            "python": platform.python_version()}


# ---------------------------------------------------------------- speech

def word_error_rate(hypothesis: str, reference: str) -> float:
    """Word-level Levenshtein distance over the reference length, on lower-cased words."""
    h = re.findall(r"[a-z0-9']+", hypothesis.lower())
    r = re.findall(r"[a-z0-9']+", reference.lower())
    prev = list(range(len(h) + 1))
    for i, rw in enumerate(r, 1):
        cur = [i]
        for j, hw in enumerate(h, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (rw != hw)))
        prev = cur
    return round(prev[-1] / len(r), 4) if r else 0.0


def ensure_recording() -> Path | None:
    """An 8-minute recording of the sample lecture, synthesised once with Windows' System.Speech."""
    from evaluate_rag import load_material

    wav, txt = ASSETS / "intro_to_ml.wav", ASSETS / "intro_to_ml.txt"
    ASSETS.mkdir(parents=True, exist_ok=True)
    if not txt.exists():
        _t, _k, segs = load_material("sample:intro_to_ml")
        txt.write_text(" ".join(s["text"] for s in segs), encoding="utf-8")
    if not wav.exists() and platform.system() == "Windows":
        script = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                  "$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, "
                  "[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono); "
                  f"$s.SetOutputToWaveFile('{wav}', $f); $s.Speak([IO.File]::ReadAllText('{txt}')); $s.Dispose()")
        subprocess.run(["powershell", "-NoProfile", "-Command", script], timeout=900)
    return wav if wav.exists() else None


# ---------------------------------------------------------------- run

def run(args) -> dict:
    from companion import ai, chunking, evaluation as ev, pdfdoc, retrieval, transcript
    from evaluate_rag import load_material
    from platform_core import models
    from sample_docs import lecture_notes_pdf

    report = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "machine": machine(), "stages": {}}
    sampler = Sampler()
    sampler.start()
    stages = report["stages"]

    def stage(name):
        sampler.stage = name
        return time.time()

    # transcription
    if not args.skip_whisper:
        wav = ensure_recording()
        whisper = models.transcriber()
        if wav and whisper.available():
            import wave
            with wave.open(str(wav)) as w:
                audio_s = w.getnframes() / w.getframerate()
            print(f"transcription: {audio_s:.0f} s of audio with faster-whisper {whisper.size}…", flush=True)
            t = stage("transcription")
            segs, info = whisper.transcribe(wav)
            seconds = time.time() - t
            text = " ".join(s["text"] for s in segs)
            stages["transcription"] = {"model": f"faster-whisper {whisper.size} (CPU, int8)", "audio_seconds": round(audio_s, 1),
                                       "seconds": round(seconds, 1), "real_time_factor": round(seconds / audio_s, 3),
                                       "segments": len(segs), "words": len(text.split()),
                                       "word_error_rate": word_error_rate(text, (ASSETS / "intro_to_ml.txt").read_text(encoding="utf-8"))}
            t = stage("transcript_processing")
            processed, _speech = transcript.process(segs, "whisper")
            stages["transcript_processing"] = {"seconds": round(time.time() - t, 3), "segments_in": len(segs), "segments_out": len(processed)}
        else:
            stages["transcription"] = {"skipped": "no recording or Whisper model"}

    # PDF extraction
    with tempfile.TemporaryDirectory() as tmp:
        pdf = Path(tmp) / "notes.pdf"
        pdf.write_bytes(lecture_notes_pdf())
        t = stage("pdf_extraction")
        for _ in range(5):
            segs_pdf, _meta = pdfdoc.extract(pdf)
        stages["pdf_extraction"] = {"pages": max(s.get("page") or 0 for s in segs_pdf), "segments": len(segs_pdf),
                                    "seconds_per_document": round((time.time() - t) / 5, 3)}

    # chunking and embedding
    embedder = models.embedder()
    embed = embedder.embed if embedder.available() else None
    title, kind, segs = load_material("sample:intro_to_ml")
    t = stage("chunk_embed")
    chunks, structure = chunking.analyse(segs, kind, 1, "doc-bench", embed=embed)
    segment_s = time.time() - t
    t2 = time.time()
    vectors = list(embed([chunking.embedding_text(c) for c in chunks])) if embed else [None] * len(chunks)
    embed_s = time.time() - t2
    stages["chunk_embed"] = {"embedding_model": embedder.name if embed else None, "passages": len(chunks),
                             "segmentation_seconds": round(segment_s, 2), "embedding_seconds": round(embed_s, 2),
                             "ms_per_passage": round(1000 * embed_s / len(chunks), 1) if chunks else None,
                             "words": sum(len(s["text"].split()) for s in segs)}
    passages = [{"title": title, "lesson_id": 1, **chunking.public(c)} for c in chunks]

    # retrieval
    data = json.loads((ROOT / "evaluation" / "datasets" / "ml_intro.json").read_text(encoding="utf-8"))
    questions = [q for q in data["questions"] if q["kind"] != "out_of_scope"]
    t = stage("retrieval")
    lexical, full = [], []
    for q in questions:
        a = time.time()
        qv = embed([q["question"]])[0] if embed else None
        b = time.time()
        retrieval.rank(q["question"], passages, vectors, qv, k=6, mode="hybrid" if embed else "bm25")
        c = time.time()
        full.append(c - a)
        lexical.append(c - b)
    stages["retrieval"] = {"questions": len(questions), "mean_ms_with_query_embedding": round(1000 * sum(full) / len(full), 1),
                           "mean_ms_ranking_only": round(1000 * sum(lexical) / len(lexical), 2)}

    # the full answer with the local model
    llm = models.llm()
    if ai.engine_name() == "ollama" and args.questions:
        rows = []

        def retriever(question, k, lexical_query=None):
            qv = embed([question])[0] if embed else None
            return retrieval.rank(question, passages, vectors, qv, k=k, mode="hybrid" if embed else "bm25",
                                  lexical_query=lexical_query)[0]
        # Ollama keeps the prompts it has read (a KV cache) and reuses a matching prefix, so the same question
        # asked again starts answering almost at once. Each question is asked twice: "cold", with a unique
        # first line so nothing can be reused (the honest worst case), then "repeat", the same prompt again.
        original = ai.CHAT_PROMPT
        for phase in ("cold", "repeat"):
            stage(f"rag_answer_{phase}")
            for q in questions[: args.questions]:
                if phase == "cold":
                    ai.CHAT_PROMPT = f"(benchmark run {uuid.uuid4().hex})\n{original}"
                    q["_prompt"] = ai.CHAT_PROMPT
                else:
                    ai.CHAT_PROMPT = q["_prompt"]
                a = time.time()
                result = ai.answer_question(q["question"], [{"lesson_id": 1, "title": title, "segments": segs}], [], retrieve=retriever)
                st = dict(getattr(llm, "last_stats", {}) or {})
                rows.append({"id": q["id"], "phase": phase, "total_s": round(time.time() - a, 2), "retrieval_s": result["seconds"]["retrieval"],
                             "generation_s": result["seconds"]["generation"], **{f"model_{k}": v for k, v in st.items()}})
                print(f"  {phase} {q['id']}: {rows[-1]['total_s']} s, {st.get('tokens_per_s')} tok/s, TTFT {st.get('ttft_s')} s", flush=True)
        ai.CHAT_PROMPT = original
        keys = ["total_s", "retrieval_s", "generation_s", "model_ttft_s", "model_tokens_per_s", "model_prompt_tokens",
                "model_output_tokens", "model_prompt_tokens_per_s", "model_load_s"]
        stages["rag_answer"] = {"model": llm.name, "questions": len(rows) // 2, "rows": rows,
                                **{phase: {"mean": {k: ev.mean(r.get(k) for r in rows if r["phase"] == phase) for k in keys},
                                           "max": {k: max((r.get(k) or 0) for r in rows if r["phase"] == phase) for k in keys}}
                                   for phase in ("cold", "repeat")}}
    else:
        stages["rag_answer"] = {"skipped": "the local model isn't running"}

    sampler.stage = "idle"
    sampler.stop.set()
    sampler.join(3)
    report["hardware"] = {name: sampler.summary(name) for name in [*stages, "rag_answer_cold", "rag_answer_repeat"]
                          if name != "rag_answer"}
    report["disk_mb"] = {"whisper_models": dir_mb(ROOT / "models"),
                         "ollama_models": dir_mb(Path(os.environ.get("OLLAMA_MODELS", ROOT.parent / "CognitiveCompanion-env" / "ollama-models"))),
                         "platform_data": dir_mb(ROOT / "data")}
    report["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    return report


def markdown(r: dict) -> str:
    m, s = r["machine"], r["stages"]
    lines = [f"# Benchmark — {r['started']}", "",
             f"{m['cpu']} ({m['cores']} cores, {m['threads']} threads) · {m['ram_gb']} GB RAM · GPU {m['gpu']} ({m['vram_gb']} GB) · {m['os']}", "",
             "## Latency by stage", "", "| Stage | Result |", "|---|---|"]
    for name, v in s.items():
        shown = {k: (val["mean"] if isinstance(val, dict) and "mean" in val else val) for k, val in v.items() if k not in ("rows", "max")}
        lines.append(f"| {name} | {json.dumps(shown, ensure_ascii=False)} |")
    lines += ["", "## Hardware by stage", "",
              "| Stage | CPU mean % | CPU max % | RAM used max (MB) | This process max (MB) | Ollama max (MB) | GPU mean % | VRAM max (MB) |",
              "|---|---|---|---|---|---|---|---|"]
    for name, h in r["hardware"].items():
        if h:
            lines.append(f"| {name} | {h['cpu_mean']} | {h['cpu_max']} | {h['ram_used_max_mb']} | {h['process_max_mb']} | "
                         f"{h['ollama_max_mb']} | {h['gpu_util_mean']} | {h['vram_max_mb']} |")
    lines += ["", f"Disk: {json.dumps(r['disk_mb'])}", ""]
    if s.get("rag_answer", {}).get("rows"):
        lines += ["## Model performance per answer", "", "| Question | Prompt | Total s | Retrieval s | Generation s | TTFT s | Tokens/s | Prompt tokens | Output tokens |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for row in s["rag_answer"]["rows"]:
            lines.append(f"| {row['id']} | {row['phase']} | {row['total_s']} | {row['retrieval_s']} | {row['generation_s']} | {row.get('model_ttft_s')} | "
                         f"{row.get('model_tokens_per_s')} | {row.get('model_prompt_tokens')} | {row.get('model_output_tokens')} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--questions", type=int, default=6)
    parser.add_argument("--skip-whisper", action="store_true")
    parser.add_argument("--out", default=str(ROOT / "evaluation" / "results"))
    args = parser.parse_args()
    report = run(args)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"bench-{time.strftime('%Y%m%d-%H%M')}"
    (out / f"{stem}.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / f"{stem}.md").write_text(markdown(report), encoding="utf-8")
    print(markdown(report))
    print(f"\nWritten: {out / stem}.json and .md")
