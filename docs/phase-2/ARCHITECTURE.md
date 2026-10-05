# Phase 2 — Enterprise System Architecture

| | |
|---|---|
| Project | Cognitive AI Learning Companion |
| Phase | 2 of 12 — System Architecture & Infrastructure |
| Date | 1 October 2026 |
| Builds on | [Phase 1 SRS](../phase-1/SRS.md) (requirement IDs FR-xx / NFR-xx refer to it) |
| Code | `platform_core/` (shared infrastructure), `services/` (gateway, users, learning, chat, rag, worker), `companion/` (domain logic) |

## 1. Summary

The Phase 1 application was a single process. Phase 2 restructures it into a **gateway, four services
and a pool of pipeline workers**. Each service owns its own data, and they share one infrastructure
library (`platform_core`).

All eleven principles in the Phase 2 brief are implemented, and each is covered by automated tests:
**74 tests** in total, 31 of them for the architecture itself, including 3 regression tests from the live runs. The architecture runs two ways:

- **On one machine without containers:** `run.bat` → `launcher.py`. This is the reference
  deployment and was exercised end to end, including a migration of real Phase 1 data.
- **As containers:** `docker compose up`, one container per service plus Ollama, a Qdrant server
  and MinIO. These files were written and statically checked, but the development PC has no
  Docker, so the container deployment has **not** been run (see §9).

![Phase 2 architecture](diagrams/architecture.svg)

*Figure 1 — Components and their dependencies. Only the gateway is reachable from a browser. Every
arrow is an authenticated call carrying a request ID.*

### Mapping the brief's diagram to the implementation

| Brief | Implementation | Port | Owns |
|---|---|---|---|
| Web Client / Learning Portal | `static/` single-page app (no build step, no CDN) | — | — |
| API Gateway | `services/gateway` | 8100 | nothing (stateless) |
| User Service | `services/users` | 8101 | `users.db`: accounts, sessions, roles, connections, groups, audit |
| Learning API | `services/learning` | 8102 | `learning.db`: lessons, study kits, practice, shares, audit; uploaded files |
| Chat Service | `services/chat` | 8103 | `chat.db`: lecture chat, group chat, private messages, audit |
| Processing Pipeline | `platform_core/queue` + `services/worker` (×N) | 8105+ (metrics) | `queue.db` |
| Whisper ASR | `platform_core/models/whisper` (in the worker) | — | model files in `models/` |
| Ollama Local LLM | `platform_core/models/ollama` → project Ollama | 11435 | model files in `CognitiveCompanion-env/` |
| Embeddings Model | `qwen3-embedding:0.6b` on the same Ollama | 11435 | — |
| RAG Engine | `services/rag` | 8104 | the vector DB |
| Vector DB | Qdrant: embedded locally, server in containers | (6333) | passages + vectors |
| Relational Database | SQLite, one file per service, WAL mode | — | — |
| Object Storage | encrypted local folder, or S3/MinIO in containers | (9000) | uploaded lectures |

## 2. Services

### 2.1 Gateway (`services/gateway/app.py`)

- **Routing.** An ordered table of path patterns maps `/api/...` to the owning service. Requests and
  responses are **streamed** in both directions, so 500 MB uploads and ranged video playback are never
  buffered in memory.
