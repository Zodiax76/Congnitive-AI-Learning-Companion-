# Cognitive Companion fine-tuning dataset

Built by `tools/finetune/build_companion_dataset.py` (seed 7) from two hand-checked files in this folder. The same
seed always gives the same files, and `tests/test_finetune.py` rebuilds them to check they're still current.

| File | What it is |
|---|---|
| `sources.jsonl` | 174 passages from 30 Wikipedia articles, at fixed revisions (`SOURCES.md`, CC BY-SA 4.0). |
| `qa_authored.jsonl` | 209 questions written against those passages. Each has a cited answer, a model answer for marking, and 141 student answers with marks between them. |
| `companion_train.jsonl` | 1,237 conversations to learn from. |
| `companion_valid.jsonl` | 51, used to watch for over-training. |
| `companion_test.jsonl` | 124, scored before and after training. |

## What each conversation is

Each line is `{"task": "chat" | "grade", "messages": [...]}`. The messages are exactly what the app sends its model.
They are not copies: the builder calls the app's own `companion.ai.answer_question` and `grade_answer` and
intercepts `ai._complete`, the one function every model call goes through. If the chat prompt or the grading
prompt changes, rebuilding picks the change up.

| | Train | Valid | Test |
|---|---|---|---|
| Answers, material covers it | 966 | 28 | 68 |
| Declines, material doesn't cover it | 161 | 14 | 34 |
| Marking a student's answer | 110 | 9 | 22 |
| *of the answers: with an earlier question in the chat* | 193 | 3 | 13 |
| Distinct questions | 161 | 14 | 34 |

## What the examples teach

- **Answer from the numbered sources and cite them.** Each prompt carries 3–6 sources, as the app's retrieval
  gives (`RAG_K` = 6). The right passages are mixed with distractors at random positions:
  - other passages from the same article, which look relevant but aren't;
  - passages from other articles.

  Only 14% of answers cite `[S1]` alone, so the model can't learn that the answer is always the first source. Every
  target is checked with the app's own `rag.resolve`. The build stops if a target cites a source that isn't there,
  or misses a passage it was written from.
- **Say plainly when the material doesn't cover the question.** Each question appears once with its passages
  removed. The target then declines and names what the sources *are* about. Every decline is checked against
  the app's decline detector (`rag._DECLINED`). An early wording, "isn't covered", failed that check, so the check
  is now part of the build.
- **Follow a conversation.** One answer in five carries an earlier question and answer on the same subject, as the
  chat service sends history. Earlier answers appear as the app stores them, with `[S1]` already turned into
  `[p. 2]`. The notebook trains only on the final answer, so the model never learns to write `[p. 2]` itself.
- **Mark a short answer.** The target is the JSON the app's schema asks for: score, strengths, gaps, feedback,
  model answer. The fields are in the schema's order, which is the order Ollama's constrained decoding produces.

## Why the test score is fair

- **Unseen subjects.** Water cycle, Binary search and Inflation are held out for testing, and Mitosis for
  validation. Their passages never appear in training: not as the answer, and not as a distractor. An early build
  put a Mitosis passage into a training prompt as a distractor; `allowed()` in the builder now prevents that,
  and the tests check it.
- **No shared questions.** No question appears in more than one split. Of the 34 test questions, 22 are on the
  held-out subjects; the other 12 are on trained subjects, picked by a hash of their id. They test new questions
  on familiar material.
- **Scored like the app.** `tools/finetune/score_companion.py` scores replies with copies of the app's own
  citation and decline patterns, which the tests keep identical to `companion.rag`. Every target scores 100% on
  its own measures, and replies with missing, invented or misplaced citations score low.

## Limits

- **Small.** 209 questions over 30 articles: enough to teach the format, the citing and the declining, not to
  teach new subject knowledge. That isn't the aim, because the answers come from the sources.
- **The marks cluster at the ends.** Of the 141 marked answers, 83 score 80 or more and 42 under 40. Only 16 fall
  in between. The model will see few borderline answers, so its marks near the 60-mark pass line are the least
  reliable. Read the "pass/fail agrees" figure with that in mind.
- **Written by Claude.** Claude wrote the questions, answers and marks against the passages.
  `tools/finetune/validate_qa.py` checked that:
  - every passage exists;
  - every citation is listed and every listed passage is cited;
  - every number in an answer appears in a passage it cites;
  - every mark is complete and within 0–100.

  A teacher's marks would be a better reference for the marking task.
- **English Wikipedia prose.** Lecture transcripts are messier (spoken, with timestamps rather than pages). The
  app's own evaluation on real lessons remains the final test.
