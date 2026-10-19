# Functions and connections

How the Cognitive AI Learning Companion is built: which functions exist, what each one does, and how they call each other.

---

## 1. What the Companion is

The Cognitive AI Learning Companion is a learning platform that runs on one computer.
A learner adds a YouTube lecture, an audio or video recording, a PDF or a text file.
The platform turns it into text, splits it into searchable passages and builds a "study kit": summaries, chapters, a glossary, a knowledge graph, quizzes and flashcards.
The learner can then chat with the lecture, practise with spaced repetition, and share material and messages with classmates.
All AI runs locally (Ollama for the language and embedding models, Whisper for speech); nothing is sent to a cloud AI service.

**How to read this document.**

- Section 2 gives the big picture: the parts and how they talk to each other.
- Section 3 follows real user actions ("journeys") from the browser to the database and back, one function call per line. Read this first if you are preparing for a viva.
- Section 4 is the reference: every module, with a table of its functions and HTTP endpoints, who calls them, and what they call.
- Section 5 covers things that cut across all modules: configuration, security, logging, privacy and organisations.
- Section 6 summarises the tests and tools.

**Conventions.** `name()` is a function, `Access.load()` is a method on a class (here `load` on `Access`), and `GET /api/lessons` is an HTTP endpoint. File links are relative to this `docs/` folder. "Called by: tests only" means no production code calls it; the test suite does.

**Words used throughout** (defined once here):

| Term | Meaning |
|---|---|
| Service | A small web server with one job (users, learning, chat, rag). Each runs as its own process. |
| Microservices | The design where the app is split into such services that talk over HTTP. |
| Gateway | The one service the browser talks to. It forwards each request to the right service. |
| Endpoint | One URL plus an HTTP method (for example `POST /api/lessons/youtube`) that a service answers. |
| FastAPI | The Python web framework every service is written in. |
| JWT | JSON Web Token: a signed piece of text that proves who you are. The server can check the signature without a database lookup. |
| RS256 / HS256 | Two ways of signing a JWT. RS256 uses a private key to sign and a public key to check. HS256 uses one shared secret. |
| Access token / refresh token | The access token (a JWT, 15 minutes) is sent on every request. The refresh token (30 days, random text) is only used to get a new access token. |
| RBAC | Role-based access control: a learner, instructor or admin role decides which actions are allowed. |
| Segment | One piece of source text with its position: a caption line with a time, or a PDF paragraph with a page. |
| Locator | The position written as text, `[12:30]` for a time or `[p. 4]` for a page. Citations use locators. |
| Chunk / passage | A short piece of the lecture (about 120 words) that search works on. |
| Embedding | A list of numbers (a vector) that represents the meaning of a text. Texts with similar meaning have similar vectors. |
| Vector database (vector DB) | A database that stores embeddings and finds the closest ones to a query. This project uses Qdrant. |
| BM25 | A classic keyword-search score: how well the words of a question match the words of a passage. |
| RAG | Retrieval-augmented generation: first find relevant passages (retrieval), then let the language model answer using only those passages (generation). |
| LLM | Large language model: the local text model (`gemma3:4b` by default) run by Ollama. |
| Ollama | The local program that runs the LLM and the embedding model. This project uses its own instance on port 11435. |
| Whisper | The speech-to-text model (faster-whisper) that turns audio into timestamped text. |
| OCR | Optical character recognition: reading text from a scanned page image (RapidOCR). |
| Job queue | A table of work items ("jobs") that workers pick up later, so slow work does not block the web request. |
| Worker | A background process that takes jobs from the queue and runs them. |
| Lease | A time limit on a claimed job. If the worker dies, the lease runs out and another worker retries the job. |
| SM-2 | The SuperMemo-2 algorithm that decides when a flashcard should be reviewed again. |
| SRS | Spaced repetition system: reviewing cards at growing intervals. |
| Bloom's taxonomy | Six levels of thinking: remember, understand, apply, analyze, evaluate, create. Questions are labelled with one level. |
| Tenant | An organisation (for example a university). Users only see people and content in their own tenant. |
| Audit log | A list of security events (sign-in, share, delete) that cannot be edited without detection. |

---

## 2. The big picture

### 2.1 The parts

| Part | Folder | Job |
|---|---|---|
| Front end | [static/app.js](../static/app.js) | A single-page app in plain JavaScript. It draws every page and calls the gateway. |
| New front end | [web/](../web/) | The Next.js app (App Router, TypeScript, Tailwind) at `/app`, run as its own Node.js process (port 8106) behind the gateway. Part 1: sign-in, library, lesson overview, streamed chat; other tabs link to the classic UI. See §4.6. |
| Gateway | [services/gateway/app.py](../services/gateway/app.py) | The only public entry (port 8100). Routes `/api/*` to the right service using the `ROUTES` regex table, adds security headers, rate-limits, proxies the `/ws` WebSocket, and serves the front end. |
| Users service | [services/users/app.py](../services/users/app.py) | Accounts, sign-in, RS256 JWTs, profiles, connections, blocks, study groups, organisations (port 8101). |
| Learning service | [services/learning/app.py](../services/learning/app.py) | Lessons, the study kit, quizzes, flashcards, sharing, exports, dashboard and knowledge graph (port 8102). Puts work on the job queue. |
| Chat service | [services/chat/app.py](../services/chat/app.py) | Chat with a lesson, group chat, private messages, and live events over WebSocket (port 8103). |
| RAG service | [services/rag/app.py](../services/rag/app.py) | Chunking, embedding and search. The only owner of the vector database (port 8104). |
| Worker | [services/worker/main.py](../services/worker/main.py) | Runs queued jobs: `lesson.ingest`, then `lesson.index`, then `lesson.generate`. A heartbeat thread keeps each job's lease alive. |
| Shared core | [platform_core/](../platform_core/) | Code every service uses: config, database access, tokens, service-to-service HTTP, job queue, logging, metrics, encryption, file storage, vector store, and the model layer in [platform_core/models/](../platform_core/models/). |
| Domain logic | [companion/](../companion/) | The "learning" code with no web parts: ingestion, chunking, chapters, AI study kit, offline engine, RAG answering, knowledge graph, spaced repetition, adaptive practice, analytics, exports, evaluation. |
| Launcher | [launcher.py](../launcher.py) | Starts every service and the worker(s), waits until each is healthy, restarts crashed ones, and stops them all on Ctrl+C. |
| Tools | [tools/](../tools/) | Benchmarks, load test, evaluation, demo video, Phase 1 migration, TLS certificate. |

### 2.2 Where data is kept

| Store | Location | What it holds | Protection |
|---|---|---|---|
| `users.db` | `data/` | users, sessions, retired refresh tokens, connection requests, blocks, study groups, tenants, audit log | passwords hashed (PBKDF2), refresh tokens and join codes stored only as SHA-256 hashes |
| `learning.db` | `data/` | lessons, quiz questions, attempts, flashcards, card reviews, review log, explanations, study time, shares, audit log | lesson `segments`, `analysis` and `notes_md` columns encrypted ("sealed"); typed answers and explanations encrypted |
| `chat.db` | `data/` | lesson chat, group messages, conversations, direct messages, audit log | message text and lesson references encrypted |
| `queue.db` | `data/` | the `jobs` table of the durable job queue | plain (no personal content) |
| Qdrant folder | `data/vectors/` | passages and their embeddings, one collection per vector size | plain; deleted with the lesson |
| Object store | `data/objects/` (or S3) | uploaded recordings and PDFs | AES-256-GCM, encrypted in 1 MiB chunks |
| Keys | `data/keys/` | JWT key pair, internal service secret, master encryption key | file permissions; must be backed up |
| Logs | `logs/<service>.jsonl` | one JSON line per request or operation, with request ID | rotated at 5 MB, 3 files per service |

Each service owns its own SQLite database file ("database per service"). A service never opens another service's database; it asks that service over HTTP.

### 2.3 Local AI

| Role | Model | Where | Reached through |
|---|---|---|---|
| Language model | `gemma3:4b` (setting `COMPANION_LLM`) | the project's own Ollama at `http://127.0.0.1:11435` | `OllamaLLM.chat()` |
| Embeddings | `qwen3-embedding:0.6b` (setting `COMPANION_EMBED_MODEL`) | same Ollama | `OllamaEmbedder.embed()` |
| Speech to text | Whisper `base` via faster-whisper | inside the worker process | `FasterWhisper.transcribe()` |
| OCR | RapidOCR | inside the worker process | `RapidOCREngine.read()` |

`run.bat` calls `start_ollama.bat`, which starts Ollama on port 11435 before `launcher.py` runs. If Ollama is not running, every AI feature falls back to the offline engine in [companion/offline.py](../companion/offline.py), which works by extracting sentences rather than generating text.

### 2.4 How the parts connect

```mermaid
flowchart LR
    B["Browser: static/app.js"] -->|"HTTP /api and WebSocket /ws"| G["gateway :8100"]
    G -->|"/api/auth, /api/me, /api/people, /api/groups"| U["users :8101"]
    G -->|"/api/lessons, /api/quiz, /api/cards, /api/graph"| L["learning :8102"]
    G -->|"/api/lessons/N/chat, /api/messages, /ws"| C["chat :8103"]
    L -->|"enqueue job"| Q[("queue.db")]
    W["worker process"] -->|"claim, heartbeat, complete"| Q
    W -->|"POST /internal/index"| R["rag :8104"]
    C -->|"POST /internal/search"| R
    C -->|"GET /internal/lessons/N/material"| L
    L -->|"GET /internal/users, groups, connected"| U
    U -->|"GET /internal/topics"| L
    L -->|"POST /internal/events"| C
    R --> V[("Qdrant: data/vectors")]
    R -->|"embed"| O["Ollama :11435"]
    W -->|"chat with JSON schema"| O
    C -->|"chat answers"| O
    L -->|"grading and reports"| O
    W -->|"reads and writes"| LD
    W --> WH["Whisper and OCR in-process"]
    L --> F[("encrypted files: data/objects")]
    W --> F
    U --> UD[("users.db")]
    L --> LD[("learning.db")]
    C --> CD[("chat.db")]
```

Three rules hold everywhere:

1. **Only the gateway is public.** Services listen on 127.0.0.1. The gateway forwards requests and adds a signed `x-gateway-token` header.
2. **Every service checks the user itself.** It verifies the JWT with the public key (`auth.current_user()`); it does not simply trust the gateway.
3. **Services call each other through `/internal/*` endpoints.** These need a short-lived service token (`X-Service-Token`), checked by `auth.require_service()`. The helper `http.call()` adds it.

---

## 3. Key journeys, end to end

Each journey is a numbered call chain. One line is one step: *function (file) — what happens*. "→ HTTP" means the step crosses into another process.

### 3.1 Sign-up, sign-in, and how a request is authorised

**Sign-up / sign-in**

1. `renderAuth()` ([app.js](../static/app.js)) — draws the form; on submit calls `api()` with `POST /api/auth/login` or `POST /api/auth/register`.
2. `security_headers()` ([gateway/app.py](../services/gateway/app.py)) — middleware; `bucket_for()` picks the strict "auth" rate limit (10 per minute per IP) and `TokenBucket.allow()` checks it, using `client_ip()` ([service.py](../platform_core/service.py)).
3. `proxy()` (gateway) — `route_for()` matches `^/api/auth/` → users; strips hop-by-hop and client-forged headers; adds `x-request-id`, `x-forwarded-for` and `x-gateway-token` (`security.issue_service_token("gateway")`); streams the request → HTTP to the users service.
4. `create_app()`'s `observe` middleware ([service.py](../platform_core/service.py)) — sets the request ID for logging and times the request.
5. `register()` or `login()` ([users/app.py](../services/users/app.py)) — `security.hash_password()` (register) or `security.verify_password()` (login, with `needs_rehash()` upgrade); register looks up the organisation code with `code_hash()`; the first account ever becomes admin.
6. `_start_session()` (users) — inserts a `sessions` row; `security.new_refresh_token()` makes the refresh token (only its hash is stored); `security.issue_access_token()` signs an RS256 JWT with `private_key()` (claims: user id, roles, tenant, session id, 15-minute expiry).
7. `_set_cookies()` (users) — sets `cc_access` (HttpOnly, path `/`) and `cc_refresh` (HttpOnly, path `/api/auth`).
8. `record()` (users) → `audit.record()` ([audit.py](../platform_core/audit.py)) — writes `auth.login` or `user.register` to the hash-chained audit log.
9. `boot()` (app.js) — calls `GET /api/me` → users `me()`; then `connectLive()`, `showEngine()`, `pollBadges()`, and starts timers for `studyBeat()` and `refreshSession()`.

**Every later request (example: `GET /api/lessons`)**

1. `api()` (app.js) — `fetch` with the cookie; the browser sends `cc_access` automatically.
2. `security_headers()` → `proxy()` (gateway) — rate limit "api", `route_for()` → learning, forward.
3. `list_lessons()` ([learning/app.py](../services/learning/app.py)) — FastAPI runs its dependency `auth.current_user()` ([auth.py](../platform_core/auth.py)).
4. `auth.current_user()` — `_token_from()` reads the cookie or `Authorization: Bearer`; `security.verify_access_token()` checks the RS256 signature with `public_key()`, issuer, audience and expiry; builds an `auth.User` with `permissions_for()` (roles → permission set).
5. Endpoints that need a permission use `auth.require("...")` instead, which also calls `User.can()` and returns 403 if missing.
6. `Access.visible_ids()` ([store.py](../services/learning/store.py)) — decides which lessons this user may see; for shared lessons it calls `Access.tenant_of()` and `Access.groups_of()` → HTTP `GET /internal/users` and `GET /internal/users/{user_id}/groups` on users.
7. `http.call()` ([http.py](../platform_core/http.py)) — adds `X-Service-Token` from `security.issue_service_token()` and the request ID; users checks it with `auth.require_service()` → `security.verify_service_token()`.

**When the access token expires** (after 15 minutes)

1. `api()` (app.js) gets a 401 → `refreshSession()` → `POST /api/auth/refresh`.
2. `refresh()` (users) — finds the session by `security.hash_refresh_token()`; if valid, retires the old refresh hash, stores a new one and sets new cookies (rotation). If an already-retired token is presented, the session is revoked and `auth.refresh_reuse_detected` is audited.
3. `api()` retries the original request once.

```mermaid
sequenceDiagram
    participant B as Browser app.js
    participant G as Gateway
    participant U as Users service
    participant L as Learning service
    B->>G: POST /api/auth/login
    G->>G: bucket_for and TokenBucket.allow
    G->>U: proxy with x-gateway-token
    U->>U: verify_password, _start_session
    U->>U: issue_access_token RS256 and new_refresh_token
    U-->>B: Set-Cookie cc_access and cc_refresh
    B->>G: GET /api/lessons with cc_access cookie
    G->>L: proxy with x-request-id
    L->>L: auth.current_user and verify_access_token
    L->>U: GET /internal/users/ID/groups with X-Service-Token
    U->>U: auth.require_service
    U-->>L: group ids
    L-->>B: lessons this user may see
    G-->>B: 401 once the access token has expired
    B->>G: POST /api/auth/refresh
    G->>U: refresh rotates the refresh token
    U-->>B: new cookies, then the request is retried
```

### 3.2 Adding a YouTube video (preview → add → ingest → index → generate)

**Preview**

1. `drawAddPanel()` (app.js) — shows the YouTube form; submit calls `previewYouTube()`.
2. `previewYouTube()` — `POST /api/lessons/youtube/preview` → gateway `proxy()` → learning.
3. `preview_youtube()` ([learning/app.py](../services/learning/app.py)) — needs `lesson:create`; calls `youtube.preview()`.
4. `preview()` ([youtube.py](../companion/youtube.py)) — `video_id()` parses the URL; `metadata()` asks `_oembed()` and `_ytdlp_info()` (title, channel, duration, live or private); `caption_check()` → `_caption_tracks()` and `choose_track()`; `too_long_to_transcribe()` rejects an uncaptioned video longer than `COMPANION_MEDIA_MAX_MINUTES`.
5. `previewYouTube()` draws the card with `captionPlan()` ("captions will be used" or "Whisper will transcribe").

**Add**

1. The "Add this lecture" button → `submitLesson()` → `POST /api/lessons/youtube`.
2. `add_youtube()` (learning) — `youtube.video_id()`, `youtube.quick_check()` (oEmbed only, about a second).
3. `_new_lesson()` (learning) — inserts a `lessons` row with status `queued` and the user's tenant; `queue.enqueue("lesson.ingest", ..., dedupe_key="ingest:<id>")` ([queue.py](../platform_core/queue.py)) stores the job together with the current request ID.
4. `record()` (learning) → `audit.record()` — `lesson.create`.
5. `submitLesson()` → `drawLessons()` refreshes the library.

**Worker: ingest**

1. `main()` ([worker/main.py](../services/worker/main.py)) — loop: `queue.claim(pipeline.JOB_TYPES)` leases the oldest ready job (900-second lease).
2. `run_job()` (worker) — starts the heartbeat thread (`beat()` → `queue.heartbeat()` every 300 s); sets the request ID to the one stored with the job; looks up `pipeline.HANDLERS[job["type"]]`.
3. `ingest_lesson()` ([pipeline.py](../services/learning/pipeline.py)) — `_lesson()` loads the row; a `Reporter` writes progress.
4. `Reporter.__call__()` → `store.set_status()` ([store.py](../services/learning/store.py)) → `http.notify("chat", "/internal/events")` → chat `publish_event()` → `Hub.send()` → the owner's browser WebSocket.
5. `youtube.ingest()` — `metadata()` again (full details), `caption_check()`, `choose_track()`, then `_fetch()` the captions; if that fails, `_ytdlp_captions()`; if there are no captions, `_download_audio()` and `media.transcribe()` (Whisper).
6. `transcript.process()` ([transcript.py](../companion/transcript.py)) — `normalize()` each fragment (fillers, repeats), `_speaker()` finds speaker marks, fragments are merged into sentence-sized segments.
7. `ingest_lesson()` saves the segments encrypted with `store.seal()`, `store.merge_meta()` adds the source details, and `queue.enqueue("lesson.index")`.
8. `run_job()` → `queue.complete()`; `logs.event("job.finish")`; metrics updated.

**Worker: index**

1. `index_lesson()` (pipeline) — `store.set_status("indexing")`; `http.post_json("rag", "/internal/index")` → HTTP to rag.
2. `index()` ([rag/app.py](../services/rag/app.py)) — `vectors.store().delete()` removes old passages; `models.embedder()`; `chunks_for()` → `chunking.analyse()` ([chunking.py](../companion/chunking.py)): `offline.build_units()`, `_blocks()`, `_similarities()` (embeddings or TF-IDF), `_topics()` (TextTiling dips) or the document's headings, then chunks with metadata.
3. `index()` embeds `chunking.embedding_text()` of each chunk with `OllamaEmbedder.embed()`, then `QdrantStore.upsert()`.
4. Back in `index_lesson()` — saves `indexed_chunks` and the `structure` (sections/topics); `queue.enqueue("lesson.generate")`. If rag fails, it still computes the structure locally with `chunking.analyse()` and continues (search falls back to keywords).

**Worker: generate**

1. `generate_lesson()` (pipeline) — `ai.status()`; `store.set_status("analyzing")`; `ai.study_pack(title, segments, structure, Reporter)`.
2. `study_pack()` ([ai.py](../companion/ai.py)) — `chapters.skeleton()` turns the structure into chapters; `_with_fallback("study_pack", model, offline)` chooses the engine with `engine_name()`.
3. Inside `model()` — long material (over 3,000 words) is first shrunk by `_condense()` → `_condense_once()` (map step, one `_complete()` per 2,500-word part); otherwise `render_material()` writes lines like `[3:05] text`.
4. Four `_complete()` calls, each with a JSON schema: outline (`OUTLINE_PROMPT`, `outline_schema()`), concepts (`CONCEPTS_SCHEMA`), quiz (`QUIZ_SCHEMA`), flashcards (`CARDS_SCHEMA`). `_complete()` → `_generate()` → `models.llm().chat()` → `OllamaLLM.chat()` → Ollama's `/api/chat` with `format` set to the schema.
5. `_repair()` — replaces invented locators (`fix_loc()` using `offline.BM25`), removes prompt echoes (`_is_echo()`), keeps the material's own chapters, tops up thin parts from `offline.study_pack()`, validates questions with `practice.repair_questions()` (which uses `bloom.reconcile()`), `practice.repair_cards()` and `practice.top_up()`.
6. `offline.finish_pack()` — adds `analyze_questions()`, links every item to its chapter with `chapters.link()`, builds the knowledge graph with `graph.build()`, writes Markdown notes with `render_notes()`.
7. `study_pack()` adds `provenance()` (engine, model digest, prompt version, input hash).
8. `store.store_pack()` (store) — replaces quiz questions and flashcards, saves the encrypted analysis and notes; `store.set_status("ready")` pushes a live event.
9. In the browser, `renderLesson()` registered `onLive()` for this lesson, so it reloads and draws the ready lesson.

If a job raises `pipeline.Permanent` (for example "no speech found") it fails at once; other errors retry with exponential backoff (`queue.fail()`), and after 3 attempts `pipeline.on_dead()` marks the lesson failed.

```mermaid
sequenceDiagram
    participant B as Browser
    participant L as Learning
    participant Q as queue.db
    participant W as Worker
    participant Y as YouTube
    participant R as RAG
    participant O as Ollama
    participant C as Chat hub
    B->>L: POST /api/lessons/youtube/preview
    L->>Y: youtube.preview: oEmbed, yt-dlp info, caption tracks
    L-->>B: title, duration, caption plan
    B->>L: POST /api/lessons/youtube
    L->>L: quick_check and _new_lesson
    L->>Q: enqueue lesson.ingest
    W->>Q: claim
    W->>Y: youtube.ingest: captions, or audio for Whisper
    W->>W: transcript.process
    W->>C: set_status sends a live event
    C-->>B: WebSocket lesson status
    W->>W: store the encrypted segments in learning.db
    W->>Q: enqueue lesson.index
    W->>R: POST /internal/index
    R->>R: chunking.analyse
    R->>O: embed passages
    R->>R: QdrantStore.upsert
    W->>Q: enqueue lesson.generate
    W->>O: ai.study_pack: outline, concepts, quiz, cards
    W->>W: _repair and offline.finish_pack with graph.build
    W->>W: store.store_pack writes learning.db, set_status ready
    C-->>B: WebSocket lesson ready
```