- **Edge security.**
  - Per-IP token-bucket rate limits: 10 sign-in attempts/min, 20 new lessons/hour, 600 API calls/min.
  - Security headers: CSP (`script-src 'self'`, YouTube allowed only as a frame), `nosniff`,
    `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, and HSTS when TLS is on.
  - Optional TLS with a generated self-signed certificate (`COMPANION_TLS=1`).
- **WebSocket proxy.** `/ws` relays to the chat service's live-event hub.
- **Administration.** It aggregates `/ready` from every service, the audit trails (with their
  integrity checks) and the logs, and requires admin permissions for all of these.
- **Stateless.** It stores nothing. Upstream HTTP clients deliberately keep no cookies (see §8, bug 1).

### 2.2 User service (`services/users/app.py`)

Identity and the social graph. It is the **only holder of the token-signing private key**.

- **Accounts.** PBKDF2-SHA256 with 600,000 iterations. Older hashes are upgraded at sign-in. The
  first account on an installation becomes its administrator.
- **Sessions.** A 15-minute RS256 access token (`cc_access` cookie) plus a 30-day refresh token
  (`cc_refresh`, sent only to `/api/auth`). Refresh tokens **rotate** on every use. Presenting an
  already-rotated token is treated as theft and revokes the session.
- **Social graph and RBAC.** Connection requests, study groups and memberships; role management and
  account disabling for administrators.

### 2.3 Learning service (`services/learning/`)

- **Lessons.** Creating one stores the source and **enqueues** the pipeline. The HTTP request returns
  immediately and the worker does the slow work.
- **Study kits and practice.** Quiz, spaced-repetition flashcards, explain-it-back, progress, and the
  exports (PDF, Anki, SRT/TXT).
- **Permission model.** View < reshare < edit < owner. A grant is valid only while its grantor still
  holds at least reshare access (`store.Access`). Group memberships are fetched from the user service
  and cached for the request.
- **Media.** Uploads are served decrypted on the fly, with HTTP Range support for video seeking.

### 2.4 Chat service (`services/chat/app.py`)

- **Conversations.** Chat with a lecture, group chat with `/ask`, and private messages. All message
  bodies are encrypted at rest.
- **Grounded answers.** Answers cite locators. Any locator not present in the source is removed
  before storage.
- **Live events.** A WebSocket hub pushes events to open browser tabs: new messages, lesson
  processing status, connection requests. Other services publish through `POST /internal/events`.

### 2.5 RAG engine (`services/rag/app.py`)

The **only process that opens the vector DB**. Embedded Qdrant allows one client per folder, and a
single owner also keeps the data boundary clean.

- `index`: chunk a lecture into ~120-word passages that keep their locators, embed them with the
  local model, and store them.
- `search`: a blended score, 0.8 × cosine similarity + 0.2 × BM25 (0.6 / 0.4 until the §6 evaluation). Lessons without vectors, or with
  the embedding model down, are searched by keywords only.

### 2.6 Processing pipeline (`platform_core/queue.py`, `services/worker/`, `services/learning/pipeline.py`)

| Stage | Does | Next |
|---|---|---|
| `lesson.ingest` | captions / Whisper / PDF / subtitles → segments | `lesson.index` |
| `lesson.index` | RAG engine indexes the passages (a failure only disables semantic search) | `lesson.generate` |
| `lesson.generate` | local LLM study kit with output repair (Phase 1) | — |

**Queue guarantees:**

- jobs are rows in SQLite, so they survive restarts;
- a worker **leases** a job; a heartbeat thread extends the lease during long work, and a dead
  worker's lease expires so another worker resumes the job;
- failures retry with exponential backoff (15 s × 2ⁿ⁻¹), then go to a **dead-letter** state that an
  administrator can retry from the console;
- dedupe keys stop duplicate work.

Handlers are idempotent because delivery is at-least-once. Each stage enqueues the next, so a failure
in generation never repeats a 10-minute transcription.

### 2.7 Model abstraction layer (`platform_core/models/`)

Code asks for **capabilities**, not products: `llm()`, `embedder()`, `transcriber()`. Providers
(`OllamaLLM`, `OllamaEmbedder`, `FasterWhisper`) are chosen by configuration (`COMPANION_LLM`,
`COMPANION_EMBED_MODEL`, `COMPANION_WHISPER_MODEL`). Changing a model or a runtime is therefore a
settings change, and tests install fakes with `models.use()`. Every provider reports a version (the
Ollama digest) and its settings for the provenance record (NFR-REP-02). Model calls are timed in
Prometheus (`companion_model_request_seconds`).

## 3. Request flows

**Upload a lecture**

1. Browser → gateway → learning: the file streams to a temporary file, is hashed with SHA-256, then
   encrypted into object storage. A `lessons` row is written and `lesson.ingest` is queued.
   The response is 200 straight away.
2. A worker claims the job, decrypts a temporary copy, transcribes it, deletes the copy and stores the
   segments. It then queues `lesson.index`.
3. The worker calls `rag /internal/index` → the embedding model → Qdrant. It queues `lesson.generate`.
4. The worker generates the study kit through the model layer and stores it atomically.
5. At each stage the learning service posts `chat /internal/events`, so the owner's open tab updates
   without polling. In the live run, a lesson turned *Ready* on screen with no reload.

**Ask the lecture a question**

1. Browser → gateway → chat. Chat asks learning (`/internal/lessons/{id}/material?user_id=`), which
   enforces the permission model.
2. If the material is small, it is sent whole. Otherwise chat asks rag `/internal/search` for the top
   8 passages.
3. The local LLM answers through the model layer, citations are checked, and the turn is stored
   encrypted.

Every hop carries the same `X-Request-ID`. The admin log view filters by it to show one action
across all services (tested: gateway → learning → users).

## 4. The eleven principles

| Principle | How it is met | Where | Verified by |
|---|---|---|---|
| **Modular services** | Five services plus workers, each owning its data. Domain logic (`companion/`) is separate from infrastructure (`platform_core/`) | `services/*` | the whole suite runs the services as separate apps |
| **API-first** | Every capability is an HTTP API with typed (Pydantic) bodies and an OpenAPI page per service at `/docs`. Internal APIs live under `/internal/*` | all services | 74 tests drive only the APIs |
| **Asynchronous processing** | The upload request returns immediately and processing happens in workers. Live status reaches the browser over a WebSocket | learning, worker, chat hub | `test_lesson_moves_through_the_pipeline_stages`, WebSocket tests |
| **Queue-based background jobs** | Durable queue with leases, heartbeats, backoff, dead-letter, dedupe, admin retry | `platform_core/queue.py` | 3 queue tests + `test_admin_can_retry_a_dead_pipeline_job` |
| **Containerization** | One image, `docker-compose.yml` (11 containers incl. Ollama, Qdrant, MinIO, Prometheus), non-root user, health checks, private network, only the gateway published | `Dockerfile`, `docker-compose.yml` | statically checked; **not run** (no Docker on the dev PC) |
| **Centralized logging** | JSON-lines logs from every process to `logs/<service>.jsonl`, each line carrying service, request ID and user. Searchable across services in the admin console | `platform_core/logs.py` | `test_one_request_id_is_traced_across_services` |
| **Monitoring** | `/health` (liveness), `/ready` (dependency checks, critical vs degraded), `/metrics` (Prometheus: requests, latency, jobs, model time, queue depth, WebSocket connections, rate-limit refusals), admin status page, Prometheus in compose | `platform_core/service.py`, `metrics.py` | `test_health_readiness_metrics_and_admin_status` |
| **Role-based access control** | Roles learner < instructor < admin with cumulative permissions, enforced in each service from the token's claims, plus per-object permissions for lessons | `platform_core/auth.py` | `test_role_based_access`, `test_disabled_accounts_are_signed_out`, `test_permission_levels` |
| **Encryption** | **At rest:** AES-256-GCM for message bodies, chat history and explanations, and chunked AES-256-GCM for uploaded files (authenticated per chunk, range-decryptable). Keys derived with HKDF from one master key. **In transit:** optional TLS at the gateway. Passwords: PBKDF2 | `platform_core/crypto.py`, `storage.py`, `tools/make_cert.py` | 9 encryption tests, incl. ciphertext-on-disk and S3 via moto |
| **Audit logging** | Hash-chained, append-only audit log per service: sign-ins (including failures), registrations, role changes, disabling, sharing, deletions, admin actions. Metadata only, never message content or passwords. Integrity verified in the admin console | `platform_core/audit.py` | `test_audit_chain_detects_tampering`, `test_security_events_are_audited` |
| **Model abstraction layer** | Capability interfaces with configurable providers; the offline engine as fallback | `platform_core/models/` | `test_model_layer_drives_the_study_kit` |

## 5. Security model

| Concern | Control |
|---|---|
| Who is the user? | RS256 JWT, 15 min, signed only by the user service. Every service verifies it with the public key, so the gateway isn't trusted blindly |
| Session theft | HttpOnly + SameSite cookies; refresh rotation with reuse detection; logout and disabling revoke sessions |
| Service-to-service | Short-lived HS256 service tokens on every internal call; `/internal/*` refuses calls without one and is not routable through the gateway |
| Authorisation | Role permissions (RBAC) plus object permissions (lesson grants), both checked server-side on every request |
| Brute force | Gateway rate limit on sign-in and sign-up; failed sign-ins are audited |
| Data at rest | AES-256-GCM for personal communications and uploaded originals; SHA-256 fingerprints of uploads |
| Transport | TLS at the gateway when enabled; services listen on 127.0.0.1 locally, or a private network in containers |
| Browser | CSP without inline scripts; all user and model text is escaped before rendering |
| Key management | `data/keys/` (signing key pair, internal secret, master key), or `COMPANION_MASTER_KEY` / `COMPANION_INTERNAL_KEY` from the environment. **Losing the master key makes encrypted data unreadable: back it up.** Key rotation is not implemented yet (see [§12](../phase-12/SECURITY_AND_PRIVACY.md)) |

## 6. Data ownership

| Database / store | Owner | Readers through APIs |
|---|---|---|
| `users.db` | users | learning, chat (`/internal/users`, `/internal/connected`, group membership) |
| `learning.db` | learning (and workers, which share its bounded context) | chat (`/internal/lessons/{id}/material`), users (`/internal/topics`) |
| `chat.db` | chat | learning (`/internal/activity`) |
| `queue.db` | learning (producer) + workers (consumers) | gateway via learning's `/internal/stats` |
| Vector DB | rag | chat, worker (`/internal/search`, `/internal/index`) |
| Object storage | learning | workers (decrypted temporary copies) |

No service opens another service's database. One review finding was the gateway reading `queue.db`
directly; it was changed to go through the learning service's API.

## 7. Deployment

**Local (reference):** `setup_ai.bat` once, then `run.bat`. The launcher:

1. migrates a Phase 1 installation if one is found;
2. starts users → rag → learning → chat → worker(s) → gateway, waiting for each `/health`;
3. restarts crashed processes with backoff;
4. on Ctrl+C sends Ctrl+Break to each process group and waits for clean exits.

Measured: everything stopped in 2.2 s, with the worker finishing its loop.

**Containers:** `docker compose up -d` (add `--profile monitoring` for Prometheus,
`--scale worker=3` for more workers). Set `MINIO_ROOT_PASSWORD` and, ideally, both keys in `.env`.
Volumes hold the databases, logs, models, vectors and objects.

**Phase 1 → Phase 2 migration** (`tools/migrate_phase1.py`, automatic):

- accounts, with their old password hashes, which are upgraded at the next sign-in;
- lessons, progress and shares;
- chats and messages, encrypted on the way;
- uploads, moved into encrypted object storage.

Lessons are re-indexed, but their study kits and learners' progress are kept. The original database
is kept as `companion.phase1.db`. Tested on a copy of the real installation: one account and two
video lessons (24 MB and 87 MB) migrated, re-indexed (8 and 15 passages) and played back from
encrypted storage.

## 8. Verification, including what running it for real found

- **Automated:** 74 tests, all passing, ~2.5 minutes, no network or models needed. The whole platform
  runs in-process with real service apps; only the network hop is replaced.
- **Clean-checkout check:** the committed tree was exported to an empty folder and the suite passed
  there. This caught `platform_core/models/` being excluded by an overly broad ignore rule.
- **Live runs** with real processes and ports, the real embedding model and a real browser
  (Playwright). They found four defects that the in-process tests had not, each now fixed with a
  regression test:
  1. **Cross-user session leak (critical).** The gateway's shared upstream client stored the
     Set-Cookie of one user's sign-in and replayed it for every later visitor. Shared clients now use
     a cookie jar that refuses all cookies.
  2. **Embedded-Qdrant race.** Two concurrent first requests both opened the vector store, and
     Qdrant allows one client per folder. Creation is now guarded by a lock.
  3. **Stale cached page.** A browser holding the Phase 1 script called `/api/login`. The old paths
     are aliased, and the web client is now revalidated on every load.
  4. **Lost chat input.** The form submitted natively, reloading the page, if Enter was pressed
     before the history loaded. Handlers are now attached first, and native submits are blocked.
- **Live latency** (this PC): connection-request badge 0.3–0.6 s; private-message badge 0.2 s;
  message into an open thread 0.2–0.4 s; sample lesson queued → ready (offline engine) ≈ 15 s;
  re-indexing an 87 MB lecture's transcript 15 s.

## 9. Limitations and what later phases address

| Limitation | Plan |
|---|---|
| Container deployment written and checked but **not run**: the dev PC has no Docker/WSL | Run it on a Docker host before Phase 12; the images use Python 3.13 wheels for the pinned versions |
| SQLite per service suits one machine, not a cluster; workers share `queue.db` and `learning.db` over a filesystem | A Postgres option behind the same `db` module if multi-host scaling is needed |
| Rate limits are in gateway memory (one gateway) | A shared store (e.g. Redis) when running several gateways |
| Logs are centralised by convention (shared folder / volume), not shipped to a log server | Optional Loki/ELK in the monitoring profile |
| No key rotation; a revoked session's access token stays valid ≤ 15 min | Phase 11: rotation, token denylist |
| Embedded Qdrant needs a single owner process | Already handled by the RAG service; the container deployment uses the Qdrant server |
| CPU-only generation is slow (≈ 14 min per 7-minute lecture) | Phase 5: faster prompting, streaming; GPU on capable hosts |

## 10. Architecture decisions

| # | Decision | Alternatives | Why |
|---|---|---|---|
| D-1 | SQLite per service (WAL) | Postgres in a container | Runs on the dev PC without Docker; database-per-service boundaries are still enforced |
| D-2 | Durable SQL job queue | Redis + Celery/RQ | No extra server to install; durable; leases/backoff/dead-letter fit in ~150 lines and are fully tested |
| D-3 | RAG engine as its own service | Each service opens the vector DB | Embedded Qdrant allows one client per folder; one owner keeps the data boundary clean |
| D-4 | RS256 user tokens verified by every service | Sessions checked by calling the user service | No per-request call to users; services don't have to trust the gateway |
| D-5 | Custom Python gateway | nginx / Traefik | No extra binary on Windows; the gateway also aggregates admin views and proxies the WebSocket |
| D-6 | WebSocket events with polling fallback | Server-sent events; polling only | Bidirectional keep-alive; works through the gateway; the fallback keeps the UI correct if the socket drops |
| D-7 | Encrypt at the application, not the disk | Disk/volume encryption only | Protects data even from someone with access to the storage backend (e.g. MinIO); per-chunk authentication detects tampering |
