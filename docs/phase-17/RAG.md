# Phase 17 · Advanced RAG: re-ranking, query transformation, per-answer metrics

The revamp brief asks for retrieval that is "enhanced" rather than replaced: the hybrid search (dense embeddings +
BM25) stays, and gains query transformation, re-ranking and retrieval metrics, with every answer still grounded in
cited chunks. Each stage is a hook in the `lesson_chat` pipeline ([HOOKS.md](HOOKS.md)), so each can be measured
and switched on its own.

```mermaid
flowchart LR
    Q[question] --> T[transform_query<br/>follow-up + previous question]
    T --> W[rewrite_query<br/>model, opt-in]
    W --> R[retrieve_passages<br/>hybrid, 20 candidates]
    R --> X[rerank_passages<br/>cross-encoder, keep 6]
    X --> C[build_context<br/>S1…S6, covered?]
    C --> G[model]
    G --> P[resolve and verify citations,<br/>check specifics, rag_metrics]
```

## Query transformation

| Hook | What it does | Default |
|---|---|---|
| `transform_query` | A short follow-up ("why does that happen?") carries the previous question into retrieval; with `COMPANION_GRAPH_RETRIEVAL=1`, the keyword side adds the question's concepts' graph neighbours | on (graph part off: it lowered P@1 in §9) |
| `rewrite_query` | The local model rewrites a follow-up into a standalone query (`REWRITE_PROMPT`) | off (`COMPANION_QUERY_REWRITE=1`): about a minute per follow-up on this CPU |

## Re-ranking: [platform_core/models/rerank.py](../../platform_core/models/rerank.py)

Retrieval scores the question and each passage separately, which is fast but coarse. A **cross-encoder** reads the
question and one passage together and judges their relevance more closely, so it re-orders the top candidates:
`retrieval.rerank()` takes 20 (`retrieval.CANDIDATES`) and keeps the best 6. The same function is used by the chat
hook and by the evaluation, so the numbers describe the code that answers students.

- **Model:** `ms-marco-MiniLM-L-6-v2`, with 22M parameters (base `cross-encoder/ms-marco-MiniLM-L-6-v2`, Apache-2.0, trained on MS MARCO).
  - It runs on ONNX Runtime with the `tokenizers` library, both already installed for OCR and Whisper, so no PyTorch is needed.
  - The 91 MB model file is downloaded once into `models/` (`rerank.download()`) and checked against its published SHA-256.
- **Fallback:** without the model files, `LexicalReranker` (BM25 over the candidates alone) is used. If the model fails at run time, retrieval's order stands and the trace says why.
- **Coverage:** whether the material covers a question is judged on all 20 candidates, so a re-ranker dropping the closest passage can't turn a covered question into "not covered".
- **Switch:** `COMPANION_RERANKER` = `cross-encoder` (default), `lexical` or `off`. Tests run with it off unless they choose their own.

## Per-answer metrics (`rag_metrics`)

Every chat answer returns, and stores with the message, `metrics`:
- **candidates and passages kept**;
- **the best and mean cosine** of the kept passages;
- **re-ranking:** whether it ran, and how many passages it promoted from beyond the top 6;
- **claims and citation coverage:** the share of the answer's statements carrying a locator;
- **sources cited**, and the share of passages used;
- **invalid citations removed**, and **unsupported specifics flagged**.

The trace panel in the chat tab shows the summary.

## Measured: [evaluation/results](../../evaluation/results)

`tools/evaluate_rag.py` now measures re-ranked modes beside the existing ones: `+ce` for the cross-encoder and `+lex`
for the lexical re-ranker, each taking the top 20 down to 6. First run: keyword retrieval (`--engine offline
--no-embed`, file `rag-offline-bm25-20261013-2154`), on 23 questions about the ML lecture and 9 about the transport-layer
notes.

| Dataset | Mode | P@1 | P@3 | R@3 | MRR | ms per question |
|---|---|---|---|---|---|---|
| ml_intro | bm25 | 0.870 | 0.507 | 0.957 | 0.924 | 4 |
| ml_intro | bm25+ce | 0.870 | 0.522 | **1.000** | 0.935 | 1,188 |
| ml_intro | bm25+lex | **0.913** | 0.507 | 0.957 | **0.946** | 8 |
| transport_notes | bm25 | 0.889 | 0.648 | 0.944 | 0.926 | 35 |
| transport_notes | bm25+ce | 0.889 | 0.648 | **1.000** | 0.926 | 8,776 |
| transport_notes | bm25+lex | 0.889 | 0.648 | **1.000** | 0.926 | 12 |

**Reading it honestly:**
- **Neither re-ranker made any measure worse.** The cross-encoder brought every evidence passage into the top 3 on both datasets.
- **The lexical re-ranker** improved the first result on the lecture.
- **The gains are small**, and both datasets are close to the ceiling already: every mode finds all the evidence within six. A harder, larger question set would separate them better.
- **Speed:** the cross-encoder costs about 1 second per question on the lecture and 9 on the PDF notes. The notes have longer passages, and this was measured while another evaluation was using the CPU. That's small next to a local model's answer (about 75 seconds), so it's the default.
- **Hybrid modes** (`hybrid+ce`, `hybrid+lex`) need the embedding model, and will be added to this table from the next run with the local AI running.
