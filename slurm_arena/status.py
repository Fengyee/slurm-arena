"""The Jobs page: my queue, my recent failures, and free GPUs per partition."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import time

from . import gpus, slurm
from .config import Config

TREND_EVERY = 280        # seconds between trend points
TREND_KEEP = 86_400
RECENT = 86_400
MAX_RECENT = 200

SCHEMA = "CREATE TABLE IF NOT EXISTS trend (ts INTEGER PRIMARY KEY, free TEXT NOT NULL)"


def _remember(conn: sqlite3.Connection, now: float, pools: list[dict]) -> dict:
    """Store a trend point every few minutes; return the last day as columns."""
    conn.execute(SCHEMA)
    last = conn.execute("SELECT MAX(ts) FROM trend").fetchone()[0]
    if last is None or now - last >= TREND_EVERY:
        free = {f"{p['name']}/{g['model']}": g["free"] for p in pools for g in p["gpus"]}
        with conn:
            conn.execute("INSERT OR REPLACE INTO trend VALUES (?, ?)", (int(now), json.dumps(free)))
            conn.execute("DELETE FROM trend WHERE ts < ?", (now - TREND_KEEP,))
    points = [(ts, json.loads(free)) for ts, free in conn.execute("SELECT ts, free FROM trend ORDER BY ts")]
    keys = sorted({k for _, free in points for k in free})
    return {"ts": [ts for ts, _ in points], "free": {k: [f.get(k) for _, f in points] for k in keys}}


def document(cfg: Config, conn: sqlite3.Connection, now: float | None = None) -> dict:
    now = now or time.time()
    active = slurm.queue(cfg.user)
    active.sort(key=lambda j: (j["state"] != "RUNNING", j["id"]))
    try:
        done = slurm.finished(cfg.user, now - RECENT)
    except (subprocess.SubprocessError, OSError) as err:  # no slurmdbd, or it is down
        print(f"sacct: {err}", file=sys.stderr)
        done = None
    failed = [j for j in done or [] if j["state"] in slurm.FAILED]
    for job in active:
        job["waited"] = max(0, int(now - job["submitted"])) if job["state"] == "PENDING" and job["submitted"] else None
        del job["submitted"]
        if not cfg.node_names:
            job["node"] = ""
    if not cfg.job_names:
        for job in active + failed:
            job["name"] = f"job {job['id']}"
    pools = []
    for name in cfg.partitions or [None]:
        models = slurm.nodes(name)
        pools.append({"name": name or "*", "gpus": [
            {"model": m, **models[m]} for m in sorted(models, key=lambda m: gpus.sort_key(m, cfg.weights))]})
    return {
        "kind": "status", "title": cfg.title, "language": cfg.language, "observed": int(now * 1000),
        "board": cfg.board,
        "counts": {
            "running": sum(j["state"] == "RUNNING" for j in active),
            "pending": sum(j["state"] == "PENDING" for j in active),
            # None: accounting is unavailable, which is not the same as no failures.
            "failed": None if done is None else len(failed),
            "completed": None if done is None else sum(j["state"] == "COMPLETED" for j in done),
        },
        "active": active,
        "failed": failed[:MAX_RECENT],
        "pools": pools,
        "trend": _remember(conn, now, pools),
    }
