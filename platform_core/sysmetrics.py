"""System metrics (brief §15): CPU, RAM, GPU, storage, databases and the vector database.

snapshot() is what the admin console's Monitoring tab shows; the same numbers are exported to
Prometheus on every /metrics scrape by a collector, so a Grafana dashboard can chart them.
The GPU is read with nvidia-smi when it exists (cached for 10 s: it takes ~100 ms).
"""
import shutil
import subprocess
import threading
import time
from pathlib import Path

import psutil
from prometheus_client.core import GaugeMetricFamily

from . import config

_gpu_cache: dict = {"t": 0.0, "value": None}
_cpu = {"times": psutil.cpu_times(), "t": time.time(), "last": 0.0}
_cpu_lock = threading.Lock()


def cpu_percent() -> float:
    """Machine CPU use since the previous reading. psutil.cpu_percent(None) keeps its baseline per thread,
    and requests run on pooled threads, so it read 0 on every request; this keeps one shared baseline."""
    with _cpu_lock:
        now, prev = psutil.cpu_times(), _cpu["times"]
        if time.time() - _cpu["t"] >= 0.5:
            total, idle = sum(now) - sum(prev), now.idle - prev.idle
            if total > 0:
                _cpu["last"] = round(max(0.0, min(100.0, 100 * (1 - idle / total))), 1)
            _cpu.update(times=now, t=time.time())
        return _cpu["last"]


def gpu() -> dict | None:
    if time.time() - _gpu_cache["t"] < 10:
        return _gpu_cache["value"]
    value = None
    if shutil.which("nvidia-smi"):
        try:
            out = subprocess.run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total",
                                  "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5).stdout
            name, util, used, total = [x.strip() for x in out.splitlines()[0].split(",")]
            num = lambda v: float(v) if v.replace(".", "", 1).isdigit() else None  # noqa: E731  (old cards report [N/A])
            value = {"name": name, "util_percent": num(util), "vram_used_mb": num(used), "vram_total_mb": num(total)}
        except Exception:
            value = None
    _gpu_cache.update(t=time.time(), value=value)
    return value


def _size_mb(path: Path) -> float:
    if path.is_file():
        return round(path.stat().st_size / 2**20, 2)
    if path.is_dir():
        return round(sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) / 2**20, 2)
    return 0.0


def ollama_mb() -> float:
    """Ollama and its model runners (llama-server child processes), which hold the models in memory."""
    seen, total = set(), 0
    for p in psutil.process_iter(["name"]):
        if "ollama" in (p.info["name"] or "").lower():
            try:
                for q in [p, *p.children(recursive=True)]:
                    if q.pid not in seen:
                        seen.add(q.pid)
                        total += q.memory_info().rss
            except psutil.Error:
                continue
    return total / 2**20


def snapshot() -> dict:
    data = config.data_dir()
    mem, disk = psutil.virtual_memory(), shutil.disk_usage(data)
    me = psutil.Process()
    dbs = {}
    for f in sorted(data.glob("*.db")):
        wal = f.with_name(f.name + "-wal")
        dbs[f.stem] = round(_size_mb(f) + (_size_mb(wal) if wal.exists() else 0), 2)
    ollama = ollama_mb()
    return {
        "cpu_percent": cpu_percent(), "cpu_count": psutil.cpu_count(),
        "load_avg": [round(x, 2) for x in psutil.getloadavg()] if hasattr(psutil, "getloadavg") else None,
        "ram_used_mb": round((mem.total - mem.available) / 2**20), "ram_total_mb": round(mem.total / 2**20),
        "ram_percent": mem.percent, "process_mb": round(me.memory_info().rss / 2**20, 1), "ollama_mb": round(ollama),
        "gpu": gpu(),
        "disk_free_gb": round(disk.free / 2**30, 1), "disk_total_gb": round(disk.total / 2**30, 1),
        "databases_mb": dbs, "uploads_mb": _size_mb(data / "objects"), "vector_db_mb": _size_mb(data / "vectors"),
        "logs_mb": _size_mb(config.log_dir()),
    }


class Collector:
    """Exports the snapshot as Prometheus gauges at scrape time."""

    def collect(self):
        s = snapshot()
        simple = {"companion_cpu_percent": ("CPU use of the machine", s["cpu_percent"]),
                  "companion_ram_used_bytes": ("RAM in use on the machine", s["ram_used_mb"] * 2**20),
                  "companion_process_rss_bytes": ("Memory of this service process", s["process_mb"] * 2**20),
                  "companion_ollama_rss_bytes": ("Memory of the Ollama processes", s["ollama_mb"] * 2**20),
                  "companion_disk_free_bytes": ("Free space on the data disk", s["disk_free_gb"] * 2**30),
                  "companion_vector_db_bytes": ("Size of the vector database", s["vector_db_mb"] * 2**20),
                  "companion_uploads_bytes": ("Size of the stored uploads", s["uploads_mb"] * 2**20)}
        for name, (doc, value) in simple.items():
            g = GaugeMetricFamily(name, doc)
            g.add_metric([], value)
            yield g
        g = GaugeMetricFamily("companion_database_bytes", "Size of each service database", labels=["database"])
        for db_name, mb in s["databases_mb"].items():
            g.add_metric([db_name], mb * 2**20)
        yield g
        if s["gpu"]:
            for name, doc, value in [("companion_gpu_util_percent", "GPU utilisation", s["gpu"]["util_percent"]),
                                     ("companion_gpu_vram_used_bytes", "GPU memory in use", (s["gpu"]["vram_used_mb"] or 0) * 2**20)]:
                if value is None:
                    continue
                g = GaugeMetricFamily(name, doc)
                g.add_metric([], value)
                yield g
