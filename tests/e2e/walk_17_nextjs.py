"""Phase 17 live walkthrough of the Next.js app at /app: every page, two learners, both themes, phone width.

Needs a fresh platform (the first account becomes the administrator) with the web app built, e.g.
COMPANION_WEB_DIST=.next-test npm run build in web/, then the launcher with the same variable (README.md here).
"""
import json
import os
import sys
import time

from playwright.sync_api import sync_playwright

BASE = os.environ.get("BASE", "http://127.0.0.1:8200") + "/app"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots-p17")
os.makedirs(OUT, exist_ok=True)
errors, notes = [], {}
stamp = int(time.time()) % 100000


def watch(page, who):
    page.on("console", lambda m: m.type == "error" and "401" not in m.text and errors.append(f"{who} console: {m.text}"))
    page.on("pageerror", lambda e: errors.append(f"{who} pageerror: {e}"))


def shot(page, name):
    page.screenshot(path=os.path.join(OUT, f"{name}.png"), full_page=True)


def overflow(page, where):
    wide = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    if wide > 1:
        errors.append(f"{where}: {wide}px horizontal overflow at phone width")


def register(page, user, name):
    page.goto(f"{BASE}/login")
    page.click("button:has-text('Create account')")
    page.fill("[name=username]", user); page.fill("[name=display_name]", name); page.fill("[name=password]", "secret123")
    page.click("form button:has-text('Create account')")
    page.wait_for_url("**/library")


