"""The Jobs page: my queue and when it moves, my recent failures, and free GPUs per partition."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import time
from functools import lru_cache
from typing import Callable

from . import accuracy, board, forecast, gpus, slurm, storage
from .config import Config

TREND_EVERY = 280        # seconds between trend points
TREND_KEEP = 86_400
RECENT = 86_400
MAX_RECENT = 200
POINTS = 96              # of the trend, on the page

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


def _thin(trend: dict) -> dict:
    """Fewer points for the page: a line this small cannot show 288."""
    ts, step = trend["ts"], max(1, -(-len(trend["ts"]) // POINTS))
    keep = range((len(ts) - 1) % step, len(ts), step)  # always with the newest
    return {"ts": [ts[i] for i in keep], "free": {k: [f[i] for i in keep] for k, f in trend["free"].items()}}


def build(cfg: Config, conn: sqlite3.Connection, now: float, active: list[dict], done: list[dict] | None,
          line: list[dict] | None, models_in: Callable[[str | None], dict[str, dict]]) -> dict:
    """The document, from what Slurm said. The demo builds its own through here."""
    conn.executescript(forecast.SCHEMA + accuracy.SCHEMA)
    past = forecast.Past(conn, board.slot_of(now) - 2 * forecast.KEEP_DAYS, cfg.board)

    if line is not None and len(line) <= len(active):
        line = None  # nobody else's jobs: the site hides them, so there is no telling
    forecast.predict(cfg, conn, now, active, line, models_in, past, TREND_EVERY)
    record = accuracy.check(conn, now, active, done)
    failed = [{k: j[k] for k in ("id", "state", "ended", "exit", "name")} for j in done or [] if j["state"] in slurm.FAILED]
    counts = {
        "running": sum(j["state"] == "RUNNING" for j in active),
        "pending": sum(j["tasks"] for j in active if j["state"] == "PENDING"),
        # None: accounting is unavailable, which is not the same as no failures.
        "failed": None if done is None else len(failed),
        "completed": None if done is None else sum(j["state"] == "COMPLETED" for j in done),
    }
    jobs = []
    for job in sorted(active, key=lambda j: (j["state"] != "RUNNING", j["id"])):
        pending = job["state"] == "PENDING"
        shown = {
            "id": job["id"], "partition": job["partition"], "state": job["state"],
            "name": job["name"] if cfg.job_names else f"job {job['id']}",
            "gpus": ",".join(f"{m}:{n}" for m, n in job["total"].items()), "elapsed": job["elapsed"], "limit": job["limit"],
            "node": job["node"] if cfg.node_names else "",
        }
        if job["nodes"] > 1:
            shown["nodes"] = job["nodes"]
        if pending:
            shown["reason"] = job["reason"]
            shown["waited"] = max(0, int(now - job["submitted"])) if job["submitted"] else None
            shown.update({k: job[k] for k in ("tasks", "why", "eta", "line", "similar") if job.get(k)})
        jobs.append(shown)
    if not cfg.job_names:
        for job in failed:
            job["name"] = f"job {job['id']}"
    # A card I use or wait for matters to me, whatever its speed.
    mine = {(p, m) for j in active for p in j["partition"].split(",") for m in j["need"]}
    pools, seen = [], []
    for name in cfg.partitions or [None]:
        models, rows = models_in(name), []
        for m in sorted(models, key=lambda m: gpus.sort_key(m, cfg.weights)):
            row = {"model": m, **{k: models[m][k] for k in ("total", "free", "block")}}
            typical = past.typical([name], m) if name else None
            if typical is not None:
                row["wait"] = typical
            if name and cfg.is_preemptible(name) and (name, m) not in mine \
                    and gpus.beyond(m, cfg.hide_below, cfg.hide_above, cfg.weights):
                row["hidden"] = True
            else:
                seen.append(f"{name or '*'}/{m}")
            rows.append(row)
        pools.append({"name": name or "*", "gpus": rows})
    trend = _remember(conn, now, pools)
    trend["free"] = {k: trend["free"][k] for k in seen if k in trend["free"]}
    return {
        "kind": "status", "title": cfg.title, "language": cfg.language, "observed": int(now * 1000),
        "board": cfg.board, "counts": counts, "active": jobs, "record": record, "failed": failed[:MAX_RECENT],
        "pools": pools, "trend": _thin(trend),
        "storage": {"used": storage.used(conn), "limit": cfg.max_mb * 1_000_000},
    }


def document(cfg: Config, conn: sqlite3.Connection, now: float | None = None) -> dict:
    now = now or time.time()
    active = slurm.queue(cfg.user)
    try:
        done = slurm.finished(cfg.user, now - RECENT)
    except (subprocess.SubprocessError, OSError) as err:  # no slurmdbd, or it is down
        print(f"sacct: {err}", file=sys.stderr)
        done = None
    line = None
    # Everyone's queue is a bigger question, so only ask it while something waits.
    if cfg.queue_position and any(j["state"] == "PENDING" for j in active):
        try:
            line = slurm.line()
        except (subprocess.SubprocessError, OSError) as err:
            print(f"squeue: {err}", file=sys.stderr)
    conn.executescript(forecast.SCHEMA)
    if not cfg.board and done is not None:
        forecast.read_own(conn, cfg, now)
    return build(cfg, conn, now, active, done, line, lru_cache(maxsize=None)(slurm.nodes))
