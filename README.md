# Cognitive AI Learning Companion

A privacy-preserving, RAG-based learning platform whose AI runs **entirely on your own computer**.
It turns YouTube lectures, audio/video recordings and PDF study material into summaries, chapters,
glossaries, knowledge graphs, quizzes, flashcards and lecture reports. You can chat with each lecture,
practise with spaced repetition, and share material with classmates.

```
Paste YouTube URL → Extract/Transcribe → Analyze → Generate Reports & Notes → Chat With Lecture
→ Practice & Review → Connect With Users → Share Study Material → Chat & Collaborate → Evaluate
```

| Phase | Documents |
|---|---|
| 1 — Requirements & design | [SRS](docs/phase-1/SRS.md) · [use-case diagrams](docs/phase-1/diagrams/) · [model benchmark](docs/phase-1/model-benchmark.md) |
| 2 — Enterprise architecture | [Architecture](docs/phase-2/ARCHITECTURE.md) |
| 3 — Multi-source ingestion | [Ingestion](docs/phase-3/INGESTION.md) |
| 4 — Speech & document intelligence | [Speech & documents](docs/phase-4/SPEECH_AND_DOCUMENTS.md) |
| 5 — Learning-material generation (in progress) | [Learning materials](docs/phase-5/LEARNING_MATERIALS.md) |

## Run it

```bat
setup_ai.bat   :: once: downloads the project's local AI models (~3.2 GB)
run.bat        :: every time: starts the local AI, all services, the worker and the gateway
```

**On a Mac**, double-click the same two steps in Finder: `setup_ai.command` once, then `run.command`.
The first run creates the virtual environment (Python 3.12+ is needed, because the pinned numpy 2.5 requires it; macOS's own `python3` is
often older: get one from python.org or `brew install python@3.13`) and the browser opens when the
app is ready. Close the window or press Ctrl+C to stop it. Ollama uses the Mac's GPU (Metal).
If macOS says the file can't be opened, right-click it → **Open** once, or run
`chmod +x *.command` in Terminal if the download lost its permissions.

Open <http://127.0.0.1:8100> and create an account. **The first account on a new installation is the
administrator** and sees the **Admin** console. Then click **Try a sample lecture**.

- A Phase 1 installation is migrated automatically on first start. The old database is kept as
  `data/companion.phase1.db`.
- **Back up `data/keys/`.** It holds the encryption key; without it, messages and uploaded files
  can't be decrypted.
- If Ollama isn't installed or running, everything still works on the built-in offline engine.
- Settings: copy `.env.example` to `.env`.