### 3.3 Uploading a PDF or a recording

1. `drawAddPanel()` (app.js) — upload form → `submitLesson()` → `POST /api/lessons/upload` (multipart). The gateway uses the "upload" rate limit (20 new lessons per hour) and streams the body without buffering.
2. `add_upload()` (learning) — `ingest.source_type_for()` checks the extension; reads the file in 1 MiB pieces into a temp file, computing SHA-256 and refusing more than 500 MB.
3. `ingest.validate_file()` ([ingest.py](../companion/ingest.py)) (in a thread) — checks the contents, not just the name: `pdfdoc.validate()` for PDFs (header, password, page limit), `media.probe()` for audio/video (decodable, has an audio track, length limit), `subtitle_segments()` or `text_segments()` for text.
4. `storage.store().save()` → `EncryptedFiles.save()` ([storage.py](../platform_core/storage.py)) → `crypto.encrypt_file()` → `LocalStore.put_file()` (or `S3Store.put_file()`).
5. `_new_lesson()` → `queue.enqueue("lesson.ingest")`; `record()` audits `lesson.create`.
6. Worker `ingest_lesson()` → `storage.store().decrypted_copy()` writes a temporary plaintext copy → `ingest.extract_file()`:
   - PDF: `pdfdoc.extract()` — per page `_text_lines()`; a page with almost no text is read by `_ocr_lines()` → `models.ocr()` → `RapidOCREngine.read()`; `_figures()`, `_tables()` (pdfplumber); then `docstructure.build()` finds headings, paragraphs, lists, tables, figures, captions and references.
   - Audio/video: `media.transcribe()` — `probe()`, `extract_audio()` to 16 kHz mono WAV, `models.transcriber()` → `FasterWhisper.transcribe()`.
   - Text/subtitles: `subtitle_segments()` or `text_segments()`.
7. Timed segments go through `transcript.process()`; then index and generate run exactly as in 3.2.
8. Playback later: `playerHtml()` (app.js) points the player at `GET /api/lessons/{lesson_id}/media` → `lesson_media()` (learning) → `EncryptedFiles.size()` and `EncryptedFiles.read_range()` → `crypto.decrypt_range()`, which decrypts only the 1 MiB chunks needed for the requested byte range (so video seeking works).

### 3.4 Chatting with a lesson (RAG)

