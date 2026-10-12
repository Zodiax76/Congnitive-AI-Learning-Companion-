# Companion fine-tuning results

Each JSON file is one run of `tools/finetune/eval_companion.py` over `finetune/dataset/companion_test.jsonl`.
- **How it ran:** each example goes through the Companion's own Ollama (port 11435) and the app's own model client
  (`OllamaLLM`: temperature 0.2, seed 42). Marking uses the app's JSON schema.
- **How it's scored:** by `tools/finetune/score_companion.py`.
- **What's kept:** every reply, so a score can be checked example by example.

| Model | Date | Cited | Right sources | No wrong decline | Word overlap | Declined (not covered) | Marking: valid JSON | Marking: pass/fail agrees | Marking: mean error | Median time |
|---|---|---|---|---|---|---|---|---|---|---|
| gemma3:4b (stock, the "before") | 2026-10-12 | 89.7% | 79.4% | 100% | 0.409 | 85.3% | 100% | 90.9% | 15.0 marks | 40.6 s |
| companion-gemma3:4b-ft (fine-tuned) | not yet run | | | | | | | | | |

There were 124 examples:
- 68 answers where the material covers the question;
- 34 where it doesn't;
- 22 markings.

Every one is on material the fine-tuned model never trains on.

## What the stock model gets wrong

- **It writes page references itself** (7 of 68 answers). Examples:
  - "…except for small arrays **[p. 1]**";
  - "…505,000 km3 … each year **[p. 6]**".

  It copies the `p. 6` from the source headings, or the `[p. N]` from earlier answers in the chat, instead of citing
  `[S2]`. The app can't link `[p. N]` to a source, so the student gets an answer with no source to check.
- **It cites the wrong source** (7 more). One example: "According to **[S5]**, the highest annual inflation rate
  observed is 833,997%… in Venezuela". The fact is right, but it is in `[S2]`, so the link sends the student to the
  wrong passage.
- **It hedges instead of declining** (5 of 34). Examples:
  - "The material doesn't directly define stagflation. However, it does provide information relevant…";
  - "there isn't a direct discussion of criticisms of Bloom's Taxonomy… However, we can glean…".

  Each time, it goes on to cite unrelated passages (overfitting, cognitive load) as if they answered the question.
  "Doesn't directly define" also slips past the app's decline detector.
- **Marking is close, with a few big misses.** All 22 replies were valid JSON, and 20 of 22 agreed on pass or fail.
  The mean error was 15 marks: 11 within 10 marks, and two 40 marks off.

## What the run measured

The Companion's model ran on CPU (Ollama's CPU backend), on this PC (Intel i7-7700K, 48 GB of RAM). A median answer
took 42 s and a median marking 17 s. Ollama 0.34.3 adds a `▁` marker to each piece of text for this model (see the
notebook, step 6). The fine-tuned model's row is added by `tools/finetune/install_model.ps1`, which also reports
the marker for it.