**Containers** (on a machine with Docker): `docker compose up -d`, and add `--profile monitoring` for
Prometheus. See [ARCHITECTURE §7](docs/phase-2/ARCHITECTURE.md#7-deployment).

**Tests:** `.venv\Scripts\python -m pip install -r requirements-dev.txt`, then
`.venv\Scripts\python -m pytest`. That's 240 tests, with no network or language models needed.

## Architecture

```
browser ──HTTPS/WS──▶ gateway :8100 ──▶ users :8101      accounts · tokens · RBAC · connections · groups
                                    ├──▶ learning :8102   lessons · study kits · practice · sharing ──▶ job queue ──▶ worker(s)
                                    └──▶ chat :8103       lecture/group chat · private messages · live events
                                                rag :8104   embeddings + Qdrant vector DB (hybrid search)
local models (Ollama :11435): gemma3:4b · qwen3-embedding:0.6b    ·    Whisper in the worker
```

| Folder | What's in it |
|---|---|
| `services/` | gateway, users, learning (+ pipeline), chat, rag, worker |
| `platform_core/` | shared infrastructure: config, JSON logging, metrics, health, service HTTP, tokens & passwords, RBAC, audit chain, AES-256-GCM encryption, object storage, vector store, job queue, **model abstraction layer** |
| `companion/` | domain logic: ingestion, AI study-kit generation and repair, offline engine, spaced repetition, exports |
| `static/` | the web client (no build step, no CDN) |
| `tools/` | Phase 1 migration, TLS certificate, model benchmark |
| `launcher.py` | runs the platform without containers |

Phase 2 principles: modular services, API-first, asynchronous processing, a durable queue, containers,
centralised logging, monitoring, RBAC, encryption, audit logging, and a model abstraction layer. How
each is met and tested: [ARCHITECTURE §4](docs/phase-2/ARCHITECTURE.md#4-the-eleven-principles).

## Local AI

| Role | Model | Where it runs |
|---|---|---|
| Language model | `gemma3:4b` (`COMPANION_LLM`) | the project's own Ollama, port 11435, CPU |
| Embeddings | `qwen3-embedding:0.6b` | same Ollama |
| Speech-to-text | Whisper `base` (faster-whisper) | inside the pipeline worker |
| OCR (scanned PDF pages) | RapidOCR, PP-OCR models bundled with it | inside the pipeline worker, CPU |

There is no cloud AI code in the project. Output is grounded: JSON-schema-constrained decoding,
locators checked against the transcript, quiz answers verified and shuffled. Each study kit records
its model, model version, settings and input hash. Details:
[model benchmark](docs/phase-1/model-benchmark.md).

## Features

| Area | What you get |
|---|---|
| **Ingest** | YouTube with a preview (metadata, chapters, caption check; captions, else audio + Whisper) · audio/video checked by content, audio extracted for Whisper · PDF by page and paragraph, scanned pages by OCR · .txt/.md/.srt/.vtt. Every passage keeps its timestamp or page; originals encrypted at rest |
| **Speech intelligence** | Transcripts cleaned (hesitations, stutters, caption echoes, `[Music]` cues) without moving a timestamp · speakers from caption markers (`>>`, `PROFESSOR:`, WebVTT voices) · a topic outline (`00:00–02:15 → Introduction`) from YouTube chapters or from where the vocabulary changes |
| **Document intelligence** | PDF blocks classified as headings (with levels), paragraphs, lists, tables (rows and caption), figures (image and caption), captions and references · page numbers and running headers/footers taken out, the printed page number kept · two-column pages read column by column · every block keeps the headings above it |
| **Semantic chunking** | Search passages follow the source's structure (a PDF's headings, a recording's topic sections), are cut where the vocabulary changes rather than every N words, keep tables, lists and references whole, and never cross two pages · each carries `document_id`, `lecture_id`, `chapter_id`, `page_number`, `timestamp_start/end`, `source_type` and `topic` into the vector database and search results · lessons indexed by an older chunker are rebuilt in the background when a worker starts |
| **Analyze** | Summaries at every level: in brief (executive), overall, detailed (concept by concept), per chapter, key points · chapters from the source's structure (a PDF's headings, a video's chapters, else where the vocabulary changes), each linked to its place in the transcript, its time range or pages, its concepts, questions and flashcards · topics, difficulty, study time · glossary · knowledge graph |
| **Chat with lecture** | RAG answers with clickable timestamps/pages |
| **Practice** | Bloom's-taxonomy quiz · SM-2 flashcards · "explain it back" grading |
| **Report & export** | PDF report · Anki deck · notes · subtitles · transcript |
| **People & sharing** | `@username` search · connection requests · view / reshare / edit sharing with cascading revocation |
| **Messages & groups** | Encrypted private messages · group chat with AI `/ask` · live updates over WebSocket |
| **Evaluate** | Mastery per concept, cognitive profile, activity, AI learning report |
| **Administration** | Service health, job queue with retry, users & roles, tamper-evident audit log, cross-service log search |

## Configuration (`.env`)

The main settings are below; all of them are listed in `.env.example`.

| Variable | Default | Meaning |
|---|---|---|
| `COMPANION_ENGINE` | `auto` | `auto` (local model, else offline) · `ollama` · `offline` |
| `COMPANION_LLM` / `COMPANION_EMBED_MODEL` | `gemma3:4b` / `qwen3-embedding:0.6b` | local models |
| `COMPANION_PORT` | `8100` | browser port (8000 is NetSentry's) |
| `COMPANION_WORKERS` | `1` | pipeline workers |
| `COMPANION_TLS`, `COMPANION_HOST` | off, `127.0.0.1` | HTTPS with a self-signed certificate; LAN access |
| `COMPANION_MASTER_KEY`, `COMPANION_INTERNAL_KEY` | generated in `data/keys/` | encryption and service-token keys |
| `COMPANION_RATE_AUTH` / `_UPLOAD` / `_API` | 10/min · 20/h · 600/min | per-IP limits |

## Known limitations

- CPU-only generation is slow: about 14 minutes for a 7-minute lecture, in the background. A chat
  answer takes about 50 s.
- The container deployment is written and checked but hasn't been run (no Docker on the development
  PC).
- Single-machine scale: SQLite per service and in-memory rate limits. See ARCHITECTURE §9.
- YouTube ingestion is tested with faked network calls only: YouTube is blocked on the development
  network. See [INGESTION §8](docs/phase-3/INGESTION.md#8-limitations).
