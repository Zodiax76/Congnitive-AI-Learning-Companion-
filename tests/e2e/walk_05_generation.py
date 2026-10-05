"""Section 5 live walkthrough: summaries, chapters → practice, every question type, flashcard levels."""
import json
import os
import time

from playwright.sync_api import sync_playwright

BASE = os.environ.get("BASE", "http://127.0.0.1:8200")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots-p5")
os.makedirs(OUT, exist_ok=True)
errors, notes = [], {}


def watch(page, who):
    page.on("console", lambda m: m.type == "error" and "401" not in m.text and errors.append(f"{who} console: {m.text}"))
    page.on("pageerror", lambda e: errors.append(f"{who} pageerror: {e}"))


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_context(viewport={"width": 1366, "height": 900}).new_page()
    watch(page, "desk")
    page.goto(BASE); page.click("text=Create account")
    page.fill("#u", f"p5tester{int(time.time()) % 100000}"); page.fill("#d", "Section Five"); page.fill("#p", "secret123")
    page.click("button:has-text('Create account')"); page.wait_for_selector("#lessons")
    page.click("[data-add=sample]"); page.click("#sample-btn")
    page.wait_for_selector(".lesson-card .badge.ready", timeout=120000)
    page.click(".lesson-card"); page.wait_for_selector("#lesson-panel .kv")
    notes["brief"] = page.inner_text(".brief")
    page.click("details.detailed summary")
    notes["detailed entries"] = page.evaluate("document.querySelectorAll('details.detailed p').length")
    page.screenshot(path=os.path.join(OUT, "01-overview.png"), full_page=True)

    page.click(".tabs a[data-tab=chapters]"); page.wait_for_selector(".chapter")
    notes["chapters"] = page.evaluate("[...document.querySelectorAll('.chapter')].map(c => c.querySelector('b').innerText + ' | ' + [...c.querySelectorAll('.small-btn')].map(b => b.innerText).join(' / '))")
    page.screenshot(path=os.path.join(OUT, "02-chapters.png"), full_page=True)
    page.click(".chapter >> nth=1 >> [data-practice]")
    page.wait_for_selector(".q")
    notes["quiz filtered to chapter 2"] = page.evaluate("({chosen: document.querySelector('#f-chap').value, shown: document.querySelectorAll('.q').length})")
    page.select_option("#f-chap", "")
    page.wait_for_selector(".q")
    notes["question types shown"] = page.evaluate("[...new Set([...document.querySelectorAll('.q')].map(q => q.dataset.type))]")

    def answer(kind, value):
        box = page.locator(f".q[data-type={kind}]").first
        if kind in ("fill_blank", "short_answer"):
            box.locator("form.typed [name=a]").fill(value)
            box.locator("form.typed button").click()
        else:
            box.locator(".opts button").nth(int(value)).click()
        box.locator(".why:not(.hidden)").wait_for(timeout=30000)
        return box.locator(".why").inner_text()[:220]

    notes["fill_blank wrong"] = answer("fill_blank", "quantum entanglement")
    notes["short_answer"] = answer("short_answer", "A model is a mathematical function with adjustable parameters that maps inputs to outputs.")
    notes["true_false"] = answer("true_false", 0)
    notes["mcq"] = answer("mcq", 0)
    notes["scenario"] = answer("scenario", 1)
    page.screenshot(path=os.path.join(OUT, "03-quiz.png"), full_page=True)
    page.select_option("#f-type", "fill_blank")
    notes["filter fill_blank"] = page.evaluate("[...document.querySelectorAll('.q')].map(q => q.dataset.type)")

    page.click(".tabs a[data-tab=cards]"); page.wait_for_selector("#flash")
    page.select_option("#c-level", "analyze"); page.wait_for_selector("#flash")
    notes["analyze card"] = page.inner_text("#flash .front")[:120]
    page.click("#flash"); time.sleep(0.4)
    notes["analyze card back"] = page.inner_text("#flash .back")[:200]
    page.screenshot(path=os.path.join(OUT, "04-cards.png"), full_page=True)

    page.click(".tabs a[data-tab=glossary]"); page.wait_for_selector("#gloss-list .list-row")
    notes["glossary row"] = page.inner_text("#gloss-list .list-row >> nth=0")
    page.click(".tabs a[data-tab=notes]"); page.wait_for_selector("#lesson-panel h2, #lesson-panel h1")
    notes["notes headings"] = page.evaluate("[...document.querySelectorAll('#lesson-panel h2')].map(h => h.innerText)")

    phone = browser.new_context(viewport={"width": 390, "height": 844}, storage_state=page.context.storage_state()).new_page()
    watch(phone, "phone")
    lesson_url = page.url.rsplit("/", 1)[0]
    for tab in ("overview", "chapters", "quiz", "cards"):
        phone.goto(f"{lesson_url}/{tab}"); phone.wait_for_selector("#lesson-panel > *"); time.sleep(0.8)
        notes[f"phone {tab} overflow px"] = phone.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    phone.screenshot(path=os.path.join(OUT, "05-phone-quiz.png"), full_page=True)
    browser.close()

print(json.dumps(notes, indent=1, ensure_ascii=False))
print("ERRORS:", json.dumps(errors, indent=1))
