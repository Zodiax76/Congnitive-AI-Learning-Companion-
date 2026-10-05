# Brief §11 — Personal learning dashboard

The brief's dashboard is the **Dashboard** page (`#/dashboard`; the old `#/progress` link opens it
too). It is computed by `GET /api/dashboard` across every lesson the learner can open, their own
and those shared with them.

```
Lectures 1 · Study hours 0 · Quiz accuracy 33% · Flashcard retention – · Topics completed 0/2 · Reviews due 32
Recommended revision · Weak concepts · Recent lectures · Recent quizzes · Upcoming reviews · Learning progress
Analytics: learning time · consistency · quiz accuracy by week · question difficulty · cognitive level ·
           flashcard retention · revision frequency · topic completion   (+ concept mastery, AI learning report)
```

Code:

- [`companion/analytics.py`](../../companion/analytics.py): pure functions, each unit-tested;
- `dashboard_stats` in [`services/learning/app.py`](../../services/learning/app.py): reads the rows;
- `renderDashboard` in [`static/app.js`](../../static/app.js).

## What each number means

| Number | Definition |
|---|---|
| **Lectures** | ready lessons the learner can open |
| **Study hours** | time a lesson or Today's Review was open, visible and in use (see below) |
| **Quiz accuracy** | share of all answers that were right |
| **Flashcard retention** | remembered share of *scheduled* reviews in the last 30 days (§8; first-time learning steps excluded) |
| **Topics completed** | chapters whose key concepts are all at ≥ 80% mastery; chapters without concepts don't count |
| **Reviews due** | due cards, new ones included (the same number as Today's Review) |
| **Weak concepts** | mastery under 60%, weakest first, with the weakest component (quiz / explanation / flashcards) and when it was last practised |
| **Question difficulty**, **cognitive level** | accuracy of the *latest* answer to each question, per difficulty and per Bloom level, so a corrected mistake counts as learnt |
| **Revision frequency** | flashcard reviews in 30 days, days with reviews, reviews per review day, reviews per card |
| **Learning consistency** | days with any study in the last 30, current streak, longest streak, active share |

**Recommended revision** is ordered by usefulness:

1. due flashcards;
2. the three weakest concepts, each pointed at its adaptive practice;
3. half-learnt concepts (60–79%) not practised for 7 days or more;
4. the weakest Bloom level, once it has 3 or more answers under 60%;
5. lessons not practised at all.

Each recommendation links to where to act.

## Study time

Nothing measured study time before this section, so it is tracked from now on. While a lesson or the
review page is open, the tab is visible and the learner is active, the browser sends
`POST /api/study-time` every 30 s. *Active* means some input (pointer, key, scroll) in the last two
minutes, or the lecture video or audio playing. The server credits each beat with no more than the
time since the learner's previous beat, and at most 120 s. Two open tabs therefore don't double-count,
and a tampered client can't claim more than wall-clock time. Time before this release isn't known
and counts as zero. Rows are kept per learner, lesson and day (`study_time`).

## Fixed along the way

Deleting a lesson left its flashcard review log (`review_log`, §8) behind. It, and the new study-time
rows, are now deleted with the lesson.

## Tests and live check

[`tests/test_dashboard.py`](../../tests/test_dashboard.py), 7 tests:

- one for each analytics function: consistency and streaks, topic completion, accuracy by
  difficulty and by week, retention and revision frequency, weak concepts and recommendations,
  learning time;
- one end to end: an empty dashboard; then a lesson studied through the API, with the heartbeat cap,
  answers, a review, and every dashboard section checked; then deletion removing the lesson's data.

Live run on the multi-process platform (ports 8200–8205, Chromium). A new learner:

1. saw an empty dashboard;
2. added the sample lecture, stayed on it for ~35 s with mouse input, answered 6 questions and
   reviewed a card;
3. then saw every brief tile and section filled from that study: 1 min of learning time today,
   33% accuracy, 32 reviews due, *Review 32 due flashcards* first among the recommendations,
   1 active day.

The first screenshot showed every bar chart drawn at full height, because an older `.spark` rule
painted the column wrappers. That was fixed and re-checked. There were no console errors, and no
horizontal overflow at 390 px.
