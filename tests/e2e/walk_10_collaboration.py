"""Section 10 live walkthrough: selective sharing, profiles, blocking, lesson references in messages."""
import json
import os
import re
import time

from playwright.sync_api import sync_playwright

BASE = os.environ.get("BASE", "http://127.0.0.1:8200")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots-p10")
os.makedirs(OUT, exist_ok=True)
errors, notes = [], {}
stamp = int(time.time()) % 100000


def watch(page, who):
    page.on("console", lambda m: m.type == "error" and "401" not in m.text and errors.append(f"{who} console: {m.text}"))
    page.on("pageerror", lambda e: errors.append(f"{who} pageerror: {e}"))
    page.on("dialog", lambda d: d.accept())


def register(browser, name, display):
    page = browser.new_context(viewport={"width": 1366, "height": 900}).new_page()
    watch(page, name)
    page.goto(BASE); page.click("text=Create account")
    page.fill("#u", f"{name}{stamp}"); page.fill("#d", display); page.fill("#p", "secret123")
    page.click("button:has-text('Create account')"); page.wait_for_selector("#lessons")
    return page, page.evaluate("fetch('/api/me').then(r => r.json()).then(j => j.id)")


def shot(page, name):
    page.screenshot(path=os.path.join(OUT, name), full_page=True)


