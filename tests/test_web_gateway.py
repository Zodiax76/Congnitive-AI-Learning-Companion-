"""Phase 17: the gateway's /app route to the Next.js front end (web/)."""


def test_app_explains_itself_when_the_web_app_isnt_running(new_user):
    client = new_user()
    r = client.get("/app/library")
    assert r.status_code == 503 and "classic interface" in r.text and 'href="/"' in r.text
    assert client.get("/").status_code == 200          # the classic interface is untouched
    assert client.get("/api/me").status_code == 200    # and so is the API


def test_the_launcher_starts_the_web_app_only_when_it_can(monkeypatch, tmp_path):
    import launcher

    monkeypatch.setattr(launcher, "WEB_SERVER", tmp_path / "missing" / "server.js")
    assert launcher.web_process() is None                # not built: the classic interface is the UI
    built = tmp_path / "server.js"
    built.write_text("// built", encoding="utf-8")
    monkeypatch.setattr(launcher, "WEB_SERVER", built)
    monkeypatch.setattr("shutil.which", lambda name: "node" if name == "node" else None)
    web = launcher.web_process()
    assert web.name == "web" and web.env["NEXT_TELEMETRY_DISABLED"] == "1" and web.health.endswith("/app/healthz")
