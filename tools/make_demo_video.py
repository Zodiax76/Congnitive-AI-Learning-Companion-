"""Record the narrated demo video of Cognitive Companion.

    python tools/make_demo_video.py --base http://127.0.0.1:8200 --user priya --password ... --out docs/video

What it does:
1. narration: each scene's text is spoken by Windows' speech synthesiser (System.Speech), then sped
   up to 1.5x with ffmpeg's atempo (pitch stays natural);
2. recording: Chromium (Playwright) walks through the running platform scene by scene, at 1280x720
   in the dark theme, with a visible pointer; each scene lasts as long as its narration;
3. assembly: the narration clips are placed at their scenes' start times, subtitles are written as
   an .srt and burned in on a semi-transparent band, and everything is encoded as H.264/AAC MP4.

Needs: Playwright with Chromium, ffmpeg (FFMPEG env var or on PATH), Windows for the voice, and a
platform with a prepared account (two learners, lessons analysed, a shared lesson and a message).
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import wave
from pathlib import Path

SPEED = 1.5
W, H = 1280, 720

SCENES = [
    ("title", "This is Cognitive Companion: a privacy-preserving learning platform that runs entirely on your own computer, "
              "built as an MSc IT project."),
    ("library", "A learner signs in and sees their library. Lectures come from YouTube, from audio and video recordings, "
                "or from PDFs, and everything is processed locally."),
    ("overview", "Opening a lesson shows its transcript beside the study kit. The local AI, Gemma 3, writes a summary, "
                 "the key concepts with their importance, and points back to the moment each one is explained."),
    ("chapters", "Chapters follow where the material changes topic, and each links to the questions and flashcards that test it."),
    ("quiz", "Quizzes cover all six levels of Bloom's taxonomy, from remembering to creating. Each answer is marked, "
             "with an explanation and its source."),
    ("adaptive", "Adaptive practice climbs each concept's Bloom ladder, one level at a time, and shows why it chose the next question."),
    ("cards", "Flashcards are scheduled with the SM-2 spaced repetition algorithm, so each card returns just before you would forget it."),
    ("chat", "Learners can chat with the lecture. Every answer is built from retrieved passages, cites its sources, "
             "and questions the material doesn't cover are declined."),
    ("map", "The knowledge map turns each lesson into a tree of topics, key concepts and terms. Select an idea to see its "
            "definition, the moment it's explained, and how it links to the rest."),
    ("review", "Today's review gathers the due cards from every lesson, with the week's forecast."),
    ("dashboard", "The dashboard tracks study time, quiz accuracy, retention, weak concepts, and what to revise next."),
    ("share", "Lessons can be shared with connections or study groups, choosing exactly what they get and what they may do."),
    ("messages", "Private messages can point at a moment in a lecture, so a question arrives with its context."),
    ("export", "Everything exports: a study guide with references, the lecture report, notes, transcripts, and Anki decks."),
    ("privacy", "Privacy is built in. Lecture text is encrypted at rest, every kind of data is classified, "
                "and the AI is checked to run on this machine."),
    ("admin", "Administrators get live monitoring, and a trace that follows one request through every service, "
              "the queue, the vector database and the language model."),
    ("end", "Cognitive Companion: local AI, grounded answers, and measurable learning. Thank you for watching."),
]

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

CARD = """<html><body style="margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
  background:radial-gradient(circle at 30% 20%,#312e81,#0f1220 60%);font-family:'Segoe UI',system-ui,sans-serif;color:#fff">
  <div style="text-align:center;max-width:900px">
    <div style="font-size:72px">🧠</div>
    <h1 style="font-size:56px;margin:.2em 0">{title}</h1>
    <p style="font-size:26px;color:#c7d2fe;margin:.4em 0">{sub}</p>
    <p style="font-size:18px;color:#a5b4fc;margin-top:1.4em">{foot}</p>
  </div></body></html>"""


def ffmpeg() -> str:
    exe = os.environ.get("FFMPEG") or shutil.which("ffmpeg")
    if not exe:
        raise SystemExit("ffmpeg not found: set FFMPEG to its path")
    return exe


def narrate(work: Path) -> list[dict]:
    """Speak each scene (System.Speech), speed it up to 1.5x, and measure it."""
    texts = work / "texts.json"
    texts.write_text(json.dumps([t for _, t in SCENES]), encoding="utf-8")
    script = f"""Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$v = $s.GetInstalledVoices() | Where-Object {{ $_.VoiceInfo.Name -like '*Zira*' }} | Select-Object -First 1
if ($v) {{ $s.SelectVoice($v.VoiceInfo.Name) }}
$texts = Get-Content -Raw -Encoding UTF8 '{texts}' | ConvertFrom-Json
for ($i = 0; $i -lt $texts.Count; $i++) {{
  $s.SetOutputToWaveFile(('{work}\\raw' + $i + '.wav'))
  $s.Speak($texts[$i])
}}
$s.Dispose()"""
    subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True, timeout=600)
    clips = []
    for i, (name, text) in enumerate(SCENES):
        fast = work / f"voice{i}.wav"
        subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-i", str(work / f"raw{i}.wav"), "-filter:a", f"atempo={SPEED}",
                        "-ar", "44100", "-ac", "2", str(fast)], check=True)
        with wave.open(str(fast)) as w:
            clips.append({"scene": name, "text": text, "file": fast, "seconds": w.getnframes() / w.getframerate()})
    return clips


def srt_time(t: float) -> str:
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h):02d}:{int(m):02d}:{int(s):02d},{int(round((s - int(s)) * 1000)):03d}"


def subtitles(clips: list[dict]) -> str:
    """Each scene's narration in short lines, timed in proportion to their length."""
    out, n = [], 1
    for c in clips:
        parts, cur = [], ""
        for word in c["text"].split():
            if len(cur) + len(word) > 70 or (cur.endswith((".", ",", ":")) and len(cur) > 35):
                parts.append(cur.strip()); cur = ""
            cur += " " + word
        parts.append(cur.strip())
        total = sum(len(p) for p in parts)
        t = c["start"]
        for p in parts:
            d = c["seconds"] * len(p) / total
            out.append(f"{n}\n{srt_time(t)} --> {srt_time(t + d)}\n{p}\n")
            n += 1
            t += d
    return "\n".join(out)


def record(args, clips: list[dict], work: Path) -> Path:
    from playwright.sync_api import sync_playwright

    ids = json.loads(Path(args.ids).read_text()) if args.ids else {}
    base = args.base
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": W, "height": H}, color_scheme="dark", record_video_dir=str(work),
                                  record_video_size={"width": W, "height": H})
        ctx.add_init_script(CURSOR_JS)
        page = ctx.new_page()
        t0 = time.time()

        def move_click(locator, pause=0.35):
            locator.scroll_into_view_if_needed()
            b = locator.bounding_box()
            page.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2, steps=18)
            time.sleep(pause)
            page.mouse.click(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)

        def glide(x, y):
            page.mouse.move(x, y, steps=20)

        def scroll(selector, dy, steps=6):
            for _ in range(steps):
                page.evaluate(f"(document.querySelector({json.dumps(selector)}) || document.scrollingElement).scrollBy(0, {dy / steps})")
                time.sleep(0.12)

        def tab(name):
            move_click(page.locator(f".tabs a[data-tab={name}]"))
            page.wait_for_selector("#lesson-panel > *")
            time.sleep(0.6)

        lesson = f"{base}/#/lesson/{ids.get('ml')}"

        def act(name):
            if name == "title":
                page.set_content(CARD.format(title="Cognitive Companion", sub="A privacy-preserving, locally deployed cognitive learning platform",
                                             foot="Local AI · retrieval with citations · Bloom's taxonomy · spaced repetition · knowledge graphs · collaboration"))
            elif name == "library":
                page.goto(base); page.wait_for_selector("#u")
                page.locator("#u").type(args.user, delay=60); page.locator("#p").type(args.password, delay=40)
                move_click(page.locator("#auth-form button")); page.wait_for_selector(".lesson-card")
                time.sleep(0.8); glide(500, 420); glide(900, 430)
            elif name == "overview":
                move_click(page.locator(".lesson-card", has_text="Machine Learning")); page.wait_for_selector("#lesson-panel .kv")
                time.sleep(1.2); scroll("#lesson-panel", 500)
            elif name == "chapters":
                tab("chapters"); scroll("#lesson-panel", 300)
            elif name == "quiz":
                tab("quiz")
                q = page.locator("#lesson-panel .q").first
                if q.locator(".opts button").count():
                    move_click(q.locator(".opts button").nth(1))
            elif name == "adaptive":
                tab("adaptive")
            elif name == "cards":
                tab("cards"); time.sleep(0.8)
                move_click(page.locator("#flash")); time.sleep(1.4)
                move_click(page.locator("#grades button[data-g=good]"))
            elif name == "chat":
                tab("chat"); time.sleep(0.6)
                page.evaluate("document.querySelector('#chat-log')?.scrollTo(0, 99999)")
                glide(820, 420)
            elif name == "map":
                page.goto(base + "/#/graph"); page.wait_for_selector(".kmap .tnode"); time.sleep(1)
                topic = page.locator(".tnode.kind-topic").first
                move_click(topic); time.sleep(0.8)
                concept = page.locator(".tnode.kind-concept").first
                move_click(concept); time.sleep(1.2)
                move_click(page.locator("[data-act=in]")); time.sleep(0.4); move_click(page.locator("[data-act=in]"))
            elif name == "review":
                page.goto(base + "/#/review"); page.wait_for_selector("#review-stats"); time.sleep(0.8)
                move_click(page.locator("#flash")); time.sleep(1.0)
            elif name == "dashboard":
                page.goto(base + "/#/dashboard"); page.wait_for_selector(".tiles"); time.sleep(1.2)
                scroll(None, 700, 10)
            elif name == "share":
                page.goto(lesson + "/share"); page.wait_for_selector("#share-form"); time.sleep(0.8); scroll(None, 300)
            elif name == "messages":
                page.goto(f"{base}/#/messages/{ids.get('rahul_id')}"); page.wait_for_selector("#dm-log .ref-card"); time.sleep(0.8)
                glide(760, 420)
            elif name == "export":
                page.goto(lesson + "/report"); page.wait_for_selector("a[href$='study-guide.pdf']"); time.sleep(0.8)
                glide(600, 260); glide(900, 260)
            elif name == "privacy":
                page.goto(base + "/#/privacy"); page.wait_for_selector(".chain"); time.sleep(1.2); scroll(None, 900, 12)
            elif name == "admin":
                page.goto(base + "/#/admin"); page.wait_for_selector("[data-admin=monitoring]")
                move_click(page.locator("[data-admin=monitoring]")); page.wait_for_selector("#admin-panel .tiles"); time.sleep(2.5)
                move_click(page.locator("[data-admin=trace]")); page.wait_for_selector("#trace-form")
                upload = page.locator("tr:has-text('/api/lessons/upload') [data-trace]")
                (upload.first if upload.count() else page.locator("[data-trace]").first).click()
                page.wait_for_selector(".trace-row"); time.sleep(0.6)
            elif name == "end":
                page.set_content(CARD.format(title="Cognitive Companion", sub="Local AI · grounded answers · measurable learning",
                                             foot="github.com/Zodiax76/Congnitive-AI-Learning-Companion-"))

        for c in clips:
            c["start"] = time.time() - t0
            act(c["scene"])
            left = c["seconds"] + 0.6 - (time.time() - t0 - c["start"])
            if left > 0:
                time.sleep(left)
            print(f"  {c['scene']:<10} {c['start']:6.1f}s  narration {c['seconds']:.1f}s", flush=True)
        clips.append({"end": time.time() - t0})
        video = Path(page.video.path())
        ctx.close(); browser.close()
    return video