with sync_playwright() as p:
    browser = p.chromium.launch()
    owner, owner_id = register(browser, "owner", "Priya Owner")
    rahul, rahul_id = register(browser, "rahul", "Rahul")
    eve, eve_id = register(browser, "eve", "Eve Stranger")

    owner.click("[data-add=sample]"); owner.click("#sample-btn")
    t0 = time.time()
    while owner.locator(".lesson-card .badge.ready").count() < 1 and time.time() - t0 < 180:
        time.sleep(0.5)
    owner.click(".lesson-card >> nth=0"); owner.wait_for_selector("#lesson-panel .kv")
    lesson_url = re.search(r".*#/lesson/\d+", owner.url).group(0)
    lesson_id = int(lesson_url.rsplit("/", 1)[1])

    # ---- connect: Rahul finds the owner by username, the owner accepts
    rahul.goto(BASE + "/#/community"); rahul.fill("#find-form input", f"owner{stamp}"); rahul.click("#find-form button")
    rahul.wait_for_selector("#find-results [data-connect]"); rahul.click("#find-results [data-connect]"); time.sleep(0.8)
    owner.goto(BASE + "/#/community"); owner.wait_for_selector("[data-accept]")
    notes["owner sees request"] = owner.inner_text("[data-accept] >> xpath=../..")[:80].replace("\n", " ")
    owner.click("[data-accept]"); time.sleep(0.8)

    # ---- share the quiz and flashcards only: view + interact
    owner.goto(lesson_url + "/share"); owner.wait_for_selector("#share-form")
    owner.select_option("#target", f"u{rahul_id}")
    for item in ["lecture", "summary", "notes", "report", "graph"]:
        owner.uncheck(f"#share-form input[name=item][value={item}]")
    notes["share perms offered"] = owner.locator("#share-form input[name=perm]").count()
    notes["share perms checked"] = [i.get_attribute("value") for i in owner.locator("#share-form input[name=perm]:checked").all()]
    shot(owner, "01-share-form.png")
    owner.click("#share-form button.primary"); owner.wait_for_selector("#access-list .share-row")
    notes["access list"] = owner.inner_text("#access-list .share-row").replace("\n", " | ")[:200]
    shot(owner, "02-access-list.png")

    # ---- Rahul sees only what was shared
    rahul.goto(BASE + f"/#/lesson/{lesson_id}"); rahul.wait_for_selector("#lesson-panel .kv")
    notes["rahul tabs"] = [a.get_attribute("data-tab") for a in rahul.locator(".tabs a[data-tab]").all()]
    notes["rahul source card"] = rahul.inner_text("#source-card")[:120]
    notes["rahul header buttons"] = rahul.locator(".lesson-layout").count() and rahul.inner_text("#app .row.spread .row").replace("\n", " ")
    shot(rahul, "03-rahul-lesson.png")
    rahul.goto(BASE + f"/#/lesson/{lesson_id}/notes"); rahul.wait_for_selector("#lesson-panel .kv")
    notes["notes tab falls back to"] = rahul.locator(".tabs a.active").get_attribute("data-tab")
    rahul.goto(BASE + f"/#/lesson/{lesson_id}/quiz"); rahul.wait_for_selector("#lesson-panel .q", timeout=15000)
    notes["rahul quiz questions"] = rahul.locator("#lesson-panel .q").count()

    # ---- the owner sends a message pointing at the third concept
    owner.goto(BASE + f"/#/messages/{rahul_id}"); owner.wait_for_selector("#dm-form")
    owner.click("#ref-toggle"); owner.wait_for_selector(f"#ref-picker select[name=lesson] option[value='{lesson_id}']", state="attached")
    owner.select_option("#ref-picker select[name=lesson]", str(lesson_id))
    owner.wait_for_selector("#ref-picker select[name=concept] option:nth-child(3)", state="attached")
    owner.fill("#dm-form input[name=m]", "Can you explain the third concept from the lecture?")
    owner.locator("#ref-picker input[name=loc]").fill(""); owner.locator("#ref-picker input[name=loc]").dispatch_event("change")
    time.sleep(0.8)
    notes["composer preview"] = owner.inner_text("#ref-preview")
    owner.click("#dm-form button.primary"); owner.wait_for_selector("#dm-log .ref-card")
    notes["sent card"] = owner.inner_text("#dm-log .ref-card").replace("\n", " | ")
    owner.click("#ref-toggle"); owner.select_option("#ref-picker select[name=lesson]", str(lesson_id))
    owner.locator("#ref-picker input[name=loc]").fill("1:05"); owner.locator("#ref-picker input[name=loc]").dispatch_event("change")
    time.sleep(0.6); owner.click("#dm-form button.primary"); time.sleep(1)
    notes["ref cards in thread"] = owner.locator("#dm-log .ref-card").count()
    shot(owner, "04-message-refs.png")

    rahul.goto(BASE + f"/#/messages/{owner_id}"); rahul.wait_for_selector("#dm-log .ref-card")
    notes["rahul ref cards"] = [c.replace("\n", " | ") for c in rahul.locator("#dm-log .ref-card").all_inner_texts()]
    shot(rahul, "05-rahul-messages.png")
    rahul.locator("#dm-log .ref-card a[data-jump-t]").last.click(); rahul.wait_for_selector("#lesson-panel .kv")
    notes["link opened"] = rahul.url.split("#")[1]

    # ---- profiles
    rahul.goto(BASE + "/#/profile"); rahul.wait_for_selector("#profile-form")
    rahul.fill("#inst", "Example University"); rahul.fill("#course", "MSc IT"); rahul.fill("#interests", "networking, machine learning")
    rahul.select_option("#vis", "connections"); rahul.click("#profile-form button"); time.sleep(0.8)
    shot(rahul, "06-profile.png")
    owner.goto(BASE + f"/#/person/{rahul_id}"); owner.wait_for_selector("#person-actions")
    notes["owner sees rahul"] = owner.inner_text("#app .card")[:300].replace("\n", " | ")
    shot(owner, "07-person.png")
    eve.goto(BASE + f"/#/person/{rahul_id}"); eve.wait_for_selector("#person-actions")
    notes["eve sees rahul"] = eve.inner_text("#app .card")[:200].replace("\n", " | ")

    # ---- blocking: Rahul blocks Eve, then unblocks
    rahul.goto(BASE + f"/#/person/{eve_id}"); rahul.wait_for_selector("[data-block]")
    rahul.click("[data-block]"); rahul.wait_for_selector("[data-unblock]")
    notes["after block"] = rahul.inner_text("#app .card .muted.small")
    eve.goto(BASE + f"/#/person/{rahul_id}"); time.sleep(1)
    notes["eve after block"] = eve.inner_text("#app")[:80]
    rahul.goto(BASE + "/#/community"); rahul.wait_for_selector("#people")
    notes["blocked list"] = rahul.inner_text("details summary.small") if rahul.locator("details summary.small").count() else "none"
    shot(rahul, "08-community-blocked.png")

    phone = browser.new_context(viewport={"width": 390, "height": 844}, storage_state=owner.context.storage_state()).new_page()
    watch(phone, "phone")
    for name, url, sel in [("share", lesson_url + "/share", "#share-form"), ("messages", BASE + f"/#/messages/{rahul_id}", "#dm-log"),
                           ("person", BASE + f"/#/person/{rahul_id}", "#person-actions"), ("profile", BASE + "/#/profile", "#profile-form")]:
        phone.goto(url); phone.wait_for_selector(sel); time.sleep(0.5)
        notes[f"phone {name} overflow px"] = phone.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    phone.goto(BASE + f"/#/messages/{rahul_id}"); phone.wait_for_selector("#dm-log"); phone.click("#ref-toggle"); time.sleep(0.4)
    notes["phone picker overflow px"] = phone.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    phone.screenshot(path=os.path.join(OUT, "09-phone-messages.png"), full_page=True)
    browser.close()

print(json.dumps(notes, indent=1, ensure_ascii=False))
print("ERRORS:", json.dumps(errors, indent=1))
