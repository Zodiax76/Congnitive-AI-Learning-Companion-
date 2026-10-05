"""Load test (brief §16): 1, 10, 50 and 100 concurrent users against a running platform.

    python tools/loadtest.py --base http://127.0.0.1:8200            levels 1 10 50 100, 45 s each
    python tools/loadtest.py --levels 1 10 --seconds 20
    python tools/loadtest.py --levels --llm 1 2 4                     only: concurrent questions straight to the local model

Start the platform for it with the offline engine and a high sign-in limit, e.g.
    COMPANION_ENGINE=offline COMPANION_RATE_AUTH=100000 COMPANION_RATE_API=1000000 python launcher.py

Setup (not timed): a teacher adds the sample lecture and shares it with a study group; every virtual
user registers and joins the group. Then each user repeats a study session as fast as the platform
answers, for the level's duration:
    library → open the lesson → dashboard → answer a question → flashcards → review a card →
    ask the lecture a question (retrieval + the offline answer engine) → messages
Measured per level: requests/s, latency p50/p95/p99 per action and overall, errors, and the CPU and
memory of the machine and of the platform's processes. The local model can't serve many users at once
on a CPU, so --llm measures it on its own: N questions at the same time, and how long each waits.
Results go to evaluation/results/load-<date>.json and .md.
"""
import argparse
import asyncio
import json
import random
import statistics
import sys
import threading
import time
from pathlib import Path

import httpx
import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

ACTIONS = ["library", "lesson", "dashboard", "quiz", "cards", "review", "chat", "messages"]


def pct(values, q):
    if not values:
        return None
    values = sorted(values)
    return round(values[min(len(values) - 1, int(q * len(values)))] * 1000, 1)


def platform_processes() -> list[psutil.Process]:
    """The launcher's service and worker processes (python running uvicorn or the worker)."""
    out = []
    for p in psutil.process_iter(["name", "cmdline"]):
        cmd = " ".join(p.info["cmdline"] or [])
        if "python" in (p.info["name"] or "").lower() and ("uvicorn" in cmd or "services.worker" in cmd or "services." in cmd):
            out.append(p)
    return out


