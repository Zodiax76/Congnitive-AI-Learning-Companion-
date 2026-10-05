"""Section 13 live walkthrough: the study guide and Anki downloads from the lesson page."""
import json
import os
import time

from playwright.sync_api import sync_playwright

BASE = os.environ.get("BASE", "http://127.0.0.1:8200")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots-p13")
os.makedirs(OUT, exist_ok=True)
errors, notes = [], {}

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_context(viewport={"width": 1366, "height": 900}, accept_downloads=True).new_page()
    page.on("console", lambda m: m.type == "error" and "401" not in m.text and errors.append(m.text))
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(BASE); page.click("text=Create account")
    page.fill("#u", f"guide{int(time.time()) % 100000}"); page.fill("#d", "Guide Reader"); page.fill("#p", "secret123")
    page.click("button:has-text('Create account')"); page.wait_for_selector("#lessons")
    page.click("[data-add=sample]"); page.click("#sample-btn")
    t0 = time.time()
    while page.locator(".lesson-card .badge.ready").count() < 1 and time.time() - t0 < 180:
        time.sleep(0.5)
    page.click(".lesson-card >> nth=0"); page.wait_for_selector("#lesson-panel .kv")
    page.click(".tabs a[data-tab=report]"); page.wait_for_selector("a[href$='study-guide.pdf']")
    notes["report tab buttons"] = [t.strip() for t in page.locator("#lesson-panel .row .btn").all_inner_texts()]
    page.screenshot(path=os.path.join(OUT, "01-report-tab.png"))
    for selector, name in [("#lesson-panel a[href$='study-guide.pdf']", "guide.pdf"), ("#lesson-panel a[href$='flashcards.apkg']", "deck.apkg"),
                           ("#lesson-panel a[href$='flashcards.txt']", "cards.txt")]:
        with page.expect_download() as dl:
            page.click(selector)
        path = os.path.join(OUT, name)
        dl.value.save_as(path)
        notes[name] = {"suggested": dl.value.suggested_filename, "bytes": os.path.getsize(path)}
    browser.close()

print(json.dumps(notes, indent=1, ensure_ascii=False))
print("ERRORS:", json.dumps(errors, indent=1))