with sync_playwright() as p:
    browser = p.chromium.launch()
    a = browser.new_context(viewport={"width": 1366, "height": 900}).new_page(); watch(a, "A")
    b = browser.new_context(viewport={"width": 1366, "height": 900}, color_scheme="dark").new_page(); watch(b, "B")
    register(a, f"ann{stamp}", "Ann Admin")
    register(b, f"ben{stamp}", "Ben Learner")
    a.goto(f"{BASE}/login"); a.click("button:has-text('Create account')")
    notes["organisation code field"] = a.locator("[name=org_code]").count() == 1
    a.goto(f"{BASE}/library")

    # Library: add the sample lecture from the new add-material panel, and wait for it
    a.click("[role=tab]:has-text('sample')"); a.click("button:has-text('Add sample lecture')")
    a.wait_for_selector("text=READY", timeout=180000)
    shot(a, "01-library")
    a.click("ul a[href*='/lesson/']")
    a.wait_for_selector("nav[aria-label=Lesson]")
    lesson = a.url.rstrip("/").split("/")[-1]
    notes["tabs"] = a.locator("nav[aria-label=Lesson] a").all_inner_texts()
    notes["transcript lines"] = a.locator("[data-t]").count()
    a.locator("[data-t] button").nth(3).click()
    notes["seek highlights a line"] = a.locator("p.bg-accent-2[data-t]").count() == 1
    shot(a, "02-overview")

    for tab, ready in [("chapters", "ol li.card"), ("structure", "table"), ("notes", ".card"), ("glossary", "dl"),
                       ("report", "text=How this was generated"), ("explain", "textarea")]:
        a.goto(f"{BASE}/lesson/{lesson}/{tab}"); a.wait_for_selector(ready, timeout=30000); shot(a, f"03-{tab}")

    # Chapters → practice filters the quiz by chapter
    a.goto(f"{BASE}/lesson/{lesson}/chapters"); a.wait_for_selector("ol li.card")
    practice = a.locator("a:has-text('question')").first
    if practice.count():
        practice.click(); a.wait_for_selector("select[aria-label=Chapter]")
        notes["quiz chapter from link"] = a.input_value("select[aria-label=Chapter]")
        if not notes["quiz chapter from link"]:
            errors.append("a chapter's practice link didn't filter the quiz by that chapter")
    a.goto(f"{BASE}/lesson/{lesson}/quiz"); a.wait_for_selector("ol li.card")
    a.locator("ol li.card").filter(has=a.locator(".grid button")).first.locator(".grid button").first.click()
    a.wait_for_selector("[role=status]:has-text('Correct'), [role=status]:has-text('Not quite')")
    notes["quiz score"] = a.inner_text("b[aria-live]")
    shot(a, "04-quiz")

    a.goto(f"{BASE}/lesson/{lesson}/adaptive"); a.wait_for_selector("text=Your Bloom ladder")
    first = a.locator("li.card .grid button").first
    if first.count():
        first.click(); a.click("button:has-text('Next question')"); a.wait_for_selector("li.card")
    notes["ladder rows"] = a.locator("table tbody tr").count()

    a.goto(f"{BASE}/lesson/{lesson}/cards"); a.wait_for_selector(".flash[role=button]")
    a.click(".flash[role=button]"); a.click("button:has-text('Good')")
    notes["after grading"] = a.locator("text=/Next review in|See it again soon/").first.inner_text(timeout=15000)
    shot(a, "05-cards")

    a.goto(f"{BASE}/lesson/{lesson}/explain"); a.wait_for_selector("textarea")
    a.fill("textarea", "Machine learning lets a computer learn patterns from data instead of being programmed with rules.")
    a.click("button:has-text('Check my understanding')"); a.wait_for_selector("text=Model answer", timeout=60000)

    a.goto(f"{BASE}/lesson/{lesson}/glossary"); a.wait_for_selector("dl")
    a.fill("input[aria-label='Filter terms']", "zzzz"); a.wait_for_selector("text=No matching terms")

    a.goto(f"{BASE}/lesson/{lesson}/graph"); a.wait_for_selector(".kmap, .cg .empty", timeout=30000)
    a.click("[data-view=net]"); a.wait_for_selector("svg.graph.net, .cg .empty")
    notes["network nodes"] = a.locator("svg.graph.net .node").count()
    shot(a, "06-graph")

    # Connect: Ben finds Ann, Ann accepts (her badge shows the request), then shares the lesson with him
    b.goto(f"{BASE}/community"); b.fill("input[aria-label='Find people']", f"ann{stamp}"); b.click("button:has-text('Search')")
    b.click("button:has-text('Connect') >> nth=0")
    a.goto(f"{BASE}/community"); a.wait_for_selector("text=Connection requests")
    a.click("button:has-text('Accept')"); a.wait_for_selector("text=You have 1 connection")
    a.goto(f"{BASE}/lesson/{lesson}/share"); a.wait_for_selector("select[name=target]")
    a.click("form button:has-text('Share')"); a.wait_for_selector("text=Shared.")
    notes["grants"] = a.locator("ul li:has-text('Revoke')").count()
    shot(a, "07-share")

    # Messages with a lesson reference; Ben's page gets it live
    b.goto(f"{BASE}/messages")
    a.goto(f"{BASE}/messages"); a.click("ul a:has-text('Ben Learner')"); a.wait_for_selector("input[aria-label=Message]")
    a.click("button[aria-label='Attach a lesson reference']")
    a.wait_for_selector(f"select[aria-label=Lesson] option[value='{lesson}']", state="attached")
    a.select_option("select[aria-label=Lesson]", lesson); a.fill("input[aria-label='Time or page']", "1:00")
    a.fill("input[aria-label=Message]", "Have a look at this part"); a.click("form button:has-text('Send')")
    a.wait_for_selector("text=Have a look at this part")
    b.wait_for_selector("ul a:has-text('Ann Admin')", timeout=15000)
    b.click("ul a:has-text('Ann Admin')"); b.wait_for_selector("text=Open in the lesson")
    notes["reference link"] = b.get_attribute("a:has-text('Open in the lesson')", "href")
    b.click("a:has-text('Open in the lesson')"); b.wait_for_selector("nav[aria-label=Lesson]")
    time.sleep(3)   # the seek waits for the player; then the ?t= is dropped from the URL
    notes["reference seeks the transcript"] = b.locator("p.bg-accent-2[data-t]").count() == 1
    if not notes["reference seeks the transcript"]:
        errors.append("opening a message reference didn't seek the lesson")
    b.goto(f"{BASE}/messages"); b.click("ul a:has-text('Ann Admin')")
    shot(b, "08-messages-dark")

    # A study group with an /ask answered by the companion
    a.goto(f"{BASE}/community"); a.fill("input[name=name]", f"Revision {stamp}"); a.click("button:has-text('Create')")
    a.wait_for_url("**/group/*"); a.fill("input[aria-label=Message]", "/ask what is machine learning?"); a.click("button:has-text('Send')")
    a.wait_for_selector("text=🧠", timeout=60000)
    shot(a, "09-group")

    for path, ready in [("review", "text=Next 7 days"), ("graph", ".kmap, .cg"), ("dashboard", "text=Analytics"),
                        ("privacy", "text=Where your material is processed"), ("profile", "text=Your profile")]:
        a.goto(f"{BASE}/{path}"); a.wait_for_selector(ready, timeout=30000); shot(a, f"10-{path}")
    a.fill("textarea[name=bio]", "Studying ML"); a.click("button:has-text('Save')"); a.wait_for_selector("text=Saved.")

    for section in ["status", "monitoring", "queue", "users", "tenants", "audit", "logs", "trace"]:
        a.goto(f"{BASE}/admin/{section}"); a.wait_for_selector("nav[aria-label=Administration]")
        a.locator("text=Loading…").first.wait_for(state="detached", timeout=30000)   # the CSP forbids eval
    a.locator("a[href*='/admin/trace/']").first.click(); a.wait_for_selector("text=← Recent requests")
    notes["trace steps"] = a.locator("ol li").count()
    shot(a, "11-admin-trace")
    b.goto(f"{BASE}/admin/status"); b.wait_for_selector("text=Administrators only")

    # Phone width, in both themes
    for page, who in [(a, "A light"), (b, "B dark")]:
        page.set_viewport_size({"width": 390, "height": 844})
        for path in ["library", f"lesson/{lesson}", f"lesson/{lesson}/quiz", "community", "messages", "dashboard", "review"]:
            page.goto(f"{BASE}/{path}"); page.wait_for_load_state("networkidle"); overflow(page, f"{who} /{path}")
    shot(b, "12-phone-dark")
    browser.close()

print(json.dumps(notes, indent=1, ensure_ascii=False))
print("ERRORS:", json.dumps(errors, indent=1) if errors else "none")
sys.exit(1 if errors else 0)
