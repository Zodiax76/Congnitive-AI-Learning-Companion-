# Brief §16 — Testing & quality assurance

`.venv\Scripts\python -m pytest` runs **257 tests** in about 8 minutes, with no network and no
language model.

**How the suite runs.** Every service is real, but the calls between them are routed in-process
([`tests/conftest.py`](../../tests/conftest.py)). Queued jobs run when a test drains the queue.
The suite has run on a clean `git archive` export before every merge to `main`.

| Layer (brief) | What it covers | Where | Tests |
|---|---|---|---|
| **Unit** | single components with no services: SM-2, Bloom classifier, chunking, retrieval ranking, ROUGE and the other metrics, graph building, exports, PDF and transcript processing | `test_units` 27, `test_bloom` 21, `test_structure` 14, `test_textmetrics` 13, `test_graph` 9, `test_srs` 7, `test_exports` 6 | 97 |
| **Integration** | whole flows through the gateway and every service: register → upload → extract → index → analyse → study → share → chat; platform mechanics (queue, encryption, audit, tokens, health) | `test_platform` 31, `test_ingestion` 19, `test_generation` 18, `test_flow` 10, `test_collab` 7, `test_dashboard` 7, `test_privacy` 7, `test_phase1` 7, `test_observability` 5, `test_migration` 1 | 112 |
| **YouTube → Transcript → AI → Database** | the brief's chain: captions or Whisper, normalisation, the study kit, stored and served. The YouTube boundary is faked (`_oembed`, `_caption_tracks`, `_download_audio`), because YouTube is blocked on this network | `test_ingestion` (`test_youtube_*`), `test_flow::test_youtube_uses_captions` | 9 |
| **RAG** | retrieval tested on its own, apart from generation: BM25, dense and hybrid ranking, citations, coverage, context construction, answer metrics. Plus the evaluation tool for measurements with the real models (§6, §14) | `test_rag`, `tools/evaluate_rag.py` | 15 |
| **Security** | the brief's six areas; see below. `test_platform`, `test_privacy` and `test_collab` add tokens, audit, tenants and share bounds | `test_security` | 33 |
| **Performance** | 1, 10, 50 and 100 concurrent users; the local model's concurrency | `tools/loadtest.py`, `tools/benchmark.py` | §2 below |
| **End to end (browser)** | the real multi-process platform in Chromium, per brief section, at desktop and phone width | [`tests/e2e/`](../../tests/e2e/README.md) | 7 walkthroughs |

## 1. Security testing

[`tests/test_security.py`](../../tests/test_security.py) works **systematically**: it reads each
service's route table, so a new endpoint is tested without anyone remembering to.

| Brief item | Tests |
|---|---|
| **Unauthorised access** | every `/api` route of every service, called without a token and with a forged one, answers 401. Every `/internal` route answers 403 without a service token or with one signed by the wrong key, and none is reachable through the gateway |
| **Broken access control** | a second learner tries 25 operations on someone else's lesson (read, media, report, guide, decks, transcript, notes, chat, cards, practice, share, copy, rename, regenerate, delete, explain, quiz, review, study time): every one is refused, and nothing changed. Other people's private messages, groups and shares are out of reach, and a recipient can't widen their own share |
| **File upload vulnerabilities** | a name of `../../../../windows/system32/evil.pdf` is stored under a random key. HTML, a disguised `.pdf` that is really HTML, `.exe`, `.js`, `.svg` with a script, `.zip` and an empty file are all refused, and nothing is queued. Oversized uploads get 413. Files are served with `nosniff` and `no-store`, and the CSP forbids inline scripts |
| **Injection** | SQL payloads in search, sign-in, titles and chat are stored and matched as text (the tables survive). Shell and SSRF payloads as YouTube URLs (`;rm -rf`, `$(whoami)`, `file://`, an internal address, `javascript:`) are refused. Path and type tricks in URLs are rejected |
| **Session security** | cookies are HttpOnly, SameSite and path-scoped (the refresh token only goes to `/api/auth`). A payload edited to claim admin, `alg: none`, and HS256 signed with the public key are all rejected. A reused refresh token revokes its session, and logout ends the refresh token |
| **Permission bypass** | a learner gets 403 or 404 on every administration route of the gateway and every service (found from the route tables), and can't create a course. Spoofed client addresses are ignored (below) |

**Found and fixed by this suite: spoofed client IP addresses.** `client_ip()` believed any
client's `X-Forwarded-For` header. A caller could have:
- sent a fresh address with every sign-in attempt, slipping past the brute-force rate limit;
- written a false address into the audit log.

Now:
- **At the gateway:** `X-Forwarded-For` is believed only from proxies listed in
  `COMPANION_TRUSTED_PROXIES` (none by default).
- **At the services:** they believe the address only when the gateway vouches for it with a
  signed `X-Gateway-Token`.
- **Spoofing headers:** the gateway drops any client copies of the platform's own headers
  (`X-Gateway-Token`, `X-Service-Token`, `X-Forwarded-*`).

The test signs in with a spoofed header and checks that the audit log recorded the real address.

**Not covered:**
- **CSRF** is handled by SameSite cookies, not tokens. A form posted from another site carries no
  `lax` cookie on POST, but that isn't tested in a browser.
