# Writing Socratic and chat-quiz content (Companion dataset v2)

Phase 17's Hook API routes a chat message to one of three model calls. Dataset v1 trained the first (explain,
CHAT_PROMPT) and grading. Version 2 adds the other two:

- **socratic**: `SOCRATIC_PROMPT` in `companion/ai.py`. The student wants to work the answer out.
- **quiz**: `CHAT_QUIZ_PROMPT` + `CHAT_QUIZ_SCHEMA`. Three multiple-choice questions written from the retrieved
  passages, then checked by `practice.repair_questions` (the `repair_quiz_schema` hook).

Write against the passages in `sources.jsonl` (CC BY-SA Wikipedia, `SOURCES.md`). Cite a passage as `[P:<passage id>]`.
The builder turns that into the `[S1]` labels of each example's numbered sources. Check every file with
`python -m tools.finetune.validate_tutoring` (0 problems).

## Rules for both

- **Only what the passages say.** Every fact must be in a cited passage. No outside knowledge.
- **Held-out subjects.** Water cycle, Binary search and Inflation (test) and Mitosis (validation) are written too, like
  any other subject; the builder keeps them out of training.
- Plain English for a student, and varied wording.

## socratic_authored.jsonl: one Socratic turn per line

```json
{"id": "soc-q001", "question_id": "q001", "learner": "What does photosynthesis actually do?",
 "tutor": "This rests on what photosynthesis converts, from one form of energy into another [P:photosynthesis-1]. Think about what a plant takes in from the sun. Where does that energy end up so the plant can use it later?",
 "reveal": ["chemical energy", "glucose"]}
```

- `question_id` is a question in `qa_authored.jsonl`, and the turn is about that question, using its passages.
- `learner` is what the student writes. Use the question as written for about half the items. Otherwise write a
  natural variant: a stuck attempt ("I think it makes oxygen?"), a request for help ("Can you give me a hint
  about…"), or a partly-right answer.
- `tutor` follows SOCRATIC_PROMPT exactly:
  - **at most three sentences**;
  - one names the idea the question rests on and cites its passage `[P:id]`;
  - at most one small hint from the passage;
  - then **ONE guiding question**, which is the last sentence and ends with "?";
  - exactly one "?" in the whole reply;
  - never state the full answer or list the facts that make it up.

  If the learner's attempt is partly right, say which part is on track (honestly) in the first sentence.
- `reveal` lists the words that would give the answer away. None may appear in `tutor`.
- Write **one** item for every question in qa_authored.jsonl. The builder adds the "material doesn't cover it" variants
  itself.

## quiz_authored.jsonl: one chat-quiz request and its three questions per line

```json
{"id": "quiz-photosynthesis-1", "passages": ["photosynthesis-1", "photosynthesis-2"],
 "request": "Quiz me on how photosynthesis stores energy",
 "quiz": [
   {"concept": "photosynthesis", "qtype": "mcq", "bloom": "understand", "difficulty": "medium",
    "question": "…", "options": ["…", "…", "…", "…"], "answer": "B",
    "explanation": "Why B is right, from the passage [P:photosynthesis-1]"},
   {"...": "two more"}]}
```

- `passages`: 1–3 passages of **one** article. Every question is answerable from them.
- `request`: what the student typed to ask for the quiz, varied: "quiz me on…", "test me on…", "give me practice
  questions about…", "can you check if I understand…".
- Exactly **3** questions, qtype "mcq", using **at least two different** Bloom levels (remember, understand, apply,
  analyze, evaluate, create). `difficulty` is easy, medium, hard or expert.
- `options`: 4 distinct plain-text options, no "A)" labels. The wrong ones are plausible. Vary the correct letter.
- `answer`: the letter (A–D) of the correct option.
- `explanation`: one or two sentences on why that option is right, using the option's own key words, ending with the
  passage it comes from as `[P:id]`. `practice.repair_questions` compares the explanation with the options and
  "corrects" an answer it doesn't support, so the explanation must clearly match the keyed option.
- Write **4 sets per article** (120 in all), with different passages or angles. Don't repeat a question.