class Sampler(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.rows, self.stop, self.procs = [], threading.Event(), platform_processes()
        psutil.cpu_percent(None)
        for p in self.procs:
            try:
                p.cpu_percent(None)
            except psutil.Error:
                pass

    def run(self):
        while not self.stop.wait(1.0):
            cpu, rss = 0.0, 0
            for p in self.procs:
                try:
                    cpu += p.cpu_percent(None)
                    rss += p.memory_info().rss
                except psutil.Error:
                    pass
            vm = psutil.virtual_memory()
            self.rows.append({"cpu": psutil.cpu_percent(None), "platform_cpu": cpu / psutil.cpu_count(),
                              "platform_mb": rss / 2**20, "ram_used_mb": (vm.total - vm.available) / 2**20})

    def summary(self):
        if not self.rows:
            return {}
        mean = lambda k: round(statistics.mean(r[k] for r in self.rows), 1)  # noqa: E731
        peak = lambda k: round(max(r[k] for r in self.rows), 1)  # noqa: E731
        return {"cpu_mean": mean("cpu"), "cpu_max": peak("cpu"), "platform_cpu_mean": mean("platform_cpu"),
                "platform_cpu_max": peak("platform_cpu"), "platform_mb_max": peak("platform_mb"), "ram_used_max_mb": peak("ram_used_mb"),
                "processes": len(self.procs)}


async def register(base: str, name: str) -> httpx.AsyncClient:
    client = httpx.AsyncClient(base_url=base, timeout=120)
    r = await client.post("/api/auth/register", json={"username": name, "password": "secret123", "display_name": name})
    if r.status_code == 409:
        r = await client.post("/api/auth/login", json={"username": name, "password": "secret123"})
    r.raise_for_status()
    return client


async def setup(base: str, users: int, run_id: str) -> tuple[dict, list[httpx.AsyncClient]]:
    teacher = await register(base, f"lt{run_id}teacher")
    lid = (await teacher.post("/api/lessons/sample")).json()["id"]
    t0 = time.time()
    while (await teacher.get(f"/api/lessons/{lid}")).json()["status"] != "ready":
        if time.time() - t0 > 600:
            raise SystemExit("the sample lesson didn't finish processing")
        await asyncio.sleep(1)
    gid = (await teacher.post("/api/groups", json={"name": f"Load test {run_id}"})).json()["id"]
    await teacher.post(f"/api/lessons/{lid}/share", json={"group_id": gid})
    clients = []
    for chunk in range(0, users, 10):           # register in batches: each sign-up hashes a password
        batch = await asyncio.gather(*[register(base, f"lt{run_id}u{i}") for i in range(chunk, min(users, chunk + 10))])
        await asyncio.gather(*[c.post(f"/api/groups/{gid}/join") for c in batch])
        clients += batch
    lesson = (await clients[0].get(f"/api/lessons/{lid}")).json()
    questions = [q["id"] for q in lesson["quiz"] if q["options"]]
    await teacher.aclose()
    return {"lesson_id": lid, "group_id": gid, "questions": questions}, clients


async def session(client: httpx.AsyncClient, ctx: dict, until: float, log: list):
    lid = ctx["lesson_id"]
    qs = ["What is overfitting?", "How does gradient descent work?", "What is a loss function?", "Why use a test set?"]

    async def timed(action, method, path, **kw):
        t = time.perf_counter()
        try:
            r = await client.request(method, path, **kw)
            ok = r.status_code < 400
        except httpx.HTTPError:
            r, ok = None, False
        log.append((action, time.perf_counter() - t, ok))
        return r

    while time.time() < until:
        await timed("library", "GET", "/api/lessons")
        await timed("lesson", "GET", f"/api/lessons/{lid}")
        await timed("dashboard", "GET", "/api/dashboard")
        await timed("quiz", "POST", f"/api/quiz/{random.choice(ctx['questions'])}/attempt", json={"chosen": random.randint(0, 3)})
        cards = await timed("cards", "GET", f"/api/lessons/{lid}/cards")
        due = (cards.json().get("due") or []) if cards is not None and cards.status_code == 200 else []
        if due:
            await timed("review", "POST", f"/api/cards/{due[0]['id']}/review", json={"grade": random.choice(["good", "easy", "hard"])})
        await timed("chat", "POST", f"/api/lessons/{lid}/chat", json={"message": random.choice(qs)})
        await timed("messages", "GET", "/api/messages")


async def level(clients, ctx, seconds: float) -> dict:
    log: list = []
    sampler = Sampler()
    sampler.start()
    started = time.time()
    await asyncio.gather(*[session(c, ctx, started + seconds, log) for c in clients])
    elapsed = time.time() - started
    sampler.stop.set()
    sampler.join(2)
    by = {a: [d for (x, d, _ok) in log if x == a] for a in ACTIONS}
    errors = sum(1 for (_a, _d, ok) in log if not ok)
    return {"users": len(clients), "seconds": round(elapsed, 1), "requests": len(log), "requests_per_s": round(len(log) / elapsed, 1),
            "errors": errors, "error_rate": round(errors / len(log), 4) if log else None,
            "sessions_per_min": round(len(by["messages"]) / elapsed * 60, 1),
            "latency_ms": {"p50": pct([d for _a, d, _o in log], 0.5), "p95": pct([d for _a, d, _o in log], 0.95),
                           "p99": pct([d for _a, d, _o in log], 0.99)},
            "by_action": {a: {"n": len(v), "p50": pct(v, 0.5), "p95": pct(v, 0.95)} for a, v in by.items() if v},
            "resources": sampler.summary()}


async def llm_concurrency(levels: list[int]) -> list[dict]:
    """N questions to the local model at the same time, each with a RAG-sized prompt (the platform's own
    tutor instructions and ~6 passages of the sample lecture) made unique so no prompt cache helps.
    Ollama queues requests it can't run in parallel, so this shows how long the n-th learner waits."""
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "tests"))
    from companion import ai
    from evaluate_rag import load_material
    from platform_core import config, models

    _t, _k, segs = load_material("sample:intro_to_ml")
    context = " ".join(s["text"] for s in segs)[:4500]
    llm = models.llm()
    out = []
    async with httpx.AsyncClient(timeout=1800) as client:
        for n in levels:
            async def ask(i):
                body = {"model": llm.name, "stream": False, "think": False, "options": {"temperature": 0.2, "seed": 42, "num_predict": 80},
                        "messages": [{"role": "system", "content": f"(load {time.time()}-{i})\n{ai.CHAT_PROMPT}\n\n<sources>\n{context}\n</sources>"},
                                     {"role": "user", "content": "In one sentence, what is overfitting?"}]}
                t = time.perf_counter()
                r = await client.post(f"{config.ollama_host()}/api/chat", json=body)
                data = r.json() if r.status_code == 200 else {}
                return {"seconds": round(time.perf_counter() - t, 1), "status": r.status_code,
                        "prompt_tokens": data.get("prompt_eval_count"), "output_tokens": data.get("eval_count")}
            t0 = time.perf_counter()
            results = await asyncio.gather(*[ask(i) for i in range(n)])
            out.append({"concurrent": n, "wall_s": round(time.perf_counter() - t0, 1), "each_s": sorted(x["seconds"] for x in results),
                        "prompt_tokens": results[0]["prompt_tokens"], "errors": sum(1 for x in results if x["status"] >= 400)})
            print(f"  LLM x{n}: {out[-1]}", flush=True)
    return out


