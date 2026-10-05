"""Sections 7-9 live walkthrough: adaptive practice, Today's Review, knowledge graphs, related concepts."""
import json
import os
import time

from playwright.sync_api import sync_playwright

BASE = os.environ.get("BASE", "http://127.0.0.1:8200")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots-p789")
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
    page.fill("#u", f"p789{int(time.time()) % 100000}"); page.fill("#d", "Sections Seven to Nine"); page.fill("#p", "secret123")
    page.click("button:has-text('Create account')"); page.wait_for_selector("#lessons")
    for _ in range(2):
        page.click("[data-add=sample]"); page.click("#sample-btn"); time.sleep(1)
    t0 = time.time()
    while page.locator(".lesson-card .badge.ready").count() < 2 and time.time() - t0 < 180:
        time.sleep(0.5)
    page.click(".lesson-card >> nth=0"); page.wait_for_selector("#lesson-panel .kv")
    import re
    lesson_url = re.search(r".*#/lesson/\d+", page.url).group(0)

    # ---- §7 adaptive
    page.click(".tabs a[data-tab=adaptive]"); page.wait_for_selector("table.ladder")
    notes["adaptive first reason"] = page.inner_text(".reason")
    notes["ladder rows"] = page.locator("table.ladder tbody tr").count()
    for step in range(4):
        box = page.locator("#lesson-panel .q")
        if box.locator(".opts button").count():
            box.locator(".opts button").first.click()
        else:
            box.locator("form.typed textarea").fill("a model learns parameters from data")
            box.locator("form.typed button").click()
        page.wait_for_selector("#next-q", state="visible", timeout=30000)
        page.click("#next-q"); page.wait_for_selector("table.ladder"); time.sleep(0.4)
        notes[f"adaptive reason {step + 2}"] = page.inner_text(".reason") if page.locator(".reason").count() else page.inner_text("#lesson-panel")[:80]
    notes["ladder cells in progress"] = page.locator("table.ladder td.lv.learning, table.ladder td.lv.mastered").count()
    page.screenshot(path=os.path.join(OUT, "01-adaptive.png"), full_page=True)

    # ---- §8 flashcards deck + Today's Review
    page.click(".tabs a[data-tab=cards]"); page.wait_for_selector(".kv.deck")
    notes["deck tiles"] = page.inner_text(".kv.deck").replace("\n", " ")
    page.click("#flash"); time.sleep(0.4); page.click("#grades button[data-g=good]"); time.sleep(0.6)
    page.goto(BASE + "/#/review"); page.wait_for_selector("#review .kv.deck")
    notes["review tiles"] = page.inner_text("#review .kv.deck").replace("\n", " ")
    notes["forecast bars"] = page.locator(".forecast .bar").count()
    page.click("#flash"); time.sleep(0.4); page.click("#grades button[data-g=easy]"); time.sleep(0.6)
    notes["review queue after one"] = page.inner_text("#review-card .row").split("·")[0]
    page.screenshot(path=os.path.join(OUT, "02-review.png"), full_page=True)

    # ---- §9 graphs
    page.goto(lesson_url + "/graph"); page.wait_for_selector("svg.graph")
    notes["lesson graph nodes"] = page.locator("svg.graph .node").count()
    notes["edge filters"] = page.inner_text(".graph-filters").replace("\n", " | ")
    page.locator(".graph-filters input[data-rel='related to']").uncheck(); time.sleep(0.4)
    notes["nodes without related-to"] = page.locator("svg.graph .node").count()
    page.locator("svg.graph .node").first.click(); time.sleep(0.3)
    notes["node info"] = page.inner_text(".graph-info")[:200]
    page.screenshot(path=os.path.join(OUT, "03-lesson-graph.png"), full_page=True)
    page.goto(BASE + "/#/graph"); page.wait_for_selector("svg.graph")
    notes["library graph intro"] = page.inner_text("#kg p.muted")
    notes["shared nodes"] = page.locator("svg.graph .node.shared").count()
    page.screenshot(path=os.path.join(OUT, "04-library-graph.png"), full_page=True)

    # ---- related concepts in chat
    page.goto(lesson_url + "/chat"); page.wait_for_selector("#chat-form")
    page.fill("#chat-form input", "Why is overfitting a problem?"); page.click("#chat-form button")
    page.wait_for_selector("#chat-log .msg.ai .sources", timeout=30000); time.sleep(0.5)
    notes["chat footer"] = " / ".join(page.locator("#chat-log .msg.ai").last.locator(".sources").all_inner_texts())

    phone = browser.new_context(viewport={"width": 390, "height": 844}, storage_state=page.context.storage_state()).new_page()
    watch(phone, "phone")
    for name, url, sel in [("adaptive", lesson_url + "/adaptive", "table.ladder"), ("review", BASE + "/#/review", "#review .kv"),
                           ("graph", BASE + "/#/graph", "svg.graph")]:
        phone.goto(url); phone.wait_for_selector(sel); time.sleep(0.5)
        notes[f"phone {name} overflow px"] = phone.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    browser.close()

print(json.dumps(notes, indent=1, ensure_ascii=False))
print("ERRORS:", json.dumps(errors, indent=1))
