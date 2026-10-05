# Brief §15 — Enterprise observability

```
REQ-20261005-3f9a1c0b2e
API → Processing service → Queue → Worker → Embedding service → Vector DB → Ollama → Response
```

Phase 2 had already built most of the foundation:
- JSON-lines logs from every process, carrying request ID and user;
- Prometheus `/metrics` on every service (requests, latency, jobs, model time, queue depth,
  WebSockets, rate limits);
- `/health` and `/ready`;
- an admin log view.

§15 closes the gaps the brief names.

## 1. The correlation ID follows the work

**Before:** the request ID stopped at the job queue. The worker gave each job an ID of its own
(`job-17`), so an upload couldn't be followed into transcription, embedding and the language model.

**Now:**

- **Readable IDs.** Request IDs look like `REQ-20261005-3f9a1c0b2e`: the day, then a random part.
  A caller's `X-Request-ID` is kept, and every response returns it.
- **Through the queue.** The queue stores the ID of the request that queued a job (`jobs.request_id`,
  a migration for existing queues). The worker runs the job under that ID. Jobs queued by jobs
  inherit it, so one upload's ingest → index → generate all carry the upload's ID.
- **Across services.** Every call between services already forwarded `X-Request-ID`. The worker's
  calls to the RAG service, and from there to the embedding model and the vector database, carry it
  too.

## 2. Log fields

Every line has the brief's fields:

| Field | Where it comes from |
|---|---|
| Timestamp | `ts` |
| User ID | `user_id` (the signed-in user, from the token) |
| Request ID | `request_id` |
| Service | `service` (`gateway`, `users`, `learning`, `chat`, `rag`, `worker`) |
| Operation | `operation`: `GET /api/lessons/{lesson_id}` for HTTP; `job.start`/`job.finish`, `model.chat`, `model.embed`, `model.transcribe`, `vector.upsert`, `rag.search` for the rest |
| Status | `status`: `ok` or `error` for operations; for HTTP lines the code, with `outcome` ok/error |
| Latency | `latency_ms` |
| Error | `error`: the exception or failure, when there was one |

Operations are logged with `logs.event()` or `logs.span()`, which times a block and logs any
exception before re-raising it. Model calls add:
- the model;
- prompt and output tokens;
- time to first token;
- tokens per second.

Failures are logged as warnings, so the Monitoring page and the level filter find them.

## 3. What is monitored

| Brief item | Prometheus (`/metrics`, per process) | Admin → Monitoring (last hour, all processes) |
|---|---|---|
| API requests | `companion_http_requests_total`, `companion_http_request_seconds` | count, 5xx, 4xx, p50/p95 latency |
| AI processing jobs | `companion_jobs_total{type,outcome}`, `companion_job_seconds` | finished by type, p50 |
| Failed jobs | `companion_jobs_total{outcome="dead"\|"retrying"}` | failed, dead in queue |
| RAG queries | `companion_rag_queries_total{mode}` | count, p50 |
| LLM latency | `companion_model_request_seconds`, **`companion_model_time_to_first_token_seconds`**, **`companion_model_tokens_total`**, **`companion_model_errors_total`** | p50/p95, tokens/s, first token, failures |
| Queue length | `companion_queue_jobs{status}` | waiting · running |
| CPU | **`companion_cpu_percent`** | CPU % |
| RAM | **`companion_ram_used_bytes`**, **`companion_process_rss_bytes`**, **`companion_ollama_rss_bytes`** | used / total, Ollama (with its model runners), this service |
| GPU | **`companion_gpu_util_percent`**, **`companion_gpu_vram_used_bytes`** (nvidia-smi) | utilisation, VRAM |
| Storage | **`companion_disk_free_bytes`**, **`companion_uploads_bytes`** | free / total, uploads, logs |
| Database | **`companion_database_bytes{database}`** | size of each service database |
| Vector DB | **`companion_vector_db_bytes`**, **`companion_vector_db_seconds{operation}`** | passages, indexing and searches, size |

New metrics are in bold. CPU, RAM, GPU and storage come from
[`platform_core/sysmetrics.py`](../../platform_core/sysmetrics.py), read when Prometheus scrapes
(psutil; nvidia-smi cached for 10 s).

**Why Monitoring reads the logs.** Each process has its own Prometheus registry, so no single
`/metrics` sees the whole platform. Prometheus in `docker-compose.yml` scrapes all of them.

**Bug fixed along the way.** The RAG query counter from §6 was registered on prometheus_client's
default registry, not the platform's, so `/metrics` never exported it. It does now.

