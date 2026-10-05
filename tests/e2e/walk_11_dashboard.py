"""Section 11 live walkthrough: the personal dashboard, fed by real study in the browser."""
import json
import os
import time

from playwright.sync_api import sync_playwright

BASE = os.environ.get("BASE", "http://127.0.0.1:8200")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots-p11")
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
    page.fill("#u", f"dash{int(time.time()) % 100000}"); page.fill("#d", "Dashboard Learner"); page.fill("#p", "secret123")
    page.click("button:has-text('Create account')"); page.wait_for_selector("#lessons")

    page.click("nav.main a[data-nav=dashboard]"); page.wait_for_selector(".tiles")
    notes["empty tiles"] = page.inner_text(".tiles").replace("\n", " | ")
    notes["empty recommended"] = page.inner_text(".card:has(h3:text('Recommended revision'))")[:120]

    page.goto(BASE + "/#/library"); page.wait_for_selector("#lessons")
    page.click("[data-add=sample]"); page.click("#sample-btn")
    t0 = time.time()
    while page.locator(".lesson-card .badge.ready").count() < 1 and time.time() - t0 < 180:
        time.sleep(0.5)
    page.click(".lesson-card >> nth=0"); page.wait_for_selector("#lesson-panel .kv")

    # Study in the browser: stay on the lesson with input for a heartbeat, answer questions, review a card
    for _ in range(3):
        page.mouse.move(400, 400); time.sleep(11); page.mouse.move(420, 420)
    time.sleep(2)
    page.click(".tabs a[data-tab=quiz]"); page.wait_for_selector("#lesson-panel .q")
    answered = 0
    for i in range(page.locator("#lesson-panel .q").count()):
        q = page.locator("#lesson-panel .q").nth(i)
        if q.locator(".opts button").count() and answered < 6:
            q.locator(".opts button").nth(answered % 2).click(); answered += 1; time.sleep(0.3)
    notes["answered"] = answered
    page.click(".tabs a[data-tab=cards]"); page.wait_for_selector(".kv.deck")
    page.click("#flash"); time.sleep(0.4); page.click("#grades button[data-g=good]"); time.sleep(0.6)

    page.click("nav.main a[data-nav=dashboard]"); page.wait_for_selector(".tiles"); time.sleep(0.5)
    notes["tiles"] = page.inner_text(".tiles").replace("\n", " | ")
    for h in ["Recommended revision", "Weak concepts", "Recent lectures", "Recent quizzes", "Upcoming reviews", "Learning progress",
              "Learning consistency", "Question difficulty", "Cognitive level", "Flashcard retention", "Revision frequency",
              "Topic completion"]:
        box = page.locator(f".card:has(h3:text-is('{h}'))")
        notes[h] = box.inner_text()[:160].replace("\n", " | ") if box.count() else "MISSING"
    notes["learning time bars"] = page.locator(".card:has(h3:text('Learning time')) .col").count()
    notes["active day cells"] = page.locator(".days span.on").count()
    page.screenshot(path=os.path.join(OUT, "01-dashboard.png"), full_page=True)
    page.locator(".rec a").first.click(); time.sleep(0.8)
    notes["first recommendation opens"] = page.url.split("#")[1]

    page.goto(BASE + "/#/progress"); page.wait_for_selector(".tiles")
    notes["old #/progress shows"] = page.inner_text("h1")

    phone = browser.new_context(viewport={"width": 390, "height": 844}, storage_state=page.context.storage_state()).new_page()
    watch(phone, "phone")
    phone.goto(BASE + "/#/dashboard"); phone.wait_for_selector(".tiles"); time.sleep(0.5)
    notes["phone overflow px"] = phone.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    phone.screenshot(path=os.path.join(OUT, "02-phone.png"), full_page=True)
    browser.close()

print(json.dumps(notes, indent=1, ensure_ascii=False))
print("ERRORS:", json.dumps(errors, indent=1))
