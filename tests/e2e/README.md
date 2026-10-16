# Browser walkthroughs (end to end)

Each script drives the real multi-process platform in Chromium the way a learner would. It prints
what it saw, as JSON, and every console error, and saves screenshots to `tests/e2e/shots-*/`. They
are how each brief section was checked live before it was merged. They are not part of `pytest`:
they need a running platform and Playwright.

| Script | Brief section | Notes |
|---|---|---|
| `walk_05_generation.py` | §5 study kit | summaries, chapters → practice, every question type |
| `walk_07_09_bloom_review_graph.py` | §7–9 | adaptive practice, Today's Review, knowledge graphs, related concepts in chat |
| `walk_10_collaboration.py` | §10 | three users: selective sharing, message references, profiles, blocking |
| `walk_11_dashboard.py` | §11 | the dashboard filled by real study in the browser |
| `walk_12_security_privacy.py` | §12 | organisations, courses, privacy page, data export and account deletion. Needs a **fresh** platform: the first account becomes the administrator |
| `walk_13_export.py` | §13 | downloads the study guide, Anki deck and card text |
| `walk_15_observability.py` | §15 | one request ID from upload to the local model; Monitoring and Trace. Run the platform **with the local AI** |
| `walk_17_nextjs.py` | §17 | every page of the Next.js interface at `/app`, two learners, dark theme, phone width. Needs a **fresh** platform with the web app built (`COMPANION_WEB_DIST` picks the build) and `COMPANION_WEB_PORT=8206` |

```
# a platform on ports 8200-8205 with its own data folder, so a real instance on 8100 is untouched
set COMPANION_DATA_DIR=%TEMP%\companion-e2e
set COMPANION_PORT=8200& set COMPANION_USERS_PORT=8201& set COMPANION_LEARNING_PORT=8202
set COMPANION_CHAT_PORT=8203& set COMPANION_RAG_PORT=8204& set COMPANION_WORKER_METRICS_PORT=8205
set COMPANION_ENGINE=offline
.venv\Scripts\python launcher.py

# in another window, with any Python that has Playwright (pip install playwright; playwright install chromium)
python tests\e2e\walk_10_collaboration.py
```

`BASE` changes the address (default `http://127.0.0.1:8200`). Every script checks for horizontal
overflow at phone width (390 px) as well as the desktop layout.
