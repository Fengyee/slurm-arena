"""When will my waiting jobs start?

Four sources, none of which needs more than an ordinary user's rights:

- Slurm's own plan (`squeue`'s expected start). It assumes every job runs up to
  its time limit, and Slurm makes one only for the first jobs in line.
- How long similar jobs really waited, from accounting. Kept as counts per half
  day, partition, GPU model and size; never who waited.
- The line: how many jobs go first, and when enough GPUs come free if every
  running job uses its whole time limit.
- The reason Slurm gives. Some jobs wait for your other jobs, not for the
  cluster, and some will never start.
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from bisect import bisect_left
from collections import defaultdict
from datetime import datetime
from typing import Callable, Iterable

from . import slurm, storage
from .config import Config

KEEP_DAYS = storage.WAITS_DAYS  # how far back a wait still says something about today
MIN_SAMPLES = 8
OWN_EVERY = 6 * 3600     # without the leaderboard, seconds between reads of my own past jobs
MOVED_OVER = 3600
FAR = 30 * 86_400

SCHEMA = """
CREATE TABLE IF NOT EXISTS waits (
    slot INTEGER, everyone INTEGER, partition TEXT, model TEXT, size INTEGER, bucket INTEGER, n INTEGER NOT NULL,
    PRIMARY KEY (slot, everyone, partition, model, size, bucket)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS place (job TEXT, ts INTEGER, ahead INTEGER NOT NULL, PRIMARY KEY (job, ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS marks (name TEXT PRIMARY KEY, value INTEGER NOT NULL);
"""

# --- why a job waits --------------------------------------------------------

EXACT = {
    "Resources": "next", "Priority": "queue", "None": "queue", "": "queue",
    "Dependency": "dependency", "BeginTime": "time", "JobHeldUser": "held", "JobHeldAdmin": "admin",
    "JobArrayTaskLimit": "quota",
    "ReqNodeNotAvail": "nodes", "PartitionDown": "nodes", "PartitionInactive": "nodes", "Reservation": "nodes",
    "DependencyNeverSatisfied": "never", "BadConstraints": "never", "PartitionTimeLimit": "never",
    "PartitionNodeLimit": "never", "InvalidAccount": "never", "InvalidQOS": "never", "AccountNotAllowed": "never",
    "QOSNotAllowed": "never",
}
MY_TURN = {"queue", "next"}          # only the line decides when it starts
COMPETING = MY_TURN | {"nodes"}


def why(reason: str) -> str:
    """One of a few plain answers, for Slurm's hundred-odd reasons."""
    if reason in EXACT:
        return EXACT[reason]
    if reason.startswith("Nodes required for job are DOWN"):
        return "nodes"
    if reason.startswith(("QOS", "Assoc", "Max")):
        if "PerJob" in reason or reason.startswith(("QOSMin", "AssocMin")):
            return "never"  # this job alone is over the limit
        return "quota" if "PerUser" in reason else "group"
    return "other"


# --- how long similar jobs waited -------------------------------------------

MINUTE, HOUR, DAY = 60, 3600, 86_400
# Bucket i holds waits up to EDGES[i]; the last one, everything longer.
EDGES = [MINUTE, 5 * MINUTE, 10 * MINUTE, 20 * MINUTE, 30 * MINUTE, 45 * MINUTE, HOUR, 1.5 * HOUR, 2 * HOUR, 3 * HOUR,
         4 * HOUR, 6 * HOUR, 8 * HOUR, 12 * HOUR, 16 * HOUR, DAY, 1.5 * DAY, 2 * DAY, 3 * DAY, 4 * DAY, 7 * DAY, 14 * DAY]


def size_of(gpus: int) -> int:
    """1, 2, 4, 8, ...: jobs of similar size share a bucket."""
    size = 1
    while size < gpus:
        size *= 2
    return size


def waits(lines: Iterable[str], slots: Iterable[int], slot_of: Callable[[float], int],
          node_models: Callable[[], dict[str, str]] = dict) -> dict[tuple, int]:
    """sacct rows -> {(slot, partition, model, size, bucket): people}. A person
    counts once per cell, or one array of 500 tasks would speak for everybody."""
    wanted, who, by_node = set(slots), defaultdict(set), None
    for line in lines:
        fields = line.rstrip("\n").split("|")
        if len(fields) < 10:
            continue
        _, user, partition, _, submit, start, _, tres, nodelist, eligible = fields[:10]
        gpus, began = slurm.allocated_gpus(tres), slurm.parse_time(start)
        if not gpus or began is None or slot_of(began) not in wanted:
            continue
        # A dependency or --begin is not the cluster's fault; count from when it was ready.
        ready = max(filter(None, (slurm.parse_time(submit), slurm.parse_time(eligible))), default=None)
        if ready is None or ready > began:
            continue
        if set(gpus) == {"gpu"}:
            by_node = node_models() if by_node is None else by_node
            gpus = {by_node.get(slurm.first_node(nodelist), "gpu"): gpus["gpu"]}
        bucket = bisect_left(EDGES, began - ready)
        for model, n in gpus.items():
            who[(slot_of(began), partition, model, size_of(n), bucket)].add(user)
    return {key: len(users) for key, users in who.items()}


def store_waits(conn: sqlite3.Connection, slots: Iterable[int], found: dict[tuple, int], everyone: bool) -> None:
    with conn:
        conn.executemany("DELETE FROM waits WHERE slot = ? AND everyone = ?", [(s, everyone) for s in slots])
        conn.executemany("INSERT INTO waits VALUES (?, ?, ?, ?, ?, ?, ?)",
                         [(slot, everyone, *rest, n) for (slot, *rest), n in sorted(found.items())])


def unread(conn: sqlite3.Connection, end: int, days: int) -> range:
    """Slots a leaderboard from before this module existed must be read for again."""
    done = conn.execute("SELECT 1 FROM marks WHERE name = 'everyones_waits'").fetchone()
    return range(0) if done else range(end - 2 * min(days, KEEP_DAYS), end)


def mark_read(conn: sqlite3.Connection) -> None:
    with conn:
        conn.execute("INSERT OR REPLACE INTO marks VALUES ('everyones_waits', 1)")


def read_own(conn: sqlite3.Connection, cfg: Config, now: float) -> None:
    """Without the leaderboard, learn from my own past jobs only."""
    from . import board  # it imports this module
    last = conn.execute("SELECT value FROM marks WHERE name = 'own_waits'").fetchone()
    if last and now - last[0] < OWN_EVERY:
        return
    with conn:  # first, so that a site without accounting is not asked every two minutes
        conn.execute("INSERT OR REPLACE INTO marks VALUES ('own_waits', ?)", (int(now),))
    end = board.slot_of(now)
    for slots in board.chunks(list(range(end - 2 * KEEP_DAYS, end + 1))):
        until = min(now, board.slot_bounds(slots[-1])[1])
        try:
            lines = slurm.accounting(board.slot_start(slots[0]), datetime.fromtimestamp(until).replace(microsecond=0),
                                     60, cfg.user)
            store_waits(conn, slots, waits(lines, slots, board.slot_of, slurm.node_models), False)
        except (subprocess.SubprocessError, OSError) as err:
            print(f"past waits: {err}", file=sys.stderr)
            return


class Past:
    """The last two weeks of waits, read once per document."""

    def __init__(self, conn: sqlite3.Connection, floor: int, everyone: bool):
        self.rows = conn.execute(
            """SELECT partition, model, size, bucket, SUM(n) FROM waits WHERE slot >= ? AND everyone = ?
               GROUP BY partition, model, size, bucket""", (floor, everyone)).fetchall()

    def counts(self, partitions: Iterable[str], model: str | None = None, size: int | None = None) -> list[int]:
        found = [0] * (len(EDGES) + 1)
        for partition, m, s, bucket, n in self.rows:
            if partition in partitions and model in (None, m) and size in (None, s):
                found[bucket] += n
        return found

    def similar(self, partitions: list[str], model: str | None, gpus: int, waited: float) -> dict | None:
        """How much longer jobs like this one waited, given that it has waited
        this long already. The closest group with enough jobs in it wins."""
        for like, args in (("size", (model, size_of(gpus))), ("model", (model, None)), ("partition", (None, None))):
            if like != "partition" and model is None:
                continue
            counts = self.counts(partitions, *args)
            n = sum(counts)
            if n < MIN_SAMPLES:
                continue
            left = [c * _after(i, waited) for i, c in enumerate(counts)]
            shorter = 1 - sum(left) / n
            if sum(left) < MIN_SAMPLES / 2:  # too few waited this long to say more
                return {"like": like, "n": n, "shorter": round(shorter, 2)}
            return {"like": like, "n": n, "shorter": round(shorter, 2),
                    "p50": max(0, round(quantile(left, 0.5, waited) - waited)),
                    "p90": max(0, round(quantile(left, 0.9, waited) - waited))}
        return None

    def typical(self, partitions: list[str], model: str) -> int | None:
        """The median wait for one GPU of this model."""
        counts = self.counts(partitions, model, 1)
        return round(quantile(counts, 0.5)) if sum(counts) >= MIN_SAMPLES else None


def _span(bucket: int) -> tuple[float, float]:
    low = EDGES[bucket - 1] if bucket else 0
    return low, EDGES[bucket] if bucket < len(EDGES) else 2 * low


def _after(bucket: int, waited: float) -> float:
    """The share of a bucket's waits that were longer than `waited`."""
    low, high = _span(bucket)
    return min(1.0, max(0.0, (high - waited) / (high - low)))


def quantile(counts: list[float], q: float, waited: float = 0) -> float:
    goal = q * sum(counts)
    for bucket, n in enumerate(counts):
        if n and goal <= n:
            low, high = _span(bucket)
            low = max(low, waited)
            return low + max(0.0, high - low) * goal / n
        goal -= n
    return _span(len(EDGES))[1]


# --- the line ---------------------------------------------------------------

def in_line(job: dict, line: list[dict], models: dict[str, dict], now: float) -> dict | None:
    """Who goes before this job, and when its GPUs come free at the latest."""
    if job["priority"] is None:
        return None
    mine = set(job["partition"].split(","))
    before = [j for j in line if j["pending"] and mine.intersection(j["partitions"])
              and j["priority"] > job["priority"] and why(j["reason"]) in COMPETING]
    found = {"ahead": sum(j["tasks"] for j in before)}
    if len(job["need"]) != 1 or "gpu" in job["need"]:
        return found
    model, = job["need"]
    row = models.get(model)
    same = [j for j in before if model in j["gpus"]]
    found["same"] = sum(j["tasks"] for j in same)
    found["same_gpus"] = sum(j["gpus"][model] * j["tasks"] for j in same)
    if row is None:
        return found
    # A rough bound: everyone runs to the limit, and any free GPU will do.
    short = found["same_gpus"] + job["total"][model] - row["free"]
    releases = sorted((max(now, j["ends"]), j["gpus"][model]) for j in line
                      if not j["pending"] and j["ends"] and j["node"] in row["hosts"] and model in j["gpus"])
    for at, gpus in releases:
        if short <= 0:
            break
        short -= gpus
        if short <= 0:
            found["room"] = int(at)
    return found


def moved(conn: sqlite3.Connection, now: float, places: dict[str, int], every: float) -> dict[str, list[int]]:
    """{job: [places gained, over how many seconds]}, over about the last hour."""
    last = conn.execute("SELECT MAX(ts) FROM place").fetchone()[0]
    with conn:
        if last is None or now - last >= every:
            conn.executemany("INSERT OR REPLACE INTO place VALUES (?, ?, ?)",
                             [(job, int(now), ahead) for job, ahead in places.items()])
        conn.execute("DELETE FROM place WHERE ts < ?", (now - MOVED_OVER,))
    found = {}
    for job, ahead in places.items():
        first = conn.execute("SELECT ts, ahead FROM place WHERE job = ? ORDER BY ts LIMIT 1", (job,)).fetchone()
        if first and now - first[0] >= every:
            found[job] = [first[1] - ahead, int(now - first[0])]
    return found


# --- the answer -------------------------------------------------------------

def eta(job: dict, active: list[dict], now: float) -> dict | None:
    """The best single guess, and where it comes from."""
    cause = job["why"]
    if cause in ("never", "held", "admin"):
        return None
    # Behind a job without a time limit, Slurm plans a year ahead; that says nothing.
    if job["start"] and (cause == "time" or job["start"] - now < FAR):
        return {"by": "begin" if cause == "time" else "slurm", "at": int(max(now, job["start"]))}
    if cause == "quota":  # it goes in when one of mine is done
        array = job["id"].split("_")[0] + "_" if job["reason"] == "JobArrayTaskLimit" else ""
        mine = [j for j in active if j["state"] == "RUNNING" and j["limit"] and j["elapsed"] is not None
                and j["id"].startswith(array)]
        near = [j for j in mine if j["partition"] in job["partition"].split(",")] or mine
        # A limit on GPUs needs enough of them back; a limit on jobs, only one job.
        short = sum(job["total"].values()) if "GRES" in job["reason"].upper() else 0
        for j in sorted(near, key=lambda j: j["limit"] - j["elapsed"]):
            short -= sum(j["total"].values())
            if short <= 0:
                return {"by": "quota", "at": int(now + max(0, j["limit"] - j["elapsed"])), "after": j["id"]}
        return None
    if cause in MY_TURN:
        past, line = job.get("similar"), job.get("line")
        if past and "p50" in past:
            return {"by": "similar", "at": int(now + past["p50"])}
        if line and "room" in line:
            return {"by": "room", "at": line["room"]}
    return None


def predict(cfg: Config, conn: sqlite3.Connection, now: float, active: list[dict], line: list[dict] | None,
            models_in: Callable[[str], dict[str, dict]], past: Past, every: float) -> None:
    """Add `why`, `line`, `similar` and `eta` to each of my waiting jobs."""
    waiting = [j for j in active if j["state"] == "PENDING"]
    for job in waiting:
        job["why"] = why(job["reason"])
        partitions = job["partition"].split(",")
        if job["why"] not in MY_TURN:
            continue
        if line:
            job["line"] = in_line(job, line, models_in(job["partition"]), now)
        if job["need"]:
            model = next(iter(job["need"])) if len(job["need"]) == 1 and "gpu" not in job["need"] else None
            job["similar"] = past.similar(partitions, model, sum(job["total"].values()),
                                          max(0, now - job["ready"]) if job["ready"] else 0)
    steps = moved(conn, now, {j["id"]: j["line"]["ahead"] for j in waiting if j.get("line")}, every)
    for job in waiting:
        if job["id"] in steps:
            job["line"]["moved"] = steps[job["id"]]
        job["eta"] = eta(job, active, now)
