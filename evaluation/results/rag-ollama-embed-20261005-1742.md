# RAG evaluation — ollama (gemma3:4b)

2026-10-05 13:33:40 · embedding model: qwen3-embedding:0.6b · k = 6 · support measured by embedding cosine >= 0.75

## ml_intro — Introduction to Machine Learning: How Machines Learn From Data

8 passages (topic segmentation), 23 questions with evidence, 3 out of scope.

### Retrieval (independent of generation)

| Mode | P@1 | P@3 | P@k | R@1 | R@3 | R@k | MRR | Context precision | Context relevance | Paraphrase recall |
|---|---|---|---|---|---|---|---|---|---|---|
| bm25 | 0.8261 | 0.5145 | 0.4797 | 0.8261 | 0.9565 | 1.0 | 0.8949 | 0.8949 | 0.5119 | 1.0 |
| dense | 0.9565 | 0.3478 | 0.1884 | 0.9565 | 1.0 | 1.0 | 0.9783 | 0.9543 | 0.4591 | 1.0 |
| hybrid | 0.9565 | 0.3623 | 0.1884 | 0.9565 | 1.0 | 1.0 | 0.9783 | 0.9746 | 0.4574 | 1.0 |

### Answers (full pipeline, hybrid retrieval)

| Metric | Value |
|---|---|
| faithfulness | 0.9638 |
| hallucination rate | 0.087 |
| correctness | 0.7326 |
| key term recall | 0.8696 |
| citation precision | 0.7826 |
| citation support | 0.7246 |
| false abstention rate | 0.0 |
| abstention accuracy | 1.0 |
| judge supported | 0.9674 |
| mean seconds | 41.0019 |
| mean retrieval seconds | 0.4939 |
| mean generation seconds | 38.1177 |
| general answer cited rate | 0.3333 |
| unsupported sentence rate | 0.087 |
| context recall | 0.9565 |

### Hallucination classes (brief §14)

| Class | Answers |
|---|---|
| Supported | 21 |
| Partially Supported | 2 |
| Unsupported | 0 |
| Hallucinated | 0 |
| Declined | 0 |

## transport_notes — Computer Networks: Transport Layer

6 passages (heading segmentation), 9 questions with evidence, 2 out of scope.

### Retrieval (independent of generation)

| Mode | P@1 | P@3 | P@k | R@1 | R@3 | R@k | MRR | Context precision | Context relevance | Paraphrase recall |
|---|---|---|---|---|---|---|---|---|---|---|
| bm25 | 0.8889 | 0.6481 | 0.6481 | 0.8333 | 0.9444 | 1.0 | 0.9259 | 0.8858 | 0.581 | 1.0 |
| dense | 1.0 | 0.6667 | 0.3704 | 0.9444 | 1.0 | 1.0 | 1.0 | 0.9042 | 0.5124 | 1.0 |
| hybrid | 1.0 | 0.5926 | 0.3704 | 0.9444 | 1.0 | 1.0 | 1.0 | 0.8671 | 0.5124 | 1.0 |

### Answers (full pipeline, hybrid retrieval)

| Metric | Value |
|---|---|
| faithfulness | 0.7315 |
| hallucination rate | 0.4444 |
| correctness | 0.6903 |
| key term recall | 1.0 |
| citation precision | 0.8333 |
| citation support | 0.6667 |
| false abstention rate | 0.0 |
| abstention accuracy | 1.0 |
| judge supported | 1.0 |
| mean seconds | 24.4673 |
| mean retrieval seconds | 0.3685 |
| mean generation seconds | 22.4732 |
| general answer cited rate | 0.0 |
| unsupported sentence rate | 0.4444 |
| context recall | 0.6667 |

### Hallucination classes (brief §14)

| Class | Answers |
|---|---|
| Supported | 5 |
| Partially Supported | 3 |
| Unsupported | 1 |
| Hallucinated | 0 |
| Declined | 0 |
