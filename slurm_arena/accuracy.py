"""Were the expected starts right?

The first estimate each source gives for a job of mine is kept, and compared
with when the job really started. The first, because it is the one people plan
by; the last one before a start is nearly always right. Three rules keep the
score honest:

- A job past its estimate and still waiting counts as late, and so does one I
  cancelled by then. Counting only the jobs that started would flatter us.
- An array counts once, and of a batch of equal jobs only one is followed at a
  time, or one sweep would speak for every job.
- A job that was put on hold, or cancelled before its time, says nothing.
"""

from __future__ import annotations

import math
import sqlite3
from collections import defaultdict

MIN_RESULTS = 5
LATEST = 30              # results in a score: what matters is how it does lately
CLOSE = 600              # seconds off that nobody would call early or late
CLOCKS = 5               # seconds the login node's clock may differ from the controller's

SCHEMA = """
CREATE TABLE IF NOT EXISTS guesses (
    job TEXT, by TEXT, made INTEGER NOT NULL, at INTEGER NOT NULL, most INTEGER, started INTEGER, gone INTEGER,
    PRIMARY KEY (job, by)
) WITHOUT ROWID;
"""


def whole(job_id: str) -> str:
    """The array a task belongs to; any other job is itself."""
    return job_id.split("_")[0]


def settle(conn: sqlite3.Connection, active: list[dict], done: list[dict]) -> None:
    """Close the guesses whose jobs have started, or have left without."""
    starts, ends = defaultdict(list), defaultdict(list)
    for job in active:
        if job["state"] != "PENDING" and job["start"]:
            starts[whole(job["id"])].append(job["start"])
    for job in done:
        key, start = whole(job.get("job", job["id"])), job.get("start")
        ends[key].append(job["ended"])
        # Some versions of Slurm give a job cancelled in line its end as its start.
        if start and not (job["state"] == "CANCELLED" and start >= job["ended"]):
            starts[key].append(start)
    waiting = {whole(j["id"]): j["why"] for j in active if j["state"] == "PENDING"}
    for job, by, made, at in conn.execute(
            "SELECT job, by, made, at FROM guesses WHERE started IS NULL AND gone IS NULL").fetchall():
        began = min((s for s in starts[job] if s >= made - CLOCKS), default=None)
        left = max((e for e in ends[job] if e >= made), default=None)
        if began is not None:
            conn.execute("UPDATE guesses SET started = ? WHERE job = ? AND by = ?", (int(max(began, made)), job, by))
        elif job in waiting:
            if waiting[job] in ("held", "admin", "time", "dependency"):
                conn.execute("DELETE FROM guesses WHERE job = ? AND by = ?", (job, by))
        elif left is not None and left > at:
            conn.execute("UPDATE guesses SET gone = ? WHERE job = ? AND by = ?", (int(left), job, by))
        elif left is not None:
            conn.execute("DELETE FROM guesses WHERE job = ? AND by = ?", (job, by))


def note(conn: sqlite3.Connection, now: float, waiting: list[dict]) -> None:
    """Keep the first estimate per job and source."""
    def alike(job: dict) -> tuple:
        return job["name"], job["partition"], tuple(sorted(job["total"].items()))
    known = {(job, by): settled for job, by, settled in conn.execute(
        "SELECT job, by, started IS NOT NULL OR gone IS NOT NULL FROM guesses")}
    followed = {(alike(j), by) for j in waiting for by in ("slurm", "quota", "similar", "room")
                if known.get((whole(j["id"]), by)) == 0}
    for job in sorted((j for j in waiting if j.get("eta")), key=lambda j: j["eta"]["at"]):
        key, by, at = whole(job["id"]), job["eta"]["by"], job["eta"]["at"]
        if by == "begin" or (key, by) in known or (alike(job), by) in followed:
            continue  # a start I asked for myself is not an estimate
        p90 = (job.get("similar") or {}).get("p90")
        conn.execute("INSERT OR IGNORE INTO guesses VALUES (?, ?, ?, ?, ?, NULL, NULL)",
                     (key, by, int(now), int(at), None if p90 is None else int(now + p90)))
        known[key, by] = 0
        followed.add((alike(job), by))


def _sum_up(results: list[tuple[float, int]]) -> dict:
    """[(seconds late, seconds foreseen)], oldest first -> how far off they were."""
    results = results[-LATEST:]
    n = len(results)
    if n < MIN_RESULTS:
        return {"n": n}
    middle = (n - 1) // 2
    off = sorted(abs(late) for late, _ in results)[middle]
    return {"n": n, "within": None if off == math.inf else int(off),  # None: half are late, and by how much is not known yet
            "lead": sorted(lead for _, lead in results)[middle],
            "later": sum(late > CLOSE for late, _ in results), "sooner": sum(late < -CLOSE for late, _ in results)}


def score(conn: sqlite3.Connection, now: float, waiting: set[str]) -> dict:
    """The score over all sources, for each one, and for "9 in 10 within"."""
    first, by_source, bands = {}, defaultdict(list), {}
    for job, by, made, at, most, started, gone in conn.execute(
            "SELECT job, by, made, at, most, started, gone FROM guesses ORDER BY made, job, by"):
        until = started or gone or (now if job in waiting else None)
        if until is None:
            continue  # it left the queue unseen
        if most is not None and (started or until > most):
            bands.setdefault(job, until <= most)
        if started or until > at:
            result = (started - at if started else math.inf, at - made)
            first.setdefault(job, result)
            by_source[by].append(result)
    found = _sum_up(list(first.values()))
    sources = {by: _sum_up(results) for by, results in by_source.items()}
    if found["n"] >= MIN_RESULTS:
        found["by"] = {by: s for by, s in sources.items() if s["n"] >= MIN_RESULTS}
    band = list(bands.values())[-LATEST:]
    if len(band) >= MIN_RESULTS:
        found["band"] = [sum(band), len(band)]
    return found


def check(conn: sqlite3.Connection, now: float, active: list[dict], done: list[dict] | None) -> dict:
    """One round. Call it after `forecast.predict`, which adds `why` and `eta`."""
    waiting = [j for j in active if j["state"] == "PENDING"]
    with conn:
        settle(conn, active, done or [])
        note(conn, now, waiting)
    return score(conn, now, {whole(j["id"]) for j in waiting})
