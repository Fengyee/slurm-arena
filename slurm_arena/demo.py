"""Made-up documents, so the page can be tried and photographed without Slurm."""

from __future__ import annotations

import json
import math
import random
import shutil
import sqlite3
import time
from bisect import bisect_left
from dataclasses import replace
from pathlib import Path

from . import accuracy, board, forecast, gpus, server
from . import status as real
from .config import Config

MODELS = {"h200": 16, "h100": 32, "a100": 48, "l40s": 40, "a6000": 64, "a5000": 96, "rtx_2080_ti": 80, "gtx_1080_ti": 40}
PARTITIONS = {"gpu": ("a100", "a6000", "a5000", "rtx_2080_ti"), "preempt": tuple(MODELS)}
PER_NODE = 8
H = 3600
# name, partition, GPUs, hours elapsed, hours allowed
RUNNING = [("train-tiny-llama", "gpu", ("a100", 4), 11.4, 24), ("eval-checkpoint", "gpu", ("a5000", 1), 0.4, 2),
           *(("sweep-lr", "preempt", ("a6000", 1), 2.6 - i / 5, 8) for i in range(6))]
# name, partition, GPUs, hours allowed, hours waited, reason, tasks, hours until Slurm expects it to start
WAITING = [("ablation-no-warmup", "preempt", ("a100", 4), 8, 0.75, "Priority", 1, 3.2),
           ("long-context-test", "preempt", ("l40s", 2), 12, 2.2, "Priority", 1, None),
           ("train-less-tiny-llama", "gpu", ("a100", 4), 24, 5.0, "QOSMaxGRESPerUser", 1, None),
           ("collect-results", "gpu", ("a5000", 1), 1, 5.0, "Dependency", 12, None),
           ("one-epoch-to-rule-them-all", "gpu", ("a100", 8), 720, 9.0, "PartitionTimeLimit", 1, None)]


def status(cfg: Config, now: float) -> dict:
    """Invent what Slurm would say, and run it through the real code."""
    rng = random.Random(7)
    conn = sqlite3.connect(":memory:")
    conn.executescript(forecast.SCHEMA + accuracy.SCHEMA + real.SCHEMA)
    stamps = [int(now) - 300 * i for i in range(287, 0, -1)]
    trend: list[dict] = [{} for _ in stamps]
    pools: dict[str, dict] = {}
    for partition, models in PARTITIONS.items():
        for m in models:
            phase, busy = rng.uniform(0, 6), rng.uniform(0.75, 0.97)
            total = MODELS[m] if partition == "preempt" else MODELS[m] // 2
            free = [max(0, min(total, round(total * (1 - busy + 0.12 * math.sin(i / 40 + phase)) + rng.gauss(0, 0.6))))
                    for i in range(len(stamps))]
            for point, n in zip(trend, free):
                point[f"{partition}/{m}"] = n
            pools.setdefault(partition, {})[m] = {
                "total": total, "free": free[-1], "block": min(PER_NODE, free[-1], rng.choice((1, 2, 4, 8))),
                "hosts": {f"{partition}-{m}"}}
    conn.executemany("INSERT INTO trend VALUES (?, ?)", [(ts, json.dumps(p)) for ts, p in zip(stamps, trend)])

    end = board.slot_of(now)
    waits: dict = {}
    for partition, models in PARTITIONS.items():
        for m in models:
            typical = rng.uniform(0.1, 0.6) * H * (1 + 4 * gpus.weight(m, {})) * (3 if partition == "gpu" else 1)
            for size in (1, 2, 4, 8):
                for _ in range(60 // size):
                    bucket = bisect_left(forecast.EDGES, typical * size ** 0.5 * rng.lognormvariate(0, 1.1))
                    key = (end - rng.randint(1, 27), partition, m, size, bucket)
                    waits[key] = waits.get(key, 0) + 1
    forecast.store_waits(conn, [], waits, True)

    blank = {"nodes": 1, "node": "", "reason": "", "start": None, "priority": None, "tasks": 1}
    active = [{**blank, "id": str(1000 + i) if m != "a6000" else f"1010_{i}", "partition": part, "state": "RUNNING",
               "name": name, "need": {m: n}, "total": {m: n}, "elapsed": int(e * H), "limit": limit * H, "submitted": now - e * H - 600}
              for i, (name, part, (m, n), e, limit) in enumerate(RUNNING)]
    active += [{**blank, "id": str(1020 + i) + (f"_[0-{tasks - 1}]" if tasks > 1 else ""), "partition": part,
                "state": "PENDING", "name": name, "need": {m: n}, "total": {m: n}, "elapsed": 0, "limit": limit * H, "tasks": tasks,
                "submitted": now - w * H, "ready": now - w * H, "reason": why, "priority": 1000, "start": now + at * H if at else None}
               for i, (name, part, (m, n), limit, w, why, tasks, at) in enumerate(WAITING)]
    line = []
    for part, models in PARTITIONS.items():
        for _ in range(140):
            m, waiting = rng.choice(models), rng.random() < 0.3
            line.append({"partitions": [part], "pending": waiting, "reason": "Priority", "priority": rng.randint(1, 2000),
                         "gpus": {m: rng.choice((1, 1, 2, 4))}, "tasks": 1, "node": f"{part}-{m}",
                         "ends": now + rng.uniform(0.1, 30) * H})
    for minutes, places in ((58, 11), (30, 6)):  # an hour ago there were more people ahead
        for job in active:
            if job["reason"] == "Priority":
                ahead = forecast.in_line(job, line, pools["preempt"], now)["ahead"]
                conn.execute("INSERT INTO place VALUES (?, ?, ?)", (job["id"], int(now - minutes * 60), ahead + places))
    for i in range(26):  # how earlier estimates turned out: a little late, more often than early
        made, lead = int(now - (27 - i) * 9 * H), rng.uniform(0.4, 7) * H
        at, by = made + int(lead), ("slurm", "similar", "similar")[i % 3]
        conn.execute("INSERT INTO guesses VALUES (?, ?, ?, ?, ?, ?, NULL)",
                     (str(700 + i), by, made, at, made + int(lead * 1.7), at + int(lead * rng.gauss(0.12, 0.45))))
    done = [{"id": str(980 + i), "state": s, "ended": now - 3_000 * (i + 1), "exit": code, "name": n}
            for i, (s, code, n) in enumerate([("OUT_OF_MEMORY", "0:125", "batch-size-too-brave"),
                                              ("FAILED", "1:0", "sweep-lr-3e-1"), ("FAILED", "1:0", "sweep-lr-3e-1"),
                                              ("TIMEOUT", "0:0", "one-more-epoch")])]
    done += [{"id": str(900 + i), "state": "COMPLETED", "ended": now, "exit": "0:0", "name": "x"} for i in range(23)]
    fake = replace(cfg, partitions=list(PARTITIONS), board=True, preemptible="preempt")
    return {**real.build(fake, conn, now, active, done, line, pools.get), "demo": True}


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
    answer = json.dumps({"now": 0, "doc": made["status"]}, separators=(",", ":"))
    (folder / "api/status").write_text(answer)
    page = folder / "index.html"
    page.write_text(server.with_status(page.read_text(encoding="utf-8"), answer), encoding="utf-8")
    (folder / "api/leaderboard").write_text(json.dumps(made["leaderboard"]))


def documents(cfg: Config) -> dict[str, dict]:
    now = time.time()
    return {"status": status(cfg, now), "leaderboard": leaderboard(cfg, now)}