1. `tabChat()` (app.js) — `send()` posts `POST /api/lessons/{lesson_id}/chat`. The gateway regex `^/api/lessons/\d+/chat$` routes it to chat.
2. `post_chat()` ([chat/app.py](../services/chat/app.py)) — needs `chat:use`; `_material()` → HTTP `GET /internal/lessons/{lesson_id}/material` → learning `internal_material()` → `Access.load(need="interact", item="lecture")` and `_lesson_graph()`; returns title, segments and graph.
3. `post_chat()` reads the last 10 messages from `lesson_chat` and decrypts them with `crypto.decrypt_text()`.
4. `ai.answer_question()` ([ai.py](../companion/ai.py)) runs the **`lesson_chat` hook pipeline** (`hooks.chat_pipeline()` in [companion/hooks.py](../companion/hooks.py), on the framework in [platform_core/hooks.py](../platform_core/hooks.py)); the learner's chosen `mode` and their `mastery` (sent by learning with the material) go in with the question. Each hook's time and note are recorded in the answer's trace.
5. **Pre-execution hooks.** `sanitise_prompt` removes control characters and prompt or template markers; `input_guardrails` (critical) refuses requests to ignore or reveal the instructions without calling the model; `route_intent` chooses explain, socratic, quiz, review or small talk (small talk is answered there and then); `transform_query` adds the previous question to a short follow-up and, with `COMPANION_GRAPH_RETRIEVAL` on, `graph.expand_query()` terms to the keyword side.
6. **Tool hooks.** `retrieve_passages`: the `retrieve` function from `_retriever()` (chat) → HTTP `POST /internal/search` → rag `search()`: `vectors.store().passages()`, `models.embedder().embed([question])`, `retrieval.rank()` ([retrieval.py](../companion/retrieval.py)) blending BM25 (`offline.BM25.scores()`) and cosine 0.2 / 0.8, top 6 (if rag cannot be reached, `ai._keyword_retrieve()`); then `rag.build_context()` ([rag.py](../companion/rag.py)) numbers the passages `[S1]`, `[S2]` in reading order within 12,000 characters, and `rag.covered()` checks the best cosine is at least 0.30. `mastery_lookup` makes the learner's weakest concepts in these passages the focus for guided and quiz answers; `propose_review` turns "remind me to review X" into a `schedule_review` proposal.
7. **Model.** `ai._chat_model()` picks `CHAT_PROMPT`, `SOCRATIC_PROMPT` or `CHAT_QUIZ_PROMPT` (with `CHAT_QUIZ_SCHEMA`), adds the focus and the sources, and calls `_with_fallback()` → `_complete()` → `_generate()` → `OllamaLLM.chat()`; a tool-calling model goes through `_tool_loop()` with the allow-listed `hooks.TOOLS`. The offline fallback uses `offline.answer_from()`; if nothing is covered and the engine is offline, the reply is `NOT_COVERED`.
8. **Post-execution hooks.** `repair_quiz_schema` and `render_quiz` (quiz intent: `practice.repair_questions()` with `bloom.reconcile()`, then a message with the answers last); `resolve_citations` (`rag.resolve()` turns `[S2]` into the passage's locator, drops citations of sources not given; `rag.strip_general_citations()`); `verify_locators` (`rag.verify_locators()`: every locator must exist in the lesson's segments); `check_hallucination` (`textmetrics.novel_specifics()` flags numbers and named terms the passages don't contain).
9. Back in `post_chat()`: both messages are stored encrypted with `crypto.encrypt_text()`, the assistant's with its sources, intent, hook trace, flags and proposed actions; the response returns them too.
10. `tabChat()` draws the reply with `md()` and the source list; `linkLocators()` makes `[12:30]` clickable, and the document-wide click handler calls `seek()` to jump the player.

```mermaid
sequenceDiagram
    participant B as Browser tabChat
    participant C as Chat service
    participant L as Learning service
    participant R as RAG service
    participant O as Ollama
    B->>C: POST /api/lessons/ID/chat
    C->>L: GET /internal/lessons/ID/material
    L->>L: Access.load interact lecture
    L-->>C: segments and knowledge graph
    C->>C: ai.answer_question runs the lesson_chat hooks
    C->>C: pre hooks sanitise, guard, route intent, transform query
    C->>R: POST /internal/search
    R->>O: embed the question
    R->>R: retrieval.rank hybrid BM25 plus cosine
    R-->>C: top 6 passages
    C->>C: rag.build_context numbered S1 to S6
    C->>O: chat with the intent's prompt and sources
    O-->>C: reply citing S numbers
    C->>C: post hooks resolve and verify citations, flag unsupported specifics
    C->>C: store both messages encrypted
    C-->>B: reply, sources, intent, hook trace, flags
    B->>B: linkLocators and seek on click
```

### 3.5 Quiz attempt and flashcard review (SRS) updating mastery

**Quiz attempt**

1. `tabQuiz()` (app.js) — a choice button or typed answer → `POST /api/quiz/{question_id}/attempt`. `tabAdaptive()` uses the same endpoint.
2. `attempt()` (learning) — needs `lesson:study`; `Access.load(need="interact", item="quiz")`.
3. Choice questions: correct if the chosen option is the stored `answer_index`. `fill_blank`: `practice.grade_blank()` (normalised match or a near-miss in spelling). `short_answer`: `ai.grade_answer()` (LLM grades 0–100 against the model answer; offline it uses `offline.evaluate_explanation()`), correct at 60 or more.
4. Inserts a `quiz_attempts` row (typed text encrypted with `crypto.encrypt_text()`).

**Adaptive practice** (`tabAdaptive()` → `GET /api/lessons/{lesson_id}/adaptive`)

1. `adaptive_next()` (learning) loads questions and attempts.
2. `adaptive.next_question()` ([adaptive.py](../companion/adaptive.py)) — `ladder()` builds each concept's state per Bloom level; `current_level()` is the lowest level not yet mastered (mastered = last two answers correct); picks the concept most in need (`progress()` weighted by importance) and a fresh question; returns a reason sentence.
3. `_ladder_rows()` (learning) formats the ladder; `ladderHtml()` (app.js) draws it.

**Flashcard review**

1. `tabCards()` (app.js) — `GET /api/lessons/{lesson_id}/cards` → `due_cards()` (new cards plus overdue reviews); `GET /api/lessons/{lesson_id}/cards/stats` → `deck_stats()` → `_deck()` → `srs.stats()`.
2. Rating a card → `POST /api/cards/{card_id}/review` with again / hard / good / easy.
3. `review_card()` (learning) — `learning.GRADES` maps the rating to 0, 3, 4 or 5; `learning.sm2()` ([learning.py](../companion/learning.py)) computes new ease, interval and repetitions (forgotten: back in 10 minutes); upserts `card_reviews`, appends `review_log`; returns `srs.state()` (new, learning, young, mastered).
4. `renderReview()` (app.js) — Today's Review across lessons: `GET /api/reviews/today` → `todays_review()` → `Access.visible_ids(item="flashcards", need="interact")`, `srs.stats()`, `srs.state()`.

**Mastery** is never stored; it is computed when needed:

- `learning.concept_mastery()` combines, per concept, the latest quiz answers (weight 0.4), the latest explanation score (0.4) and the average flashcard grade (0.2).
- `learning.lesson_mastery()` averages the concepts.
- Read by `get_lesson()`, `_summary_row()` (library cards), `build_report()`, `group_lessons()`, `progress_stats()` and `dashboard_stats()`.
- `dashboard_stats()` (`GET /api/dashboard`, drawn by `renderDashboard()`) adds the analytics from [analytics.py](../companion/analytics.py): `topic_completion()`, `accuracy_by()`, `weekly_accuracy()`, `weekly_retention()`, `learning_time()`, `consistency()`, `revision_frequency()`, `weak_concepts()` and `recommendations()`. Study time comes from `studyBeat()` (app.js) → `POST /api/study-time` → `study_time()`.

### 3.6 Sharing a lesson, and a direct message with a lesson reference

**Sharing**

1. `tabShare()` (app.js) — loads `GET /api/groups`, `GET /api/connections` and `GET /api/lessons/{lesson_id}/access` (→ `lesson_access()`), then shows permission and item checkboxes (`checkboxes()`, `picked()`).
2. Submit → `POST /api/lessons/{lesson_id}/share` → `share_lesson()` (learning).
3. `requested()` builds a `Grant` from the chosen permissions (view, interact, copy, download, reshare, edit) and items (lecture, summary, notes, report, flashcards, quiz, graph).
4. `Access.load(need="reshare")` gets the sharer's own grant; `_check_within()` refuses to give more than the sharer has.
5. Checks the target: group membership via `GET /internal/users/{user_id}/groups`, or a connection via `GET /internal/connected` (users `internal_connected()`, which also checks blocks and same tenant).
6. `_grant_row()` → insert or update the `shares` row.
7. Announces it: `http.notify("chat", "/internal/group-messages")` → `internal_group_message()` → `_post_group()`, or `http.notify("chat", "/internal/direct-messages")` → `internal_direct()` → `send_direct()`; both push live events with `Hub.publish()`.
8. `record()` audits `share.grant`.
9. For the receiver, `Access.grant()` resolves access at request time: the owner gets everything; otherwise each matching share counts only if its grantor still holds `reshare` (checked recursively, cycles ignored) and only within the same tenant (`Access.tenant_of()`). `shared_analysis()` cuts the study kit down to the shared items.
10. Owners can narrow a share (`PUT /api/shares/{share_id}` → `change_permission()`) or revoke it (`DELETE /api/shares/{share_id}` → `revoke_share()`); a receiver with `copy` can `POST /api/lessons/{lesson_id}/copy` → `copy_lesson()`.

**Direct message with a lesson reference**

1. `renderMessages(peerId)` (app.js) — the reference picker loads `GET /api/lessons` and `GET /api/lessons/{lesson_id}` (for concepts) and previews with `GET /api/messages/reference`.
2. `preview_reference()` (chat) → `_reference()` → HTTP `GET /internal/lessons/{lesson_id}/reference` → learning `internal_reference()`: `Access.load()` (the sender must be able to open it), `normal_loc()` turns `18:42` or `page 14` into `[18:42]` / `[p. 14]`, `ordinal_concept()` reads "the third concept" from the text. `_visible()` → `GET /internal/lessons/visible` tells whether the peer can open it.
3. If the peer cannot open it, the composer can share first (`POST /api/lessons/{lesson_id}/share` with view permission).
4. Send → `POST /api/messages/{peer_id}` → `send_message()` (chat): needs `message:send`; `_connected()` → `GET /internal/connected` (only connected people can message); `_reference()` resolves the reference again; `send_direct()` stores body and reference encrypted in `direct_messages` (conversation from `_conversation()`); `Hub.publish()` sends a `dm` event; `audit.record()` logs `message.direct` (metadata only).
5. The peer's `connectLive()` receives the event and calls `pollBadges()`; opening the thread calls `GET /api/messages/{peer_id}` → `direct_thread()`: decrypts, marks as read, and marks each reference `available` / `peer_can_open` using `_visible()`.
6. `refCard()` (app.js) draws the reference; its "Open in the lesson" link carries `data-jump-t` or `data-jump-page`; the click handler stores `state.pendingJump`; `renderLesson()` calls `jumpTo()` → `seek()` to open the lesson at that moment or page.

### 3.7 The knowledge map / graph page

1. `route()` (app.js) — hash `#/graph` → `renderGraph()`; a lesson's Graph tab → `tabGraph()`.
2. `renderGraph()` → `GET /api/graph/tree` → `graph_tree()` (learning): `Access.visible_ids(item="graph")`; for each ready lesson `_lesson_graph()` returns the stored `analysis["graph"]`, or builds one with `graph.build()` for older lessons; `graph.tree()` turns each graph into lesson → topics → key concepts → terms (plus cross links); `walk()` collects ideas shared by several lessons.
3. `graphViews()` (app.js) — draws the Map/Network switch and calls `knowledgeMap()` first.
4. `knowledgeMap()` — the tree view: `kmIndex()` indexes nodes, `kmLayout()` places the open branches (using `kmFit()` and `kmWidth()` to measure labels); selecting an idea shows its definition and a clickable locator.
5. Network view → `GET /api/graph` → `library_graph()` → `graph.merge()` merges same-named concepts across lessons and adds `EDGE_TYPES` and `NODE_KINDS`; `drawGraph()` draws it after `layoutNetwork()` computes positions.
6. `tabGraph()` uses `GET /api/graph/tree?lesson_id=...` for one lesson, and the lesson's own `analysis.graph` (or `legacyGraph()` for very old lessons) for the network view.

How the graph is made, at generation time: `offline.finish_pack()` → `graph.build()` — nodes from concepts, glossary terms and chapter topics (`kind_of()` labels each node); edges from the model's relations, from wording in the text (`text_relations()`), from definitions (`prerequisites()`), from chapter membership and from co-occurrence.

### 3.8 Exporting the PDF report, study guide and other files

1. `drawLessonShell()` and `tabReport()` (app.js) show download links (plain HTML links, so the browser downloads directly through the gateway).
2. **Lecture report**: `GET /api/lessons/{lesson_id}/report` (shown on screen) and `GET /api/lessons/{lesson_id}/report.pdf` → `lesson_report_pdf()` → `_ready(need="download")` (lesson must be ready) → `build_report()` (content, provenance, the learner's mastery and results via `learning.concept_mastery()`) → `exports.report_pdf()` ([exports.py](../companion/exports.py)) using the `_Doc` PDF helper and `generated_by()`.
3. **Study guide**: `GET /api/lessons/{lesson_id}/study-guide.pdf` → `lesson_study_guide()` → `_ready(item="summary")`, `_source_info()` (title, author, link, citation), `shared_analysis()` (only shared items), `exports.length_label()` → `exports.study_guide_pdf()`, which collects cited locators with `references()`.
4. **Anki deck**: `GET /api/lessons/{lesson_id}/flashcards.apkg` → `lesson_anki()` → `_anki_notes()` → `exports.anki_notes()` → `exports.anki_deck()` (genanki, stable ids so a re-import updates the deck). `flashcards.txt` → `lesson_anki_text()` → `exports.anki_text()`.
5. **Transcript**: `GET /api/lessons/{lesson_id}/transcript.{fmt}` → `lesson_transcript()` → `exports.transcript_srt()` or `exports.transcript_txt()`.
6. **Notes**: `GET /api/lessons/{lesson_id}/notes.md` → `download_notes()`.
7. **All my data**: `renderPrivacy()` / `renderProfile()` link `GET /api/me/export` → users `export_me()` → `GET /internal/users/{user_id}/export` on learning (`internal_export()`) and chat (`internal_export()`), returned as one JSON file and audited as `user.export`.

---

## 4. Module by module

Tables list every public function, every HTTP endpoint, and the private helpers that matter. Pydantic request models (classes ending in `In`, such as `ChatIn`) only describe and validate request bodies; they are named once per module and not repeated in the tables.

### 4.1 Services

#### services/gateway/app.py — [app.py](../services/gateway/app.py)

The only public entry point. It serves the web client, adds security headers, rate-limits by client IP, forwards `/api/*` by the `ROUTES` regex table (first match wins; `LEGACY` maps old Phase 1 paths), proxies the `/ws` WebSocket to chat, and gathers admin views from all services.

| Function / endpoint | What it does | Called by | Calls |
|---|---|---|---|
| `route_for()` | Returns the service name for a path using `COMPILED` (the compiled `ROUTES`). | `proxy()` | — |
| `TokenBucket.allow()` | Token-bucket rate limiter per key; returns allowed or not, and the wait time. Three buckets in `LIMITS`: auth, upload, api. | `security_headers()` | — |
| `bucket_for()` | Chooses the bucket: sign-in/up → auth; new lessons → upload; else api. | `security_headers()` | — |
| `security_headers()` (HTTP middleware) | Rate limit for `/api/*` (429 with `Retry-After`), then adds `CSP`, `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options`, `Permissions-Policy`, and HSTS when TLS is on. | every request | `bucket_for()`, `TokenBucket.allow()`, `client_ip()`, `config.tls_enabled()` |
| `_get()` | GET another service and return (status, JSON); 0 if unreachable. | admin endpoints below | `http.call()` |
| `GET /api/admin/status` → `admin_status()` | Health of each service (`/ready`), Ollama models, queue and per-service stats. Needs `admin:system`. | app.js `adminStatus()` | `_get()`, `ollama.installed()`, `config.service_url()` |
| `GET /api/admin/audit` → `admin_audit()` | Merges audit entries from users, learning, chat and their chain checks. Needs `admin:audit`. | app.js `adminAudit()` | `_get()` on `/internal/audit` and `/internal/audit/verify` |
| `GET /api/admin/logs` → `admin_logs()` | Recent log lines, filterable by service, request ID, level. | app.js `adminLogs()` | `logs.read_logs()` |
| `GET /api/admin/trace/{request_id}` → `admin_trace()` | Every log line of one request ID across services, as timed steps. | app.js `adminTrace()` | `logs.trace()` |
| `GET /api/admin/requests` → `admin_requests()` | Latest request IDs seen at the gateway. | app.js `adminTrace()` | `logs.recent_requests()` |
| `GET /api/admin/monitoring` → `admin_monitoring()` | Last-hour numbers from logs: API latency percentiles, jobs, RAG queries, LLM speed and tokens, embeddings, vector DB, recent errors, plus a machine snapshot. | app.js `adminMonitoring()` | `logs.read_logs()`, `_pct()`, `_get()`, `sysmetrics.snapshot()` |
| `_pct()` | Percentile of a list. | `admin_monitoring()` | — |
| `WS /ws` → `websocket_proxy()` | Opens a WebSocket to chat with the user's `cc_access` token as a Bearer header and copies messages both ways. | app.js `connectLive()` | chat `websocket()` |
| `/api/{path:path}` (all methods) → `proxy()` | Forwards to the service from `route_for()`, streaming body and response; drops `HOP_BY_HOP` and `CLIENT_MAY_NOT_SET` headers; adds request ID, client IP and `x-gateway-token`. 503 if the service is down. | every `/api` call from app.js | `route_for()`, `logs.request_id_var`, `client_ip()`, `security.issue_service_token()`, `http.async_client()` |
| `/app`, `/app/{path}` → `web_app()` | Forwards to the Next.js process (`http.async_client("web")`) with the same header filtering as `proxy()`, plus `x-forwarded-for`/`-proto`. If it isn't running, returns the `WEB_DOWN` page (503) saying how to build it. The security middleware keeps the page's own nonce CSP, because it only sets missing headers. | the browser (pages under `/app`) | `client_ip()`, `http.async_client()`, `_streamed()` |
| `_streamed()` | Passes an upstream response through chunk by chunk with its headers (minus `HOP_BY_HOP`), so SSE reaches the browser as it's written. | `proxy()`, `web_app()` | — |
| static mount `/` | Serves [static/](../static/) (`index.html`, `app.js`, `style.css`). | the browser | — |

#### services/users/app.py — [app.py](../services/users/app.py)

Identity and the social graph: accounts, sessions, roles, connection requests, blocks, study groups and courses, organisations (tenants). Issues the RS256 access tokens that every other service checks. On import it creates its tables, the default tenant "Independent learners", and the JWT key pair (`security.private_key()`). Request models: `Credentials`, `LoginIn`, `Profile`, `ConfirmIn`, `GroupIn`, `RolesIn`, `TenantIn`, `MoveIn`, `DisabledIn`.

| Function / endpoint | What it does | Called by | Calls |
|---|---|---|---|
| `_check_db()` | Readiness check (user count). | `/ready` | `db.connect()` |
| `record()` | Audits an action with the actor and client IP. | most endpoints below | `audit.record()`, `client_ip()` |
| `roles_of()`, `public()` | Roles list of a user row; the public view of a user (profile fields only if visible). | many endpoints | `db.loads()` |
| `blocked_between()`, `blocked_by_me()`, `blocking_me()` | Block lookups. | `person()`, `people()`, `search_users()`, `my_connections()`, `internal_connected()` and others | `db.one()`, `db.all_()` |
| `code_hash()` | SHA-256 of an organisation join code. | `register()`, `create_tenant()`, `new_tenant_code()` | — |
| `_set_cookies()` | Sets `cc_access` and `cc_refresh` cookies (Secure when TLS is on). | `_start_session()`, `refresh()` | — |
| `_start_session()` | New session row, refresh token, access token, cookies. | `register()`, `login()` | `security.new_refresh_token()`, `security.issue_access_token()`, `_set_cookies()` |
| `POST /api/auth/register` → `register()` | Creates an account (first one is admin), optional organisation code. | app.js `renderAuth()` | `security.hash_password()`, `code_hash()`, `_start_session()`, `record()` |
| `POST /api/auth/login` → `login()` | Checks the password, refuses disabled accounts, upgrades old hashes. | app.js `renderAuth()` | `security.verify_password()`, `security.needs_rehash()`, `_start_session()`, `record()` |
| `POST /api/auth/refresh` → `refresh()` | Rotates the refresh token; detects reuse and revokes the session. | app.js `refreshSession()` | `security.hash_refresh_token()`, `security.new_refresh_token()`, `security.issue_access_token()`, `_set_cookies()`, `record()` |
| `POST /api/auth/logout` → `logout()` | Revokes the session and clears cookies. | app.js sign-out button handler | `auth.optional_user()`, `record()` |
| `GET /api/me` → `me()` | The signed-in user's profile, roles, permissions and tenant. | app.js `boot()`, `renderProfile()` | `auth.current_user()`, `public()`, `auth.permissions_for()` |
| `PUT /api/me` → `update_me()` | Saves profile fields and visibility. Needs `profile:edit`. | app.js `renderProfile()` | `auth.require()` |
| `connection_status()` | none / outgoing / incoming / connected / rejected / blocked, as seen by one user. | `_people()`, `request_connection()`, `internal_connected()` | `db.one()` |
| `visible_to()` | Whether a profile is shown to this viewer. | `_people()`, `person()` | — |
| `_topics()` | Study topics per user from learning (for "what you have in common"). | `_people()` | HTTP `GET /internal/topics` (learning) |
| `_people()` | Builds person cards with shared topics, match %, connection state. | `person()`, `people()`, `search_users()`, `user_by_username()` | `_topics()`, `connection_status()`, `public()` |
| `_connected_ids()` | Ids of accepted connections. | `person()` | `db.all_()` |
| `GET /api/people/{peer_id}` → `person()` | One profile with mutual connections. | app.js `renderPerson()` | `_people()`, `_connected_ids()`, `blocking_me()` |
| `GET /api/people` → `people()` | People in the same tenant, best topic match first. | app.js `renderCommunity()` | `_people()` |
| `GET /api/users/search` → `search_users()` | Search by username or name. | app.js `renderCommunity()` | `_people()` |
| `GET /api/users/by-username/{username}` → `user_by_username()` | Look up one user by username. | tests only | `_people()` |
| `GET /api/me/export` → `export_me()` | Everything about you from every service as one JSON download. | app.js `renderPrivacy()`, `renderProfile()` | HTTP `GET /internal/users/{user_id}/export` on learning and chat, `record()` |
| `DELETE /api/me` → `delete_me()` | Deletes the account after the password check; other services first; the last admin cannot delete. | app.js `renderProfile()` | HTTP `POST /internal/users/{user_id}/delete` on learning and chat, `record()` |
| `POST /api/people/{peer_id}/connect` → `request_connection()` | Sends a request, or accepts theirs if pending. | app.js `wirePeople()` | `connection_status()`, `record()`, `http.notify()` (chat event) |
| `DELETE /api/people/{peer_id}/connect` → `remove_connection()` | Cancels or removes a connection. | app.js `wirePeople()` | `record()` |
| `GET /api/connections` → `my_connections()` | Connected, incoming, outgoing and blocked lists. | app.js `renderCommunity()`, `tabShare()`, `renderMessages()` | `blocking_me()`, `blocked_by_me()` |
| `POST /api/people/{peer_id}/block` → `block()` | Blocks, ends any connection, withdraws direct shares. | app.js `wirePeople()` | `record()`, `http.notify()` → learning `/internal/blocked` |
| `DELETE /api/people/{peer_id}/block` → `unblock()` | Removes a block. | app.js `wirePeople()` | `record()` |
| `POST /api/connections/{request_id}/{decision}` → `answer_request()` | Accepts or rejects a request ("decline" kept for old clients). | app.js `renderCommunity()` | `record()`, `http.notify()` (chat event) |
| `GET /api/requests/count` → `pending_requests()` | Number of incoming requests (badge). | app.js `pollBadges()` | — |
| `_require_group()` | Loads a group, 404 if missing or in another tenant. | `join_group()`, `get_group()`, `internal_group_members()` | `db.one()` |
| `GET /api/groups` → `list_groups()` | Groups and courses in my tenant, with member and share counts. | app.js `renderCommunity()`, `tabShare()`; learning `lesson_access()` | HTTP `GET /internal/groups/share-counts` (learning) |
| `POST /api/groups` → `create_group()` | New group (or course, instructors only). | app.js `renderCommunity()` | `auth.require("group:create")`, `record()` |
| `POST /api/groups/{group_id}/join` → `join_group()` | Join a group. | app.js `renderCommunity()` | `_require_group()`, `record()` |
| `POST /api/groups/{group_id}/leave` → `leave_group()` | Leave a group. | app.js `renderGroup()` | `record()` |
| `GET /api/groups/{group_id}` → `get_group()` | Group details and members (members only). | app.js `renderGroup()` | `_require_group()` |
| `GET /api/admin/users` → `admin_users()` | All users. Needs `admin:users`. | app.js `adminUsers()` | — |
| `PUT /api/admin/users/{user_id}/roles` → `set_roles()` | Change roles; keeps at least one admin. | app.js `adminUsers()` | `roles_of()`, `record()` |
| `_new_code()` | Random join code like `4F2A-91C0-7B3E`. | `create_tenant()`, `new_tenant_code()` | — |
| `GET /api/admin/tenants` → `admin_tenants()` | Organisations with user and course counts. | app.js `adminUsers()`, `adminTenants()` | — |
| `POST /api/admin/tenants` → `create_tenant()` | New organisation; the code is shown once, only its hash is stored. | app.js `adminTenants()` | `_new_code()`, `code_hash()`, `record()` |
| `POST /api/admin/tenants/{tenant_id}/code` → `new_tenant_code()` | Rotates a join code. | app.js `adminTenants()` | `_new_code()`, `code_hash()`, `record()` |
| `PUT /api/admin/users/{user_id}/tenant` → `move_user()` | Moves a user to another organisation; ends groups, connections and sessions there. | app.js `adminUsers()` | `http.notify()` → learning `/internal/tenant-moved`, `record()` |
| `PUT /api/admin/users/{user_id}/disabled` → `set_disabled()` | Disables or enables an account (revokes sessions). | app.js `adminUsers()` | `record()` |
| `GET /internal/users` → `internal_users()` | Public view plus tenant of several users. | learning `_names()`, `Access.tenant_of()`, `lesson_access()`; chat `_users()` | `public()` |
| `GET /internal/connected` → `internal_connected()` | Whether two users are connected, not blocked, same tenant. | chat `_connected()`; learning `share_lesson()` | `connection_status()`, `blocked_between()` |
| `GET /internal/users/{user_id}/groups` → `internal_user_groups()` | Group ids of a user. | learning `Access.groups_of()`, `share_lesson()`, `group_lessons()` | — |
| `GET /internal/groups/{group_id}/members` → `internal_group_members()` | Members of a group. | chat `_members()`; learning `group_lessons()` | `_require_group()` |
| `GET /internal/audit`, `GET /internal/audit/verify` → `internal_audit()`, `internal_audit_verify()` | Audit entries and chain check. | gateway `admin_audit()` | `audit.entries()`, `audit.verify()` |
| `GET /internal/stats` → `internal_stats()` | Users, active sessions, groups. | gateway `admin_status()` | — |

#### services/learning/app.py — [app.py](../services/learning/app.py)

The biggest service: lessons, the study kit, practice and review, sharing, progress, the dashboard, the knowledge graph and exports. Creating a lesson stores the source and queues the pipeline. On import it runs `store.init()` and `queue.init()`. Request models: `YouTubeIn`, `RenameIn`, `AttemptIn`, `ReviewIn`, `ExplainIn`, `ShareIn`, `PermissionIn`, `StudyTimeIn`, `ForgetIn`, `MovedIn`, `BlockIn`.

*Helpers and system*

| Function / endpoint | What it does | Called by | Calls |
|---|---|---|---|
| `_check_db()`, `_check_queue()`, `_check_model()` | Readiness checks (lesson count, queue counts, local model). | `/ready` | `queue.stats()`, `ai.status()` |
| `record()` | Audits an action. | many endpoints | `audit.record()`, `client_ip()` |
| `_names()` | Display names of users. | `list_lessons()`, `get_lesson()` | HTTP `GET /internal/users` (users) |
| `GET /api/system/engine` → `engine()` | Which AI engine and models are in use. | app.js `showEngine()` | `ai.status()` |
| `GET /api/system/privacy` → `privacy_model()` | The privacy model: data classes, inventory, stores, where each AI stage runs. | app.js `renderPrivacy()` | `privacy.ai_locations()`, `privacy.remote_allowed()` |

*Lessons*

| Function / endpoint | What it does | Called by | Calls |
|---|---|---|---|
| `_new_lesson()` | Inserts a lesson (status queued, user's tenant) and queues `lesson.ingest`. | `add_youtube()`, `add_upload()`, `add_sample()` | `queue.enqueue()` |
| `POST /api/lessons/youtube/preview` → `preview_youtube()` | Video details and caption plan before adding. | app.js `previewYouTube()` | `youtube.preview()` |
| `POST /api/lessons/youtube` → `add_youtube()` | Adds a YouTube lesson. | app.js `previewYouTube()` (via `submitLesson()`) | `youtube.video_id()`, `youtube.quick_check()`, `_new_lesson()`, `record()` |
| `POST /api/lessons/upload` → `add_upload()` | Streams an upload (max 500 MB), validates by content, stores it encrypted, adds the lesson. | app.js `drawAddPanel()` (via `submitLesson()`) | `ingest.source_type_for()`, `ingest.validate_file()`, `storage.store()`, `EncryptedFiles.save()`, `_new_lesson()`, `record()` |
| `POST /api/lessons/sample` → `add_sample()` | Adds the bundled sample lecture. | app.js `drawAddPanel()` | `pipeline.sample_segments()`, `_new_lesson()`, `record()` |
| `_summary_row()` | The library-card view of a lesson (topics, difficulty, mastery, access). | `list_lessons()`, `get_lesson()` | `learning.concept_mastery()`, `learning.lesson_mastery()`, `Access.level()`, `_source_card()` |
| `shared_analysis()` | Cuts the study kit to the shared items of a `Grant`. | `get_lesson()`, `lesson_study_guide()`, `copy_lesson()`, `internal_reference()` | — |
| `_source_card()` | A few source facts for the card (thumbnail, duration, pages). | `_summary_row()` | — |
| `GET /api/lessons` → `list_lessons()` | All lessons the user can see. | app.js `drawLessons()`, `renderMessages()` | `Access.visible_ids()`, `_names()`, `_summary_row()` |
| `GET /api/lessons/{lesson_id}` → `get_lesson()` | One lesson with transcript, study kit, quiz, counts and mastery, filtered by the grant. | app.js `renderLesson()`, `renderMessages()` | `Access.load()`, `_summary_row()`, `learning.concept_mastery()`, `shared_analysis()` |
| `GET /api/lessons/{lesson_id}/passages` → `lesson_passages()` | The indexed passages, or how the lesson would be chunked. | app.js `tabStructure()` | HTTP `GET /internal/index/{lesson_id}/passages` (rag), `chunking.analyse()`, `chunking.public()` |
| `purge_lesson()` | Deletes every row of a lesson (`LESSON_ROWS`), everyone's progress included. | `delete_lesson()`, `internal_forget()` | — |
| `purge_lesson_elsewhere()` | Deletes the stored file, the vector index and the lesson chat. | `delete_lesson()`, `internal_forget()` | `EncryptedFiles.delete()`, `http.notify()` → rag and chat |
| `DELETE /api/lessons/{lesson_id}` → `delete_lesson()` | Owner deletes a lesson. | app.js `drawLessonShell()` | `Access.load()`, `purge_lesson()`, `purge_lesson_elsewhere()`, `record()` |
| `POST /api/lessons/{lesson_id}/regenerate` → `regenerate()` | Re-runs index and generate (or ingest if no text). Needs edit. | app.js `drawLessonShell()` | `Access.load()`, `store.set_status()`, `queue.enqueue()`, `record()` |
| `PUT /api/lessons/{lesson_id}` → `rename_lesson()` | Renames. Needs edit. | app.js `drawLessonShell()` | `Access.load()`, `record()` |

*Reports and exports*

| Function / endpoint | What it does | Called by | Calls |
|---|---|---|---|
| `_safe_name()` | A filename-safe version of the title. | export endpoints | — |
| `build_report()` | Report data: content, provenance, the learner's results. | `lesson_report()`, `lesson_report_pdf()` | `learning.concept_mastery()`, `learning.lesson_mastery()`, `exports.length_label()` |
| `_ready()` | `Access.load()` plus "must be ready" (409 otherwise). | report and export endpoints | `Access.load()` |
| `GET /api/lessons/{lesson_id}/report` → `lesson_report()` | Report as JSON. | app.js `tabReport()` | `_ready()`, `build_report()` |
| `GET /api/lessons/{lesson_id}/report.pdf` → `lesson_report_pdf()` | Report as PDF. Needs download. | app.js `drawLessonShell()`, `tabReport()` (links) | `_ready()`, `build_report()`, `exports.report_pdf()` |
| `_source_info()` | Title, author, link and one-line citation of the source. | `_anki_notes()`, `lesson_study_guide()` | — |
| `_anki_notes()` | Flashcards as Anki notes with chapter names. | `lesson_anki()`, `lesson_anki_text()` | `exports.anki_notes()`, `_source_info()` |
| `GET /api/lessons/{lesson_id}/flashcards.apkg` → `lesson_anki()` | Anki package. | app.js `tabReport()` (link) | `_ready()`, `_anki_notes()`, `exports.anki_deck()` |
| `GET /api/lessons/{lesson_id}/flashcards.txt` → `lesson_anki_text()` | Tab-separated deck. | app.js `tabReport()` (link) | `_ready()`, `_anki_notes()`, `exports.anki_text()` |
| `GET /api/lessons/{lesson_id}/study-guide.pdf` → `lesson_study_guide()` | Study guide PDF of the shared parts. | app.js `drawLessonShell()`, `tabReport()` (links) | `_ready()`, `_source_info()`, `shared_analysis()`, `exports.length_label()`, `exports.study_guide_pdf()` |
| `GET /api/lessons/{lesson_id}/transcript.{fmt}` → `lesson_transcript()` | Transcript as SRT or TXT. | app.js `tabReport()` (link) | `Access.load()`, `exports.transcript_srt()`, `exports.transcript_txt()` |
| `GET /api/lessons/{lesson_id}/notes.md` → `download_notes()` | Markdown notes. | app.js `tabNotes()`, `tabReport()` (links) | `Access.load()` |
| `GET /api/lessons/{lesson_id}/media` → `lesson_media()` | The uploaded original, decrypted on the fly, with HTTP byte ranges (`MEDIA_TYPES` sets the content type). | app.js `playerHtml()`, `jumpTo()`, the page-locator click handler | `Access.load()`, `storage.store()`, `EncryptedFiles.size()`, `EncryptedFiles.read_range()` |

*Practice and review*

| Function / endpoint | What it does | Called by | Calls |
|---|---|---|---|
| `POST /api/quiz/{question_id}/attempt` → `attempt()` | Grades an answer and stores the attempt. | app.js `tabQuiz()`, `tabAdaptive()` | `Access.load()`, `practice.grade_blank()`, `ai.grade_answer()`, `crypto.encrypt_text()` |
| `GET /api/lessons/{lesson_id}/cards` → `due_cards()` | Due flashcards (optionally one chapter or Bloom level). | app.js `tabCards()` | `Access.load()` |
| `POST /api/cards/{card_id}/review` → `review_card()` | SM-2 review: new schedule, review log. | app.js `tabCards()`, `renderReview()` | `Access.load()`, `learning.sm2()`, `srs.state()` |
| `_deck()` | Cards, reviews and log rows for a set of lessons. | `deck_stats()`, `todays_review()`, `dashboard_stats()` | — |
| `GET /api/lessons/{lesson_id}/cards/stats` → `deck_stats()` | Deck numbers: due, new, learning, young, mastered, retention, forecast. | app.js `tabCards()` | `Access.load()`, `_deck()`, `srs.stats()` |
| `GET /api/reviews/today` → `todays_review()` | Today's review across all lessons. | app.js `renderReview()` | `Access.visible_ids()`, `_deck()`, `srs.stats()`, `srs.state()` |
| `_ladder_rows()` | Formats the Bloom ladder per concept. | `adaptive_next()` | `adaptive.current_level()`, `adaptive.progress()` |
| `GET /api/lessons/{lesson_id}/adaptive` → `adaptive_next()` | Next adaptive question, the reason, and the ladder. | app.js `tabAdaptive()` | `Access.load()`, `adaptive.next_question()`, `adaptive.ladder()`, `_ladder_rows()` |
| `GET /api/lessons/{lesson_id}/bloom` → `bloom_profile()` | Questions, answers and accuracy per Bloom level. | tests only | `Access.load()` |
| `POST /api/lessons/{lesson_id}/explain` → `explain_back()` | Feynman check: grades the learner's own explanation of a concept. | app.js `tabExplain()` | `Access.load()`, `offline.build_units()`, `offline.definition_unit()`, `ai.evaluate_explanation()`, `crypto.encrypt_text()` |

*Sharing*

| Function / endpoint | What it does | Called by | Calls |
|---|---|---|---|
| `requested()` | Builds the wanted `Grant` from permissions/items or a legacy level. | `share_lesson()`, `change_permission()` | `Grant` |
| `_check_within()` | Refuses to grant more than the sharer holds. | `share_lesson()` | — |
| `_grant_row()` | A grant as stored columns (label, perms JSON, items JSON). | `share_lesson()`, `change_permission()` | — |
| `POST /api/lessons/{lesson_id}/share` → `share_lesson()` | Shares with one group or one connected person; announces it in chat. | app.js `tabShare()`, `renderMessages()` | `requested()`, `Access.load()`, `_check_within()`, HTTP users `/internal/users/{user_id}/groups` or `/internal/connected`, `_grant_row()`, `http.notify()` → chat, `record()` |
| `GET /api/lessons/{lesson_id}/access` → `lesson_access()` | Who has access and with what; owners see all grants. | app.js `tabShare()` | `Access.load()`, `store.share_grant()`, HTTP users `/internal/users` and `GET /api/groups` |
| `_own_share()` | Loads a share the user owns or made. | `change_permission()`, `revoke_share()` | — |
| `PUT /api/shares/{share_id}` → `change_permission()` | Owner changes what a share allows. | app.js `tabShare()` | `requested()`, `_own_share()`, `store.share_grant()`, `_grant_row()`, `record()` |
| `POST /api/lessons/{lesson_id}/copy` → `copy_lesson()` | Copies the shared items into the user's library (own encrypted file copy, own index). | app.js `drawLessonShell()` | `Access.load()`, `EncryptedFiles.decrypted_copy()`, `EncryptedFiles.save()`, `shared_analysis()`, `store.seal()`, `queue.enqueue()`, `record()` |
| `DELETE /api/shares/{share_id}` → `revoke_share()` | Removes a share. | app.js `tabShare()` | `_own_share()`, `record()` |
| `GET /api/groups/{group_id}/lessons` → `group_lessons()` | Material shared with a group and each member's mastery. | app.js `renderGroup()` | HTTP users `/internal/users/{user_id}/groups` and `/internal/groups/{group_id}/members`, `learning.concept_mastery()`, `learning.lesson_mastery()` |

*Progress and dashboard*

| Function / endpoint | What it does | Called by | Calls |
|---|---|---|---|
| `progress_stats()` | Mastery per lesson and concept, accuracy, cognitive profile, due cards, 14-day activity, streak. | `progress()`, `progress_report()` | `Access.visible_ids()`, `learning.concept_mastery()`, `learning.lesson_mastery()`, HTTP chat `/internal/activity` |
| `POST /api/study-time` → `study_time()` | Credits study time (at most the time since the last beat, max 120 s). | app.js `studyBeat()` | `Access.load()`, `analytics.day_of()` |
| `dashboard_stats()` | The whole personal dashboard and analytics. | `dashboard()` | `Access.visible_ids()`, `learning.concept_mastery()`, `analytics.topic_completion()`, `analytics.accuracy_by()`, `_deck()`, `srs.stats()`, `analytics.last_days()`, `analytics.weak_concepts()`, `analytics.recommendations()`, `analytics.learning_time()`, `analytics.weekly_accuracy()`, `analytics.weekly_retention()`, `analytics.revision_frequency()`, `analytics.consistency()` |
| `GET /api/dashboard` → `dashboard()` | Dashboard JSON. | app.js `renderDashboard()` | `dashboard_stats()` |
| `GET /api/progress` → `progress()` | Progress JSON. | app.js `renderDashboard()` | `progress_stats()` |
| `POST /api/progress/report` → `progress_report()` | AI-written learning report (headline, strengths, weak areas, advice). | app.js `renderDashboard()` | `progress_stats()`, `ai.learning_report()` |

*Knowledge graph*

| Function / endpoint | What it does | Called by | Calls |
|---|---|---|---|
| `_lesson_graph()` | The stored graph, or one built now for older lessons. | `internal_material()`, `library_graph()`, `graph_tree()` | `graph.build()` |
| `GET /api/graph` → `library_graph()` | One merged graph over all visible lessons. | app.js `renderGraph()` (Network view) | `Access.visible_ids()`, `_lesson_graph()`, `graph.merge()` |
| `GET /api/graph/tree` → `graph_tree()` | Each lesson as a tree, plus ideas shared by several lessons. | app.js `renderGraph()`, `tabGraph()` | `Access.visible_ids()`, `_lesson_graph()`, `graph.tree()` |

*Administration and internal endpoints*

| Function / endpoint | What it does | Called by | Calls |
|---|---|---|---|
| `GET /api/admin/queue` → `admin_queue()` | Queue stats and recent jobs. Needs `admin:system`. | app.js `adminQueue()` | `queue.stats()`, `queue.recent()` |
| `POST /api/admin/queue/{job_id}/retry` → `admin_retry()` | Re-queues a dead job. | app.js `adminQueue()` | `queue.retry_dead()`, `record()` |
| `_ids()` | Parses "1,2,3" into ints. | internal endpoints | — |
| `GET /internal/topics` → `internal_topics()` | Study topics per user. | users `_topics()` | — |
| `GET /internal/groups/share-counts` → `internal_share_counts()` | Shares per group. | users `list_groups()` | `_ids()` |
| `GET /internal/lessons/{lesson_id}/material` → `internal_material()` | Lesson text, graph and the learner's own concept mastery for chat, after an interact check. | chat `_material()` | `Access.load()`, `_lesson_graph()`, `learning.concept_mastery()` |
| `POST /api/lessons/{lesson_id}/review-concept` → `review_concept()` (`ConceptIn`) | Makes a concept's flashcards due now: what a confirmed `schedule_review` proposal from the chat does. 404 if the lesson has no cards on it. | HTTP from `tabChat()`'s Confirm button | `Access.load(item="flashcards")`, `db.placeholders()` |
| `ordinal_concept()` | "the third concept" → 3. | `internal_reference()` | — |
| `normal_loc()` | "18:42" or "page 14" → `[18:42]` or `[p. 14]`. | `internal_reference()` | — |
| `GET /internal/lessons/{lesson_id}/reference` → `internal_reference()` | Resolves what a message reference points at. | chat `_reference()` | `Access.load()`, `shared_analysis()`, `ordinal_concept()`, `normal_loc()` |
| `GET /internal/users/{user_id}/export` → `internal_export()` | Everything learning holds about a learner, decrypted. | users `export_me()` | `store.explanation_text()`, `crypto.decrypt_text()` |
| `POST /internal/users/{user_id}/delete` → `internal_forget()` | Erases a learner's lessons, progress and shares (`LEARNER_ROWS`). | users `delete_me()` | `purge_lesson()`, `purge_lesson_elsewhere()` |
| `POST /internal/tenant-moved` → `internal_tenant_moved()` | Moves a user's lessons to the new tenant. | users `move_user()` | — |
| `POST /internal/blocked` → `internal_blocked()` | Withdraws direct shares from a blocker to the blocked person. | users `block()` | — |
| `GET /internal/lessons/visible` → `internal_visible()` | Which of these lessons a user can open. | chat `_visible()` | `Access.visible_ids()` |
| `GET /internal/groups/{group_id}/material` → `internal_group_material()` | Segments of every ready lesson shared with a group. | chat `post_group_message()` | — |
| `GET /internal/audit`, `GET /internal/audit/verify`, `GET /internal/stats` → `internal_audit()`, `internal_audit_verify()`, `internal_stats()` | Audit entries, chain check, and lesson/queue/engine stats. | gateway `admin_audit()`, `admin_status()`, `admin_monitoring()` | `audit.entries()`, `audit.verify()`, `queue.stats()`, `queue.recent()`, `ai.status()` |

#### services/learning/store.py — [store.py](../services/learning/store.py)

The learning database (tables, migrations, sealed columns) and the permission model for shared lessons. Used by the learning API and by the worker. `SEALED` columns (`segments`, `analysis`, `notes_md`) are encrypted with the "lecture" key; reads decrypt them automatically through `db.seal_columns()`.

| Function / class | What it does | Called by | Calls |
|---|---|---|---|
| `seal()` | Encrypts text with the lecture key. | pipeline `ingest_lesson()`, `store_pack()`, `init()`, learning `copy_lesson()` | `crypto.encrypt_text()` |
| `init()` | Creates tables, runs migrations, encrypts old plaintext rows once. | learning app start, worker `main()` | `db.init()`, `seal()` |
| `merge_meta()` | Merges details into a lesson's `source_meta`. | pipeline `ingest_lesson()` | `db.connect()` |
| `set_status()` | Sets status and detail; tells the owner's browser via chat. | pipeline stages and `Reporter.__call__()`, `on_dead()`, learning `regenerate()` | `http.notify()` → chat `/internal/events` |
| `store_pack()` | Replaces quiz, flashcards, analysis, notes and provenance in one transaction. | pipeline `generate_lesson()` | `seal()` |
| `explanation_text()` | Decrypts an explanation. | learning `internal_export()` | `crypto.decrypt_text()` |
| `Grant` (with `label`, `__or__`) | A set of permissions (`PERMS`) and items (`ITEMS`); two grants add up through `__or__` (the "or" operator). `OWNER` holds everything. | `Access`, learning sharing code | — |
| `share_grant()` | A `shares` row as a `Grant` (old one-level shares mapped by `LEGACY`). | `Access.grant()`, learning `lesson_access()`, `change_permission()` | — |
| `Access.tenant_of()` | A user's tenant, cached per request; fails closed if users is down. | `Access.grant()` | HTTP `GET /internal/users` |
| `Access.groups_of()` | A user's groups, cached per request; fails closed. | `Access.grant()`, `Access.visible_ids()` | HTTP `GET /internal/users/{user_id}/groups` |
| `Access.grant()` | The effective grant of a user on a lesson (owner, or shares whose grantor still holds reshare, same tenant, no cycles). | `Access.level()`, `Access.visible_ids()`, `Access.load()` | `tenant_of()`, `groups_of()`, `share_grant()` |
| `Access.level()` | The one-word label (owner, edit, reshare, view). | learning `_summary_row()` | `grant()` |
| `Access.visible_ids()` | Lesson ids a user can open, optionally needing an item or permission. | learning list, review, dashboard, graph and internal endpoints | `groups_of()`, `grant()` |
| `Access.load()` | Loads a lesson and enforces a permission and item (404/403). | almost every learning endpoint that takes a `lesson_id` | `grant()` |

#### services/learning/pipeline.py — [pipeline.py](../services/learning/pipeline.py)

The three jobs a worker runs for each lesson. Each stage queues the next, so a failure is retried from that stage only. `HANDLERS` maps job type to function; `JOB_TYPES` lists them.

| Function / class | What it does | Called by | Calls |
|---|---|---|---|
| `Permanent` | An error that retrying cannot fix; the lesson fails at once. | raised by the stages | — |
| `sample_segments()` | Reads `companion/samples/intro_to_ml.txt` and times it at 2.5 words per second. | learning `add_sample()`, `ingest_lesson()` | — |
| `_lesson()` | Loads the lesson row or raises `Permanent`. | all three stages | `db.connect()` |
| `Reporter.__call__()` | Writes progress to the lesson and the job heartbeat, at most every 2.5 s per stage. | the ingest and generate stages (passed as `progress`) | `store.set_status()`, the worker's `progress()` |
| `_summary()` | One-line summary of what was extracted. | `ingest_lesson()` | — |
| `ingest_lesson()` | Job `lesson.ingest`: source → segments, normalised and stored encrypted; queues index. | worker `run_job()` | `youtube.ingest()`, `EncryptedFiles.decrypted_copy()`, `ingest.extract_file()`, `transcript.process()`, `store.seal()`, `store.merge_meta()`, `queue.enqueue()` |
| `index_lesson()` | Job `lesson.index`: asks rag to chunk and embed; stores the structure; queues generate (or stops at ready for a copy). | worker `run_job()` | `store.set_status()`, `http.post_json()` → rag `/internal/index`, `chunking.analyse()` (fallback), `queue.enqueue()` |
| `generate_lesson()` | Job `lesson.generate`: builds and stores the study kit. | worker `run_job()` | `ai.status()`, `ai.study_pack()`, `store.store_pack()`, `store.set_status()` |
| `on_dead()` | Marks the lesson failed with the reason. | worker `run_job()` | `store.set_status()` |

#### services/chat/app.py — [app.py](../services/chat/app.py)

Chat with a lesson, group chat, private messages, and live events. Message text and lesson chat history are encrypted. A WebSocket hub pushes events (new messages, lesson status, connection requests) to the user's open tabs. Request models: `EventIn`, `ChatIn`, `MessageIn`, `GroupPostIn`, `RefIn`, `DirectMessageIn`, `DirectIn`.

| Function / endpoint | What it does | Called by | Calls |
|---|---|---|---|
| `_check_db()` | Readiness check. | `/ready` | — |
| `Hub.add()`, `Hub.remove()` | Track open WebSockets per user. | `websocket()` | `metrics.WS_CONNECTIONS` |
| `Hub.send()` | Sends an event to every open socket of the given users. | `publish_event()`, `Hub.publish()` | — |
| `Hub.publish()` | Fire-and-forget send from any thread. | `_post_group()`, `send_direct()` | `Hub.send()` |
| `WS /ws` → `websocket()` | Accepts a socket after checking the JWT; answers "ping". | gateway `websocket_proxy()` | `security.verify_access_token()`, `Hub.add()`, `Hub.remove()` |
| `POST /internal/events` → `publish_event()` | Other services push an event to users. | learning `store.set_status()`; users `request_connection()`, `answer_request()` | `Hub.send()` |
| `ground_citations()` | Removes locators the lesson does not contain; now a wrapper of `rag.verify_locators()`, which the pipeline's `verify_locators` hook calls. | kept for callers | `rag.verify_locators()` |
| `_retriever()` | Returns a `retrieve()` function that searches through rag, or falls back to keywords. | `post_chat()`, `post_group_message()` | HTTP `POST /internal/search` (rag), `ai._keyword_retrieve()` |
| `_material()` | Lesson text and graph from learning, with the access check. | `get_chat()`, `post_chat()`, `clear_chat()` | HTTP `GET /internal/lessons/{lesson_id}/material` |
| `GET /api/lessons/{lesson_id}/chat` → `get_chat()` | The user's chat history with a lesson. | app.js `tabChat()` | `_material()`, `crypto.decrypt_text()` |
| `POST /api/lessons/{lesson_id}/chat` → `post_chat()` | Asks a question (RAG); stores both messages. Needs `chat:use`. | app.js `tabChat()` | `_material()`, `ai.answer_question()`, `_retriever()`, `ground_citations()`, `crypto.encrypt_text()` |
| `POST /api/lessons/{lesson_id}/chat/stream` → `stream_chat()` | The same turn as Server-Sent Events (status, sources, token, citations, final, cancelled, error); a closed connection stops the model. See [phase-17/STREAMING.md](phase-17/STREAMING.md). | app.js `streamApi()` from `tabChat()` | `_chat_inputs()`, `ai.answer_question(stream=True)`, `_chat_result()`, `event_stream()` |
| `_chat_inputs()`, `_chat_result()` | A chat turn's lesson, history and sources; storing the turn and building the response. Shared by both chat endpoints. | `post_chat()`, `stream_chat()` | `_material()`, `crypto`, `db` |
| `event_stream()`, `_sse()` | The SSE body: forwards events, keep-alives every 5 s, checks `is_disconnected()` every 50 ms and sets the cancel event; one event's text. | `stream_chat()` | — |
| `DELETE /api/lessons/{lesson_id}/chat` → `clear_chat()` | Clears the history. | app.js `tabChat()` | `_material()` |
| `_members()`, `_require_member()` | Group members from users; 403 if not a member. | group endpoints | HTTP `GET /internal/groups/{group_id}/members` |
| `_post_group()` | Stores a group message encrypted and pushes an event. | `post_group_message()`, `internal_group_message()` | `crypto.encrypt_text()`, `Hub.publish()` |
| `GET /api/groups/{group_id}/messages` → `group_messages()` | Group messages after an id. | app.js `renderGroup()` | `_require_member()`, `crypto.decrypt_text()` |
| `POST /api/groups/{group_id}/messages` → `post_group_message()` | Posts a message; `/ask ...` is answered by the AI from the group's shared material. | app.js `renderGroup()` | `_require_member()`, `_post_group()`, HTTP learning `/internal/groups/{group_id}/material`, `ai.answer_question()`, `ground_citations()` |
| `POST /internal/group-messages` → `internal_group_message()` | Posts on behalf of a user (share announcements). | learning `share_lesson()` | `_members()`, `_post_group()` |
| `_connected()` | Whether two users may message each other. | `direct_thread()`, `send_message()` | HTTP `GET /internal/connected` (users) |
| `_conversation()` | Finds or creates the conversation row of two users. | `send_direct()`, `direct_thread()` | — |
| `send_direct()` | Stores a private message (and reference) encrypted; pushes a `dm` event. | `send_message()`, `internal_direct()` | `_conversation()`, `crypto.encrypt_text()`, `Hub.publish()` |
| `_users()` | User names from users. | `conversations()`, `direct_thread()` | HTTP `GET /internal/users` |
| `GET /api/messages` → `conversations()` | Conversations with last message and unread count. | app.js `renderMessages()` | `_users()`, `crypto.decrypt_text()` |
| `GET /api/messages/unread` → `unread_count()` | Unread private messages (badge). | app.js `pollBadges()` | — |
| `_reference()` | Resolves a lesson reference through learning (sender must be able to open it). | `preview_reference()`, `send_message()` | HTTP `GET /internal/lessons/{lesson_id}/reference` |
| `GET /api/messages/reference` → `preview_reference()` | What a reference would attach, and whether the peer can open it. | app.js `renderMessages()` | `_reference()`, `_visible()` |
| `_visible()` | Which lessons a user can open (empty if learning is down). | `preview_reference()`, `direct_thread()` | HTTP `GET /internal/lessons/visible` |
| `GET /api/messages/{peer_id}` → `direct_thread()` | The thread with one person; marks as read; flags reference availability. | app.js `renderMessages()` | `_users()`, `_conversation()`, `crypto.decrypt_text()`, `_visible()`, `_connected()` |
| `POST /api/messages/{peer_id}` → `send_message()` | Sends a private message with an optional reference. Needs `message:send`. | app.js `renderMessages()` | `_connected()`, `_reference()`, `send_direct()`, `audit.record()` |
| `POST /internal/direct-messages` → `internal_direct()` | Sends a message on behalf of a user (share announcements). | learning `share_lesson()` | `send_direct()` |
| `POST /internal/lessons/{lesson_id}/delete` → `internal_delete_lesson()` | Deletes a lesson's chat. | learning `purge_lesson_elsewhere()` | — |
| `GET /internal/users/{user_id}/export` → `internal_export()` | A learner's chats and messages, decrypted. | users `export_me()` | `crypto.decrypt_text()` |
| `POST /internal/users/{user_id}/delete` → `internal_forget()` | Erases what a learner wrote. | users `delete_me()` | — |
| `GET /internal/activity` → `internal_activity()` | Times of questions asked (for the activity chart). | learning `progress_stats()` | — |
| `GET /internal/audit`, `GET /internal/audit/verify`, `GET /internal/stats` → `internal_audit()`, `internal_audit_verify()`, `internal_stats()` | Audit and stats. | gateway `admin_audit()`, `admin_status()` | `audit.entries()`, `audit.verify()` |

#### services/rag/app.py — [app.py](../services/rag/app.py)

The RAG engine and the only owner of the vector database (embedded Qdrant allows one process). It chunks and embeds lessons, and ranks passages for a question. On shutdown it closes the store (`vectors.reset()`). Request models: `IndexIn`, `Source`, `SearchIn`.

| Function / endpoint | What it does | Called by | Calls |
|---|---|---|---|
| `_check_store()`, `_check_embedder()` | Readiness: passage count; embedding model available (not critical). | `/ready` | `vectors.store()`, `models.embedder()` |
| `chunks_for()` | Semantic chunks with an index number, and the structure found. | `index()`, `search()` | `chunking.analyse()`, `chunking.public()` |
| `_hit()` | A passage as a search hit with its metadata (`META`). | `search()` | — |
| `POST /internal/index` → `index()` | Deletes old passages, chunks (with embeddings when available), embeds and upserts. Returns structure and count. | pipeline `index_lesson()` | `vectors.store()`, `QdrantStore.delete()`, `models.embedder()`, `chunks_for()`, `chunking.embedding_text()`, `OllamaEmbedder.embed()`, `QdrantStore.upsert()`, `logs.span()` |
| `GET /internal/index/{lesson_id}/passages` → `passages()` | Stored passages without vectors. | learning `lesson_passages()` | `QdrantStore.passages()` |
| `POST /internal/index/{lesson_id}/delete` → `delete()` | Removes a lesson's passages. | learning `purge_lesson_elsewhere()` | `QdrantStore.delete()` |
| `POST /internal/search` → `search()` | Embeds the question and ranks stored passages (hybrid; BM25 only when there are no vectors). Lessons without stored passages are chunked on the fly. | chat `_retriever()` | `QdrantStore.passages()`, `chunks_for()`, `OllamaEmbedder.embed()`, `retrieval.rank()`, `logs.event()` |
| `GET /internal/stats` → `stats()` | Store description, passage count, embedding model. | gateway `admin_status()`, `admin_monitoring()` | `vectors.store()`, `models.embedder()` |

#### services/worker/main.py — [main.py](../services/worker/main.py)

The pipeline worker. Run with `python -m services.worker.main`; the launcher starts `COMPANION_WORKERS` of them. While a job runs, a heartbeat thread extends its lease so a long transcription is not given to another worker.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `run_job()` | Runs one claimed job: starts the heartbeat thread (`beat()` every `LEASE` / 3 seconds), carries the job's request ID into the logs, calls the handler, then completes, retries or marks it dead. Records metrics and `job.start`/`job.finish` events. | `main()`, `drain()` | `pipeline.HANDLERS`, `queue.heartbeat()`, `queue.complete()`, `queue.fail()`, `pipeline.on_dead()`, `logs.event()` |
| `drain()` | Runs every ready job now (for tests and one-off processing). | tests | `queue.claim()`, `run_job()` |
| `main()` | Sets up logging, the database and queue, a metrics port (8105+), signal handlers; then loops claim → run, backing off up to 5 s when idle, and updates queue-depth metrics. | `launcher.py` (as a process) | `logs.setup()`, `store.init()`, `queue.init()`, `queue.claim()`, `run_job()`, `queue.stats()` |

`services/__init__.py` holds only a docstring; the other `__init__.py` files in `services/*/` are empty and only mark packages.

### 4.2 Shared core: platform_core

`platform_core/__init__.py` only lists the modules in its docstring.

#### platform_core/config.py — [config.py](../platform_core/config.py)

Settings from environment variables, read through functions so tests and the launcher can change them before a service starts. `PORTS` holds the default ports; `ROOT` is the project folder.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `env()`, `flag()` | Read a variable; read a yes/no flag. | everywhere | — |
| `data_dir()`, `log_dir()`, `key_dir()` | The data, log and key folders (created if missing). | `db_path()`, `logs.setup()`, `security`, `storage`, `vectors`, `sysmetrics` | `env()` |
| `db_path()` | `data/<service>.db`. | users, learning store, chat, queue, `SqliteStore` | `data_dir()` |
| `port()` | A service's port (`COMPANION_PORT` for the gateway, `COMPANION_<SERVICE>_PORT` for others). | `launcher.py`, `service_url()` | `env()` |
| `service_url()` | A service's base URL (overridable with `COMPANION_<SERVICE>_URL`). | `http.client()`, gateway | `port()` |
| `ollama_host()` | `COMPANION_OLLAMA_HOST`, default `http://127.0.0.1:11435`. | `OllamaLLM.from_config()`, `ai.status()`, gateway, privacy | `env()` |
| `tls_enabled()` | `COMPANION_TLS` flag. | gateway headers, users cookies, launcher | `flag()` |

#### platform_core/service.py — [service.py](../platform_core/service.py)

Builds each service's FastAPI app with the shared pieces: request IDs, access logging, metrics, `/health`, `/ready`, `/metrics` and safe error responses.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `create_app()` | Creates the app. Its `observe` middleware sets the request ID (from `x-request-id` or new), the service name and user context, logs each request with its latency, counts metrics, and turns crashes into a 500 with the request ID. Adds `GET /health`, `GET /ready` (runs the service's checks) and `GET /metrics`. | every service app, at import | `logs.setup()`, `logs.new_request_id()`, `metrics.HTTP_REQUESTS`, `metrics.HTTP_LATENCY`, `metrics.render()` |
| `client_ip()` | The caller's IP; believes `x-forwarded-for` only from a trusted proxy or a request the gateway signed. | gateway rate limit, `record()` in users/learning, `_start_session()`, chat `send_message()` | `_trusted_proxies()`, `_vouched_for()` |
| `_trusted_proxies()`, `_vouched_for()` | `COMPANION_TRUSTED_PROXIES`; checks `x-gateway-token`. | `client_ip()` | `security.verify_service_token()` |

#### platform_core/logs.py — [logs.py](../platform_core/logs.py)

Central logging. Every service writes JSON lines to `logs/<service>.jsonl`. Context variables (`request_id_var`, `user_id_var`, `service_var`) put the request ID and user ID in every line, so one action can be followed across services and through the job queue.

| Function / class | What it does | Called by | Calls |
|---|---|---|---|
| `JsonFormatter.format()`, `ConsoleFormatter.format()` | JSON line for the file; short line for the console. | the logging system | — |
| `setup()` | Configures root logging for a process (console + rotating JSON file, 5 MB × 3). | `create_app()`, worker `main()` | `config.log_dir()` |
| `new_request_id()` | `REQ-<date>-<random>`. | `create_app()` middleware | — |
| `event()` | Logs one operation with operation, status, latency and error fields. | `span()`, `OllamaLLM.chat()`, rag `search()`, worker `run_job()` | — |
| `span()` | Times a block and logs it as an operation (also on error). | `OllamaEmbedder.embed()`, `FasterWhisper.transcribe()`, rag `index()` | `event()` |
| `read_logs()` | Reads recent entries across services with filters. | gateway `admin_logs()`, `admin_monitoring()`, `trace()`, `recent_requests()` | `config.log_dir()` |
| `trace()` | All lines of one request ID, oldest first. | gateway `admin_trace()` | `read_logs()` |
| `recent_requests()` | Latest request IDs at the gateway. | gateway `admin_requests()` | `read_logs()` |

#### platform_core/metrics.py — [metrics.py](../platform_core/metrics.py)

Prometheus metrics, one `REGISTRY` per process, exposed at `/metrics`. Defines counters and histograms such as `HTTP_REQUESTS`, `HTTP_LATENCY`, `JOBS`, `JOB_SECONDS`, `MODEL_SECONDS`, `MODEL_TOKENS`, `MODEL_TTFT`, `MODEL_ERRORS`, `QUEUE_DEPTH`, `WS_CONNECTIONS`, `RATE_LIMITED`, `RAG_QUERIES`, `VECTOR_SECONDS`.

| Function / class | What it does | Called by | Calls |
|---|---|---|---|
| `_register_system_collector()` | Adds the system-metrics collector at import. | module import | `sysmetrics.Collector` |
| `render()` | The metrics text and content type. | `/metrics` in `create_app()` | `generate_latest` |
| `Timer` | Context manager that observes a histogram. | `OllamaLLM.chat()`, `OllamaEmbedder.embed()`, `FasterWhisper.transcribe()`, `RapidOCREngine.read()`, rag `index()` and `search()` | — |

#### platform_core/sysmetrics.py — [sysmetrics.py](../platform_core/sysmetrics.py)

Machine metrics: CPU, RAM, GPU, disk, database sizes, vector DB size, Ollama memory.

| Function / class | What it does | Called by | Calls |
|---|---|---|---|
| `cpu_percent()` | CPU use since the previous reading (one shared baseline). | `snapshot()` | psutil |
| `gpu()` | GPU name, use and memory from `nvidia-smi`, cached 10 s. | `snapshot()` | — |
| `_size_mb()`, `ollama_mb()` | Size of a file/folder; memory of Ollama processes. | `snapshot()` | — |
| `snapshot()` | All numbers as a dict. | gateway `admin_monitoring()`, `Collector.collect()` | the above, `config.data_dir()` |
| `Collector.collect()` | Exports the snapshot as Prometheus gauges at scrape time. | Prometheus registry | `snapshot()` |

#### platform_core/hooks.py — [hooks.py](../platform_core/hooks.py)

The Hook API: lifecycle interceptors around every model call. A `HookContext` (request, state, output, engine, flags, trace) passes through pre → tools → model → post; a hook is `fn(ctx) -> note or None`. A failing hook is recorded and skipped, a critical one stops the request. See [phase-17/HOOKS.md](phase-17/HOOKS.md).

| Function / class | What it does | Called by | Calls |
|---|---|---|---|
| `HookContext` (`finish()`, `flag()`, `emit()`) | One model call's request, shared state, output and trace; `finish()` answers without the model, `flag()` adds a warning, `emit()` tells listeners (status, sources, citations, done). | `ai.answer_question()`, `ai._complete()`, every hook | listeners |
| `hook()` | Gives a hook function its display name and `critical` flag. | `companion/hooks.py` | — |
| `ModelHookPipeline` (`pre()`, `tools()`, `post()`, `on_event()`, `describe()`, `run()`) | Registers hooks by stage and runs pre → tools → model → post, recording each hook in `ctx.trace` and the log. | `hooks.chat_pipeline()`, `hooks.generation_pipeline()` | `_add()`, `_stage()`, `_record()` |
| `_add()`, `_stage()`, `_record()` | Register hooks; run one stage (skipping a failing hook, raising `HookError` for a critical one); record timing and note. | `ModelHookPipeline` | `logs.event()` |
| `HookError`, `ToolNotAllowed` | A critical hook failed; a model asked for a tool that isn't registered. | `_stage()`; `ToolRegistry.call()` | — |
| `Tool`, `ToolRegistry` (`schemas()`, `call()`) | The allow-list of tools a model may call; a tool that writes becomes a proposal the learner confirms instead of running. | `hooks.TOOLS`, `ai._tool_loop()` | the tool's function |

#### platform_core/http.py — [http.py](../platform_core/http.py)

Service-to-service HTTP by service name. Every call carries a service token and the request ID. Clients never store cookies (`_stateless()`), so one user's cookie can never be sent for another.

| Function / class | What it does | Called by | Calls |
|---|---|---|---|
| `ServiceUnavailable` | Raised when a service cannot be reached. | caught by callers such as `Access.tenant_of()` and gateway `_get()` | — |
| `register_inprocess()` | Replaces the network with in-process apps for tests. | tests only (`conftest.py`) | — |
| `headers()` | `X-Service-Token`, `X-Request-ID` and optional user Bearer token. | `call()` | `security.issue_service_token()`, `logs.request_id_var` |
| `client()`, `async_client()` | Shared sync/async httpx clients per service. | `call()`; gateway `proxy()` | `config.service_url()`, `_stateless()` |
| `call()` | One request; raises `ServiceUnavailable` or an HTTP error. | `get_json()`, `post_json()`, `notify()`, chat `_material()`, `_members()`, `_reference()`, gateway `_get()`, learning `lesson_access()` | `headers()`, `client()` |
| `get_json()`, `post_json()` | `call()` and return JSON. | users, learning, chat, store, pipeline | `call()` |
| `notify()` | Best-effort POST that never raises (events, clean-up). | `store.set_status()`, users `request_connection()`, `block()`, `answer_request()`, `move_user()`, learning `share_lesson()`, `purge_lesson_elsewhere()` | `call()` |

#### platform_core/security.py — [security.py](../platform_core/security.py)

Passwords, keys and tokens. Passwords: PBKDF2-SHA256 with 600,000 iterations. User tokens: RS256 JWTs for 15 minutes (`ACCESS_TTL`); only users holds the private key. Service tokens: HS256 JWTs for 120 seconds (`SERVICE_TTL`) with an internal secret.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `hash_password()`, `verify_password()`, `needs_rehash()` | Hash, check, and detect old hashes. | users `register()`, `login()`, `delete_me()` | — |
| `_create_once()` | Writes a key file exactly once, even with several services starting. | `secret_bytes()`, `private_key()` | — |
| `secret_bytes()` | A secret from the environment or a key file made on first use. | `issue_service_token()`, `verify_service_token()`, `crypto.key()` | `config.env()`, `config.key_dir()`, `_create_once()` |
| `private_key()` | The JWT signing key (creates the pair if missing). | users app import, `issue_access_token()` | `_create_once()` |
| `public_key()` | The verification key (waits for users to create it). | `verify_access_token()` | — |
| `reset_key_cache()` | Clears the cached keys. | no caller in the current code | — |
| `issue_access_token()`, `verify_access_token()` | Sign and verify the RS256 user token (issuer, audience, expiry). | users `_start_session()`, `refresh()`; `auth.current_user()`, chat `websocket()` | `private_key()`, `public_key()` |
| `new_refresh_token()`, `hash_refresh_token()` | Random refresh token and its SHA-256. | users `_start_session()`, `refresh()`, `logout()` | — |
| `issue_service_token()`, `verify_service_token()` | Sign and verify the HS256 service token. | `http.headers()`, gateway `proxy()`; `auth.require_service()`, `_vouched_for()` | `secret_bytes()` |

#### platform_core/auth.py — [auth.py](../platform_core/auth.py)

FastAPI dependencies for authentication and role-based access control. `ROLES` is learner < instructor < admin; `PERMISSIONS` lists what each adds (for example `lesson:create`, `chat:use`, `admin:system`).

| Function / class | What it does | Called by | Calls |
|---|---|---|---|
| `permissions_for()` | The permission set of a list of roles (higher roles include lower ones). | `current_user()`, users `me()` | — |
| `User`, `User.can()` | The signed-in user (id, roles, tenant, token, permissions). | every endpoint | — |
| `_token_from()` | Token from `Authorization: Bearer` or the `cc_access` cookie. | `current_user()` | — |
| `current_user()` | Verifies the token and builds a `User`; 401 if missing, invalid or expired. | endpoints via `Depends`, `optional_user()`, `require()` | `security.verify_access_token()`, `permissions_for()` |
| `optional_user()` | `current_user()` or `None`. | users `logout()` | `current_user()` |
| `require()` | Dependency factory: the user must hold a permission (403 otherwise). | endpoints such as `add_youtube()`, `post_chat()`, admin endpoints | `current_user()`, `User.can()` |
| `require_service()` | Dependency for `/internal/*`: needs a valid service token. | all internal endpoints | `security.verify_service_token()` |

#### platform_core/audit.py — [audit.py](../platform_core/audit.py)

Tamper-evident audit log in each service's `audit_log` table. Each entry stores SHA-256 of its content plus the previous entry's hash, so editing or deleting any entry breaks the chain.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `_digest()` | Hash of an entry plus the previous hash. | `record()`, `verify()` | — |
| `record()` | Appends an entry in a write transaction (no forks in the chain). | users `record()`, learning `record()`, chat `send_message()` | `db.connect()`, `logs` context vars |
| `verify()` | Walks the chain and reports where it breaks. | `internal_audit_verify()` in users, learning, chat | `_digest()` |
| `entries()` | Recent entries, filterable by action or actor. | `internal_audit()` in users, learning, chat | `db.all_()` |

#### platform_core/crypto.py — [crypto.py](../platform_core/crypto.py)

Encryption at rest with AES-256-GCM. One master key (`COMPANION_MASTER_KEY` or `data/keys/master.key`); a separate key per purpose ("fields", "lecture", "files") is derived with HKDF. Text is stored as `enc1:<base64>`.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `key()` | Derives and caches the key for a purpose. | all functions below | `security.secret_bytes()` |
| `reset()` | Clears cached keys. | tests only | — |
| `encrypt_text()`, `decrypt_text()` | Encrypt/decrypt a text field (values without the prefix pass through). | `store.seal()`, `db` sealed-row factory, chat, learning `attempt()`, `explain_back()`, exports | `key()` |
| `encrypt_file()` | Encrypts a file in 1 MiB chunks; each chunk is bound to its index and the total size. | `EncryptedFiles.save()` | `key()`, `_aad()` |
| `plaintext_size()` | Size from the header. | `EncryptedFiles.size()` | — |
| `decrypt_range()` | Decrypts only the chunks covering a byte range. | `EncryptedFiles.read_range()` | `key()`, `_aad()` |
| `DecryptionError` | Raised when stored data can't be decrypted (a wrong key or tampered bytes); AES-GCM's check fails rather than returning garbage. | raised by the decrypt functions | — |

#### platform_core/db.py — [db.py](../platform_core/db.py)

SQLite access for a service's own database; rows come back as dicts. WAL mode lets readers and one writer work together. Write transactions queue on a per-database lock in the process before taking SQLite's lock (the "write queue"), which fixed "database is locked" errors under load.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `seal_columns()` | Declares encrypted columns of a database; reads decrypt them automatically. | learning store (module import) | — |
| `_sealed_row()`, `_dict_row()` | Row factories (with and without decryption). | `connect()` | `crypto.decrypt_text()` |
| `_writer_lock()` | The per-database write lock. | `connect()` | — |
| `connect()` | Context manager: opens a connection; with `immediate=True`, waits for the write lock and begins a write transaction; commits or rolls back. | every module that uses a database | `_writer_lock()` |
| `init()` | Creates tables and adds missing columns (simple migrations). | users, chat, `store.init()`, `queue.path()`, `SqliteStore` | `connect()` |
| `now()`, `one()`, `all_()`, `insert()`, `loads()`, `placeholders()` | Small helpers: time, one row, all rows, insert and return id, safe JSON load, `?,?,?`. | everywhere | — |

#### platform_core/queue.py — [queue.py](../platform_core/queue.py)

Durable job queue on SQLite (`queue.db`). Jobs survive restarts; a job is leased to one worker; failures retry with backoff (`BACKOFF_BASE` 15 s, doubling); after `max_attempts` (3) a job is dead until an admin retries it; a dedupe key stops the same work being queued twice.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `path()`, `init()` | The queue database path (created and migrated on first use). | all functions below; learning app start, worker `main()` | `db.init()` |
| `worker_id()` | The host name and process id. | `claim()`, worker `main()` | — |
| `enqueue()` | Adds a job (with the current request ID); returns `None` if a duplicate is pending. | learning `_new_lesson()`, `regenerate()`, `copy_lesson()`; pipeline stages | `db.connect()` |
| `claim()` | Leases the oldest ready job of given types, including jobs with an expired lease. | worker `main()`, `drain()` | `db.connect(immediate=True)` |
| `heartbeat()` | Extends the lease and records progress. | worker `run_job()` (`progress()` and `beat()`) | — |
| `complete()`, `fail()` | Mark success; record a failure and return "queued" (retry) or "dead". | worker `run_job()` | — |
| `retry_dead()` | Puts a dead job back in the queue. | learning `admin_retry()` | — |
| `stats()`, `recent()` | Counts by status and age of the oldest; recent jobs. | learning `_check_queue()`, `admin_queue()`, `internal_stats()`; worker `main()` | — |

#### platform_core/storage.py — [storage.py](../platform_core/storage.py)

Object storage for uploads, always encrypted before it reaches the backend. Backend: a local folder (`data/objects`) or S3 (`COMPANION_STORAGE` set to s3, for example MinIO).

| Function / class | What it does | Called by | Calls |
|---|---|---|---|
| `LocalStore.put_file()`, `read_at()`, `exists()`, `delete()`, `describe()`, `_path()` | Folder backend; `_path()` checks a key stays inside the root folder. | `EncryptedFiles` | — |
| `S3Store` (same methods) | S3 backend with ranged reads. | `EncryptedFiles` | boto3 |
| `EncryptedFiles.save()` | Encrypts a plaintext file and hands it to the backend. | learning `add_upload()`, `copy_lesson()` | `crypto.encrypt_file()`, backend `put_file()` |
| `EncryptedFiles.size()`, `read_range()`, `_reader()` | Plain size; decrypted byte range; `_reader()` gives crypto a read function for the stored file. | learning `lesson_media()` | `crypto.plaintext_size()`, `crypto.decrypt_range()` |
| `EncryptedFiles.decrypted_copy()` | Temporary plaintext copy, deleted afterwards. | pipeline `ingest_lesson()`, learning `copy_lesson()` | `read_range()` |
| `EncryptedFiles.exists()`, `delete()`, `describe()` | Pass-through to the backend. | learning `lesson_media()`, `purge_lesson_elsewhere()`, `internal_stats()` | backend |
| `store()` | The process-wide store, created once. | learning, pipeline | `config.env()` |
| `reset()` | Forget the store. | tests only | — |

#### platform_core/vectors.py — [vectors.py](../platform_core/vectors.py)

The vector database for passages. Default Qdrant: embedded in `data/vectors` or a server (`COMPANION_QDRANT_URL`). Fallback: a SQLite table (`COMPANION_VECTOR_BACKEND` set to sqlite, or when qdrant-client is missing). Collections are named by vector size (`passages_<dim>`), so models of different sizes never mix.

| Function / class | What it does | Called by | Calls |
|---|---|---|---|
| `QdrantStore.upsert()` | Stores passages with vectors and payload (point id = lesson id × 100,000 + index). | rag `index()` | `_collection()` |
| `QdrantStore.delete()` | Deletes a lesson's points in every collection. | rag `index()`, `delete()` | `_collections()` |
| `QdrantStore.passages()` | All passages of a lesson with vectors. | rag `search()`, `passages()` | `_collections()` |
| `QdrantStore.search()` | Nearest passages for a vector within given lessons. | tests only (rag ranks with `retrieval.rank()` over `passages()`) | `_collection()` |
| `QdrantStore.count()`, `describe()`, `close()` | Passage count, description, close. | rag checks and stats, `reset()` | — |
| `SqliteStore` (same methods) | The same interface on a SQLite table. | when selected by `store()` | `db.init()`, `db.connect()` |
| `store()` | The process-wide store, created once (embedded Qdrant allows one client). | rag | `QdrantStore`, `SqliteStore` |
| `reset()` | Closes and forgets the store. | rag shutdown, tests | `close()` |

#### platform_core/privacy.py — [privacy.py](../platform_core/privacy.py)

The privacy model: six data `CLASSES` (user, lecture, generated, shared, system, audit), an `INVENTORY` of every table and `STORES` of every other store, and the rule that AI hosts must be local.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `_t()` | Builds one inventory row. | module constants | — |
| `tables_by_store()` | Tables grouped by database. | tests only (checks every table is classified) | — |
| `is_local()` | Loopback, private or single-label host. | `ollama.permitted()`, `ai_locations()` | — |
| `remote_allowed()` | `COMPANION_ALLOW_REMOTE_AI` flag. | `ollama.permitted()`, learning `privacy_model()` | `config.flag()` |
| `ai_locations()` | Where each AI stage runs, and whether it is local. | learning `privacy_model()` | `config.ollama_host()`, `is_local()` |

#### platform_core/models/__init__.py — [\_\_init\_\_.py](../platform_core/models/__init__.py)

The model abstraction layer. Code asks for a capability, not a product; providers are chosen by configuration.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `llm()` | The language model (`OllamaLLM`). | `ai._llm_available()`, `ai.status()`, `ai.provenance()`, `ai._generate()` | `OllamaLLM.from_config()` |
| `embedder()` | The embedding model (`OllamaEmbedder`). | rag `index()`, `search()`, checks; `ai.status()` | `OllamaEmbedder.from_config()` |
| `transcriber()` | Speech to text (`FasterWhisper`). | `media.transcribe()` | `FasterWhisper.from_config()` |
| `ocr()` | OCR (`RapidOCREngine`). | `pdfdoc.extract()`, `pdfdoc._ocr_lines()` | `RapidOCREngine.from_config()` |
| `use()`, `reset()` | Install a provider; clear all. | tests only | — |

#### platform_core/models/base.py — [base.py](../platform_core/models/base.py)

Interfaces every provider implements: `LanguageModel` (`available()`, `version()`, `settings()`, `chat()`, `chat_stream()` (one piece by default), and optionally `supports_tools()` / `chat_tools()` for tool calling, off by default), `Embedder` (`available()`, `embed()`), `SpeechToText` (`available()`, `transcribe()`), `TextReader` (`available()`, `read()`), and `ModelError`, which callers catch to fall back instead of failing.

#### platform_core/models/ollama.py — [ollama.py](../platform_core/models/ollama.py)

Ollama providers for the project's own instance. A non-local host is refused (unless `COMPANION_ALLOW_REMOTE_AI=1`), so lecture text never leaves the machine. Fixed `SEED` 42 and `TEMPERATURE` 0.2 make output repeatable.

| Function / class | What it does | Called by | Calls |
|---|---|---|---|
| `stats()` | Token counts, time to first token and speed from Ollama's counters. | `OllamaLLM.chat()` | — |
| `permitted()`, `_guard()` | Is the host allowed; raise `ModelError` if not. | `installed()`, `chat()`, `embed()` | `privacy.is_local()`, `privacy.remote_allowed()` |
| `installed()` | Installed models and digests (`/api/tags`), cached 10 s. | `OllamaLLM.available()`, `version()`, `OllamaEmbedder.available()`, gateway `admin_status()` | `permitted()` |
| `OllamaLLM.from_config()`, `available()`, `version()`, `settings()` | Build from settings; is the model installed; its digest; its options. | `models.llm()`, `ai.status()`, `ai.provenance()` | `installed()` |
| `OllamaLLM.chat()` | Calls Ollama's `/api/chat` with the messages, optional JSON schema (`format`), context size grown to fit; records metrics and a `model.chat` event; raises `ModelError` on failure, cut-off or empty reply. | `ai._generate()` | `_guard()`, `stats()`, `metrics.Timer`, `logs.event()` |
| `OllamaLLM.chat_stream()`, `_body()`, `_record()` | Streaming `/api/chat`: yields pieces, closes the connection when `should_stop()` turns true (Ollama stops); the request body and metrics shared with `chat()`. | `ai._generate_stream()` | `httpx.stream`, `stats()` |
| `OllamaLLM.supports_tools()`, `chat_tools()` | Whether the model can call tools (Ollama `/api/show` capabilities, cached 10 min); one chat turn with tools offered, returning content and tool calls. | `ai._chat_model()`, `ai._tool_loop()` | `permitted()`, `_guard()`, `stats()` |
| `OllamaEmbedder.from_config()`, `available()` | Build; is the embedding model installed. | `models.embedder()`, rag checks | `installed()` |
| `OllamaEmbedder.embed()` | Calls Ollama's `/api/embed` in batches of 32; returns L2-normalised vectors. | rag `index()`, `search()`; `chunking._similarities()` (passed as `embed`) | `_guard()`, `metrics.Timer`, `logs.span()` |

#### platform_core/models/whisper.py — [whisper.py](../platform_core/models/whisper.py)

Speech to text with faster-whisper on the CPU, loaded once per process. The model comes from `models/`, else Hugging Face, else the ModelScope mirror with SHA-256 checks.

| Function / class | What it does | Called by | Calls |
|---|---|---|---|
| `_local_model()` | A complete local model folder, if present. | `FasterWhisper._load()` | — |
| `download_model_from_modelscope()` | Downloads the model files and verifies each checksum. | `FasterWhisper._load()` | — |
| `FasterWhisper.from_config()`, `available()` | Build from `COMPANION_WHISPER_MODEL`; is faster-whisper installed. | `models.transcriber()`, `transcribe()` | — |
| `FasterWhisper._load()` | Loads the model (local → Hugging Face → ModelScope). | `transcribe()` | `_local_model()`, `download_model_from_modelscope()` |
| `FasterWhisper.transcribe()` | Transcribes with voice-activity filtering, reports progress, returns segments and language info. | `media.transcribe()` | `_load()`, `metrics.Timer`, `logs.span()` |

#### platform_core/models/ocr.py — [ocr.py](../platform_core/models/ocr.py)

OCR for scanned PDF pages with RapidOCR on the CPU.

| Function / class | What it does | Called by | Calls |
|---|---|---|---|
| `RapidOCREngine.from_config()`, `available()` | Build; is rapidocr installed. | `models.ocr()`, `pdfdoc.extract()` | — |
| `RapidOCREngine.read()` | Text lines with confidence and pixel boxes for one page image. | `pdfdoc._ocr_lines()` | `metrics.Timer` |

### 4.3 Domain logic: companion

`companion/` has no `__init__.py`; Python treats it as a namespace package. `companion/samples/intro_to_ml.txt` is the bundled sample lecture.

#### companion/ingest.py — [ingest.py](../companion/ingest.py)

Turns a source into **segments**: dicts with the text, a start time in seconds (speech) or a page number (documents), and more fields per source. `validate_file()` runs at upload; `extract_file()` runs in the worker.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `IngestError` | An error whose message is shown to the user. | raised across ingestion; caught by learning and pipeline | — |
| `source_type_for()` | audio / video / pdf / text from the extension (`ALLOWED_EXT`). | learning `add_upload()`, `validate_file()` | — |
| `youtube_id()` | Wrapper for `youtube.video_id()`. | tests only | `youtube.video_id()` |
| `_read_text()` | Reads a text file, refusing binary data. | `validate_file()`, `extract_file()` | — |
| `validate_file()` | Checks an upload by its contents; returns type and metadata. | learning `add_upload()` (in a thread) | `pdfdoc.validate()`, `media.probe()`, `subtitle_segments()`, `text_segments()` |
| `extract_file()` | Segments and details for a validated file. | pipeline `ingest_lesson()` | `pdfdoc.extract()`, `media.transcribe()`, `subtitle_segments()`, `text_segments()` |
| `subtitle_segments()` | SRT/VTT cues → timed segments (keeps WebVTT voice tags). | `validate_file()`, `extract_file()` | — |
| `text_segments()` | Paragraphs; Markdown headings start sections. | `validate_file()`, `extract_file()` | — |
| `fmt_time()` | Seconds → minutes:seconds, or hours:minutes:seconds. | `locator()`, `rag.span_label()`, `exports.length_label()` | — |
| `locator()` | A segment's locator, `[12:30]` or `[p. 4]`. | `ai.render_material()`, `ai._repair()`, chat `ground_citations()`, `offline` helpers, `exports.transcript_txt()` | `fmt_time()` |

#### companion/youtube.py — [youtube.py](../companion/youtube.py)

YouTube: URL → validation → metadata → caption check → captions, or audio for Whisper. Each network call is a small function so tests can replace it; a network failure degrades instead of failing.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `video_id()`, `watch_url()` | Parse the 11-character id; build the watch URL. | learning `add_youtube()`, `preview()`, `ingest.youtube_id()`; many helpers | — |
| `_oembed()` | YouTube oEmbed: exists? title, channel, thumbnail. | `quick_check()`, `metadata()` | — |
| `_ytdlp_opts()`, `_ytdlp_info()` | yt-dlp options; video info without downloading. | `metadata()`, `_ytdlp_captions()`, `_download_audio()` | yt-dlp |
| `_caption_tracks()` | Caption tracks via youtube-transcript-api. | `caption_check()` | — |
| `_ytdlp_captions()`, `_json3_segments()` | Captions by yt-dlp's route; parse YouTube's json3 format. | `ingest()` | `_ytdlp_opts()` |
| `_has_js_runtime()`, `download_error()` | Whether a JS runtime exists for yt-dlp; turn yt-dlp errors into a sentence. | `_download_audio()` | — |
| `_download_audio()` | Downloads the audio for Whisper. | `ingest()` | `download_error()` |
| `quick_check()` | Fast oEmbed check when a video is added. | learning `add_youtube()` | `_oembed()`, `watch_url()` |
| `metadata()` | Full validated details; rejects private, restricted or live videos. | `preview()`, `ingest()` | `_oembed()`, `_ytdlp_info()` |
| `_describe()`, `choose_track()` | Describe a track; pick human English, then auto English, then a translated track. | `caption_check()`, `ingest()` | — |
| `caption_check()` | Which captions exist and which would be used. | `preview()`, `ingest()` | `_caption_tracks()`, `choose_track()` |
| `_fetch()` | Downloads a caption track as segments (drops "[Music]"). | `ingest()` | — |
| `too_long_to_transcribe()` | Refusal message for an uncaptioned video over `MAX_MINUTES`. | `preview()`, `ingest()` | — |
| `preview()` | What the user sees before adding. | learning `preview_youtube()` | `video_id()`, `metadata()`, `caption_check()`, `too_long_to_transcribe()` |
| `ingest()` | Timestamped segments and metadata (captions, or Whisper). | pipeline `ingest_lesson()` | `metadata()`, `caption_check()`, `choose_track()`, `_fetch()`, `_ytdlp_captions()`, `_download_audio()`, `media.transcribe()` |

#### companion/media.py — [media.py](../companion/media.py)

Audio and video: validate → metadata → extract audio → Whisper. Uses PyAV (FFmpeg). `MAX_MINUTES` comes from `COMPANION_MEDIA_MAX_MINUTES` (default 360).

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `_rate()` | Safe float for frame rates. | `probe()` | — |
| `probe()` | Opens the file, requires an audio track, checks length, returns codecs and tags. | `ingest.validate_file()`, `transcribe()` | PyAV |
| `extract_audio()` | Decodes to 16 kHz mono WAV with progress. | `transcribe()` | PyAV |
| `transcribe()` | Extracts audio, then runs the transcriber. | `ingest.extract_file()`, `youtube.ingest()` | `probe()`, `extract_audio()`, `models.transcriber()`, `FasterWhisper.transcribe()` |

#### companion/pdfdoc.py — [pdfdoc.py](../companion/pdfdoc.py)

PDF: validate → extract text → OCR where needed → document structure → segments. Limit `MAX_PAGES` from `COMPANION_PDF_MAX_PAGES`.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `validate()` | Checks the header, password and page count; returns document metadata. | `ingest.validate_file()` | pypdf |
| `_font()`, `_text_lines()` | Font size/bold/italic of a character; positioned text lines of a page. | `extract()` | pypdfium2 |
| `_ocr_lines()` | OCR lines of a scanned page. | `extract()` | `models.ocr()`, `RapidOCREngine.read()` |
| `_figures()`, `_tables()` | Large images (figures); ruled tables via pdfplumber. | `extract()` | — |
| `extract()` | Segments (headings, paragraphs, lists, tables, figures, references) with page, section and position; OCR for pages without text. | `ingest.extract_file()` | the helpers above, `models.ocr()`, `docstructure.build()` |

#### companion/docstructure.py — [docstructure.py](../companion/docstructure.py)

Turns positioned text lines into document structure: headings with levels, paragraphs, lists, tables, figures with captions, references; removes page numbers and running headers.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `_norm()`, `_furniture()` | Normalise text; remove page numbers and repeated headers/footers. | `build()` | — |
| `_inside()`, `_kind()` | Is a line inside a box; classify a line (heading, list, caption, body). | `build()`, `_blocks()` | — |
| `_blocks()`, `_attach_captions()` | Group lines into blocks; attach captions to figures/tables. | `build()` | `_kind()` |
| `_table_text()`, `_levels()`, `_reference_entries()` | Table as searchable sentences; heading levels by font size; split a reference list. | `build()` | — |
| `build()` | Segments plus a structure (sections, page labels, block counts, references). | `pdfdoc.extract()` | the helpers above |

#### companion/transcript.py — [transcript.py](../companion/transcript.py)

Cleans speech after transcription and merges fragments into sentence-sized segments with speakers when the source names them.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `normalize()` | Removes fillers, repeated words, sound tags; fixes spacing. | `process()` | — |
| `_speaker()` | Speaker from a voice tag, a `NAME:` prefix, or a `>>` turn mark. | `process()` | — |
| `process()` | Normalise, attach speakers, merge at sentence ends, pauses (1.5 s), speaker changes or 45 words. | pipeline `ingest_lesson()` | `_speaker()`, `normalize()` |

#### companion/chunking.py — [chunking.py](../companion/chunking.py)

Semantic chunking: units → 40-word blocks → similarity between neighbours → sections (document headings) or topics (similarity dips, the TextTiling method) → chunks that never cross a section, topic or page → metadata for retrieval and citation.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `_blocks()` | Units into blocks of about 40 words within one page and section. | `analyse()` | — |
| `_lexical_vectors()`, `_similarities()` | TF-IDF vectors; cosine similarity of each block with the next (embeddings if given). | `analyse()` | `offline.content_words()`, `offline.stem()`, the `embed` function |
| `_depths()`, `_topics()` | TextTiling depth scores; topic ranges at the deepest dips. | `analyse()` | — |
| `_cased()`, `_title()` | Display form of a term; a working title for a passage. | `analyse()` | `offline.defined_terms()`, `offline.keywords()` |
| `_span()` | Start/end locator, times and pages of a group of units. | `analyse()` | — |
| `analyse()` | (chunks, structure) for a lesson. | rag `chunks_for()`, pipeline `index_lesson()`, learning `lesson_passages()`, `ai.study_pack()`, `ai._keyword_retrieve()`, `offline.study_pack()`, `offline.answer()` | `offline.build_units()` and the helpers above |
| `section_titles_levels()`, `_chapter_of_section()` | Heading levels; each section's top-level chapter. | `analyse()` | `chapters._choose_sections()` |
| `embedding_text()` | The text that is embedded (topic + passage). | rag `index()` | — |
| `public()` | A chunk without its working units. | rag `chunks_for()`, learning `lesson_passages()`, `ai._keyword_retrieve()` | — |

#### companion/chapters.py — [chapters.py](../companion/chapters.py)

Chapters: chosen from the material's own structure, and the links from every concept, question and card to its chapter.

| Function / class | What it does | Called by | Calls |
|---|---|---|---|
| `seconds()`, `page()` | Locator → seconds or page number. | `Locator.chapter_of()`, `evaluation.contains()` | — |
| `_choose_sections()` | The shallowest heading level that gives at least two chapters. | `skeleton()`, `chunking._chapter_of_section()` | — |
| `skeleton()` | Chapters with id, span and keywords. | `ai.study_pack()`, `offline.study_pack()` | `_choose_sections()`, `_fallback()` |
| `_fallback()` | Equal parts when there is no usable structure. | `skeleton()` | `offline.build_units()`, `offline.split_sections()`, `offline.keywords()` |
| `Locator.chapter_of()` | Which chapter a locator (plus a text hint) belongs to. | `link()` | `_by_time()`, `_by_page()`, `offline.BM25.top()` |
| `Locator.first_mention()` | Where the material first uses a term. | `link()` | — |
| `Locator._unit_chapter()` | Chapter of one unit. | `offline.study_pack()`, `chapter_of()` | — |
| `link()` | Gives every concept, glossary term, question and card a `chapter_id`; adds first mentions and related terms. | `offline.finish_pack()` | `Locator` |

#### companion/ai.py — [ai.py](../companion/ai.py)

All AI features on top of the model layer: the study kit, RAG chat, grading and coaching. Two engines, both local: "ollama" and "offline". Public functions return (result, engine); a failing model call falls back to the offline engine instead of an error. Holds the prompts (`OUTLINE_PROMPT`, `CONCEPTS_PROMPT`, `QUIZ_PROMPT`, `CARDS_PROMPT`, `PART_PROMPT`, `CHAT_PROMPT`) and JSON schemas.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `AIError` | The error a failed model call raises (Ollama unreachable, invalid JSON, or nothing usable in the study kit). `_with_fallback()` catches it and uses the offline engine instead. | raised by `_generate()`, `_complete()`, `study_pack()` | — |
| `_llm_available()`, `engine_name()` | Is the model installed; which engine to use (`COMPANION_ENGINE` auto/ollama/offline). | `status()`, `_with_fallback()`, `answer_question()` | `models.llm()` |
| `status()` | Engine, model, host, availability of LLM and embedder. | learning `engine()`, `_check_model()`, `internal_stats()`; pipeline `generate_lesson()` | `models.llm()`, `models.embedder()` |
| `provenance()` | What produced a result (engine, model digest, prompt version, time). | `study_pack()` | `models.llm()` |
| `_with_fallback()` | Runs the model function; on any error runs the offline function. | `study_pack()`, `answer_question()`, `evaluate_explanation()`, `learning_report()`, `grade_answer()` | `engine_name()` |
| `_generate()` | The single function that sends anything to the model. | `_complete()` | `models.llm().chat()` → `OllamaLLM.chat()` |
| `_generate_stream()`, `GenerationCancelled` | The same, streamed to a callback; raises `GenerationCancelled` when stopped, which `_with_fallback()` re-raises rather than falling back. | `_complete(on_token=...)` | `LanguageModel.chat_stream()` |
| `_complete()` | One model request through the `generation.<task>` hook pipeline (`check_prompt_size`, then `parse_json` and `check_schema` for schema replies); returns parsed JSON or text. | all model functions; `evaluation.judge_claims()` | `hooks.generation_pipeline()`, `_generate()` |
| `render_material()` | Segments as lines starting with their locator. | `study_pack()`, `_condense()` | `ingest.locator()` |
| `_obj()`, `_text()`, `_list()`, `outline_schema()` | Build bounded JSON schemas (bounds stop small models looping). | module constants, `study_pack()` | — |
| `_condense()`, `_condense_once()` | Map step for long material: summarise 2,500-word parts, repeat while still long. | `study_pack()` | `render_material()`, `_complete()` |
| `_is_echo()` | Detects text that only repeats the prompt. | `_repair()` | — |
| `_repair()` | Makes model output safe: real locators, consistent terms, the material's chapters, valid questions and cards, offline top-ups. Counts every repair. | `study_pack()` | `offline.build_units()`, `offline.BM25`, `offline.study_pack()`, `offline.find_relations()`, `practice.repair_questions()`, `practice.top_up()`, `practice.repair_cards()` |
| `_span()`, `_chapter_list()` | Chapter span fields; the chapter list for the prompt. | `_repair()`, `study_pack()` | — |
| `study_pack()` | Builds the whole study kit (four schema-constrained calls, repair, finish) or the offline kit. | pipeline `generate_lesson()`; tools | `chunking.analyse()`, `chapters.skeleton()`, `_condense()`, `_complete()`, `_repair()`, `offline.finish_pack()`, `offline.study_pack()`, `provenance()` |
| `_keyword_retrieve()` | BM25 search when rag is unavailable. | `answer_question()`, chat `_retriever()` | `chunking.analyse()`, `retrieval.rank()` |
| `answer_question()` | Lesson chat as the `lesson_chat` hook pipeline; returns the reply, sources, retrieved passages, engine, coverage, intent, hook trace, flags, unsupported specifics and proposed actions. | chat `post_chat()`, `post_group_message()`, `chat()`; tools | `hooks.chat_pipeline()`, `_chat_model()` |
| `_chat_model()` | The chat pipeline's model stage: `CHAT_PROMPT`, `SOCRATIC_PROMPT` or `CHAT_QUIZ_PROMPT`/`CHAT_QUIZ_SCHEMA` by intent, the learner's focus, the sources; offline fallback. | `answer_question()` (as the pipeline's model) | `_with_fallback()`, `_complete()`, `_tool_loop()`, `offline.answer_from()` |
| `_tool_loop()` | With `COMPANION_TOOL_CALLING=1` and a tool-calling model: offers `hooks.TOOLS` up to 3 rounds and returns the answer. | `_chat_model()` | `LanguageModel.chat_tools()`, `ToolRegistry.call()` |
| `chat()` | `answer_question()` returning only (reply, engine). | tests only | `answer_question()` |
| `evaluate_explanation()` | Grades a learner's explanation 0–100 with feedback. | learning `explain_back()` | `_complete()`, `offline.evaluate_explanation()` |
| `learning_report()` | Coach-style report from progress data. | learning `progress_report()` | `_complete()`, `offline.learning_report()` |
| `grade_answer()` | Grades a typed short answer against the model answer. | learning `attempt()` | `_complete()`, `offline.evaluate_explanation()` |

#### companion/hooks.py — [hooks.py](../companion/hooks.py)

The Companion's hooks and its two pipelines. Most hooks are existing logic given one place and a name.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `chat_pipeline()` | `lesson_chat`: the hooks below in order. | `ai.answer_question()` | `ModelHookPipeline` |
| `generation_pipeline()` | `generation.<task>`: `check_prompt_size`, `strip_reasoning`, `parse_json`, `check_schema`. | `ai._complete()` | `ModelHookPipeline` |
| `sanitise_prompt` | Removes control characters and prompt or chat-template markers; caps at 4,000 characters. | pre stage | — |
| `input_guardrails` (critical) | Refuses requests to ignore or reveal the instructions, without the model. | pre stage | `HookContext.finish()` |
| `route_intent` | explain, socratic, quiz, review or small talk, by rules; the learner's chosen mode wins. | pre stage | — |
| `transform_query` | Follow-ups carry the previous question; graph terms on the keyword side when enabled. | pre stage | `graph.expand_query()`, `graph.neighbours()` |
| `rewrite_query`, `REWRITE_PROMPT` | Opt-in model rewrite of a follow-up into a standalone query. | pre stage | `ai._complete()` |
| `retrieve_passages`, `_reranker()` | Retrieval: 20 candidates when a re-ranker is on (the caller's choice, else `models.reranker()`). | tools stage | the `retrieve` function or `ai._keyword_retrieve()` |
| `rerank_passages` | Keeps the best k candidates by the re-ranker; retrieval's order if it fails. | tools stage | `retrieval.rerank()` |
| `build_context` | Numbered context and coverage (judged on all candidates). | tools stage | `rag.build_context()`, `rag.covered()` |
| `mastery_lookup` | The learner's weakest concepts in the passages become the focus (guided and quiz answers). | tools stage | — |
| `propose_review`, `_concept_in()` | "Remind me to review X" → a `schedule_review` proposal and a confirmation message. | tools stage | — |
| `TOOLS`, `_search_tool()`, `_mastery_tool()` | The registry a tool-calling model may use: `search_material`, `learner_mastery`, `schedule_review` (writes: proposed). | `ai._tool_loop()` | the `retrieve` function, `rag.build_context()` |
| `strip_reasoning` | Removes inline `<think>…</think>` reasoning from a reply. | post stage, both pipelines | — |
| `repair_quiz_schema` | Chat-quiz questions repaired type by type; unsound ones dropped. | post stage | `practice.repair_questions()` |
| `render_quiz` | The repaired questions as a message, answers last. | post stage | — |
| `resolve_citations` | `[Sn]` → locators; invalid numbers removed; general answers uncited. | post stage | `rag.resolve()`, `rag.strip_general_citations()`, `evaluation.contains()` |
| `verify_locators` | Locators must exist in the material. | post stage | `rag.verify_locators()` |
| `check_hallucination` | Flags numbers and named terms the passages don't contain. | post stage | `textmetrics.novel_specifics()` |
| `rag_metrics` | Per-answer retrieval and citation numbers (`metrics` in the reply). | post stage | — |
| `check_prompt_size` | Estimates prompt tokens; flags one near the context limit. | generation pre stage | — |
| `parse_json` | Parses a schema reply, mending a code fence or trailing comma. | generation post stage | — |
| `check_schema`, `conform()`, `_Invalid` | Conforms the JSON to its schema: trims, converts, matches enums, cuts arrays, drops invalid items. | generation post stage | — |

#### companion/offline.py — [offline.py](../companion/offline.py)

The offline engine: extractive, rule-based versions of every AI feature, with the same output shapes as the model engine. Also holds text tools used everywhere (units, BM25, keywords).

| Function / class | What it does | Called by | Calls |
|---|---|---|---|
| `words()`, `stem()`, `content_words()`, `stems()` | Tokenise, stem, drop stop words. | BM25, chunking, evaluation, practice, `answer_from()` | — |
| `build_units()` | Sentence-like units with locator, page, section and time. | `chunking.analyse()`, `ai._repair()`, `graph.build()`, `chapters`, `study_pack()`, `finish_pack()`, learning `explain_back()` | `ingest.locator()` |
| `build_chunks()` | Older fixed-size passage splitter. | no caller in the current code | — |
| `BM25` (`scores()`, `top()`) | Keyword relevance scores. | `retrieval.rank()`, `ai._repair()`, `chapters.Locator.chapter_of()`, `answer()` | `content_words()` |
| `keywords()`, `defined_terms()`, `pick_concepts()` | Frequent keywords; terms the material defines; the concepts to teach. | `study_pack()`, `chunking._title()`, `chapters._fallback()` | — |
| `_term_pattern()`, `definition_unit()` | Regex for a term; the unit that defines it. | `study_pack()`, `graph.build()`, practice, learning `explain_back()` | — |
| `syllables()`, `difficulty()` | Readability-based difficulty. | `study_pack()` | — |
| `split_sections()` | Equal split of units. | `chapters._fallback()` | — |
| `_unit_score()`, `_clean()` | Score a unit by keyword weights; tidy text. | `study_pack()` | — |
| `study_pack()` | The offline study kit (concepts, chapters, summaries, glossary, relations, quiz). | `ai.study_pack()` (fallback and top-ups), `ai._repair()` | `chunking.analyse()`, `chapters.skeleton()`, `chapters.Locator`, `pick_concepts()`, `glossary_entries()`, `find_relations()`, `practice.offline_questions()`, `finish_pack()` |
| `finish_pack()` | Steps shared by both engines: analyze questions, cards if none, chapter links, knowledge graph, notes. | `study_pack()`, `ai.study_pack()` | `analyze_questions()`, `practice.offline_cards()`, `chapters.link()`, `graph.build()`, `render_notes()`, `practice.default_difficulty()` |
| `glossary_entries()`, `find_relations()` | Every defined term A–Z; graph edges between terms. | `study_pack()`, `ai._repair()` | — |
| `analyze_questions()` | Bloom "analyze" questions from the relations. | `finish_pack()` | — |
| `render_notes()` | The Markdown study notes. | `finish_pack()` | — |
| `_mask()`, `_describe()` | Hide a term in a sentence; rephrase a definition so it does not name its term. | `practice.offline_questions()`, `practice._situations()` | — |
| `answer()` | Quotes best-matching passages (older, chunk-based answerer). | no caller in the current code | `chunking.analyse()`, `BM25` |
| `answer_from()` | Offline RAG answer from the retrieved, numbered passages. | `ai.answer_question()` (fallback) | `stems()`, `ingest.locator()` |
| `evaluate_explanation()` | Feynman check by word coverage of the ideas around a concept. | `ai.evaluate_explanation()`, `ai.grade_answer()` | `stems()` |
| `learning_report()` | Rule-based learning report. | `ai.learning_report()` | — |

#### companion/practice.py — [practice.py](../companion/practice.py)

Quiz questions of seven types (`QTYPES`: mcq, true_false, fill_blank, short_answer, scenario, conceptual, application) and flashcards at five levels (`CARD_BLOOM`); repair of model-written items.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `default_difficulty()` | Difficulty from Bloom level and type. | `_q()`, `repair_questions()`, `offline.finish_pack()` | — |
| `_q()`, `_variants()` | Build a question dict; spelling variants of a term. | offline question builders | — |
| `offline_questions()` | Questions of every type from the offline concepts. | `offline.study_pack()` | `_q()`, `_higher_order()`, `_situations()`, `_context()`, `offline._mask()`, `offline._describe()` |
| `_higher_order()`, `_context()`, `_situations()` | Evaluate/create tasks; the sentence after a definition; scenario and application questions. | `offline_questions()`, `offline.study_pack()` | `offline.definition_unit()` |
| `offline_cards()` | Cards: define, explain, example, relate, compare. | `offline.finish_pack()` | — |
| `_check_answer()`, `unpack_options()` | Trust the explanation over a wrong answer letter; split options a model packed into one string. | `repair_questions()` | — |
| `repair_questions()` | Validates model questions type by type, fixes answers and locators, relabels Bloom level when the wording clearly differs. | `ai._repair()` | `bloom.reconcile()`, `unpack_options()`, `_check_answer()` |
| `repair_cards()` | Validates model flashcards. | `ai._repair()` | the `fix_point` function from `_repair()` |
| `top_up()` | Adds offline items for any type or level the model left out. | `ai._repair()` | — |
| `_norm()`, `grade_blank()` | Normalise; grade a fill-in-the-blank answer (exact or near miss). | learning `attempt()` | — |

#### companion/bloom.py — [bloom.py](../companion/bloom.py)

Bloom's taxonomy classifier using the verbs and question frames of each level (`LEVELS`, `CUES`).

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `classify()` | The highest level a question clearly asks for, with confidence and the matching cue. | `reconcile()`; tests | — |
| `reconcile()` | Keeps the model's label unless the wording asks for a level more than one step away. | `practice.repair_questions()` | `classify()` |

#### companion/adaptive.py — [adaptive.py](../companion/adaptive.py)

Adaptive practice: climb Bloom's levels one concept at a time.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `_state()` | new / learning / mastered (last two answers correct). | `ladder()` | — |
| `ladder()` | Per concept and level: state, questions, attempts, correct. | `next_question()`, learning `adaptive_next()` | `_state()` |
| `current_level()`, `progress()` | Lowest unmastered level; share of levels mastered. | `next_question()`, learning `_ladder_rows()` | — |
| `next_question()` | Picks the concept most in need, its current level, a fresh question, and a reason. | learning `adaptive_next()` | `ladder()`, `current_level()`, `progress()` |

#### companion/learning.py — [learning.py](../companion/learning.py)

SM-2 scheduling and per-concept mastery. `GRADES` maps again/hard/good/easy to 0/3/4/5; `WEIGHTS` sets quiz 0.4, explain 0.4, cards 0.2.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `sm2()` | New ease, interval and repetitions from a grade. | learning `review_card()` | — |
| `concept_mastery()` | Mastery 0–100 per concept from quiz, explanations and cards. | learning `_summary_row()`, `get_lesson()`, `build_report()`, `group_lessons()`, `progress_stats()`, `dashboard_stats()` | `db.one()`, `db.all_()` |
| `lesson_mastery()` | Average over concepts. | same as above | — |

#### companion/srs.py — [srs.py](../companion/srs.py)

Card states and retention statistics for spaced repetition.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `state()` | new / learning / young / mastered from the interval (`MATURE_DAYS` 21). | `stats()`, learning `review_card()`, `todays_review()` | — |
| `stats()` | Due, states, success rate, retention of scheduled reviews, 7-day forecast. | learning `deck_stats()`, `todays_review()`, `dashboard_stats()` | `state()` |

#### companion/analytics.py — [analytics.py](../companion/analytics.py)

Dashboard analytics. `COMPLETE` (80) and `WEAK` (60) are the mastery thresholds.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `day_of()`, `last_days()`, `week_of()` | Date helpers. | learning `study_time()`, `dashboard_stats()`; the weekly functions | — |
| `learning_time()`, `consistency()` | Minutes per day; active days and streaks. | learning `dashboard_stats()` | — |
| `topic_completion()` | Chapters whose concepts are all learnt. | learning `dashboard_stats()` | — |
| `accuracy_by()`, `weekly_accuracy()`, `weekly_retention()`, `revision_frequency()` | Accuracy by level or difficulty; weekly trends; review frequency. | learning `dashboard_stats()` | `week_of()`, `day_of()` |
| `weak_concepts()`, `recommendations()` | Weakest concepts; what to revise next with links. | learning `dashboard_stats()` | — |

#### companion/graph.py — [graph.py](../companion/graph.py)

The knowledge graph: typed nodes (`NODE_KINDS`: concept, term, topic, person, technology) and typed edges (`EDGE_TYPES`: related to, depends on, part of, example of, prerequisite of, contrasts with), per lesson and across a library.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `kind_of()` | Node kind of a term. | `build()` | — |
| `_pattern()`, `text_relations()` | Edges stated by the wording ("X such as Y", "unlike X"). | `build()` | — |
| `prerequisites()` | A is a prerequisite of B if B's definition uses A and A comes first. | `build()` | — |
| `build()` | One lesson's graph from concepts, glossary, topics, model relations, wording, definitions, chapters and co-occurrence. | `offline.finish_pack()`, learning `_lesson_graph()` | `offline.build_units()`, `kind_of()`, `text_relations()`, `prerequisites()` |
| `merge()` | Many lesson graphs into one, merging same-named nodes. | learning `library_graph()` | — |
| `neighbours()`, `expand_query()` | Strongest neighbours of a term; a question plus its concepts' neighbours. | `ai.answer_question()` | — |
| `_time()`, `tree()` | Sort key for locators; one lesson's graph as lesson → topics → concepts → terms (`TREE_LINKS` decide branches). | learning `graph_tree()` | — |

#### platform_core/models/rerank.py — [rerank.py](../platform_core/models/rerank.py)

Re-ranking ([phase-17/RAG.md](phase-17/RAG.md)): a cross-encoder on ONNX Runtime, with a lexical fallback.

| Function / class | What it does | Called by | Calls |
|---|---|---|---|
| `reranker()` | The configured re-ranker (`COMPANION_RERANKER`), cross-encoder if installed, else lexical; None when off. | `hooks._reranker()`, `models.reranker` | `CrossEncoderReranker`, `LexicalReranker` |
| `installed()`, `download()` | Are the model files in `models/`; fetch them, checking size and SHA-256. | `reranker()`, tests; run once by hand or setup | — |
| `CrossEncoderReranker` (`available()`, `score()`, `_load()`) | Scores question–passage pairs with ms-marco-MiniLM-L-6-v2 in batches of 16. | `retrieval.rerank()` | `onnxruntime`, `tokenizers` |
| `LexicalReranker` (`available()`, `score()`) | BM25 of the question over the candidates. | `retrieval.rerank()` | `offline.BM25` |

#### companion/rag.py — [rag.py](../companion/rag.py)

The answer side of RAG: build numbered context, turn `[Sn]` citations into real locators, and decide whether the material covers the question (`MIN_COSINE` 0.30, `MAX_CONTEXT_CHARS` 12,000).

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `span_label()` | `12:32–13:40`, `p. 14` or `pp. 14–15`. | `build_context()` | `ingest.fmt_time()` |
| `build_context()` | Numbered sources in reading order within the budget. | `ai.answer_question()`; tools | `span_label()` |
| `resolve()` | Replaces `[Sn]` with locators, lists sources used, counts invalid citations. | `ai.answer_question()` | — |
| `strip_general_citations()` | Removes citations from a labelled general answer after "not covered". | `ai.answer_question()` | — |
| `covered()` | Whether retrieval found something relevant. | `ai.answer_question()` | — |
| `verify_locators()` | Removes `[12:30]` / `[p. 4]` locators the material doesn't contain; returns (text, removed). | `hooks.verify_locators`, chat `ground_citations()` | `ingest.locator()` |

#### companion/retrieval.py — [retrieval.py](../companion/retrieval.py)

Ranking passages: dense (embeddings), sparse (BM25) or hybrid (`SEMANTIC_WEIGHT` 0.8).

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `rank()` | Top-k hits with `cosine`, `bm25` and `score`; falls back to BM25 when there are no vectors. | rag `search()`, `ai._keyword_retrieve()`; tools | `offline.BM25.scores()` |

#### companion/exports.py — [exports.py](../companion/exports.py)

Exports: lecture report and study guide as PDF (fpdf2), flashcards as an Anki package (genanki) or text, transcripts as SRT/TXT.

| Function / class | What it does | Called by | Calls |
|---|---|---|---|
| `generated_by()` | Sentence saying which engine and model made the lesson. | `report_pdf()`, `study_guide_pdf()` | — |
| `_Doc` (`text()`, `heading()`, `bullet()`, `rows()`, `bytes()`) | Shared PDF look with a Unicode font when available. | `report_pdf()`, `study_guide_pdf()` | fpdf |
| `_seconds()`, `references()` | Locator to seconds; every cited locator once, in order, with what it is. | `study_guide_pdf()` | — |
| `study_guide_pdf()` | Title, summary, chapters, concepts, glossary, questions, references. | learning `lesson_study_guide()` | `_Doc`, `references()`, `generated_by()` |
| `report_pdf()` | The lecture report with the learner's results. | learning `lesson_report_pdf()` | `_Doc`, `generated_by()` |
| `_stable_id()`, `_tag()` | Stable numeric ids; Anki-safe tags. | `anki_notes()`, `anki_deck()` | — |
| `anki_notes()`, `anki_deck()`, `anki_text()` | Card fields (Front, Back, Tags, Source, Chapter, Difficulty); `.apkg` package; tab-separated text. | learning `_anki_notes()`, `lesson_anki()`, `lesson_anki_text()` | genanki |
| `transcript_srt()`, `transcript_txt()` | Transcript files (SRT with numbered, timed cues; TXT with a locator per line). | learning `lesson_transcript()` | `ingest.locator()` (TXT) |
| `length_label()` | "12 min" or "34 pages". | learning `build_report()`, `lesson_study_guide()` | `ingest.fmt_time()` |

#### companion/evaluation.py — [evaluation.py](../companion/evaluation.py)

Measures the RAG pipeline and generated answers. Used by the evaluation tools, with one helper used in production.

| Function / class | What it does | Called by | Calls |
|---|---|---|---|
| `contains()` | Does a passage span the place a locator points to. | `ai.answer_question()` (offline citations), `retrieval_metrics()`, `answer_metrics()` | `chapters.seconds()`, `chapters.page()` |
| `retrieval_metrics()` | Hit rate, precision, recall, MRR at k. | `tools/evaluate_rag.py` | `contains()` |
| `_stems()`, `token_f1()` | Stem overlap F1. | `Similarity` | `offline.stem()` |
| `Similarity` (`threshold()`, `matrix()`, `one()`, `_vec()`) | Sentence similarity: embedding cosine (`_vec()` embeds), or stem F1. | `answer_metrics()`, `context_relevance()`, `textmetrics.embed_score()`, tools | the `embed` function |
| `sentences()`, `_plain()` | Claims in an answer. | `answer_metrics()` | — |
| `answer_metrics()` | Faithfulness, relevance, citation and hallucination metrics for one answer. | `tools/evaluate_rag.py` | `Similarity`, `textmetrics.hallucination_class()` |
| `context_relevance()`, `mean()` | Relevance of retrieved passages; mean ignoring missing values. | tools | `Similarity` |
| `judge_claims()` | Asks the local model whether each claim is supported. | `tools/evaluate_rag.py` | `ai._complete()` |

#### companion/textmetrics.py — [textmetrics.py](../companion/textmetrics.py)

Text-generation metrics: ROUGE, a BERTScore-style semantic score, a lead baseline, and hallucination classes.

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `tokens()`, `_ngrams()`, `_prf()`, `_lcs()` | Helpers for ROUGE. | `rouge_n()`, `rouge_l()` | — |
| `rouge_n()`, `rouge_l()`, `rouge()` | ROUGE-1, ROUGE-2, ROUGE-L. | `tools/evaluate_generation.py` | helpers |
| `_sentences()`, `embed_score()` | Greedy sentence matching with `Similarity`. | `tools/evaluate_generation.py` | `Similarity` |
| `lead_baseline()` | First n sentences of the source. | `tools/evaluate_generation.py` | — |
| `novel_specifics()`, `hallucination_class()` | Numbers and names a claim adds; the hallucination class of an answer. | `evaluation.answer_metrics()` | — |

### 4.4 launcher.py — [launcher.py](../launcher.py)

Runs the whole platform without containers (`python launcher.py`, called by `run.bat` / `run.command` after Ollama is started).

| Function / class | What it does | Called by | Calls |
|---|---|---|---|
| `service_command()` | The uvicorn command for `services.<name>.app:app` with host and port; adds the TLS certificate for the gateway when TLS is on. | `main()` | `config.port()`, `tools.make_cert.ensure_certificate()` |
| `Process.start()`, `alive()`, `stop()` | Start in its own process group; check; ask to stop (Ctrl+Break on Windows, SIGTERM elsewhere). | `main()` | — |
| `Process.wait_healthy()` | Polls `GET /health` until 200 or timeout. | `main()` | the service's `/health` |
| `web_process()` | The Next.js server (`WEB_SERVER`, `web/.next/standalone/server.js`) run with `node` on port 8106, with telemetry off, health-checked at `/app/healthz`. Returns None when it isn't built or Node.js is missing, so the platform runs without it. | `main()` | `config.port("web")`, `Process` |
| `say()` | Prints, ignoring a closed terminal. | `main()` | — |
| `main()` | Migrates Phase 1 data if needed; starts users, rag, learning, chat, the worker(s), the web app if built (`web_process()`) and finally the gateway in order, each waited until healthy; restarts crashed processes with backoff; stops all in reverse order on Ctrl+C. | `run.bat`, `run.command` | `tools.migrate_phase1.migrate_if_needed()`, `service_command()`, `Process` |

### 4.5 static/app.js — the front end ([app.js](../static/app.js))

One JavaScript file, no build step and no CDN (the CSP allows scripts only from the app itself). `state` holds the signed-in user, the open lesson, the player and timers. `route()` reads the hash (`#/lesson/<id>/<tab>`, `#/graph`, `#/messages/<peer>`, ...) and calls one `render...` function.

**Core: requests, session, live updates**

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `streamApi()` | `fetch` POST reading Server-Sent Events, with an `AbortController` signal; renews an expired session once. | `tabChat()` `send()` | `refreshSession()`, `signedOut()` |
| `api()` | `fetch` wrapper: JSON body, error messages, and on 401 one `refreshSession()` then retry, else `signedOut()`. | almost every page function | `refreshSession()`, `signedOut()` |
| `refreshSession()` | `POST /api/auth/refresh`; concurrent callers share one request. | `api()`, `boot()` (every 12 minutes), `connectLive()` | — |
| `signedOut()`, `toast()` | Back to sign-in; short notice. | `api()`; many | `disconnectLive()`, `renderAuth()` |
| `every()`, `clearTimers()`, `onLive()` | Timers and live-event listeners that are cleared on navigation. | page functions; `route()` | — |
| `studyBeat()` | Every 30 s, while a lesson or review page is visible and in use, `POST /api/study-time`. | `boot()` timer | `api()` |
| `connectLive()`, `disconnectLive()` | WebSocket to `/ws` with ping, reconnect with backoff, and dispatch to `onLive()` listeners; `dm`/`connection` events update badges. | `boot()`; `signedOut()` | `pollBadges()`, `refreshSession()` |

**Text, player and navigation helpers**

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `esc()`, `text()`, `md()` | Escape HTML; escape and link locators; small Markdown renderer. | everywhere | `linkLocators()` |
| `parseTime()`, `fmtTime()`, `linkLocators()` | Time parsing/formatting; make `[12:30]` and `[p. 4]` clickable (`.ts` spans). | `md()`, `text()`, `refCard()`, `knowledgeMap()` | — |
| `meter()`, `flow()`, `engineBadge()`, `avatar()` | Small display pieces (mastery bar, the learning-flow stepper, engine badge, initials). | many pages | — |
| `hue()`, `timeRange()`, `pct()`, `ago()`, `mb()`, `num()`, `dayLabel()` | Formatting helpers: a stable colour per name (avatars), "3:05–7:40", "85%", "5 min ago", "1.2 GB", a value with its unit or "–", a day's short label. | `avatar()`, `transcriptHtml()`, dashboard and admin pages | `fmtTime()` |
| `safeUrl()`, `langName()`, `shareSummary()` | Only `https://` links from YouTube metadata are shown; strip YouTube's "(auto-generated)" from a caption language; a share's items in words ("Everything" or "Quiz, Flashcards"). | `sourceDetails()`; `captionPlan()`, `transcriptSource()`; lesson header and share lists | — |
| `seek()` | Jumps the YouTube embed (postMessage), the media element, or the "Watch on YouTube" link to a time, and highlights the transcript line. | document click handler on `.ts`, `jumpTo()` | — |
| `watchYouTube()`, `ytCard()`, `ytFallback()` | Detects a YouTube embed that fails and swaps in a card that opens YouTube. | `drawLessonShell()`, `playerHtml()` | — |
| `jumpTo()` | Opens a pending message reference at its time or PDF page. | `renderLesson()` | `seek()` |
| `renderAuth()`, `boot()`, `showEngine()`, `pollBadges()`, `route()` | Sign-in form; start-up after sign-in; engine badge (`GET /api/system/engine`); message and request badges (`GET /api/messages/unread`, `GET /api/requests/count`); the hash router. | page load, `hashchange` | `api()`, page renderers |

**Library and adding material**

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `renderLibrary()` | The library page with the add panel. | `route()` | `drawAddPanel()`, `drawLessons()` |
| `drawAddPanel()` | YouTube, upload or sample form. Upload: `POST /api/lessons/upload`; sample: `POST /api/lessons/sample`. | `renderLibrary()` | `previewYouTube()`, `submitLesson()` |
| `previewYouTube()`, `captionPlan()` | `POST /api/lessons/youtube/preview`, shows the card, then `POST /api/lessons/youtube`. | `drawAddPanel()` | `submitLesson()` |
| `submitLesson()` | Runs a send function, toasts, refreshes the list. | `drawAddPanel()`, `previewYouTube()` | `drawLessons()` |
| `drawLessons()`, `lessonCard()`, `statusBadge()` | `GET /api/lessons` and the cards; refreshes on live lesson events. | `renderLibrary()`, `submitLesson()` | `api()`, `onLive()` |

**Lesson page** (`#/lesson/<id>/<tab>`)

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `renderLesson()` | `GET /api/lessons/{lesson_id}`; while processing, waits for live events or polls; when ready draws the tab. | `route()` | `drawLessonShell()`, `drawTab()`, `jumpTo()`, `onLive()` |
| `drawLessonShell()` | Header, download links, copy/rename/regenerate/delete buttons, player, source details and transcript, tab bar (filtered by `tabAllowed()`, `can()`, `has()`). | `renderLesson()` | `playerHtml()`, `sourceDetails()`, `transcriptHtml()`, `watchYouTube()`, `api()` |
| `playerHtml()` | YouTube embed, an HTML video or audio element, or a PDF frame on `GET /api/lessons/{lesson_id}/media`. | `drawLessonShell()` | `ytCard()` |
| `sourceDetails()`, `transcriptSource()`, `speakerInfo()` | Where the text came from (captions, Whisper, OCR...) and source facts. | `drawLessonShell()` | — |
| `transcriptHtml()`, `blockHtml()` | Transcript lines or PDF blocks with clickable locators. | `drawLessonShell()` | `linkLocators()` |
| `drawTab()` | Calls the tab function from `LESSON_TABS`. | `renderLesson()` | the `tab...` functions |
| `tabOverview()`, `tabChapters()`, `tabGlossary()`, `tabNotes()` | Summaries and concept mastery; chapters with their practice counts; glossary; Markdown notes. | `drawTab()` | `text()`, `meter()` (overview), `md()` (notes) |
| `tabStructure()` | `GET /api/lessons/{lesson_id}/passages`: sections and passages. | `drawTab()` | `api()` |
| `tabReport()` | `GET /api/lessons/{lesson_id}/report` and links to every export. | `drawTab()` | `api()`, `md()` |
| `tabChat()` | Lesson chat: history, suggestions, `POST`/`DELETE /api/lessons/{lesson_id}/chat`, sources as clickable locators. | `drawTab()` | `api()`, `md()` |
| `tabQuiz()` | Filterable quiz; `POST /api/quiz/{question_id}/attempt`. | `drawTab()` | `api()` |
| `tabAdaptive()`, `ladderHtml()` | `GET /api/lessons/{lesson_id}/adaptive`, answers, and the Bloom ladder. | `drawTab()` | `api()` |
| `tabCards()`, `deckSummary()` | Due cards and deck stats; `POST /api/cards/{card_id}/review`. | `drawTab()` | `api()` |
| `tabExplain()` | Feynman box; `POST /api/lessons/{lesson_id}/explain`. | `drawTab()` | `api()` |
| `tabShare()`, `checkboxes()`, `picked()` | Share form and the list of grants; share, change, revoke. | `drawTab()` | `api()` |
| `tabGraph()` | The lesson's knowledge map and network. | `drawTab()` | `graphViews()`, `legacyGraph()` |

**Knowledge map and graph** (`#/graph`)

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `renderGraph()` | `GET /api/graph/tree`, then the Map view; Network view loads `GET /api/graph`. | `route()` | `graphViews()` |
| `graphViews()` | Map/Network switch. | `renderGraph()`, `tabGraph()` | `knowledgeMap()`, `drawGraph()` |
| `knowledgeMap()` | Collapsible tree: main topics, topics, concepts, terms; search; definitions with locators; cross links. | `graphViews()` | `kmIndex()`, `kmLayout()` |
| `kmIndex()`, `kmLayout()`, `kmFit()`, `kmWidth()` | Index nodes; place open branches; fit and measure labels. | `knowledgeMap()` | — |
| `drawGraph()`, `layoutNetwork()` | SVG network with zoom, pan, filters by edge type; layout of connected groups. | `graphViews()` | `layoutNetwork()` |
| `legacyGraph()` | Builds a simple graph from the analysis of very old lessons. | `tabGraph()` | — |

**Review, people, groups and messages**

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `renderReview()`, `forecastHtml()` | Today's Review across lessons (`GET /api/reviews/today`, card reviews). | `route()` | `deckSummary()`, `api()` |
| `renderCommunity()` | People, search, requests, groups; connect, accept, reject, create and join groups. | `route()` | `personRow()`, `wirePeople()`, `api()` |
| `personButton()`, `personRow()`, `wirePeople()` | Person card and the connect/cancel/block/unblock buttons. | `renderCommunity()`, `renderPerson()` | `api()` |
| `renderPerson()` | One profile (`GET /api/people/{peer_id}`). | `route()` | `wirePeople()` |
| `renderGroup()` | Group page: members, shared lessons with mastery, group chat (with `/ask`), leave. | `route()` | `api()`, `onLive()`, `md()` |
| `renderMessages()` | Conversations and one thread; the lesson-reference picker and preview; share-then-send; live updates. | `route()` | `api()`, `refCard()`, `onLive()` |
| `refCard()` | Draws a lesson reference with "Open in the lesson", "Ask to share" or "Share it" buttons. | `renderMessages()` | `parseTime()` |

**Dashboard, admin, privacy, profile**

| Function | What it does | Called by | Calls |
|---|---|---|---|
| `renderDashboard()`, `barChart()` | `GET /api/dashboard` and `GET /api/progress`; tiles, charts, weak concepts, recommendations; AI report via `POST /api/progress/report`. | `route()` | `api()`, `meter()` |
| `renderAdmin()` | Admin tabs (needs `admin:system`); refreshes status, queue and monitoring every 10 s. | `route()`, `wireTraceLinks()` | the `admin...` functions |
| `adminStatus()`, `adminMonitoring()`, `adminQueue()`, `adminUsers()`, `adminTenants()`, `adminAudit()`, `adminLogs()`, `adminTrace()`, `wireTraceLinks()` | One function per admin tab, each calling its `/api/admin/...` endpoint; request IDs link to the trace view. | `renderAdmin()` | `api()` |
| `renderPrivacy()` | The privacy model (`GET /api/system/privacy`) and data export. | `route()` | `api()` |
| `renderProfile()` | Edit profile (`PUT /api/me`), export, delete account (`DELETE /api/me`). | `route()` | `api()`, `renderAuth()` |

---

### 4.6 web/ — the Next.js front end ([web/](../web/))

Next.js 16 (App Router), TypeScript and Tailwind CSS v4, served under the base path `/app` by the gateway's `web_app()`.
It is built once with `npm run build`, which runs [scripts/build.mjs](../web/scripts/build.mjs): `next build` with telemetry off,
then `.next/static` and `public/` copied next to the standalone `server.js`. `launcher.py` `web_process()` then starts
it. All data comes from the same `/api` as the classic UI, through the gateway, with the same cookies.

**Configuration and request handling**

| File / function | What it does | Called by | Calls |
|---|---|---|---|
| [next.config.ts](../web/next.config.ts) | `basePath "/app"`, `output "standalone"`, no `x-powered-by`, strict mode. Partial Prerendering and Cache Components stay off: a nonce needs per-request rendering. | `next build` | — |
| [proxy.ts](../web/proxy.ts) `proxy()`, `config` | Next.js 16's proxy (formerly middleware). Makes a random nonce per request and sets the CSP: `script-src 'self' 'nonce-…' 'strict-dynamic'` (plus `unsafe-eval` in dev only), a nonce for styles, images from the app and YouTube thumbnails, frames from YouTube only, `connect-src 'self'`. `config.matcher` skips static files and prefetches. | every page request | — |
| [app/healthz/route.ts](../web/app/healthz/route.ts) `GET()` | `{"ok": true, "service": "web"}` for the launcher's health check. | `launcher.py` `Process.wait_healthy()` | — |
| [app/layout.tsx](../web/app/layout.tsx) `RootLayout()`, `metadata` | The HTML shell; `await connection()` makes every page render per request, so Next.js puts the nonce on its scripts. | every page | — |
| [app/page.tsx](../web/app/page.tsx) `Home()` | Redirects `/app` to `/app/library`. | the browser | — |

**Pages**

| File / function | What it does | Called by | Calls |
|---|---|---|---|
| [app/login/page.tsx](../web/app/login/page.tsx) `LoginPage()`, `LoginForm()` | Sign in or create an account, then go back to `?next=` (a local path only, never `//…`) or the library. | `AppShell()` redirect | `api()` → `POST /api/auth/login`, `/api/auth/register` |
| [app/(app)/layout.tsx](../web/app/%28app%29/layout.tsx) `SignedInLayout()` | Wraps every signed-in page in `AppShell`. | Next.js routing | `AppShell()` |
| [app/(app)/library/page.tsx](../web/app/%28app%29/library/page.tsx) `LibraryPage()` | The learner's lessons as cards: source icon, status, difficulty, study time, who shared it, mastery bar, topics. It reloads every 10 s so lessons being analysed move on by themselves; `STATUS_STYLE` colours the status. "Add study material" opens the classic library. | the nav | `api()` → `GET /api/lessons`, `SOURCE_ICON`, `ClassicLink()` |
| [app/(app)/lesson/[id]/layout.tsx](../web/app/%28app%29/lesson/[id]/layout.tsx) `LessonLayout()` | Puts the lesson's pages inside `LessonProvider`. | Next.js routing | `LessonProvider()` |
| [app/(app)/lesson/[id]/page.tsx](../web/app/%28app%29/lesson/[id]/page.tsx) `OverviewPage()` | Summary, key takeaways and key concepts, or the lesson's status while it is still being analysed. | the lesson tabs | `useLesson()`, `Markdown()` |
| [app/(app)/lesson/[id]/chat/page.tsx](../web/app/%28app%29/lesson/[id]/chat/page.tsx) `ChatPage()` | Chat with the lesson over SSE. The question shows at once and the words appear as they're written. Send becomes Stop: aborting closes the connection, so the server stops the model. The `final` event replaces the raw text with the checked answer. History that arrives while a question is in flight is placed before it, not over it. Also: the modes Auto, Explain, Guide me and Quiz me (`MODES`; `INTENT_LABEL` names the intent chip); suggestions; Clear. | the lesson tabs | `streamApi()` → `POST /api/lessons/{id}/chat/stream`; `api()` → `GET`/`DELETE /api/lessons/{id}/chat` |
| `Answer()` | One reply: the streaming text, a "Stopped" note, sources, related concepts, the intent chip, flags, the Confirm button for a proposed review, and the trace. | `ChatPage()` | `api()` → `POST /api/lessons/{id}/review-concept`, `Sources()`, `Trace()`, `Markdown()` |
| `Sources()`, `Trace()` | The cited passages as chips (▶ time, or Page n), or a "not covered" note. Under "How this answer was made", the hook pipeline's steps with stage, time and note. | `Answer()` | — |

**Components and libraries**

| File / function | What it does | Called by | Calls |
|---|---|---|---|
| [components/AppShell.tsx](../web/components/AppShell.tsx) `AppShell()`, `useMe()` | The header and nav (`NAV`), with links to classic pages that haven't moved yet. Also the engine badge, a Classic view link and sign-out. It loads `/api/me` and sends a signed-out visitor to `/app/login?next=…`. `useMe()` gives pages the signed-in user from `MeContext`. | `SignedInLayout()` | `api()` → `/api/me`, `/api/system/engine`, `/api/auth/logout`; `ClassicLink()` |
| [components/LessonProvider.tsx](../web/components/LessonProvider.tsx) `LessonProvider()`, `useLesson()` | Loads `/api/lessons/{id}` once for all the lesson's pages, and draws the title and tabs (`TABS`); pages read it from `LessonContext` through `useLesson()`. Overview and Chat are native. Chapters, Notes, Glossary, Graph, Quiz, Cards and Report open the classic `/#/lesson/{id}/…`. | `LessonLayout()`; pages via `useLesson()` | `api()`, `ClassicLink()` |
| [components/ClassicLink.tsx](../web/components/ClassicLink.tsx) `ClassicLink()` | A plain `<a>` to the classic UI. That UI is outside the base path, so a Next.js `Link` can't be used. | `AppShell()`, `LessonProvider()`, `LibraryPage()` | — |
| [lib/api.ts](../web/lib/api.ts) `api()`, `refreshSession()`, `streamApi()`, `ApiError`, `detail()` | The browser side of the REST API, as in app.js. JSON goes in and out. On a 401 it refreshes the session once and retries; concurrent callers share that refresh. FastAPI error details come back as text. `streamApi()` reads SSE from a POST and stops when its `AbortSignal` fires. | every page | `fetch` → gateway `/api` |
| [lib/markdown.tsx](../web/lib/markdown.tsx) `Markdown()`, `inline()` | Renders a model answer as React elements: paragraphs, lists, bold, italic and locator chips (the `INLINE` pattern). It never sets HTML, so an answer can't inject markup. | `OverviewPage()`, `Answer()` | — |
| [lib/types.ts](../web/lib/types.ts) | The API's shapes (`Me`, `LessonSummary`, `Lesson`, `Concept`, `Source`, `HookRun`, `ProposedAction`, `ChatTurn`, `ChatReply`) and `SOURCE_ICON`. | the pages | — |
| [app/globals.css](../web/app/globals.css) | The Companion's colour tokens, light and dark, as Tailwind theme colours. Also the shared `.card`, `.btn`, `.input`, `.chip`, `.muted` and `.streaming` classes. | `RootLayout()` | — |

## 5. Cross-cutting pieces

### 5.1 Configuration

All settings are environment variables, read through `config.env()` and `config.flag()`. `run.bat` loads `.env` (copy it from `.env.example`).

| Variable | Default | Effect |
|---|---|---|
| `COMPANION_ENGINE` | `auto` | `auto` uses Ollama when the model is installed, else offline; `ollama` or `offline` force one (`ai.engine_name()`). |
| `COMPANION_LLM` | `gemma3:4b` | Language model name (`OllamaLLM.from_config()`). |
| `COMPANION_EMBED_MODEL` | `qwen3-embedding:0.6b` | Embedding model (`OllamaEmbedder.from_config()`). |
| `COMPANION_OLLAMA_HOST` | `http://127.0.0.1:11435` | Ollama address (`config.ollama_host()`); `start_ollama.bat` sets it from `COMPANION_OLLAMA_PORT`. |
| `COMPANION_ALLOW_REMOTE_AI` | off | Allows a non-local model host (`privacy.remote_allowed()`). |
| `COMPANION_WHISPER_MODEL` | `base` | Whisper size or folder. |
| `COMPANION_MEDIA_MAX_MINUTES` | `360` | Longest recording, or uncaptioned YouTube video, that is transcribed (`media.MAX_MINUTES`, `youtube.MAX_MINUTES`). |
| `COMPANION_PDF_MAX_PAGES` | `1000` | Largest PDF (`pdfdoc.MAX_PAGES`). |
| `COMPANION_GRAPH_RETRIEVAL` | off | Adds graph neighbours to the keyword side of chat search. |
| `COMPANION_PORT` | `8100` | Gateway port (`config.port()`). |
| `COMPANION_<SERVICE>_PORT` (for example COMPANION_USERS_PORT, COMPANION_RAG_PORT) | 8101–8104 | Service ports; the name is built from the service name in `config.port()`. |
| `COMPANION_<SERVICE>_URL` | `http://127.0.0.1:<port>` | Service address (`config.service_url()`), used in containers. |
| `COMPANION_HOST` | `127.0.0.1` | Address the gateway listens on (`service_command()`). |
| `COMPANION_WORKERS` | `1` | Number of worker processes. |
| `COMPANION_WORKER_METRICS_PORT` | `8105` | First worker metrics port (one per worker). |
| `COMPANION_TLS` | off | HTTPS for the gateway with a self-signed certificate; Secure cookies; HSTS. |
| `COMPANION_RATE_AUTH`, `COMPANION_RATE_UPLOAD`, `COMPANION_RATE_API` | 10, 20, 600 | Rate limits (per minute, per hour, per minute). |
| `COMPANION_TRUSTED_PROXIES` | empty | Proxies whose `x-forwarded-for` is believed. |
| `COMPANION_MASTER_KEY`, `COMPANION_INTERNAL_KEY` | generated in `data/keys/` | Encryption master key; service-token secret. |
| `COMPANION_DATA_DIR`, `COMPANION_LOG_DIR`, `COMPANION_LOG_LEVEL` | `data/`, `logs/`, `INFO` | Folders and log level. |
| `COMPANION_STORAGE`, `COMPANION_S3_BUCKET`, `COMPANION_S3_ENDPOINT`, `COMPANION_S3_ACCESS_KEY`, `COMPANION_S3_SECRET_KEY` | `local` | Upload storage backend. |
| `COMPANION_VECTOR_BACKEND`, `COMPANION_QDRANT_URL` | `qdrant`, embedded | Vector store choice and Qdrant server. |

### 5.2 Security

- **Passwords**: `security.hash_password()` (PBKDF2-SHA256, 600,000 iterations); old hashes are upgraded at sign-in.
- **User tokens (JWT, RS256)**: only the users service signs (`security.issue_access_token()` with `private_key()`); every service verifies with the public key in `auth.current_user()`. The access token lives 15 minutes in the HttpOnly `cc_access` cookie. The refresh token lives 30 days in `cc_refresh` (path `/api/auth`, SameSite strict); it is rotated on every use and reuse revokes the session.
- **RBAC**: `auth.require()` checks a permission from `PERMISSIONS`; roles accumulate (admin ⊃ instructor ⊃ learner).
- **Per-lesson permissions**: `Access` and `Grant` in [store.py](../services/learning/store.py) — six permissions and seven items; a sharer can never give more than they hold; revoking someone withdraws what they passed on.
- **Service tokens (HS256)**: `/internal/*` endpoints need `X-Service-Token` (`auth.require_service()`); tokens last 120 seconds. The gateway also signs `x-gateway-token`, so services can trust the client IP it forwards (`client_ip()`).
- **Gateway protections**: rate limits (`TokenBucket`), `CSP` (scripts only from the app itself; YouTube frames allowed), `X-Frame-Options`, `nosniff`, `Referrer-Policy`, `Permissions-Policy`, HSTS with TLS; client-sent `x-gateway-token`, `x-service-token`, `x-forwarded-for` and `x-forwarded-proto` headers are dropped.
- **Encryption at rest**: `crypto` (AES-256-GCM, keys derived per purpose). Encrypted: lesson transcript, study kit and notes (`store.SEALED`), typed answers, explanations, lesson chat, group and private messages, message references, and every uploaded file (`EncryptedFiles`). Not encrypted (by design, see the privacy inventory): quiz and flashcard text, the vector index, logs.
- **Audit log**: `audit.record()` in users, learning and chat (sign-ins, failed sign-ins, refresh reuse, registrations, lesson create/delete/copy/share, admin changes, direct messages as metadata only). `audit.verify()` checks the hash chain; admins see both through `admin_audit()`.
- **Upload checks**: by content, not name (`ingest.validate_file()`), 500 MB cap, page and duration limits.

### 5.3 Observability

- **Request IDs**: `create_app()` gives each request an ID like `REQ-20261005-3f9a1c0b2e` (`logs.new_request_id()`) or keeps the gateway's; `http.headers()` passes it to other services; `queue.enqueue()` stores it with the job and `run_job()` restores it, so one upload can be followed from the browser through the worker, rag, embeddings, Qdrant and Ollama.
- **Structured logs**: JSON lines with timestamp, service, request ID and user ID. Operations are logged with `logs.event()` and `logs.span()`: `model.chat`, `model.embed`, `model.transcribe`, `rag.search`, `vector.upsert`, `job.start`, `job.finish`, plus every HTTP request.
- **Metrics**: Prometheus counters and histograms in [metrics.py](../platform_core/metrics.py) at `/metrics` on each service (and the worker's own port); machine gauges from `sysmetrics.Collector`. `deploy/prometheus.yml` scrapes them in the container deployment.
- **Health**: `GET /health` (alive) and `GET /ready` (checks: database, queue, model, vector store, embedder).
- **Admin console**: status, monitoring (from the logs), queue with retry of dead jobs, logs, and the trace view (`admin_trace()`), which shows one request's path across services with timings.

### 5.4 Privacy: export and delete

- **Privacy page**: `privacy_model()` returns `privacy.CLASSES`, `privacy.INVENTORY`, `privacy.STORES` and `privacy.ai_locations()`; a test fails if a table is not in the inventory.
- **Local-only AI**: `ollama.permitted()` refuses a model host that is not local unless `COMPANION_ALLOW_REMOTE_AI=1`; then the offline engine is used instead.
- **Export**: `export_me()` (users) gathers account, sessions, connections, blocks and groups, then calls learning `internal_export()` and chat `internal_export()` for lessons, answers, reviews, explanations, study time, shares, chats and messages, all decrypted, as one JSON file.
- **Delete**: `delete_me()` (users) checks the password and that you are not the last admin; calls learning `internal_forget()` (owned lessons with `purge_lesson()` and `purge_lesson_elsewhere()`, progress rows in `LEARNER_ROWS`, shares) and chat `internal_forget()` (what you wrote); only if both succeed does it delete the users rows. Audit entries remain, because the chain cannot be edited; they hold metadata, never content.

### 5.5 Tenants (organisations)

- The `tenants` table in users; tenant 1 is "Independent learners". `register()` joins a tenant with a join code (only its hash is stored, `code_hash()`); admins create tenants and rotate codes (`create_tenant()`, `new_tenant_code()`).
- The tenant is a claim in the JWT (`auth.User.tenant`).
- People lists, search, groups and connections are filtered by tenant in users; `internal_connected()` requires the same tenant.
- Lessons carry `tenant_id`; `Access.grant()` gives shared access only within the same tenant, and fails closed if users cannot be reached.
- `move_user()` moves an account (ending its groups, connections and sessions in the old tenant) and tells learning (`internal_tenant_moved()`) to move its lessons.

---

## 6. Tests and tools

### 6.1 Tests ([tests/](../tests/))

Run with `.venv\Scripts\python -m pytest`. There are 226 test functions, which run as 271 tests once parametrised cases are counted (all passing on 2026-10-07). They need no network and no language model.

- [conftest.py](../tests/conftest.py) runs the whole platform in one process: every service app is real, but service-to-service HTTP is replaced with in-process clients through `http.register_inprocess()`, and fake models are installed with `models.use()`.
- By topic: Phase 1 requirements and migration (`test_phase1.py`, `test_migration.py`, `test_legacy_lessons.py`); the architecture principles (`test_platform.py`); full user flow through the gateway (`test_flow.py`); ingestion and document structure (`test_ingestion.py`, `test_structure.py`); generation (`test_generation.py`); RAG (`test_rag.py`); Bloom and adaptive practice (`test_bloom.py`); spaced repetition (`test_srs.py`); knowledge graph (`test_graph.py`); collaboration and sharing (`test_collab.py`); dashboard (`test_dashboard.py`); security and privacy (`test_security.py`, `test_privacy.py`); exports (`test_exports.py`); observability (`test_observability.py`); text metrics (`test_textmetrics.py`); and unit tests (`test_units.py`). [sample_docs.py](../tests/sample_docs.py) generates structured documents for the tests.
- [tests/e2e/](../tests/e2e/) holds live browser walkthroughs (`walk_05_generation.py` to `walk_15_observability.py`) that drive the real running platform, section by section.

### 6.2 Tools ([tools/](../tools/))

| Tool | What it does |
|---|---|
| [benchmark.py](../tools/benchmark.py) | Performance, hardware and model benchmark of the pipeline stages. |
| [benchmark_models.py](../tools/benchmark_models.py) | Benchmarks a local LLM on the sample lecture through the real `study_pack()`. |
| [evaluate_rag.py](../tools/evaluate_rag.py) | Evaluates retrieval and answers on the datasets in `evaluation/datasets` (uses `retrieval.rank()`, `answer_question()` and `evaluation`). |
| [evaluate_generation.py](../tools/evaluate_generation.py) | Scores generated summaries with ROUGE and the semantic score (`textmetrics`). |
| [loadtest.py](../tools/loadtest.py) | Load test with 1, 10, 50 and 100 concurrent users against a running platform. |
| [make_demo_video.py](../tools/make_demo_video.py), [prepare_demo.py](../tools/prepare_demo.py) | Prepare demo accounts and record the narrated demo video. |
| [make_local_ai_video.py](../tools/make_local_ai_video.py) | Records the narrated walkthrough of the local AI: stock `gemma3:4b` and the fine-tuned `companion-gemma3:4b-ft2` live in the chat, then the measured results ([docs/video/README.md](video/README.md)). |
| [migrate_phase1.py](../tools/migrate_phase1.py) | Migrates a Phase 1 installation; the launcher calls `migrate_if_needed()`. |
| [make_cert.py](../tools/make_cert.py) | Creates the self-signed TLS certificate (`ensure_certificate()`). |
| [start_ollama.sh](../tools/start_ollama.sh) | Starts the project's Ollama on macOS and Linux. |