- **No external tools were run.** A scanner (OWASP ZAP) and dependency auditing (`pip-audit`) are
  recommended before a real deployment.

## 2. Performance testing

[`tools/loadtest.py`](../../tools/loadtest.py) runs against the live multi-process platform (ports
8200–8205), on the same i7-7700K (4 cores) as §14.

**Setup:** a teacher shares the sample lecture with a study group, and every virtual user joins.

**The study session.** Each user repeats it as fast as the platform answers:

```
library → lesson → dashboard → answer a question → flashcards → review a card →
ask the lecture a question (retrieval with the real embedding model + the offline answer engine) → messages
```

The language model is left out of this test (the offline engine answers) and measured separately
below, because on this CPU it answers one question at a time.

### Results

**Before:** [`load-…-1912-before-fix.md`](../../evaluation/results/load-20261005-1912-before-fix.md).

| Users | Requests/s | p50 | p95 | p99 | Errors |
|---|---|---|---|---|---|
| 1 | 7.8 | 29 ms | 0.58 s | 0.89 s | 0 |
| 10 | 32.9 | 114 ms | 1.28 s | 1.94 s | 0 |
| 50 | 31.3 | 331 ms | 6.37 s | 22.5 s | **9** |
| 100 | 31.2 | 1.84 s | 8.64 s | 23.8 s | **9** |

At 50 and 100 users, answering a question took 19–25 s (p95) and reviewing a card 18–24 s, and
18 requests failed with **"database is locked"**. SQLite admits one writer at a time, and its busy
wait isn't fair: under contention, unlucky writers kept losing the race until the 30-second timeout
ran out. Registration made it worse by hashing the password, about half a second, while holding
the write lock.

**The fix** ([`platform_core/db.py`](../../platform_core/db.py)):

- **Ordered writers.** Write transactions queue on a lock per database within each process before
  taking SQLite's.
- **Faster commits.** Connections use `synchronous=NORMAL`, which in WAL mode is safe against
  corruption and skips an fsync per commit.
- **Short transactions.** The hot write paths (answers, reviews, study time, explanations, chat
  and messages) do their checks first and write in a short transaction. Registration hashes the
  password before opening its transaction.

**After:** [`load-20261005-1922.md`](../../evaluation/results/load-20261005-1922.md).

| Users | Requests/s | Study sessions/min | p50 | p95 | p99 | Errors | CPU (machine) | Platform RAM |
|---|---|---|---|---|---|---|---|---|
| 1 | 8.0 | 62 | 29 ms | 0.54 s | 0.78 s | 0 | 23% | 717 MB |
| 10 | 33.5 | 255 | 103 ms | 1.31 s | 1.97 s | 0 | 73% | 854 MB |
| 50 | **41.5** | 313 | 787 ms | **3.57 s** | **6.48 s** | **0** | 92% | 1.2 GB |
| 100 | **38.5** | 289 | 1.39 s | 10.4 s | **12.6 s** | **0** | 87% | 1.3 GB |

p95 by action at 100 users:

| Action | p95 |
|---|---|
| Answer a question | 1.8 s (was 18.9 s) |
| Review a card | 2.7 s (was 23.7 s) |
| Library | 2.7 s |
| Dashboard | 1.8 s |
| Chat | 12.8 s |

**Reading it:**

- **Zero errors** at every level after the fix.
- **Throughput** rises to about 40 requests/s from 50 users on, a session for each user roughly
  every 20 seconds. Past that point the machine is CPU-bound (87–92%): extra users wait longer
  rather than fail.
- **Chat is the slowest action.** Every question is embedded by the local embedding model, which
  also runs on the CPU.
- **Scaling out** would mean more than one process per service (uvicorn workers) and a server
  database (the services' SQLite files are the next limit).

### The local language model under concurrency

Measured with `tools/loadtest.py --levels --llm 1 2 4`
([`load-…-1926-llm.md`](../../evaluation/results/load-20261005-1926-llm.md)). Each request had a
RAG-sized prompt made unique, so the prompt cache couldn't help.

| Questions at once | Wall time | Each answered after |
|---|---|---|
| 1 | 34.3 s | 34.3 s |
| 2 | 56.9 s | 28.2, 56.9 s |
| 4 | 116.7 s | 29.3, 58.8, 87.3, 116.7 s |

Ollama on this CPU runs one generation at a time and queues the rest. The n-th learner waits about
n × 29 s, with no errors. The platform's answers are therefore usable for one learner at a time on
this hardware. A GPU, or `OLLAMA_NUM_PARALLEL` on a machine with the memory and cores for it, is
the lever for more; the queueing is visible live on Admin → Monitoring (§15).

## 3. How quality is kept

- **Every section is checked the same way:**
  - a branch per section, with checkpoint commits;
  - the full suite gated on pytest's own exit code;
  - a clean `git archive` export tested before merging;
  - a live browser walkthrough of the real multi-process platform, at desktop and phone width,
    with console errors collected.
- **Problems the live runs and load test found** (beyond what the in-process suite catches), all
  fixed and recorded in each section's document:
  - the dashboard's charts drew full-height bars (§11);
  - an invalid input pattern on the Organisations page (§12);
  - the study guide's duplicated locators (§13);
  - the benchmark measuring cached prompts (§14);
  - CPU read per thread, and empty citations (§15);
  - database lock starvation and spoofable client IPs (§16).
