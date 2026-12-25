"""The leaderboard: who used the most, and the best, GPUs.

Everyone's accounting records are summed into half-day slots per user and GPU
model in a local SQLite file; jobs themselves are never stored. Unless the
config says `names = real`, other users leave this module only as aliases.

A slot is half a local calendar day (00-12, 12-24), numbered 2 * date ordinal
+ half. Windows are whole slots, so a window and the one before it compare.
"""

from __future__ import annotations

import math
import secrets
import sqlite3
import subprocess
import sys
import time
from collections import defaultdict
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Callable, Iterable

from . import forecast, gpus, slurm, storage
from .config import Config

WINDOWS = (3, 7, 30, 180, 365)  # days
HEAT_DAYS = 182
CHUNK_SLOTS = 14          # one sacct call covers at most a week
MIN_TITLE_HOURS = 24
# A job shows up in sacct's GPU rows only once it starts, so its submission is
# known late. Every slot is therefore read with the three days after it, and
# redone at each refresh until those have passed.
SETTLE_S = 3 * 86_400
REQUEUE_LOOP_S = 60       # a requeued run shorter than this was not preempted

LIVE_STATES = {"RUNNING", "SUSPENDED", "COMPLETING", "STOPPED"}


# --- time slots -------------------------------------------------------------

def slot_of(ts: float) -> int:
    t = datetime.fromtimestamp(ts)
    return 2 * t.toordinal() + (t.hour >= 12)