## 4. Trace view

*Admin → Trace* lists the latest requests. Choosing one, or a "trace →" link on any log line or
warning, shows its **waterfall**:

- every log line of that ID, from every service, in time order;
- each operation drawn as a bar of its latency, coloured by service;
- the details: job types, model, tokens, tokens/s, vector-search hits.

Endpoints:
- `GET /api/admin/trace/{request_id}`;
- `GET /api/admin/requests`;
- `GET /api/admin/monitoring`.

All are for administrators only.

## 5. Tests and live check

[`tests/test_observability.py`](../../tests/test_observability.py), 5 tests:

- **ID format.** The format, and that a given ID is kept.
- **Log fields.** `event()` and `span()` write the brief's fields, an error is logged as a warning
  with its message, and the JSON line carries them all.
- **Through the queue.** An upload's request ID is stored on its job, and ingest, index and generate
  all appear under it in the trace, from the gateway through learning to the worker.
- **Model calls.** A model call logs model, tokens, time to first token and tokens/s, and counts
  tokens; a failed call is logged as an error.
- **Monitoring.** The system snapshot, the new Prometheus series, and the Monitoring summary;
  administrators only.

Live run on the multi-process platform with the local models (ports 8200–8205):

1. **The upload.** A short text lesson was uploaded as `REQ-20261005-f9c88b6207`. Its trace (22
   lines, five services) is the brief's chain:

   ```
   +0.00 s   learning POST /api/lessons/upload            531 ms
   +0.00 s   gateway  POST /api/{path}                    539 ms
   +2.47 s   worker   job.start lesson.ingest
   +3.59 s   worker   job.finish lesson.ingest             1.1 s
   +3.70 s   worker   job.start lesson.index
   +5.91 s   rag      model.embed qwen3-embedding:0.6b     945 ms
   +7.07 s   rag      vector.upsert                        176 ms
   +7.49 s   worker   job.finish lesson.index              3.8 s
   +7.59 s   worker   job.start lesson.generate
   +163.8 s  worker   model.chat gemma3:4b  484 → 874 tokens, first token 11.1 s, 6.06 tok/s   155.5 s
   +366.8 s  worker   model.chat gemma3:4b  395 → 1,178 tokens                                 202.7 s
   +817.7 s  worker   model.chat gemma3:4b  586 → 2,502 tokens                                 450.7 s
   +962.5 s  worker   model.chat gemma3:4b  337 → 843 tokens                                   144.5 s
   +963.2 s  worker   job.finish lesson.generate           955.6 s
   ```

   The waterfall makes the cost plain: 99% of the 16 minutes is the study kit's four model calls
   (outline, concepts, quiz, cards), all spent generating at about 6 tokens/s.
2. **A chat question.** It traced through learning (material) → rag (embed 346 ms, hybrid search
   616 ms) → chat (`model.chat` 8.6 s: 249 prompt tokens, 28 output, first token 4.4 s,
   6.7 tok/s) → gateway: 10.7 s in all.
3. **Monitoring** showed:
   - 315 API requests (0 errors, p50 20 ms);
   - 3 jobs and 0 failed;
   - RAG queries, embeddings and the vector database;
   - LLM p50 155 s (the kit's long calls) at 6.1 tok/s;
   - CPU 19%, RAM 31.1 of 47.9 GB, with Ollama 11.6 GB;
   - the GT 710's VRAM;
   - storage and database sizes.
4. **Prometheus.** `/metrics` on learning exported the CPU, database, token and vector-database
   series. The RAG service's `companion_rag_queries_total{mode="hybrid"}` was counted.
5. **No errors.** There were no console errors, and no horizontal overflow at 390 px on Monitoring
   or Trace.

The live run caught four problems, all fixed and re-checked:

- **CPU always read 0%.** `psutil.cpu_percent(None)` keeps its baseline per thread, and every
  request runs on a pooled thread. CPU use is now computed from CPU-time deltas with one shared
  baseline.
- **Database sizes showed "0 MB".** They were rounded to whole megabytes; small sizes now show one
  decimal. The uploads folder was also misnamed (`objects`, not `uploads`).
- **Empty citations in plain-text lessons.** A chat answer for a plain-text lesson ended
  "…light **[]**.": text has no timestamps or pages, so a citation resolved to an empty locator.
  The marker is now dropped and the source stays in the answer's list. This was a §6 bug, now with
  a test.
- **IDs cut short in the console.** The console showed the first 8 characters of each request ID,
  which with the new format is just "REQ-2026". It shows the whole ID now.