async def main(args):
    run_id = time.strftime("%H%M%S")
    report = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "base": args.base, "seconds_per_level": args.seconds,
              "machine": {"cpu": psutil.cpu_count(logical=False), "threads": psutil.cpu_count(),
                          "ram_gb": round(psutil.virtual_memory().total / 2**30, 1)}, "levels": []}
    if args.levels:
        print(f"setting up {max(args.levels)} users…", flush=True)
        ctx, clients = await setup(args.base, max(args.levels), run_id)
        for n in args.levels:
            print(f"{n} users for {args.seconds}s…", flush=True)
            result = await level(clients[:n], ctx, args.seconds)
            report["levels"].append(result)
            print(f"  {result['requests_per_s']} req/s, p50 {result['latency_ms']['p50']} ms, p95 {result['latency_ms']['p95']} ms, "
                  f"errors {result['errors']}", flush=True)
        await asyncio.gather(*[c.aclose() for c in clients])
    if args.llm:
        report["llm_concurrency"] = await llm_concurrency(args.llm)
    report["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    return report


def markdown(r: dict) -> str:
    lines = [f"# Load test — {r['started']}", "", f"{r['base']} · {r['seconds_per_level']} s per level · "
             f"{r['machine']['cpu']} cores / {r['machine']['threads']} threads, {r['machine']['ram_gb']} GB", ""]
    if r["levels"]:
        lines += ["| Users | Requests/s | Study sessions/min | p50 ms | p95 ms | p99 ms | Errors | CPU mean % | Platform CPU max % | Platform RAM max MB |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for lv in r["levels"]:
            res = lv["resources"]
            lines.append(f"| {lv['users']} | {lv['requests_per_s']} | {lv['sessions_per_min']} | {lv['latency_ms']['p50']} | {lv['latency_ms']['p95']} | "
                         f"{lv['latency_ms']['p99']} | {lv['errors']} ({lv['error_rate']}) | {res.get('cpu_mean')} | {res.get('platform_cpu_max')} | "
                         f"{res.get('platform_mb_max')} |")
        lines += ["", "## p95 latency by action (ms)", "", "| Users | " + " | ".join(ACTIONS) + " |", "|---" * (len(ACTIONS) + 1) + "|"]
        for lv in r["levels"]:
            lines.append(f"| {lv['users']} | " + " | ".join(str(lv["by_action"].get(a, {}).get("p95", "–")) for a in ACTIONS) + " |")
    if r.get("llm_concurrency"):
        lines += ["", "## Local model, concurrent questions", "", "| Concurrent | Wall time s | Each (s) | Errors |", "|---|---|---|---|"]
        for x in r["llm_concurrency"]:
            lines.append(f"| {x['concurrent']} | {x['wall_s']} | {', '.join(map(str, x['each_s']))} | {x['errors']} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", default="http://127.0.0.1:8200")
    parser.add_argument("--levels", type=int, nargs="*", default=[1, 10, 50, 100])
    parser.add_argument("--seconds", type=float, default=45)
    parser.add_argument("--llm", type=int, nargs="*", default=[])
    parser.add_argument("--out", default=str(ROOT / "evaluation" / "results"))
    args = parser.parse_args()
    report = asyncio.run(main(args))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"load-{time.strftime('%Y%m%d-%H%M')}"
    (out / f"{stem}.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    (out / f"{stem}.md").write_text(markdown(report), encoding="utf-8")
    print(markdown(report))
    print(f"Written: {out / stem}.json and .md")
