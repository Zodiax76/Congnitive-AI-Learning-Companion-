"""Section 15 live walkthrough: one request ID from upload to the local model, monitoring and the trace view."""
import json
import os
import re
import tempfile
import time

from playwright.sync_api import sync_playwright

BASE = os.environ.get("BASE", "http://127.0.0.1:8200")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots-p15")
os.makedirs(OUT, exist_ok=True)
errors, notes = [], {}
TEXT = ("Photosynthesis is the process plants use to turn light into chemical energy. It takes place in the chloroplasts, "
        "which contain the green pigment chlorophyll. Chlorophyll absorbs red and blue light and reflects green light. "
        "In the light-dependent reactions, water is split and oxygen is released. "
        "In the Calvin cycle, carbon dioxide is fixed into sugar using the energy captured earlier. "
        "The rate of photosynthesis depends on light intensity, carbon dioxide concentration and temperature.")

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_context(viewport={"width": 1366, "height": 900}).new_page()
    page.on("console", lambda m: m.type == "error" and "401" not in m.text and "409" not in m.text and errors.append(m.text))
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(BASE); page.click("text=Create account")
    page.fill("#u", "opsadmin"); page.fill("#d", "Ops Admin"); page.fill("#p", "secret123")
    page.click("button:has-text('Create account')"); time.sleep(1)
    if page.locator("#auth-error:not(.hidden)").count():
        page.click("[data-mode=login]"); page.fill("#u", "opsadmin"); page.fill("#p", "secret123"); page.click("#auth-form button")
    page.wait_for_selector("#lessons")

    def get_json(url, tries=5):
        for i in range(tries):
            try:
                return page.request.get(url).json()
            except Exception:          # a kept-alive connection reset: try again
                time.sleep(2)
        raise RuntimeError(f"{url} kept failing")

    existing = [l for l in get_json(BASE + "/api/lessons") if l["title"] == "Photosynthesis"]
    if existing:                       # an earlier run's upload: reuse it and its request ID
        lesson_id = existing[0]["id"]
        upload_rid = os.environ.get("UPLOAD_RID") or next(r["request_id"] for r in get_json(BASE + "/api/admin/requests?limit=200") if r["path"] == "/api/lessons/upload")
    else:
        resp = page.request.post(BASE + "/api/lessons/upload", multipart={"file": {"name": "photosynthesis.txt", "mimeType": "text/plain",
                                                                                "buffer": TEXT.encode()}, "title": "Photosynthesis"})
        upload_rid, lesson_id = resp.headers["x-request-id"], resp.json()["id"]
    notes["upload request id"] = upload_rid
    t0 = time.time()
    while time.time() - t0 < 1500:
        status = get_json(BASE + f"/api/lessons/{lesson_id}")["status"]
        if status in ("ready", "failed"):
            break
        time.sleep(5)
    notes["lesson status"] = status
    notes["processing seconds"] = round(time.time() - t0)
    chat = page.request.post(BASE + f"/api/lessons/{lesson_id}/chat", data=json.dumps({"message": "What does chlorophyll absorb?"}),
                             headers={"content-type": "application/json"}, timeout=300000)
    chat_rid = chat.headers["x-request-id"]
    notes["chat reply"] = chat.json().get("reply", "")[:160]

    page.goto(BASE + "/#/admin"); page.wait_for_selector("[data-admin=monitoring]")
    page.click("[data-admin=monitoring]"); page.wait_for_selector("#admin-panel .tiles")
    notes["monitoring tiles"] = [t.replace("\n", " | ") for t in page.locator("#admin-panel .tile").all_inner_texts()]
    page.screenshot(path=os.path.join(OUT, "01-monitoring.png"), full_page=True)

    page.click("[data-admin=trace]"); page.wait_for_selector("#trace-form")
    page.fill("#trace-form input", upload_rid); page.click("#trace-form button"); page.wait_for_selector(".trace-row")
    rows = page.locator(".trace-row .trace-label").all_inner_texts()
    notes["upload trace rows"] = len(rows)
    notes["upload trace services"] = page.inner_text(".card p.small.muted")
    ops = []
    for r in rows:
        m = re.match(r"\+[\d.]+ s\s+(\w+)\s+(\S+)", r)
        if m and (m.group(1), m.group(2)) not in ops:
            ops.append((m.group(1), m.group(2)))
    notes["upload trace operations"] = [f"{s} {o}" for s, o in ops]
    page.screenshot(path=os.path.join(OUT, "02-trace-upload.png"), full_page=True)

    page.click("#trace-back"); page.wait_for_selector("#trace-form")
    page.fill("#trace-form input", chat_rid); page.click("#trace-form button"); page.wait_for_selector(".trace-row")
    notes["chat trace"] = [r.replace("\n", " ")[:170] for r in page.locator(".trace-row .trace-label").all_inner_texts()]
    page.screenshot(path=os.path.join(OUT, "03-trace-chat.png"), full_page=True)

    page.click("[data-admin=logs]"); page.wait_for_selector("#log-filter")
    page.locator("[data-trace]").first.click(); page.wait_for_selector(".trace-row")
    notes["log line opens a trace"] = True

    metrics_text = page.request.get("http://127.0.0.1:8202/metrics").text()
    notes["learning /metrics has"] = [n for n in ("companion_cpu_percent", "companion_database_bytes", "companion_model_tokens_total",
                                                  "companion_vector_db_bytes") if n in metrics_text]
    rag_metrics = page.request.get("http://127.0.0.1:8204/metrics").text()
    notes["rag queries counted"] = [l for l in rag_metrics.splitlines() if l.startswith("companion_rag_queries_total")]

    phone = browser.new_context(viewport={"width": 390, "height": 844}, storage_state=page.context.storage_state()).new_page()
    phone.goto(BASE + "/#/admin"); phone.wait_for_selector("[data-admin=monitoring]")
    phone.click("[data-admin=monitoring]"); phone.wait_for_selector("#admin-panel .tiles"); time.sleep(0.5)
    notes["phone monitoring overflow px"] = phone.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    phone.click("[data-admin=trace]"); phone.wait_for_selector("#trace-form")
    phone.fill("#trace-form input", upload_rid); phone.click("#trace-form button"); phone.wait_for_selector(".trace-row"); time.sleep(0.4)
    notes["phone trace overflow px"] = phone.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    browser.close()

print(json.dumps(notes, indent=1, ensure_ascii=False))
print("ERRORS:", json.dumps(errors, indent=1))
