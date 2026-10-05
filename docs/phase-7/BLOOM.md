# Brief §7 — Bloom's taxonomy & adaptive learning

The brief asks that generated questions be classified by Bloom's (revised) taxonomy, from Remember
to Create, so the platform supports *progressive* cognitive learning rather than only producing
summaries. Three parts:

| Part | Where |
|---|---|
| Classifying questions into the six levels | [`companion/bloom.py`](../../companion/bloom.py) |
| Generating questions at all six levels | `ai.QUIZ_PROMPT`; `practice._higher_order` (offline); a top-up per level |
| Adaptive practice: climbing the levels per concept | [`companion/adaptive.py`](../../companion/adaptive.py); `GET /api/lessons/{id}/adaptive`; the Adaptive tab |

## 1. Classification

Each level has its characteristic task verbs and question frames, after the revised taxonomy's verb
tables (Anderson & Krathwohl, 2001), trimmed to verbs that are unambiguous in quiz questions:

| Level | Cues (examples) |
|---|---|
| Remember | define, list, name, *what is X?*, *which term*, true or false, fill in the blank |
| Understand | explain, describe, summarise, *in your own words*, *why does*, *best describes*, give an example |
| Apply | apply, calculate, solve, configure, *what would happen if*, *in this situation*, *given…* |
| Analyze | compare, contrast, distinguish, *difference between*, *how are X and Y related*, *why is … failing* |
| Evaluate | judge, justify, assess, critique, recommend, *which would be the better choice*, *compare X and Y **for** this design* |
| Create | *design…*, *propose…*, *how would you design…*, *devise*, *formulate* (as the task, not the noun "design") |

A question is given the **highest level it clearly asks for**. Two distinctions matter:
- "Compare TCP and UDP" is *analysis*, but comparing them *for a purpose* ("…for this network
  design") is a judgement, so *evaluate*;
- "design" counts as *create* only when it is the task ("Design a…"), not when it is a noun ("for
  this network design").

The brief's own six examples (OSPF, from *"What is OSPF?"* to *"Design a routing architecture…"*)
are all classified at the level the brief gives them; they are a test.

**Uses.**
- The model labels its own questions. When the wording contradicts its label by more than one
  level, the wording wins and the correction is counted (`repairs.bloom_relabelled`), which also
  measures how often the model mislabels.
- The offline engine's questions are labelled by construction.

## 2. Questions at every level

The quiz prompt asks for 14 questions that together cover **all six levels**. *Evaluate* (judge or
choose between approaches, with reasons) and *create* (design or propose something new) are written
answers, marked against a model answer like any short answer (§5). If the model leaves a level out,
it is topped up from the offline engine (`topped_up: "Bloom levels: …"`).

The offline engine writes its higher-order questions from the material itself:
- **evaluate:** the concept whose trade-off the material states most sharply, e.g. *"Judge, using the
  material: what goes wrong at either extreme of learning rate, and how would you choose it well?"*,
  with *"If the learning rate is too large… too small…"* as the model answer;
- **create:** a short plan combining two concepts the material discusses together, avoiding terms
  so general that they appear everywhere.

## 3. Adaptive practice

Each concept climbs **remember → understand → apply → analyze → evaluate → create**.

- A level is **mastered** after two correct answers in a row at it, on any of that concept's
  questions at that level.
- A concept's **current level** is its lowest level, among those it has questions for, that isn't
  mastered yet.
- **Next question:**
  1. the concept most in need: least of its ladder mastered, weighted by importance, and not the
     concept just practised when another is open;
  2. at that concept's current level;
  3. a question never tried, else one answered wrongly, else the one tried longest ago, never the
     one just answered.

Each choice comes with its reason, e.g. *"You've mastered recalling overfitting; now apply it."*
The **Adaptive** tab shows the next question, the reason, and the learner's **Bloom ladder**: every
concept × six levels, marked mastered ●, in progress ◐, not tried ○ or without questions, with the
current level outlined. `GET /api/lessons/{id}/bloom` gives accuracy per level. The Progress page's
cognitive profile now covers all six levels.

## 4. Verification

[`tests/test_bloom.py`](../../tests/test_bloom.py) (21 tests):
- the classifier on the brief's six examples and the boundary cases;
- label reconciliation;
- ladder states;
- starting at the bottom and climbing, with importance and no repetition;
- wrong answers coming back, and mastery ending the session;
- the offline quiz reaching every level, with the evaluate question on the stated trade-off;
- model labels corrected from the wording;
- model kits topped up to all six levels;
- an API run where a learner who always answers correctly climbs at least three levels and the
  per-level profile counts each answered question once.

Live in Chromium: the Adaptive tab chose *model* at *remember* first, rotated concepts, explained each
choice, and the ladder updated after each answer. No console errors, and no horizontal scrolling at
390 px.

## 5. Limitations

- The classifier is rule-based. It is transparent, and it is exact on the brief's examples, but
  wording outside its verb tables falls back to *remember* (low confidence). Agreement with
  human-labelled questions would be part of the §14 evaluation.
- Grading *evaluate* and *create* answers offline is word coverage against the model answer. It
  rewards covering the material's points, not originality. With the local model running, it's a
  rubric score.
