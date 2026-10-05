"""Section 12 live walkthrough: organisations, courses, the privacy page, data export and account deletion."""
import json
import os
import re
import time

from playwright.sync_api import sync_playwright

BASE = os.environ.get("BASE", "http://127.0.0.1:8200")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots-p12")
os.makedirs(OUT, exist_ok=True)
errors, notes = [], {}
stamp = int(time.time()) % 100000


def watch(page, who):
    page.on("console", lambda m: m.type == "error" and "401" not in m.text and errors.append(f"{who} console: {m.text}"))
    page.on("pageerror", lambda e: errors.append(f"{who} pageerror: {e}"))
    page.on("dialog", lambda d: d.accept())


def register(browser, name, code="", fixed=False):
    page = browser.new_context(viewport={"width": 1366, "height": 900}).new_page()
    watch(page, name)
    username = name if fixed else f"{name}{stamp}"
    page.goto(BASE); page.click("text=Create account")
    page.fill("#u", username); page.fill("#d", name.title()); page.fill("#p", "secret123")
    if code:
        page.fill("#org", code)
    page.click("button:has-text('Create account')"); time.sleep(1)
    if page.locator("#auth-error:not(.hidden)").count():          # the administrator from an earlier run: sign in
        page.click("[data-mode=login]"); page.fill("#u", username); page.fill("#p", "secret123"); page.click("#auth-form button")
    page.wait_for_selector("#lessons")
    return page, page.evaluate("fetch('/api/me').then(r => r.json()).then(j => j.id)")


def shot(page, name):
    page.screenshot(path=os.path.join(OUT, name), full_page=True)


with sync_playwright() as p:
    browser = p.chromium.launch()
    admin, _ = register(browser, "rootadmin", fixed=True)
    admin.goto(BASE + "/#/admin"); admin.wait_for_selector("[data-admin=tenants]")
    admin.click("[data-admin=tenants]"); admin.wait_for_selector("#tenant-form")
    codes = {}
    for name, slug in [("University A", f"uni-a-{stamp}"), ("University B", f"uni-b-{stamp}")]:
        admin.fill("#tenant-form input[name=name]", name); admin.fill("#tenant-form input[name=slug]", slug)
        admin.click("#tenant-form button"); admin.wait_for_selector(f"#tenant-code:has-text('{name}') code")
        codes[name] = admin.inner_text("#tenant-code code")
    notes["codes look like"] = re.sub(r"[0-9A-F]", "X", codes["University A"])
    shot(admin, "01-organisations.png")

    alice, alice_id = register(browser, "alice", codes["University A"])
    carol, carol_id = register(browser, "carol", codes["University A"])
    bob, bob_id = register(browser, "bob", codes["University B"])
    notes["alice organisation"] = alice.evaluate("fetch('/api/me').then(r => r.json()).then(j => j.tenant.name)")

    alice.goto(BASE + "/#/community"); alice.wait_for_selector("#people")
    notes["alice sees people"] = [t.split("\n")[0] for t in alice.locator("#people .list-row .person b").all_inner_texts()]
    alice.fill("#find-form input", f"bob{stamp}"); alice.click("#find-form button"); time.sleep(0.8)
    notes["alice searches bob"] = alice.inner_text("#find-results")

    # Alice becomes an instructor and creates a course
    admin.click("[data-admin=users]"); admin.wait_for_selector(f"[data-role='{alice_id}']")
    admin.select_option(f"[data-role='{alice_id}']", "instructor"); time.sleep(0.8)
    alice.evaluate("fetch('/api/auth/refresh', {method: 'POST'})"); alice.reload(); alice.wait_for_selector("#people")
    alice.evaluate("fetch('/api/me').then(r => r.json()).then(j => { window.__me = j; })")
    alice.goto(BASE + "/#/community"); alice.wait_for_selector("#group-form")
    notes["course checkbox shown"] = alice.locator("#group-form input[name=kind]").count()
    alice.fill("#group-form input[name=name]", "Networks 101"); alice.check("#group-form input[name=kind]")
    alice.press("#group-form input[name=name]", "Enter"); alice.wait_for_url(re.compile(r".*#/group/\d+"))
    carol.goto(BASE + "/#/community"); carol.wait_for_selector("#people")
    notes["carol sees course"] = carol.locator(".list-row:has-text('Networks 101') .chip").all_inner_texts()
    bob.goto(BASE + "/#/community"); bob.wait_for_selector("#people")
    notes["bob sees Networks 101"] = bob.locator(".list-row:has-text('Networks 101')").count()
    shot(carol, "02-carol-community.png")

    admin.click("[data-admin=users]"); admin.wait_for_selector("[data-tenant]")
    notes["admin users organisations"] = sorted({o for o in admin.locator("select[data-tenant] option[selected]").all_inner_texts()})
    shot(admin, "03-admin-users.png")

    # Privacy page
    alice.goto(BASE + "/#/privacy"); alice.wait_for_selector(".chain")
    notes["privacy statement"] = alice.inner_text(".card:has(.chain) > p >> nth=0")
    notes["chain"] = [t.replace("\n", " | ") for t in alice.locator(".chain .step").all_inner_texts()]
    notes["class sections"] = alice.locator("table.privacy").count()
    notes["lessons row"] = alice.inner_text("table.privacy tr:has-text('lessons')").replace("\t", " | ")
    shot(alice, "04-privacy.png")

    # Your data: export and deletion
    carol.goto(BASE + "/#/profile"); carol.wait_for_selector("#delete-form", state="attached")
    export = carol.request.get(BASE + "/api/me/export")
    data = export.json()
    notes["export"] = {"status": export.status, "disposition": export.headers.get("content-disposition"),
                       "keys": sorted(data), "organisation": data["account"]["organisation"]["name"]}
    shot(carol, "05-profile.png")
    carol.click("text=Delete my account"); carol.fill("#del-pw", "secret123"); carol.click("#delete-form button")
    carol.wait_for_selector("#auth-form"); time.sleep(0.5)
    notes["after delete"] = carol.inner_text(".auth h1")
    carol.fill("#u", f"carol{stamp}"); carol.fill("#p", "secret123"); carol.click("#auth-form button"); time.sleep(1)
    notes["carol signs in again"] = carol.inner_text("#auth-error")

    phone = browser.new_context(viewport={"width": 390, "height": 844}, storage_state=admin.context.storage_state()).new_page()
    watch(phone, "phone")
    for name, url, sel in [("privacy", BASE + "/#/privacy", ".chain"), ("profile", BASE + "/#/profile", "#profile-form"),
                           ("admin", BASE + "/#/admin", "[data-admin=tenants]")]:
        phone.goto(url); phone.wait_for_selector(sel); time.sleep(0.5)
        if name == "admin":
            phone.click("[data-admin=tenants]"); phone.wait_for_selector("#tenant-form"); time.sleep(0.4)
        notes[f"phone {name} overflow px"] = phone.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    phone.goto(BASE + "/#/privacy"); phone.wait_for_selector(".chain"); time.sleep(0.4)
    phone.screenshot(path=os.path.join(OUT, "06-phone-privacy.png"), full_page=True)
    browser.close()

print(json.dumps(notes, indent=1, ensure_ascii=False))
print("ERRORS:", json.dumps(errors, indent=1))