def assemble(clips, video: Path, out: Path, work: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    total = clips.pop()["end"]
    srt = out / "cognitive-companion-demo.srt"
    srt.write_text(subtitles(clips), encoding="utf-8")
    inputs, filters = [], []
    for i, c in enumerate(clips):
        inputs += ["-i", str(c["file"])]
        ms = int(c["start"] * 1000)
        filters.append(f"[{i + 1}:a]adelay={ms}|{ms}[a{i}]")
    mix = "".join(f"[a{i}]" for i in range(len(clips))) + f"amix=inputs={len(clips)}:normalize=0[voice]"
    style = ("FontName=Segoe UI,FontSize=17,PrimaryColour=&H00FFFFFF,OutlineColour=&H70000000,BackColour=&H70000000,"
             "BorderStyle=3,Outline=6,Shadow=0,MarginV=22,Alignment=2")
    srt_arg = str(srt).replace("\\", "/").replace(":", "\\:")
    target = out / "cognitive-companion-demo.mp4"
    subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-i", str(video), *inputs,
                    "-filter_complex", ";".join(filters + [mix]) + f";[0:v]subtitles='{srt_arg}':force_style='{style}'[v]",
                    "-map", "[v]", "-map", "[voice]", "-t", f"{total:.2f}", "-c:v", "libx264", "-preset", "slow", "-crf", "24",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(target)], check=True)
    print(f"Written: {target} ({target.stat().st_size / 2**20:.1f} MB, {total:.0f} s) and {srt.name}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="http://127.0.0.1:8200")
    ap.add_argument("--user", default="priya")
    ap.add_argument("--password", required=True)
    ap.add_argument("--ids", help="JSON with the demo lesson ids: {ml, net, rahul_id}")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[1] / "docs" / "video"))
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        clips = narrate(work)
        print(f"narration: {sum(c['seconds'] for c in clips):.0f} s at {SPEED}x", flush=True)
        video = record(a, clips, work)
        assemble(clips, video, Path(a.out), work)
