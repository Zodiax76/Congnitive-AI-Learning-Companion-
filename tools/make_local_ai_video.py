r"""Record the narrated, captioned walkthrough of the Companion's fine-tuned local AI, before and after.

    ..\netsentry\.venv\Scripts\python.exe tools\make_local_ai_video.py --prepare     once: the demo account and lesson
    ...make_local_ai_video.py --probe          the live questions through the API, both models (no video)
    ...make_local_ai_video.py --rehearse       every beat, screenshots only, no narration
    ...make_local_ai_video.py                  record every scene (then encode and join, if LIVE_LINES are written)
    ...make_local_ai_video.py --only before    re-record some scenes (ids: intro role training before after ...)
    ...make_local_ai_video.py --encode-only    speak all the narration, encode the recorded scenes, join them
    ...make_local_ai_video.py --join-only      re-join the scenes already encoded

Two passes, because the models' replies aren't exactly the same from one run to the next: record, read what each model
said (<work>\before\replies.txt and <work>\after\replies.txt), write LIVE_LINES to match, then --encode-only. Check
frames of the result against the narration before publishing it.

Produces docs/video/local-ai-walkthrough.mp4 (a title card before each scene, captions burned in) and its captions
as .srt and .vtt. The scenes and their narration are SCENES below. Working files go to
..\CognitiveCompanion-env\video-work\local-ai.

NEEDS
- The Companion's own Ollama on port 11435 (start_ollama.bat) with gemma3:4b, companion-gemma3:4b-ft2 and
  qwen3-embedding:0.6b. This script doesn't start or stop it.
- The Next.js interface built into web\.next-video:  cd web  &  set COMPANION_WEB_DIST=.next-video  &  npm run build
- The Companion's .venv (it runs the platform), and any Python with Playwright to run this script (the e2e
  walkthroughs use the same), with PLAYWRIGHT_BROWSERS_PATH pointing at the Chromium it needs.
- ffmpeg: FFMPEG, or ..\netsentry-env\ffmpeg\bin\ffmpeg.exe.

THE PLATFORM
Started by this script on the test ports 8200-8206 with its own data folder (video-work\local-ai\platform-data),
so a real instance on 8100-8106 and its data are untouched. --prepare runs it with COMPANION_ENGINE=offline (the
lesson's study kit by the offline engine, quickly; the embeddings still come from the local Ollama), registers the
demo learner and adds the built-in sample lecture (companion/samples/intro_to_ml.txt). No other material is
uploaded. Each live scene then starts the platform with COMPANION_ENGINE=ollama, once per model, because
COMPANION_LLM is read at start-up:
  before  COMPANION_LLM not set, so the app's default, stock gemma3:4b, answers;
  after   COMPANION_LLM=companion-gemma3:4b-ft2, the fine-tuned model.
The chat is cleared before each scene, so both models get the same questions with the same history.

THE VOICE
Windows' offline voice "Microsoft Zira Desktop" (System.Speech), as tools/make_demo_video.py uses, sped up with
ffmpeg's atempo. It is synthesised speech.

WAITING FOR THE MODEL
Replies took 10-40 s each in the recording on this 4-core CPU (the benchmark medians are 40.8 s and 47.0 s). The recording keeps the first moments of the wait and the last seconds of
the streamed answer, cuts the rest from the picture, and puts the real time the reply took on screen.

THE FIGURES
Every number in the narration and on the slides is from docs/finetune/RESULTS.md, which takes them from
finetune/results/*.json:
- "On the PC" table: stock gemma3:4b against companion-gemma3:4b-ft2 on the 204 v2 test examples through the app's
  own model client, 15 Oct 2026 (companion-gemma3_4b-companion2_test-2026-10-15.json and
  companion-companion-gemma3_4b-ft2-companion2_test-2026-10-15.json): right sources 77.9% -> 98.5%, cited 89.7% ->
  100%, not covered declined 85.3% -> 100%, marking mean score error 16.8 -> 6.8 marks, pass/fail agrees 90.9% ->
  100%, Socratic tutor OK 38.2% -> 50.0%, Socratic not covered declined 0% -> 79.4%, quizzes well formed 33.3% ->
  100%, quiz right sources 16.7% -> 100%, median time per example 40.8 s -> 47.0 s ("about 15% slower").
- Kaggle table (v2 test): Socratic tutor OK 52.9% after; answer withheld is the usual miss.
- Training table: QLoRA of unsloth/gemma-3-4b-it on a Kaggle T4, 1,821 train / 83 valid / 204 test examples,
  2 epochs, 232.4 min of training, Q4_K_M GGUF of 2.49 GB; test subjects (water cycle, binary search, inflation) and
  the validation subject (mitosis) held out; CC BY-SA Wikipedia passages plus content written against them.
- v3 section: ft3, one epoch, 19 Oct 2026 (companion-companion-gemma3_4b-ft3-companion2_test-2026-10-19.json):
  Socratic tutor OK 50.0% (ties ft2), Socratic not covered declined 85.3% (ft2 79.4%), median 37.4 s, quiz well
  formed 91.7% and right sources 75.0% (ft2 100% / 100%), answers right sources 95.6% (ft2 98.5%); the app keeps ft2.
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import shutil
import signal
import socket
import subprocess
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT.parent / "CognitiveCompanion-env"
WORK = ENV / "video-work" / "local-ai"
DATA = WORK / "platform-data"
OUT = ROOT / "docs" / "video"
STEM = "local-ai-walkthrough"
VENV_PY = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
FFMPEG = os.environ.get("FFMPEG") or str(ROOT.parent / "netsentry-env" / "ffmpeg" / "bin" / "ffmpeg.exe")
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT.parent / "netsentry-env" / "ms-playwright"))

BASE = "http://127.0.0.1:8200"
PORTS = {"COMPANION_PORT": 8200, "COMPANION_USERS_PORT": 8201, "COMPANION_LEARNING_PORT": 8202,
         "COMPANION_CHAT_PORT": 8203, "COMPANION_RAG_PORT": 8204, "COMPANION_WORKER_METRICS_PORT": 8205,
         "COMPANION_WEB_PORT": 8206}
WEB_DIST = os.environ.get("COMPANION_WEB_DIST", ".next-video")
OLLAMA = "http://127.0.0.1:11435"
USER, PASSWORD, DISPLAY = "maya", "demo-pass-123", "Maya (demo learner)"

STOCK, TUNED = "gemma3:4b", "companion-gemma3:4b-ft2"
CONFIGS = {"before": None, "after": TUNED}       # None: COMPANION_LLM unset, the app's default (stock gemma3:4b)
MODEL_OF = {"before": STOCK, "after": TUNED}
BADGE = {"before": "Model: gemma3:4b (stock, the app's default)", "after": "Model: companion-gemma3:4b-ft2 (fine-tuned)"}

W, H = 1280, 720
VOICE = "Microsoft Zira Desktop"
SPEED = 1.5                      # atempo on the SAPI voice, as make_demo_video.py
KEEP_WAITING = 1.8               # seconds of the wait kept before a cut
KEEP_STREAM = 2.6                # seconds of the streamed answer kept before it is finished
NOTE_SECONDS = 3.5               # how long the "reply took N s" note stays on screen
TAIL = 0.5                       # pause after each narration line
SLACK = 0.7                      # seconds of picture kept after a line's narration ends
LIVE_HOLD = 17.0                 # seconds a live reply stays on screen, for the narration about it
CARD_SECONDS = 1.6

# The live questions, asked in this order in both scenes (the chat is cleared first, so the history matches).
QUESTIONS = [
    ("explain", "What is overfitting, and how can we prevent it?"),
    ("explain", "How does the attention mechanism in a transformer work?"),
    ("socratic", "Why can a model with 99% accuracy still be useless?"),
]
MODE_LABEL = {"": "Auto", "explain": "Explain", "socratic": "Guide me", "quiz": "Quiz me"}

# ---------------------------------------------------------------- the script
# Each scene: id, title (the card before it), config (None for slides), and beats of (narration, action, arg).
# An action runs first, then its narration is spoken over the result.
SCENES = [
    {"id": "intro", "title": "The local AI, before and after", "config": None, "beats": [
        ("This is Cognitive Companion, a learning platform that runs entirely on the student's own computer. "
         "This walkthrough covers its local AI: what it does, how we fine-tuned it, and what changed.",
         "slide", "intro"),
    ]},
    {"id": "role", "title": "What the local AI does", "config": None, "beats": [
        ("The local AI is Gemma 3 with four billion parameters, running on the Companion's own Ollama. It has four jobs.",
         "slide", "role"),
        ("It answers from the student's own material with citations, or declines when the material doesn't cover the question. "
         "It marks written answers. It tutors Socratically, guiding with questions. And it writes practice quizzes.", "hold", None),
    ]},
    {"id": "training", "title": "How it was fine-tuned", "config": None, "beats": [
        ("We fine-tuned unsloth's Gemma 3 4B instruct model with QLoRA, on a free Kaggle T4 GPU.", "slide", "training"),
        ("The data is only Creative Commons Wikipedia passages plus tutoring content written against them: "
         "1,821 training examples across the four tasks. No student material leaves the PC.", "hold", None),
        ("The test subjects, the water cycle, binary search and inflation, never reach training, not even as a distractor. "
         "Two epochs took 232.4 minutes of training, and the result was quantised to a 2.49 gigabyte Q4_K_M model for Ollama.", "hold", None),
    ]},
    {"id": "before", "title": "Before: stock gemma3:4b", "config": "before", "beats": [
        ("First, the app as it ships. With no setting, the Companion uses stock Gemma 3 4B, as its privacy page shows.",
         "privacy", None),
        ("The lesson is the platform's built-in sample lecture, an introduction to machine learning. We ask a question it covers.",
         "chat", None),
        ("@before-0", "ask", 0),
        ("Next, a question the lecture never mentions: how attention works in a transformer.", "hold", None),
        ("@before-1", "ask", 1),
        ("Then a Socratic turn, with Guide me selected: the tutor should not just give the answer away.", "hold", None),
        ("@before-2", "ask", 2),
    ]},
    {"id": "after", "title": "After: companion-gemma3:4b-ft2", "config": "after", "beats": [
        ("Now the fine-tuned model. Setting COMPANION_LLM to companion-gemma3:4b-ft2 selects it, and the privacy page shows the switch.",
         "privacy", None),
        ("The same lesson, an empty chat, and the same three questions.", "chat", None),
        ("@after-0", "ask", 0),
        ("@after-1", "ask", 1),
        ("@after-2", "ask", 2),
    ]},
    {"id": "results", "title": "Measured before and after", "config": None, "beats": [
        ("Both models answered the same 204 held-out test examples on this PC, through the app's own model client.",
         "slide", "results"),
        ("Answers that cite the right sources rose from 77.9 percent to 98.5. Questions the material doesn't cover were declined "
         "85.3 percent of the time before, and 100 percent after.", "focus", "answers"),
        ("When marking, the mean error fell from 16.8 marks to 6.8, and pass or fail agreed in all 22 marking tests.", "focus", "marking"),
        ("Socratic tutoring passed all five checks 38.2 percent of the time before, 50.0 percent after. "
         "And quizzes were well formed in 33.3 percent of cases before, 100 percent after.", "focus", "socratic"),
    ]},
    {"id": "limits", "title": "Limits, and the one-epoch experiment", "config": None, "beats": [
        ("Some limits, honestly. Socratic tutoring is still the weakest task: half the replies pass every check, "
         "and the usual miss is a word that gives the answer away.", "slide", "limits"),
        ("The fine-tuned model is also about 15 percent slower: a median of 47.0 seconds per reply against 40.8. "
         "Its answers are longer, and closer to the sources.", "hold", None),
        ("We also tried one epoch instead of two, model ft3. It was faster, a median of 37.4 seconds, and tied on Socratic tutoring, "
         "but its quizzes were worse, with right sources at 75.0 percent against 100. So the app keeps ft2.", "hold", None),
    ]},
    {"id": "end", "title": "Using it", "config": None, "beats": [
        ("The app's default is still stock Gemma 3. To use the fine-tuned model, set COMPANION_LLM to companion-gemma3:4b-ft2 in the .env file. "
         "Every figure here is in docs/finetune/RESULTS.md. Thank you for watching.", "slide", "end"),
    ]},
]

# ---------------------------------------------------------------- slides
SLIDES = {
    "intro": {"eyebrow": "Cognitive Companion · local AI", "title": "Fine-tuning the local tutor",
              "lead": "Stock gemma3:4b against companion-gemma3:4b-ft2: live in the app, and measured on held-out tests",
              "cards": []},
    "role": {"eyebrow": "What the local AI does", "title": "Gemma 3 4B on the Companion's own Ollama (port 11435)",
             "cards": [("explain", "Answer from your material", ["Cites the passages it used, as [S1], [S2]",
                                                                  "Declines when the material doesn't cover the question"]),
                       ("mark", "Mark an answer", ["A score out of 100 and pass or fail", "Feedback against the model answer"]),
                       ("socratic", "Tutor Socratically (Guide me)", ["At most three sentences, one question",
                                                                       "Leads the student without giving the answer away"]),
                       ("quiz", "Write a quiz (Quiz me)", ["Multiple choice at two or more Bloom levels",
                                                            "Each explanation cites its source"])]},
    "training": {"eyebrow": "How it was fine-tuned", "title": "QLoRA of Gemma 3 4B on a Kaggle T4",
                 "cards": [("base", "Model", ["unsloth/gemma-3-4b-it (Gemma Terms of Use)", "LoRA r 16, alpha 16, learning rate 2e-4"]),
                           ("data", "Data", ["CC BY-SA Wikipedia passages + content written against them",
                                             "1,821 train / 83 valid / 204 test, all four tasks"]),
                           ("held", "Held out", ["Test: water cycle, binary search, inflation", "Validation: mitosis"]),
                           ("run", "Run", ["2 epochs, 232.4 min of training on the T4", "Q4_K_M GGUF, 2.49 GB, served by Ollama"])],
                 "foot": "finetune/companion_finetune.ipynb · finetune/dataset/SOURCES.md · docs/finetune/RESULTS.md"},
    "results": {"eyebrow": "Measured on this PC · 204 held-out v2 test examples · the app's model client",
                "title": "gemma3:4b (stock) → companion-gemma3:4b-ft2",
                "table": [("answers", "Answers (68): cite the right sources", "77.9%", "98.5%"),
                          ("answers", "Answers: cited", "89.7%", "100%"),
                          ("answers", "Not covered (34): declined", "85.3%", "100%"),
                          ("marking", "Marking (22): mean score error", "16.8 marks", "6.8 marks"),
                          ("marking", "Marking: pass/fail agrees", "90.9%", "100%"),
                          ("socratic", "Socratic (34): tutor OK, all five checks", "38.2%", "50.0%"),
                          ("socratic", "Socratic, not covered (34): declined", "0%", "79.4%"),
                          ("socratic", "Quiz (12): well formed", "33.3%", "100%"),
                          ("socratic", "Quiz: right sources", "16.7%", "100%"),
                          ("time", "Median time per example", "40.8 s", "47.0 s")],
                "foot": "docs/finetune/RESULTS.md, \"On the PC\" · finetune/results/*companion2_test-2026-10-15.json · 15 Oct 2026, Ollama 0.34.3, CPU"},
    "limits": {"eyebrow": "Limits", "title": "What it doesn't fix, and ft3",
               "cards": [("soc", "Socratic is still the weakest task", ["Tutor OK 50.0% on the PC (52.9% on Kaggle)",
                                                                         "Usual miss: a word that reveals the answer"]),
                         ("slow", "About 15% slower", ["Median 47.0 s per reply against 40.8 s",
                                                       "Longer answers, closer to the sources"]),
                         ("ft3", "ft3: one epoch instead of two", ["Faster (37.4 s), Socratic tie (50.0%)",
                                                                   "Quiz right sources 75.0% vs 100%, well formed 91.7%"]),
                         ("keep", "Decision: the app keeps ft2", ["One epoch didn't generalise better",
                                                                   "On Kaggle ft3 was level or lower on every measure"])],
               "foot": "docs/finetune/RESULTS.md, \"Caveats\" and \"v3\" · finetune/results/*ft3-companion2_test-2026-10-19.json"},
    "end": {"eyebrow": "Using it", "title": "COMPANION_LLM=companion-gemma3:4b-ft2",
            "lead": "Put it in .env to switch. Without it the app keeps stock gemma3:4b.",
            "cards": [], "foot": "Figures: docs/finetune/RESULTS.md · Re-record: tools/make_local_ai_video.py · github.com/Zodiax76/Congnitive-AI-Learning-Companion-"},
}

SLIDE_CSS = """
:root { --bg:#0f1220; --surface:#171b2c; --surface-2:#1e2337; --border:#2a3048; --text:#e6e8f0; --muted:#9aa1b8;
        --accent:#8b85ff; --good:#4ade80; }
* { box-sizing:border-box; }
html, body { margin:0; height:100%; background:var(--bg); color:var(--text); font-family:"Segoe UI",system-ui,sans-serif; }
.wrap { padding:40px 64px 96px; height:100vh; display:flex; flex-direction:column; }
.wrap.center { justify-content:center; text-align:center; background:radial-gradient(circle at 30% 20%,#2a2770,#0f1220 60%); }
.eyebrow { text-transform:uppercase; letter-spacing:.12em; font-size:15px; font-weight:600; color:var(--accent); margin:0 0 8px; }
h1 { font-size:38px; margin:0 0 26px; }
.center h1 { font-size:54px; margin:10px 0 18px; }
.center h1.long { font-size:42px; white-space:nowrap; }
.lead { font-size:23px; color:#c7d2fe; margin:0 auto; max-width:1100px; }
.grid { display:grid; grid-template-columns:repeat(2,1fr); gap:20px; align-content:start; }
.step { background:var(--surface); border:1px solid var(--border); border-radius:16px; padding:22px 26px; }
.step h2 { font-size:23px; margin:0 0 12px; color:var(--accent); }
.step ul { margin:0; padding-left:22px; font-size:19px; line-height:1.5; }
table { border-collapse:collapse; width:100%; font-size:20px; }
td, th { padding:6px 14px; border-bottom:1px solid var(--border); text-align:left; }
th { color:var(--muted); font-size:15px; text-transform:uppercase; letter-spacing:.06em; }
td.n { text-align:right; font-variant-numeric:tabular-nums; width:150px; }
td.after { color:var(--good); font-weight:600; }
td.slower { color:#fbbf24; font-weight:600; }
tr { transition:background .3s, opacity .3s; }
body.focusing tr.row { opacity:.45; }
body.focusing tr.row.on { opacity:1; background:var(--surface-2); }
.foot { margin-top:auto; padding-top:16px; font-size:14px; color:var(--muted); }
.center .foot { margin-top:40px; }
"""


def esc(t: str) -> str:
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def slide_html(name: str) -> str:
    s = SLIDES[name]
    centred = not s.get("cards") and not s.get("table")
    long = ' class="long"' if centred and len(s["title"]) > 28 else ""
    body = [f'<p class="eyebrow">{esc(s["eyebrow"])}</p>', f'<h1{long}>{esc(s["title"])}</h1>']
    if s.get("lead"):
        body.append(f'<p class="lead">{esc(s["lead"])}</p>')
    if s.get("cards"):
        body.append('<div class="grid">' + "".join(
            f'<section class="step" id="{cid}"><h2>{esc(h)}</h2><ul>{"".join(f"<li>{esc(i)}</li>" for i in items)}</ul></section>'
            for cid, h, items in s["cards"]) + "</div>")
    if s.get("table"):
        rows = "".join(f'<tr class="row" data-g="{g}"><td>{esc(m)}</td><td class="n">{esc(a)}</td><td class="n {("slower" if g == "time" else "after")}">{esc(b)}</td></tr>'
                       for g, m, a, b in s["table"])
        body.append(f'<table><thead><tr><th>Measure (examples)</th><th class="n">Stock</th><th class="n">ft2</th></tr></thead>'
                    f"<tbody>{rows}</tbody></table>")
    if s.get("foot"):
        body.append(f'<p class="foot">{esc(s["foot"])}</p>')
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{esc(s["title"])}</title><style>{SLIDE_CSS}</style>'
            f'</head><body><div class="wrap{" center" if centred else ""}">{"".join(body)}</div></body></html>')


# ---------------------------------------------------------------- helpers
def run(cmd: list[str], **kw) -> None:
    subprocess.run(cmd, check=True, **kw)


def port_free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def get_json(url: str, timeout: float = 5):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read())


class Api:
    """A signed-in session on the platform (cookies), with JSON in and out."""

    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def call(self, method: str, path: str, body=None, timeout: float = 900):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json"})
        try:
            with self.opener.open(req, timeout=timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            if e.code == 401 and not path.startswith("/api/auth"):
                self.call("POST", "/api/auth/refresh", {})
                with self.opener.open(req, timeout=timeout) as r:
                    raw = r.read()
            else:
                raise RuntimeError(f"{method} {path}: {e.code} {e.read()[:300]!r}") from e
        return json.loads(raw) if raw else None

    def login(self):
        self.call("POST", "/api/auth/login", {"username": USER, "password": PASSWORD})
        return self


def ids() -> dict:
    path = WORK / "ids.json"
    if not path.exists():
        raise SystemExit("Run --prepare first: there is no demo lesson yet.")
    return json.loads(path.read_text())


# ---------------------------------------------------------------- the platform
def start_platform(engine: str, llm: str | None) -> subprocess.Popen:
    busy = [p for p in PORTS.values() if not port_free(p)]
    if busy:
        raise SystemExit(f"Ports {busy} are in use: stop whatever is listening there first.")
    if not (ROOT / "web" / WEB_DIST / "standalone" / "server.js").exists():
        raise SystemExit(f"web/{WEB_DIST} isn't built: cd web, set COMPANION_WEB_DIST={WEB_DIST}, npm run build.")
    env = {k: v for k, v in os.environ.items() if k not in ("COMPANION_LLM", "COMPANION_ENGINE")}
    env.update({k: str(v) for k, v in PORTS.items()})
    env.update(COMPANION_DATA_DIR=str(DATA), COMPANION_WEB_DIST=WEB_DIST, COMPANION_ENGINE=engine,
               COMPANION_OLLAMA_HOST=OLLAMA, PYTHONIOENCODING="utf-8")
    if llm:
        env["COMPANION_LLM"] = llm
    DATA.mkdir(parents=True, exist_ok=True)
    log = open(WORK / f"platform-{engine}-{llm or 'default'}.log", "w", encoding="utf-8")
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    proc = subprocess.Popen([str(VENV_PY), "launcher.py"], cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT,
                            creationflags=flags)
    for _ in range(240):
        if proc.poll() is not None:
            raise SystemExit(f"The platform stopped; see {log.name}.")
        try:
            get_json(BASE + "/health")
            urllib.request.urlopen(BASE + "/app/login", timeout=5).read()
            return proc
        except (OSError, ValueError):
            time.sleep(0.5)
    stop_platform(proc)
    raise SystemExit("The platform did not start in two minutes.")


def stop_platform(proc: subprocess.Popen) -> None:
    """Ctrl+Break to the launcher (it stops every service in order), then the whole tree if it's still there."""
    if proc.poll() is None:
        try:
            proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGTERM)
            proc.wait(timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
            else:
                proc.kill()
            proc.wait(timeout=30)
    for _ in range(40):
        if all(port_free(p) for p in PORTS.values()):
            return
        time.sleep(0.5)


def warm(model: str) -> None:
    """Load a model into Ollama with the app's context size and keep-alive, so the first reply isn't a cold start."""
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": "Hi"}], "stream": False, "keep_alive": "30m",
                       "options": {"num_predict": 1, "num_ctx": 8192}}).encode()
    req = urllib.request.Request(OLLAMA + "/api/chat", data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        r.read()


def prepare() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    proc = start_platform("offline", None)
    try:
        api = Api()
        try:
            api.call("POST", "/api/auth/register", {"username": USER, "password": PASSWORD, "display_name": DISPLAY})
        except RuntimeError as e:
            if "409" not in str(e):
                raise
            api.login()
        lessons = api.call("GET", "/api/lessons")
        lid = next((l["id"] for l in lessons if l.get("source_type") == "sample"), None)
        lid = lid or api.call("POST", "/api/lessons/sample", {})["id"]
        t0 = time.time()
        while (lesson := api.call("GET", f"/api/lessons/{lid}"))["status"] not in ("ready", "failed"):
            if time.time() - t0 > 900:
                raise SystemExit("The sample lesson wasn't ready after 15 minutes.")
            time.sleep(3)
        print(f"  lesson {lid}: {lesson['status']} ({lesson.get('engine')}) in {time.time() - t0:.0f} s, '{lesson['title']}'")
        (WORK / "ids.json").write_text(json.dumps({"lesson": lid, "title": lesson["title"]}))
    finally:
        stop_platform(proc)


def probe() -> None:
    """The live questions through the chat API with each model, as the scenes will ask them. No video."""
    lid = ids()["lesson"]
    for scene, llm in CONFIGS.items():
        warm(MODEL_OF[scene])
        proc = start_platform("ollama", llm)
        try:
            api = Api().login()
            api.call("DELETE", f"/api/lessons/{lid}/chat")
            out = []
            for mode, q in QUESTIONS:
                t = time.time()
                r = api.call("POST", f"/api/lessons/{lid}/chat", {"message": q, "mode": mode or None})
                out.append({"mode": mode, "question": q, "seconds": round(time.time() - t, 1), "engine": r.get("engine"),
                            "covered": r.get("covered"), "intent": r.get("intent"), "reply": r.get("reply"),
                            "sources": [s.get("span") for s in r.get("sources", [])], "flags": r.get("flags")})
                print(f"  {scene} {MODEL_OF[scene]} {out[-1]['seconds']:5.1f}s covered={out[-1]['covered']} {q}\n    {r.get('reply')!r}\n")
            (WORK / f"probe-{scene}.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
        finally:
            stop_platform(proc)


# ---------------------------------------------------------------- narration
SAY = {"companion-gemma3:4b-ft2": "companion Gemma 3, 4 B, F T 2", "COMPANION_LLM": "Companion L L M",
       "docs/finetune/RESULTS.md": "docs, finetune, results dot M D", ".env": "dot env", "Gemma 3 4B": "Gemma 3, 4 B",
       "QLoRA": "Q-Lora", "T4": "T 4", "Q4_K_M": "Q 4 K M", "ft2": "F T 2", "ft3": "F T 3", "Ollama": "Oh-llama"}


def spoken(text: str) -> str:
    """How the voice should say what the captions write."""
    for written in sorted(SAY, key=len, reverse=True):
        text = text.replace(written, SAY[written])
    return text


def line_text(text: str) -> str:
    return LIVE_LINES[text[1:]] if text.startswith("@") else text


def narration_lines(scenes, live: bool = True) -> dict[str, str]:
    """{scene-beat: text} for the scenes' narration; live=False leaves out the lines spoken over a live reply."""
    lines = {}
    for s in scenes:
        for i, (text, _, _) in enumerate(s["beats"]):
            if (live or not text.startswith("@")) and line_text(text).strip():
                lines[f"{s['id']}-{i:02d}"] = line_text(text)
    return lines


def speak_all(lines: dict[str, str]) -> dict[str, tuple[Path, float]]:
    """Every line with the SAPI voice in one PowerShell run, then sped up with atempo. Returns path and length."""
    jobs = [{"path": str(WORK / f"raw-{k}.wav"), "text": spoken(t)} for k, t in lines.items()]
    (WORK / "speech-jobs.json").write_text(json.dumps(jobs, ensure_ascii=True), encoding="utf-8")
    script = WORK / "speak.ps1"
    script.write_text(
        "param([string]$Jobs, [string]$Voice)\n"
        "Add-Type -AssemblyName System.Speech\n"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer\n"
        "$s.SelectVoice($Voice)\n"
        "foreach ($it in (Get-Content -Raw -Encoding UTF8 $Jobs | ConvertFrom-Json)) {\n"
        "  $s.SetOutputToWaveFile($it.path); $s.Speak($it.text); $s.SetOutputToNull()\n"
        "}\n$s.Dispose()\n", encoding="utf-8")
    run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Jobs", str(WORK / "speech-jobs.json"),
         "-Voice", VOICE], timeout=900)
    out = {}
    for k in lines:
        fast = WORK / f"voice-{k}.wav"
        run([FFMPEG, "-y", "-loglevel", "error", "-i", str(WORK / f"raw-{k}.wav"), "-filter:a", f"atempo={SPEED}",
             "-ar", "44100", "-ac", "1", str(fast)])
        with wave.open(str(fast)) as w:
            out[k] = (fast, w.getnframes() / w.getframerate())
    return out


# What is said over each live reply. The replies aren't exactly the same from run to run (they stream, on a CPU), so
# these are written after recording, from what each model replied in the recording (<scene>\replies.txt and the
# frames), and then spoken with --encode-only. Each must fit in LIVE_HOLD seconds.
LIVE_LINES = {
    "before-0": "Stock Gemma answers with a long list and cites the lecture twice, but adds explanations of its own that the "
                "passages don't give, and ends by offering more.",
    "before-1": "It says the sources don't cover attention, then explains attention anyway, from general knowledge, "
                "and still lists two lecture passages as its sources.",
    "before-2": "In Guide me mode it gives the answer away: ninety-nine percent accurate, but completely useless. It cites the "
                "overfitting passage, not the one on accuracy, and offers to explain more instead of asking the student to think.",
    "after-0": "The fine-tuned model answers in two sentences that stay with the lecture: the definition, then four ways to "
               "fight overfitting, each sentence cited. This reply was quick, but over the 204 tests it is about 15 percent slower.",
    "after-1": "Asked about attention, it declines plainly, says what the passages it found are about, and suggests asking about "
               "the lecture's own concepts. The warning is the app's fact check flagging a topic name: a false alarm.",
    "after-2": "In Guide me mode it names the idea, cites the passage on accuracy, gives the fraud example as a hint, and asks "
               "one question. It still gives away much of the answer: Socratic tutoring remains its weakest task.",
}

# ---------------------------------------------------------------- recording
CURSOR_JS = """
(() => {
  if (window.__cursor) return; window.__cursor = true;
  const make = () => {
    const c = document.createElement('div');
    c.id = '__cursor';
    c.style.cssText = 'position:fixed;left:0;top:0;width:18px;height:18px;margin:-9px 0 0 -9px;border-radius:50%;' +
      'background:rgba(255,255,255,.85);border:2px solid #6366f1;box-shadow:0 0 0 4px rgba(99,102,241,.25);' +
      'z-index:2147483647;pointer-events:none;transition:transform .12s ease';
    document.documentElement.appendChild(c);
    addEventListener('mousemove', (e) => { c.style.left = e.clientX + 'px'; c.style.top = e.clientY + 'px'; }, true);
    addEventListener('mousedown', () => { c.style.transform = 'scale(.65)'; }, true);
    addEventListener('mouseup', () => { c.style.transform = 'scale(1)'; }, true);
  };
  document.readyState === 'loading' ? addEventListener('DOMContentLoaded', make) : make();
})();
"""


def record_scene(pw, scene, audio, rehearse: bool):
    d = WORK / scene["id"]
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    lid = ids()["lesson"] if scene["config"] else None
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport={"width": W, "height": H}, color_scheme="dark", record_video_dir=str(d),
                              record_video_size={"width": W, "height": H})
    ctx.add_init_script(CURSOR_JS)
    page = ctx.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    if scene["config"]:
        page.goto(f"{BASE}/app/login")
        page.fill("[name=username]", USER)
        page.fill("[name=password]", PASSWORD)
        page.click("form button.btn-primary")
        page.wait_for_url("**/library")
    t0 = time.monotonic()
    now = lambda: time.monotonic() - t0          # noqa: E731

    def glide_to(locator, click=False):
        locator.scroll_into_view_if_needed()
        b = locator.bounding_box()
        x, y = b["x"] + min(b["width"] / 2, 60), b["y"] + b["height"] / 2
        page.mouse.move(x, y, steps=18)
        if click:
            time.sleep(0.25)
            page.mouse.click(x, y)

    def fit_chat():
        """The chat panel fills the frame (in the recording only), so a whole answer is readable. Set through the CSSOM:
        the app's CSP refuses an added style sheet."""
        page.evaluate("""() => { const c = document.querySelector("section[aria-label='Chat with the lesson']");
          const top = document.querySelector('header')?.getBoundingClientRect().bottom ?? 0;   // the sticky top bar
          c.style.setProperty('height', `calc(100vh - ${top + 16}px)`, 'important');
          window.scrollTo(0, c.getBoundingClientRect().top + window.scrollY - top - 8); }""")

    def show_turn():
        """Scroll the chat so the last question and its answer start at the top."""
        page.evaluate("""() => { const log = document.querySelector("[aria-label='Chat with the lesson'] .overflow-y-auto");
          const q = log.children[log.children.length - 2];
          log.scrollTo({top: log.scrollTop + q.getBoundingClientRect().top - log.getBoundingClientRect().top - 6, behavior: 'smooth'}); }""")

    def read_through(seconds):
        """Scroll slowly to the end of the answer while it is talked about."""
        page.evaluate("""s => { const log = document.querySelector("[aria-label='Chat with the lesson'] .overflow-y-auto");
          setTimeout(() => {
            const from = log.scrollTop, to = log.scrollHeight - log.clientHeight, t0 = performance.now();
            if (to <= from) return;
            const step = (t) => { const k = Math.min(1, (t - t0) / (s * 1000));
              log.scrollTop = from + (to - from) * (k < .5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2);
              if (k < 1) requestAnimationFrame(step); };
            requestAnimationFrame(step); }, 2500); }""", seconds)

    def ask(n):
        mode, q = QUESTIONS[n]
        glide_to(page.locator("fieldset label", has_text=MODE_LABEL[mode]), click=True)
        time.sleep(0.3)
        box = page.locator("input[name=m]")
        glide_to(box, click=True)
        box.type(q, delay=28)
        time.sleep(0.3)
        glide_to(page.locator("form button.btn-primary", has_text="Send"), click=True)
        submitted = time.monotonic()
        page.wait_for_selector("form button.btn-danger", timeout=10_000)          # Send became Stop
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            if page.locator("form button.btn-primary", has_text="Send").count():
                break
            time.sleep(0.2)
        else:
            raise TimeoutError("no reply in 10 minutes")
        replied = time.monotonic()
        time.sleep(0.3)
        show_turn()
        page.mouse.move(W * 0.93, H * 0.5, steps=12)
        return submitted, replied

    def act(action, arg):
        if action == "slide":
            page.set_content(slide_html(arg))
            page.mouse.move(W - 40, H - 40)
        elif action == "focus":
            page.evaluate("g => { document.body.classList.add('focusing');"
                          " document.querySelectorAll('tr.row').forEach(r => r.classList.toggle('on', r.dataset.g === g)); }", arg)
        elif action == "privacy":
            page.goto(f"{BASE}/app/privacy")
            page.wait_for_selector("li:has-text('Language model')")
            time.sleep(0.6)
            b = page.locator("li", has_text="Language model").bounding_box()
            page.mouse.move(b["x"] + b["width"] + 30, b["y"] + b["height"] / 2, steps=18)      # beside it, not over the text
        elif action == "chat":
            page.goto(f"{BASE}/app/lesson/{lid}/chat")
            page.wait_for_selector("input[name=m]")
            time.sleep(0.8)
            fit_chat()
            time.sleep(0.4)
            glide_to(page.locator("input[name=m]"))
        elif action == "ask":
            return ask(arg)
        return None

    if scene["config"]:          # an empty chat for this model, before the picture starts
        page.evaluate(f"async () => {{ await fetch('/api/lessons/{lid}/chat', {{method: 'DELETE'}}); }}")
    lead = now()
    lines, cuts, replies = [], [], []
    for i, (text, action, arg) in enumerate(scene["beats"]):
        live = text.startswith("@")
        try:
            waited = act(action, arg)
            if waited:
                a, b = (w - t0 - lead for w in waited)
                if b - a > KEEP_WAITING + KEEP_STREAM + 1:
                    cuts.append((a + KEEP_WAITING, b - KEEP_STREAM, round(b - a, 1)))
                replies.append(round(b - a, 1))
        except Exception as exc:                                       # noqa: BLE001
            errors.append(f"beat {i} {action} {arg!r}: {str(exc)[:300]}")
        start = now() - lead
        key = f"{scene['id']}-{i:02d}"
        if live:
            hold = LIVE_HOLD
            read_through(LIVE_HOLD - 6)
        elif text.strip():
            hold = 1.2 if rehearse else audio[key][1] + TAIL
        else:
            hold = 1.0
        if text.strip():
            lines.append({"key": key, "text": text, "start": start, "slot": hold})
        time.sleep(hold)
        if rehearse:
            page.screenshot(path=str(d / f"beat-{i:02d}.png"))
    time.sleep(0.4)
    length = now() - lead
    if scene["config"]:
        texts = page.locator("[aria-label='Chat with the lesson'] .bg-surface-2").all_inner_texts()
        (d / "replies.txt").write_text("\n\n-----\n\n".join(texts), encoding="utf-8")
    video = page.video
    ctx.close()
    browser.close()
    timing = {"raw": str(video.path()), "lead": lead, "length": length, "lines": lines, "cuts": cuts, "replies": replies,
              "errors": errors}
    (d / "timing.json").write_text(json.dumps(timing, indent=1), encoding="utf-8")
    return timing, errors


def kept(t: float, cuts) -> float:
    """A scene time on the cut timeline."""
    out = t
    for a, b, _ in cuts:
        if t >= b:
            out -= b - a
        elif t > a:
            out -= t - a
    return out


def ts(t: float, sep: str = ",") -> str:
    h, rem = divmod(max(t, 0), 3600)
    m, s = divmod(rem, 60)
    return f"{int(h):02d}:{int(m):02d}:{int(s):02d}{sep}{int(round((s - int(s)) * 1000)) % 1000:03d}"


def split_cues(start: float, dur: float, text: str) -> list[tuple[float, float, str]]:
    """A line in caption-sized pieces, timed in proportion to their length."""
    parts, cur = [], ""
    for word in text.split():
        if cur and (len(cur) + len(word) > 78 or (cur.endswith((".", ",", ":", ";")) and len(cur) > 40)):
            parts.append(cur.strip())
            cur = ""
        cur += " " + word
    parts.append(cur.strip())
    if len(parts) > 1 and len(parts[-1]) < 16:          # no caption of a word or two on its own
        parts[-2:] = [f"{parts[-2]} {parts[-1]}"]
    total = sum(len(p) for p in parts)
    out, t = [], start
    for p in parts:
        d = dur * len(p) / total
        out.append((t, t + d, p))
        t += d
    return out


def write_captions(stem: Path, cues) -> None:
    srt = "\n".join(f"{n}\n{ts(a)} --> {ts(b)}\n{t}\n" for n, (a, b, t) in enumerate(cues, 1))
    vtt = "WEBVTT\n\n" + "\n".join(f"{ts(a, '.')} --> {ts(b, '.')}\n{t}\n" for a, b, t in cues)
    stem.with_suffix(".srt").write_text(srt, encoding="utf-8")
    stem.with_suffix(".vtt").write_text(vtt, encoding="utf-8")


def read_srt(path: Path):
    out = []
    for block in path.read_text(encoding="utf-8").strip().split("\n\n"):
        rows = block.splitlines()
        if len(rows) >= 3:
            a, b = (x.strip() for x in rows[1].split("-->"))
            sec = lambda s: int(s[:2]) * 3600 + int(s[3:5]) * 60 + float(s[6:].replace(",", "."))  # noqa: E731
            out.append((sec(a), sec(b), " ".join(rows[2:])))
    return out


FONT = "C\\:/Windows/Fonts/segoeui.ttf"
SUB_STYLE = ("FontName=Segoe UI,FontSize=12,PrimaryColour=&H00FFFFFF,OutlineColour=&H70000000,BackColour=&H70000000,"
             "BorderStyle=3,Outline=5,Shadow=0,MarginV=12,Alignment=2")


def dt(text: str) -> str:
    return text.replace("\\", "\\\\").replace(":", "\\:").replace("'", "’").replace(",", "\\,").replace("%", "\\%")


def encode_scene(scene, timing: dict, audio: dict) -> float:
    """One scene: the model waits cut (with a note of the real time), the picture after each line's narration cut down
    to SLACK seconds, the narration and captions placed, the model badge on a live scene."""
    sid, lead, length = scene["id"], timing["lead"], timing["length"]
    raw = timing["raw"]
    cuts = [tuple(c) for c in timing["cuts"]]
    for line in timing["lines"]:
        dur = audio[line["key"]][1]
        if dur > line["slot"] + 0.05:
            raise SystemExit(f"{line['key']}: the narration is {dur:.1f} s, longer than its {line['slot']:.1f} s slot. Shorten it.")
        if line["slot"] - dur > SLACK + 0.3:
            cuts.append((line["start"] + dur + SLACK, line["start"] + line["slot"], None))
    cuts.sort()
    final_len = kept(length, cuts)
    cues, placed, said = [], [], narration_lines([scene])
    for line in timing["lines"]:
        wav, dur = audio[line["key"]]
        s = kept(line["start"], cuts)
        cues += split_cues(s, dur, said[line["key"]])     # the text as the script has it now, as spoken
        placed.append((s, str(wav)))
    write_captions(WORK / sid, cues)

    segs, t = [], 0.0
    for a, b, _ in cuts:
        segs.append((t, a))
        t = b
    segs.append((t, length))
    parts = [f"[0:v]trim=start={lead + a:.3f}:end={lead + b:.3f},setpts=PTS-STARTPTS[s{k}]" for k, (a, b) in enumerate(segs)]
    chain = "".join(f"[s{k}]" for k in range(len(segs))) + f"concat=n={len(segs)}:v=1:a=0[cat]"
    srt_arg = str(WORK / f"{sid}.srt").replace("\\", "/").replace(":", "\\:")
    vf = [f"subtitles='{srt_arg}':force_style='{SUB_STYLE}'"]
    if scene["config"]:
        vf.append(f"drawtext=fontfile='{FONT}':text='{dt(BADGE[scene['config']])}':fontsize=19:fontcolor=0xffffff:box=1:"
                  f"boxcolor=0x4f46e5@0.9:boxborderw=10:x=24:y=h-text_h-74")
    for a, b, secs in cuts:
        if secs is None:
            continue
        at = kept(b, cuts) - 0.2          # from the cut, over the end of the streamed answer
        note = f"The reply took {secs:.0f} s on this 4-core CPU · the wait is cut"
        vf.append(f"drawtext=fontfile='{FONT}':text='{dt(note)}':fontsize=24:fontcolor=0xffffff:box=1:boxcolor=0x1e293b@0.88:"
                  f"boxborderw=14:x=(w-text_w)/2:y=26:enable='between(t,{at:.2f},{at + NOTE_SECONDS:.2f})'")
    inputs, mix = [], []
    for k, (s, wav) in enumerate(placed):
        inputs += ["-i", wav]
        ms = int(s * 1000)
        mix.append(f"[{k + 1}:a]adelay={ms}|{ms}[a{k}]")
    if placed:
        mix.append("".join(f"[a{k}]" for k in range(len(placed))) + f"amix=inputs={len(placed)}:normalize=0,apad[voice]")
    else:
        inputs += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono"]
        mix.append("[1:a]anull[voice]")
    graph = ";".join(parts + [chain, f"[cat]{','.join(vf)}[v]"] + mix)
    run([FFMPEG, "-y", "-loglevel", "error", "-i", str(raw), *inputs, "-filter_complex", graph, "-map", "[v]", "-map", "[voice]",
         "-t", f"{final_len:.3f}", "-r", "25", "-c:v", "libx264", "-preset", "slow", "-crf", "26", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "96k", "-ar", "44100", "-ac", "1", "-movflags", "+faststart", str(WORK / f"{sid}.mp4")])
    return final_len


def title_card(text: str, number: int, path: Path) -> None:
    vf = (f"drawtext=fontfile='{FONT}':text='{dt(text)}':fontcolor=0xe6e8f0:fontsize=46:x=(w-text_w)/2:y=(h-text_h)/2-24,"
          f"drawtext=fontfile='{FONT}':text='{dt(f'Cognitive Companion · local AI · {number:02d}')}':fontcolor=0x9aa1b8:"
          f"fontsize=22:x=(w-text_w)/2:y=(h-text_h)/2+42")
    run([FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c=0x0f1220:s={W}x{H}:d={CARD_SECONDS}:r=25",
         "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-vf", vf, "-t", f"{CARD_SECONDS}",
         "-c:v", "libx264", "-preset", "slow", "-crf", "26", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k",
         "-ar", "44100", "-ac", "1", str(path)])


def join() -> None:
    index = json.loads((WORK / "index.json").read_text(encoding="utf-8"))
    made = [index[s["id"]] for s in SCENES if s["id"] in index and (WORK / f"{s['id']}.mp4").exists()]
    listing, cues, clock = [], [], 0.0
    for n, m in enumerate(made, 1):
        if m["id"] != "intro":
            card = WORK / f"card-{m['id']}.mp4"
            title_card(m["title"], n - 1, card)
            listing.append(card)
            clock += CARD_SECONDS
        for a, b, text in read_srt(WORK / f"{m['id']}.srt"):
            cues.append((clock + a, clock + b, text))
        listing.append(WORK / f"{m['id']}.mp4")
        clock += m["seconds"]
    concat = WORK / "concat.txt"
    concat.write_text("\n".join(f"file '{str(p).replace(chr(92), '/')}'" for p in listing), encoding="utf-8")
    OUT.mkdir(parents=True, exist_ok=True)
    final = OUT / f"{STEM}.mp4"
    run([FFMPEG, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(concat), "-c", "copy",
         "-movflags", "+faststart", str(final)])
    write_captions(OUT / STEM, cues)
    print(f"\n  {final.relative_to(ROOT)}  {clock / 60:.1f} min, {final.stat().st_size / 1_048_576:.1f} MB, {len(cues)} captions")


def record(args) -> int:
    """Record the scenes (the fixed narration is spoken first, as it sets each beat's length), then encode and join
    them unless a live scene's narration is still to be written."""
    from playwright.sync_api import sync_playwright

    scenes = chosen(args)
    audio = {}
    if not args.rehearse:
        lines = narration_lines(scenes, live=False)
        print(f"  speaking {len(lines)} lines with {VOICE}...")
        audio = speak_all(lines)
    failed = 0
    with sync_playwright() as pw:
        for scene in scenes:
            proc = None
            if scene["config"]:
                warm(MODEL_OF[scene["config"]])
                proc = start_platform("ollama", CONFIGS[scene["config"]])
            try:
                timing, errors = record_scene(pw, scene, audio, args.rehearse)
            finally:
                if proc:
                    stop_platform(proc)
            failed += bool(errors)
            replies = ", ".join(f"{r}s" for r in timing["replies"])
            print(f"  [{'ok ' if not errors else 'ERR'}] {scene['id']:<9} {timing['length']:6.1f}s recorded  "
                  f"{('replies ' + replies) if replies else ''}", flush=True)
            for e in errors[:5]:
                print(f"        {e}")
    if args.rehearse:
        print(f"\n  rehearsal screenshots in {WORK}\\<scene>\\beat-NN.png")
        return 1 if failed else 0
    missing = [k for k, v in LIVE_LINES.items() if not v.strip()]
    if missing:
        print(f"\n  Recorded. Now write LIVE_LINES {missing} from <scene>\\replies.txt, then run --encode-only.")
        return 1 if failed else 0
    encode_all(args)
    return 1 if failed else 0


def chosen(args):
    wanted = [w.strip() for w in args.only.split(",")] if args.only else None
    return [s for s in SCENES if not wanted or s["id"] in wanted]


def encode_all(args) -> None:
    """Speak every line (live ones included), encode the recorded scenes, and join them."""
    scenes = [s for s in chosen(args) if (WORK / s["id"] / "timing.json").exists()]
    missing = [k for k in (t[1:] for s in scenes for t, _, _ in s["beats"] if t.startswith("@")) if not LIVE_LINES[k].strip()]
    if missing:
        raise SystemExit(f"Write the narration for {missing} in LIVE_LINES first.")
    audio = speak_all(narration_lines(scenes))
    print(f"  {sum(d for _, d in audio.values()) / 60:.1f} min of speech at {SPEED}x")
    index_path = WORK / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else {}
    for scene in scenes:
        timing = json.loads((WORK / scene["id"] / "timing.json").read_text(encoding="utf-8"))
        seconds = encode_scene(scene, timing, audio)
        index[scene["id"]] = {"id": scene["id"], "title": scene["title"], "seconds": round(seconds, 2)}
        print(f"  encoded {scene['id']:<9} {seconds:6.1f}s")
    index_path.write_text(json.dumps(index, indent=2), encoding="utf-8")
    join()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--prepare", action="store_true")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--rehearse", action="store_true")
    ap.add_argument("--only", default="")
    ap.add_argument("--encode-only", action="store_true")
    ap.add_argument("--join-only", action="store_true")
    args = ap.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    if args.prepare:
        prepare()
        return 0
    if args.probe:
        probe()
        return 0
    if args.join_only:
        join()
        return 0
    if args.encode_only:
        encode_all(args)
        return 0
    return record(args)


if __name__ == "__main__":
    raise SystemExit(main())
