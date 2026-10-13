# Phase 17 · Streaming answers, and stopping them

The revamp brief asks for "full real-time SSE streaming with support for request cancellation (aborting
generation)". A chat answer now appears as the model writes it, and **Stop** really stops the model rather than just
hiding its output.

## The flow

```mermaid
sequenceDiagram
    participant B as Browser (streamApi)
    participant G as Gateway
    participant C as Chat service
    participant W as Worker thread
    participant O as Ollama
    B->>G: POST /api/lessons/ID/chat/stream
    G->>C: proxied, streamed back chunk by chunk
    C->>W: answer_question(stream=True, cancel)
    W-->>C: status, sources (from the hooks)
    W->>O: /api/chat stream=true
    O-->>W: tokens
    W-->>B: event token, piece by piece
    Note over B: Stop pressed: AbortController.abort()
    B--xG: connection closed
    C->>C: event_stream sees is_disconnected(), sets cancel
    W->>O: chat_stream sees should_stop(), closes its connection
    Note over O: Ollama stops generating
    W-->>C: GenerationCancelled, nothing stored
```

## The parts

| Part | What it does |
|---|---|
| `OllamaLLM.chat_stream()` ([ollama.py](../../platform_core/models/ollama.py)) | Ollama's streaming `/api/chat`: yields each piece; checks `should_stop()` between pieces and, when it turns true, leaves the `httpx.stream` block, closing the connection, which is how Ollama is told to stop. `LanguageModel.chat_stream()` gives models that can't stream a one-piece default |
| `ai._generate_stream()`, `_complete(on_token=, should_stop=)` | Streams through the same generation hook pipeline as every other call; raises `GenerationCancelled` when stopped |
| `GenerationCancelled` | A stopped answer. `_with_fallback()` re-raises it, so a stop is never mistaken for a model failure and answered by the offline engine |
| `answer_question(stream=True, cancel=event)` | The `lesson_chat` pipeline as before; the model stage emits `token` events. The post hooks run on the whole answer once it is complete |
| `POST /api/lessons/{id}/chat/stream` → `stream_chat()` ([chat/app.py](../../services/chat/app.py)) | Checks access first (errors stay ordinary HTTP errors), runs the turn in a worker thread, and returns `text/event-stream` |
| `event_stream()` | The response body: forwards events, sends `: keep-alive` every 5 s while the model is quiet, and checks `request.is_disconnected()` every 50 ms; a closed connection sets the cancel event. The explicit check matters: the server doesn't promise to close a streaming generator promptly on its own |
| Gateway | Already streamed responses chunk by chunk (`aiter_raw`); only the route `^/api/lessons/\d+/chat(/stream)?$` was added. Its 10-minute read timeout is per chunk, so keep-alives hold a slow answer open |
| `streamApi()` ([app.js](../../static/app.js)) | `fetch` POST (EventSource can only GET) with an `AbortController`, reading the stream and parsing events; renews an expired session once, like `api()` |
| Chat tab | Shows "Finding the passages…" then "Writing the answer…", the words as they arrive (with a blinking cursor, still under reduced motion), and Send turns into Stop. The `final` event replaces the raw text with the checked answer: citations resolved, sources, intent, the hook trace and metrics. A stopped answer keeps its partial text on screen, marked "Stopped. This answer wasn't saved." |

## Events

| Event | Data |
|---|---|
| `status` | `{"stage": "retrieving"}`, then `{"stage": "generating"}` |
| `sources` | the numbered passages given to the model |
| `token` | `{"text": piece}`; raw, with `[S1]`-style citations |
| `citations` | the sources the answer cites, once checked |
| `final` | the whole response, exactly as `POST /api/lessons/{id}/chat` returns it; the turn is stored |
| `cancelled` | `{"detail"}`: stopped; nothing is stored |
| `error` | `{"detail"}` |

The non-streaming `POST /api/lessons/{id}/chat` stays, for scripts, the evaluation and group chat. Quiz answers
are JSON under a schema, so they arrive in one piece.

## Measured live (2026-10-14, gemma3:4b on this PC, the CPU shared with another job)

| Step | Result |
|---|---|
| "What is a loss function?" | first words after 105 s (passages, prompt reading, a shared CPU); complete at 120 s; the raw `[S1]` became `1:54` in the final answer |
| "Explain gradient descent step by step in detail", Stop after 3 s of text | the partial text stayed, marked "Stopped. This answer wasn't saved."; the server logged `model.chat cancelled` and `chat.cancelled`; nothing was stored |
| A new question right after Stop | its first token came 50 s later, so Ollama wasn't still generating the stopped answer (it serves one request at a time) |
| A script that dropped its connection after the first token | cancelled the same way: the disconnect check doesn't depend on the browser |

The live run found one bug: pressing Stop showed the browser's "Please fill out this field". The abort settled before
the click's default action, by which time the button was a submit button again, so the click submitted the empty
form. The Stop handler now calls `preventDefault()`; checked again in the browser.

## Tests: [tests/test_streaming.py](../../tests/test_streaming.py)

- Tokens arrive in order, after the sources, and the final answer is still checked by the post hooks.
- Stopping after the third piece raises `GenerationCancelled`, the model is asked for nothing more, and there's no offline fallback.
- `OllamaLLM.chat_stream()` closes its connection when told to stop (the `httpx.stream` block is left).
- The endpoint sends `status`, `sources`, `token` and finally `final`, and the turn is stored.
- The whole cancellation chain: a browser that disconnects after the first token stops a 200-piece answer within a few pieces, through the real `event_stream`.
- A quiet stream sends keep-alives.
