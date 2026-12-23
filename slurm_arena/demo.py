"""Made-up documents, so the page can be tried and photographed without Slurm."""

from __future__ import annotations

import json
import math
import random
import shutil
import sqlite3
import time
from dataclasses import replace
from pathlib import Path

from . import board, gpus, server
from .config import Config

MODELS = {"h200": 16, "h100": 32, "a100": 48, "l40s": 40, "a6000": 64, "a5000": 96, "rtx_2080_ti": 80, "gtx_1080_ti": 40}
PARTITIONS = {"gpu": ("a100", "a6000", "a5000", "rtx_2080_ti"), "preempt": tuple(MODELS)}
JOBS = [("train-tiny-llama", "a100:4", 41_000, 86_400), ("sweep-lr-3e-4", "a6000:1", 9_300, 43_200),
        ("eval-checkpoint", "a5000:1", 1_500, 7_200)]


def status(cfg: Config, now: float) -> dict:
    rng = random.Random(7)
    stamps = [int(now) - 300 * i for i in range(287, -1, -1)]
    trend, pools = {}, []
    for partition, models in PARTITIONS.items():
        rows = []
        for m in models:
            phase, busy = rng.uniform(0, 6), rng.uniform(0.6, 0.95)
            total = MODELS[m] if partition == "preempt" else MODELS[m] // 2
            free = [max(0, min(total, round(total * (1 - busy + 0.12 * math.sin(i / 40 + phase)) + rng.gauss(0, 0.6))))
                    for i in range(len(stamps))]
            trend[f"{partition}/{m}"] = free
            rows.append({"model": m, "total": total, "free": free[-1]})
        pools.append({"name": partition, "gpus": sorted(rows, key=lambda r: gpus.sort_key(r["model"], {}))})
    active = [{"id": str(1000 + i), "partition": "gpu", "state": "RUNNING", "name": name, "gpus": g, "elapsed": e,
               "limit": limit, "node": "", "reason": "", "waited": None} for i, (name, g, e, limit) in enumerate(JOBS)]
    active.append({"id": "1009", "partition": "preempt", "state": "PENDING", "name": "ablation-no-warmup", "gpus": "h100:2",
                   "elapsed": 0, "limit": 28_800, "node": "", "reason": "Priority", "waited": 2_700})
    failed = [{"id": str(980 + i), "state": s, "ended": now - 3_000 * (i + 1), "exit": code, "name": n}
              for i, (s, code, n) in enumerate([("OUT_OF_MEMORY", "0:125", "batch-size-too-brave"),
                                                ("FAILED", "1:0", "sweep-lr-3e-1"), ("FAILED", "1:0", "sweep-lr-3e-1"),
                                                ("TIMEOUT", "0:0", "one-more-epoch")])]
    return {"kind": "status", "demo": True, "title": cfg.title, "language": cfg.language, "observed": int(now * 1000), "board": True,
            "counts": {"running": 3, "pending": 1, "failed": 4, "completed": 23},
            "active": active, "failed": failed, "pools": pools, "trend": {"ts": stamps, "free": trend}}


def leaderboard(cfg: Config, now: float, users: int = 90) -> dict:
    """Invent a year of usage and run it through the real leaderboard code."""
    rng = random.Random(11)
    conn = sqlite3.connect(":memory:")
    conn.executescript(board.SCHEMA)
    end = board.slot_of(now)
    slots = range(end - 730, end)
    usage: dict = {}
    activity: dict = {}
    for i in range(users):
        user = cfg.user if i == 17 else f"demo{i:03d}"
        cards = 60 * (i + 1) ** -0.85 * rng.uniform(0.6, 1.4)
        taste = rng.sample(sorted(MODELS), rng.choice((1, 2, 3, 5)))
        habit, night = rng.uniform(0.35, 1.0), rng.choice((0, 0, 0.2, 1))
        spare = rng.random()
        on = True
        season, start = rng.uniform(40, 160), rng.uniform(0, 6)
        for s in slots:
            if rng.random() < 0.12:
                on = rng.random() < habit
            if not on:
                continue
            load = cards * rng.uniform(0.4, 1.5) * (1 + 0.9 * math.sin(s / season + start))
            for j, m in enumerate(taste):
                sec = int(load / (j + 1) ** 1.3 * 43_200)
                if sec > 600:
                    usage[(s, user, m)] = [sec, int(sec * spare)]
            submits = rng.randint(0, 6)
            activity[(s, user)] = board.Activity(submits, int(submits * night) if s % 2 == 0 else 0,
                                                 int(spare * rng.random() * 3), rng.randint(1, 60) * 3_600)
    board.store(conn, slots, usage, activity, now + board.SETTLE_S * 2)
    return board.document(conn, now, replace(cfg, real_names=False))


def export(cfg: Config, folder: Path) -> None:
    """A static copy of the page with invented data, for GitHub Pages."""
    shutil.copytree(server.WEB, folder, ignore=shutil.ignore_patterns("login.html"))
    made = documents(cfg)
    (folder / "api").mkdir()
    (folder / "api/status").write_text(json.dumps({"now": 0, "doc": made["status"]}))
    (folder / "api/leaderboard").write_text(json.dumps(made["leaderboard"]))


def documents(cfg: Config) -> dict[str, dict]:
    now = time.time()
    return {"status": status(cfg, now), "leaderboard": leaderboard(cfg, now)}