def slot_start(slot: int) -> datetime:
    return datetime.fromordinal(slot // 2) + timedelta(hours=12 * (slot % 2))


def slot_bounds(slot: int) -> tuple[float, float]:
    return slot_start(slot).timestamp(), slot_start(slot + 1).timestamp()


# --- sacct ------------------------------------------------------------------

@dataclass
class Activity:
    submits: int = 0    # distinct submit moments, so a job array counts once
    night: int = 0      # of those, 00:00-06:00
    preempted: int = 0
    longest: int = 0    # seconds, the longest run as of the slot's end


def aggregate(lines: Iterable[str], slots: Iterable[int], now: float,
              preemptible: Callable[[str], bool], node_models: Callable[[], dict[str, str]] = dict):
    """Sum sacct rows into {(slot, user, gpu): [gpu_s, preemptible_gpu_s]} and
    {(slot, user): Activity}, for the given slots only."""
    bounds = {s: slot_bounds(s) for s in slots}
    first, last = min(bounds), max(bounds)
    usage: dict = defaultdict(lambda: [0, 0])
    activity: dict = defaultdict(Activity)
    submitted: dict[str, tuple[str, float]] = {}  # job -> its first submission
    seen = set()
    by_node = None
    for line in lines:
        fields = line.rstrip("\n").split("|")
        if len(fields) < 8:
            continue
        job, user, partition, state, submit, start, end, tres, *nodelist = fields
        models = slurm.allocated_gpus(tres)
        if set(models) == {"gpu"} and nodelist:
            # This site records how many GPUs, not which: ask the node.
            by_node = node_models() if by_node is None else by_node
            models = {by_node.get(slurm.first_node(nodelist[0]), "gpu"): models["gpu"]}
        if not user or not models:
            continue
        state = state.split(" ")[0]
        at = slurm.parse_time(submit)
        if at is not None and (job not in submitted or at < submitted[job][1]):
            submitted[job] = (user, at)
        t0 = slurm.parse_time(start)
        # `sacct -D` lists every run of a requeued job; each has its own start.
        if t0 is None or (job, t0) in seen:
            continue
        seen.add((job, t0))
        t1 = slurm.parse_time(end)
        if t1 is None:
            if state not in LIVE_STATES:
                continue  # a broken record: no end, yet not running
            t1 = now
        t1 = min(t1, now)
        spare = preemptible(partition)
        if t1 > t0:
            for slot in range(max(first, slot_of(t0)), min(last, slot_of(t1)) + 1):
                if slot not in bounds:
                    continue
                lo, hi = bounds[slot]
                seconds = min(t1, hi) - max(t0, lo)
                if seconds <= 0:
                    continue
                for gpu, n in models.items():
                    cell = usage[(slot, user, gpu)]
                    cell[0] += round(seconds * n)
                    cell[1] += round(seconds * n) if spare else 0
                a = activity[(slot, user)]
                a.longest = max(a.longest, round(min(t1, hi) - t0))
        # A preempted run ends PREEMPTED, or REQUEUED when the job goes back
        # in line (PreemptMode=REQUEUE). Jobs that requeue themselves every
        # few seconds look the same but for their length.
        if state == "PREEMPTED" or (state == "REQUEUED" and spare and t1 - t0 >= REQUEUE_LOOP_S):
            slot = slot_of(t1)
            if slot in bounds:
                activity[(slot, user)].preempted += 1
    for user, at in set(submitted.values()):
        slot = slot_of(at)
        if slot in bounds:
            a = activity[(slot, user)]
            a.submits += 1
            a.night += datetime.fromtimestamp(at).hour < 6
    return dict(usage), dict(activity)


def fetch(slots: list[int], timeout: float, preemptible: Callable[[str], bool]):
    now = time.time()
    end = min(now, slot_bounds(slots[-1])[1] + SETTLE_S)
    lines = slurm.accounting(slot_start(slots[0]), datetime.fromtimestamp(end).replace(microsecond=0), timeout)
    models = lru_cache(maxsize=None)(slurm.node_models)
    return (*aggregate(lines, slots, now, preemptible, models), forecast.waits(lines, slots, slot_of, models))


# --- storage ----------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS names (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS slots (slot INTEGER PRIMARY KEY, computed_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS usage (
    slot INTEGER, user INTEGER, gpu INTEGER, sec INTEGER NOT NULL, spare INTEGER NOT NULL,
    PRIMARY KEY (slot, user, gpu)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS activity (
    slot INTEGER, user INTEGER, submits INTEGER NOT NULL, night INTEGER NOT NULL,
    preempted INTEGER NOT NULL, longest INTEGER NOT NULL,
    PRIMARY KEY (slot, user)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS aliases (user INTEGER PRIMARY KEY, alias TEXT NOT NULL UNIQUE);
"""


def store(conn: sqlite3.Connection, slots: Iterable[int], usage: dict, activity: dict, now: float) -> None:
    slots = [(s,) for s in slots]
    names = {(name,) for _, user, gpu in usage for name in (user, gpu)} | {(u,) for _, u in activity}
    with conn:
        conn.executemany("INSERT OR IGNORE INTO names (name) VALUES (?)", sorted(names))
        ids = dict(conn.execute("SELECT name, id FROM names"))
        for table in ("usage", "activity"):
            conn.executemany(f"DELETE FROM {table} WHERE slot = ?", slots)
        conn.executemany("INSERT INTO usage VALUES (?, ?, ?, ?, ?)",
                         [(s, ids[u], ids[g], *cell) for (s, u, g), cell in sorted(usage.items())])
        conn.executemany("INSERT INTO activity VALUES (?, ?, ?, ?, ?, ?)",
                         [(s, ids[u], a.submits, a.night, a.preempted, a.longest)
                          for (s, u), a in sorted(activity.items())])
        conn.executemany("INSERT OR REPLACE INTO slots VALUES (?, ?)", [(s, int(now)) for s, in slots])


def due_slots(conn: sqlite3.Connection, now: float, days: int) -> list[int]:
    """Finished slots never computed, or computed before their jobs settled."""
    computed = dict(conn.execute("SELECT slot, computed_at FROM slots"))
    end = slot_of(now)
    return [s for s in range(max(end - 2 * days, storage.oldest_slot(conn)), end)
            if s not in computed or computed[s] < slot_bounds(s)[1] + SETTLE_S]


def chunks(slots: list[int], size: int = CHUNK_SLOTS) -> list[list[int]]:
    out: list[list[int]] = []
    for s in slots:
        if out and out[-1][-1] == s - 1 and len(out[-1]) < size:
            out[-1].append(s)
        else:
            out.append([s])
    return out


# --- aliases ----------------------------------------------------------------

ADJECTIVES = """Neon Velvet Cosmic Turbo Silent Electric Midnight Golden Pixel Crimson Lunar Solar
Quantum Frozen Hidden Rapid Lucky Sleepy Mighty Gentle Curious Brave Dizzy Fuzzy Jolly Noble Rusty
Salty Sneaky Stormy Swift Wild Zesty Amber Azure Cobalt Coral Jade Mystic Orbital""".split()
ANIMALS = """Fox Otter Panda Lynx Raven Koala Gecko Heron Bison Moose Badger Falcon Dolphin Walrus
Ferret Penguin Tiger Rabbit Beaver Hedgehog Jaguar Narwhal Octopus Puffin Quokka Raccoon Salmon Toucan
Turtle Wombat Yak Zebra Alpaca Capybara Dingo Ibex Lemur Mantis Newt Owl""".split()


def public_names(conn: sqlite3.Connection, users: Iterable[str], cfg: Config) -> dict[str, str]:
    """Real username -> the name that may leave this machine. An alias is drawn
    at random and kept, so it cannot be computed from the username."""
    if cfg.real_names:
        return {u: u for u in users}
    ids = dict(conn.execute("SELECT name, id FROM names"))
    known = dict(conn.execute("SELECT user, alias FROM aliases"))
    taken = set(known.values()) | {cfg.me}
    names = {}
    with conn:
        for u in sorted(users):
            if u == cfg.user:
                names[u] = cfg.me
                continue
            if ids[u] not in known:
                alias = cfg.me
                while alias in taken:
                    alias = f"{secrets.choice(ADJECTIVES)} {secrets.choice(ANIMALS)} {secrets.randbelow(90) + 10}"
                taken.add(alias)
                known[ids[u]] = alias
                conn.execute("INSERT INTO aliases VALUES (?, ?)", (ids[u], alias))
            names[u] = known[ids[u]]
    return names


# --- the document -----------------------------------------------------------

Weigh = Callable[[str], float]


def lux_min_hours(days: int) -> float:
    """Hours needed for the card-quality board, so five minutes on a B300 don't win it."""
    return min(6.0 * days, 360.0)


def _totals(conn, lo: int, hi: int, weigh: Weigh) -> dict[str, dict]:
    users: dict[str, dict] = {}
    for user, gpu, sec, spare in conn.execute(
            """SELECT u.name, g.name, SUM(sec), SUM(spare) FROM usage
               JOIN names u ON u.id = user JOIN names g ON g.id = gpu
               WHERE slot >= ? AND slot < ? GROUP BY user, gpu""", (lo, hi)):
        r = users.setdefault(user, {"u": user, "h": 0.0, "w": 0.0, "spare": 0.0, "gpus": {}})
        r["gpus"][gpu] = sec / 3600
        r["h"] += sec / 3600
        r["w"] += sec / 3600 * weigh(gpu)
        r["spare"] += spare / 3600
    for r in users.values():
        r["lux"] = round(r["w"] / r["h"], 2) if r["h"] else 0.0
    return users


def _ranks(users: dict[str, dict], days: int, names: dict[str, str]) -> dict[str, dict[str, int]]:
    """Ties go by public name: the order of the real ones would be a hint."""
    scores = {
        "hours": {u: r["h"] for u, r in users.items()},
        "power": {u: r["w"] for u, r in users.items()},
        "lux": {u: r["lux"] for u, r in users.items() if r["h"] >= lux_min_hours(days)},
    }
    ranks: dict[str, dict[str, int]] = {u: {} for u in users}
    for board, score in scores.items():
        for i, u in enumerate(sorted(score, key=lambda u: (-score[u], -users[u]["h"], names.get(u, u))), 1):
            ranks[u][board] = i
    return ranks


def titles(rows: list[dict], days: int, weigh: Weigh) -> dict[str, list[str]]:
    rows = [r for r in rows if r["h"] >= MIN_TITLE_HOURS]
    got: dict[str, list[str]] = defaultdict(list)

    def best(title, key, floor):  # one holder per window
        top = max(rows, key=lambda r: (key(r), r["h"]), default=None)
        if top is not None and key(top) >= floor:
            got[top["u"]].append(title)

    best("rising", lambda r: r["prev"].get("hours", 0) - r["rank"]["hours"], 10)
    best("spare", lambda r: r["spare"], 1)
    best("night", lambda r: r["night"], 3)
    best("phoenix", lambda r: r["preempted"], 3)
    best("collector", lambda r: len(r["gpus"]), 4)
    best("nail", lambda r: r["longest"], 86_400)
    for r in rows:
        if days >= 7 and r["active_days"] >= days:
            got[r["u"]].append("streak")
        if days >= 30 and r["best_day"] >= 0.5 * r["h"]:
            got[r["u"]].append("burst")
        if sum(h for g, h in r["gpus"].items() if weigh(g) < gpus.COMMON_BELOW) >= 0.5 * r["h"]:
            got[r["u"]].append("archaeologist")
        if r["submits"] >= 30 and max(r["gpus"].values()) >= 0.99 * r["h"]:
            got[r["u"]].append("loyal")
    return dict(got)


def window(conn: sqlite3.Connection, end: int, days: int, weigh: Weigh, names: dict[str, str] = {}) -> dict:
    """The boards for the `days` before slot `end`."""
    lo = end - 2 * days
    done = {s for s, in conn.execute("SELECT slot FROM slots WHERE slot >= ? AND slot < ?", (lo - 2 * days, end))}
    has_prev = all(s in done for s in range(lo - 2 * days, lo))
    users = _totals(conn, lo, end, weigh)
    ranks = _ranks(users, days, names)
    prev = _ranks(_totals(conn, lo - 2 * days, lo, weigh), days, names) if has_prev else {}
    acts = {u: rest for u, *rest in conn.execute(
        """SELECT name, SUM(submits), SUM(night), SUM(preempted), MAX(longest) FROM activity
           JOIN names ON id = user WHERE slot >= ? AND slot < ? GROUP BY user""", (lo, end))}
    # A "day" is two slots counted back from the window's end.
    per_day = {u: rest for u, *rest in conn.execute(
        """SELECT name, COUNT(*), MAX(s) FROM (
               SELECT user, SUM(sec) AS s FROM usage WHERE slot >= ? AND slot < ?
               GROUP BY user, (? - 1 - slot) / 2
           ) JOIN names ON id = user GROUP BY user""", (lo, end, end))}
    rows = []
    for u, r in users.items():
        submits, night, preempted, longest = acts.get(u, (0, 0, 0, 0))
        active_days, best_day = per_day[u]
        rows.append({**r, "submits": submits, "night": night, "preempted": preempted, "longest": longest,
                     "active_days": active_days, "best_day": best_day / 3600,
                     "rank": ranks[u], "prev": prev.get(u, {})})
    rows.sort(key=lambda r: r["rank"]["hours"])
    won = titles(rows, days, weigh)
    for r in rows:
        r["titles"] = won.get(r["u"], [])
    return {"days": days, "covered": all(s in done for s in range(lo, end)), "has_prev": has_prev,
            "lux_min_hours": lux_min_hours(days), "rows": rows}


def _round(value: float) -> float:
    return round(value, 1) if value < 100 else round(value)


def document(conn: sqlite3.Connection, now: float, cfg: Config) -> dict:
    def weigh(model: str) -> float:
        return gpus.weight(model, cfg.weights)

    end = slot_of(now)
    everyone = {u for u, in conn.execute("SELECT name FROM names WHERE id IN (SELECT user FROM usage)")}
    names = public_names(conn, everyone, cfg)
    windows = [window(conn, end, d, weigh, names) for d in WINDOWS]
    for w in windows:
        for r in w["rows"]:
            for key in ("h", "w", "spare", "best_day"):
                r[key] = _round(r[key])
            r["gpus"] = {g: _round(h) for g, h in sorted(r["gpus"].items(), key=lambda kv: -kv[1])}
    last_day = date.fromordinal(end // 2 - 1)  # whole days only
    heat: dict[str, list[int]] = {}
    for u, day, sec in conn.execute(
            """SELECT name, slot / 2, SUM(sec) FROM usage JOIN names ON id = user
               WHERE slot / 2 > ? AND slot / 2 <= ? GROUP BY user, slot / 2""",
            (last_day.toordinal() - HEAT_DAYS, last_day.toordinal())):
        series = heat.setdefault(u, [0] * HEAT_DAYS)
        series[day - last_day.toordinal() + HEAT_DAYS - 1] = math.ceil(sec / 3600)
    models = sorted({m for w in windows for r in w["rows"] for m in r["gpus"]}, key=lambda m: (-weigh(m), m))
    for w in windows:
        for r in w["rows"]:
            r["u"] = names[r["u"]]
    return {
        "kind": "leaderboard", "me": cfg.user if cfg.real_names else cfg.me, "aliased": not cfg.real_names,
        # Slurm's PrivateData setting hides other people's jobs on some sites.
        "only_me": everyone <= {cfg.user},
        "generated": int(now * 1000), "until": int(slot_bounds(end - 1)[1] * 1000),
        "weights": {m: weigh(m) for m in models},
        "tiers": gpus.TIERS, "unrated": [m for m in models if not gpus.known(m, cfg.weights)],
        "windows": windows,
        "heat": {"last_day": last_day.isoformat(), "days": HEAT_DAYS,
                 # Sorted by alias: the stored order follows the real names.
                 "users": {names[u]: heat[u] for u in sorted(heat, key=names.get)}},
    }


# --- refresh ----------------------------------------------------------------

def refresh(conn: sqlite3.Connection, cfg: Config, timeout: float = 600) -> int:
    """Fill in what is missing, newest first; returns how many chunks failed."""
    conn.executescript(SCHEMA + forecast.SCHEMA)
    due, recent = due_slots(conn, time.time(), cfg.history_days), forecast.unread(conn, slot_of(time.time()), cfg.history_days)
    todo = chunks(sorted({*due, *recent}))
    with ThreadPoolExecutor(cfg.workers) as pool:
        # Each chunk commits, so an interrupted first run picks up where it stopped.
        jobs = {pool.submit(fetch, c, timeout, cfg.is_preemptible): c for c in reversed(todo)}
        try:
            finished = enumerate(as_completed(jobs), 1)
            missing = [jobs[job] for i, job in finished if not _save(conn, jobs[job], job, i, len(jobs))]
        except BaseException:  # Ctrl-C: do not send the queued calls any more
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    storage.expire(conn, time.time())
    if recent and not any(chunk[-1] >= recent[0] for chunk in missing):
        forecast.mark_read(conn)
    return len(missing)


def _save(conn: sqlite3.Connection, chunk: list[int], job: Future, number: int, total: int) -> bool:
    span = f"{slot_start(chunk[0]):%Y-%m-%d} to {slot_start(chunk[-1]):%Y-%m-%d}"
    try:
        usage, activity, waits = job.result()
        # Before the slots are marked as done, and only what is recent enough to use.
        if chunk[-1] >= slot_of(time.time()) - 2 * forecast.KEEP_DAYS:
            forecast.store_waits(conn, chunk, waits, True)
        store(conn, chunk, usage, activity, time.time())
    except (subprocess.SubprocessError, OSError) as err:
        print(f"leaderboard: {span} failed: {err}", file=sys.stderr)
        return False
    print(f"leaderboard: read {span} ({number}/{total})", file=sys.stderr, flush=True)
    return True
