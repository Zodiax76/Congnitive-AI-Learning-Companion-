# Cognitive AI Learning Companion

A privacy-preserving, RAG-based learning platform that runs its AI **on your own computer**. It turns
YouTube lectures, audio/video recordings and PDF study material into summaries, chapters, glossaries,
knowledge graphs, quizzes, flashcards and lecture reports. You can chat with each lecture, practise with
spaced repetition, and share material with classmates.

```
Paste YouTube URL → Extract/Transcribe → Analyze → Generate Reports & Notes → Chat With Lecture
→ Practice & Review → Connect With Users → Share Study Material → Chat & Collaborate → Evaluate
```

Requirements, use cases, user stories, constraints and risks: [docs/phase-1/SRS.md](docs/phase-1/SRS.md).

## Run it

```bat
setup_ai.bat   :: once: downloads the project's local AI models (~3.2 GB)
run.bat        :: every time
```

Then open <http://127.0.0.1:8100>, create an account, and click **Try a sample lecture**.

- `run.bat` creates `.venv` on first run, starts the **project's own Ollama** (port 11435, models in
  `..\CognitiveCompanion-env\ollama-models`, separate from other projects), then starts the web app.
- If Ollama isn't installed or running, every feature still works on the built-in offline engine.
  The badge in the top bar always shows which engine is active.
- Settings live in `.env` (copy `.env.example`).

Tests: `.venv\Scripts\python -m pytest` (no network or model needed).

## Local AI

| Role | Model | Where it runs |
|---|---|---|
| Language model (notes, quiz, chat, grading) | `gemma3:4b` (set `COMPANION_LLM`) | Ollama on port 11435, CPU |
| Embeddings (semantic search for chat) | `qwen3-embedding:0.6b` | same Ollama |
| Speech-to-text | Whisper `base` via faster-whisper | in-process, CPU |

Choosing and tuning the models: [docs/phase-1/model-benchmark.md](docs/phase-1/model-benchmark.md).

- **Nothing leaves the machine.** There is no cloud AI code in the project: `COMPANION_ENGINE=auto`
  uses the local model, or the offline engine if it is down. No API key is needed.
- **Grounded output.** Every model call uses JSON-schema-constrained decoding. Each timestamp or page
  the model cites is checked against the real transcript; invented ones are replaced by the real
  passage's locator. Malformed questions are dropped, and sparse output is topped up by the extractive
  engine.
- **Reproducible.** Fixed seed and temperature, a versioned prompt set, and a provenance record per
  study kit: model, model digest, settings, input SHA-256. It's shown in the Report tab and the PDF.
- **Long lectures** (over 3,000 words) are summarised part by part before generation. Chat sends small
  lectures whole and retrieves passages from large ones (0.6 × embedding similarity + 0.4 × BM25).
- **GPU off by default.** On this PC the GT 710 made prompt processing 8× slower (6.5 vs 50 tokens/s).
  Set `COMPANION_OLLAMA_GPU=1` on a machine with a capable GPU.

## Features

| Area | What you get |
|---|---|
| **Ingest** | YouTube URL (captions, else audio + Whisper) · audio/video upload · PDF by page · .txt/.md/.srt/.vtt |
| **Analyze** | Summary, topics, difficulty, study time · chapters with start/end and summaries · key points |
| **Notes & glossary** | Markdown notes with clickable timestamps · searchable A–Z glossary |
| **Knowledge graph** | Concepts and typed relations (is a, causes, part of, involves…), interactive |
| **Chat with lecture** | RAG answers citing timestamps/pages; a click seeks the video or opens the PDF page |
| **Practice** | Bloom's-taxonomy quiz (remember → analyze) · SM-2 flashcards · "explain it back" grading |
| **Report & export** | Lecture report · **PDF** · **Anki deck (.apkg)** · notes (.md) · subtitles (.srt) · transcript (.txt) |
| **People** | Find users by unique `@username` · connection requests (accept/decline) |
| **Sharing** | Share with a connection or a study group as **view**, **reshare** or **edit**; see who has access; change or revoke |
| **Messages** | Private one-to-one chat between connected users, with unread counts |
| **Groups** | Group chat; `/ask` gets an AI answer from the group's shared material; members' progress |
| **Evaluate** | Mastery per concept, cognitive profile by Bloom level, 14-day activity, AI learning report |

## Architecture (Phase 1 baseline)

```
app/
  main.py       HTTP API: auth, lessons, sharing & permissions, connections, messages, groups, progress, exports
  ingest.py     YouTube / Whisper / PDF / subtitle extraction → timestamped or paged segments
  ai.py         engine abstraction (local Ollama · offline), prompts, schemas, output repair, provenance
  rag.py        chunking, local embeddings, hybrid retrieval
  offline.py    extractive engine: concepts, glossary, relations, chapters, quiz, answers, grading
  learning.py   SM-2 scheduling and mastery scoring
  exports.py    PDF report, Anki deck, SRT/TXT
  db.py         SQLite schema and migrations
static/         single-page front end (no build step, no CDN)
tests/          API flow, Phase 1 feature tests and unit tests
docs/phase-1/   SRS, use-case diagrams, model benchmark
```

Phase 2 splits this into the target service architecture (gateway, services, queue, vector DB).

## Configuration (`.env`)

| Variable | Default | Meaning |
|---|---|---|
| `COMPANION_ENGINE` | `auto` | `auto` (local model, else offline) · `ollama` · `offline` |
| `COMPANION_LLM` | `gemma3:4b` | local language model |
| `COMPANION_EMBED_MODEL` | `qwen3-embedding:0.6b` | local embedding model (empty = keyword search only) |
| `COMPANION_OLLAMA_PORT` | `11435` | the project's Ollama instance |
| `COMPANION_OLLAMA_GPU` | unset | `1` lets Ollama use the GPU |
| `COMPANION_WHISPER_MODEL` | `base` | Whisper size or a local model folder |
| `COMPANION_PORT` | `8100` | web app port (8000 is NetSentry's) |
| `COMPANION_DATA_DIR` | `./data` | database and uploads |

## Known limitations

- CPU-only generation is slow: a study kit for a 7-minute lecture takes several minutes in the
  background (see the benchmark), and chat answers take ~30 s. Streaming answers come in Phase 6.
- The first audio/video transcription downloads Whisper (~150 MB) into `models/`, from Hugging Face or,
  if that's blocked, from ModelScope with checksum verification.
- Scanned PDFs have no text layer; OCR is planned for Phase 4.
- Chat, messages and processing status refresh by polling; WebSockets come in Phase 2.
- No rate limiting, TLS, audit log or encryption at rest yet (Phases 2 and 11).
