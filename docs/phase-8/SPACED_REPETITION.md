# Brief §8 — Spaced-repetition engine (SM-2)

```
Card → Review → User rating → Ease factor → Interval → Next review date
```

Flashcards (§5, at five cognitive levels) are scheduled with SM-2. This section adds what the brief
asks to be stored and shown: review counts, successes and failures, the ease factor, the current
interval, the next review date, retention statistics, and a **Today's Review** dashboard.

| Brief item | Where |
|---|---|
| SM-2 scheduling | `companion/learning.sm2` (since Phase 1) |
| Number of reviews, successful, failed | `card_reviews.reviews / successes / failures` (new columns, migrated in place) |
| Ease factor, current interval, next review date | `card_reviews.ease / interval_days / due_at` |
| Retention statistics | `review_log`, a new table with one row per review; [`companion/srs.py`](../../companion/srs.py) |
| Dashboard (*Due 24 · New 8 · Learning 13 · Mastered 42 · Retention 87%*) | `GET /api/reviews/today`, the **Review** page; per lesson, `GET /api/lessons/{id}/cards/stats` on the Flashcards tab |

## 1. Scheduling

Ratings map to SM-2 grades: *again* 0, *hard* 3, *good* 4, *easy* 5. A grade of 3 or more counts as
remembered. After each review:

- **ease factor:** `EF' = max(1.3, EF + 0.1 − (5 − q)(0.08 + 0.02(5 − q)))`;
- **interval:** 1 day after the first successful review, 6 days after the second, then the
  previous interval × EF;
- **forgotten** (grade < 3): repetitions restart, and the card comes back in **10 minutes**.
  Classic SM-2 waits a day here; relearning in the same session is the common refinement (Anki's
  learning steps);
- *hard* shortens the new interval to 0.8× and *easy* lengthens it to 1.3×.

## 2. Card states

These use Anki's convention, by the card's current interval:

| State | Meaning |
|---|---|
| new | never reviewed |
| learning | reviewed, interval under 1 day (first steps, or just forgotten) |
| young | interval of 1–20 days |
| mastered | interval of 21 days or more ("mature") |

## 3. Retention, measured honestly

Every review is logged: grade, ease and interval before and after, when the card was due, and when it
was reviewed. Two rates come from the log, over the last 30 days:

- **Retention**: of the *scheduled* reviews (cards already past their learning steps, interval
  before the review ≥ 1 day), the share remembered. This is what spaced repetition is meant to keep
  high, and the figure the brief's dashboard shows.
- **Success rate**: the share of all reviews remembered, first-time learning included. It is
  always lower early on.

Keeping the two apart matters for the evaluation. A learner who has only seen cards for the first
time has a success rate but no retention yet, and the dashboard shows "–" rather than a misleading
number.

## 4. Today's Review

The **Review** page (new in the navigation) covers every lesson the learner can study, their own and
shared ones:

- **Due · New · Learning · Young · Mastered · Retention** tiles;
- reviews in the last 30 days and the overall success rate;
- a **7-day forecast** of due cards;
- one queue of due cards across all lessons (overdue first, then new), each with its lesson,
  cognitive level and state. It flips and grades just like the deck, and *again* sends a card to
  the back of the queue for this session.

The Flashcards tab of each lesson shows the same tiles for that lesson's deck.

## 5. Verification

[`tests/test_srs.py`](../../tests/test_srs.py) (7 tests):

- card states at each boundary;
- the SM-2 schedule (1 → 6 → 6 × EF; *easy* raises the ease; *again* restarts);
- dashboard arithmetic on a hand-made deck (states, due, retention over scheduled reviews only, the
  30-day window, the forecast);
- the empty case;
- reviews counted and logged through the API (*again* then *good*: 2 reviews, 1 success, 1 failure,
  the log's before/after intervals);
- Today's Review across two lessons, before and after a review;
- the database migration from §5.
