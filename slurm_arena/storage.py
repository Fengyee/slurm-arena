"""What this program keeps on disk, for how long, and how much at most.

One SQLite file and two JSON documents. Every table has an age limit; the whole
file has a size limit (`max_mb`), which the oldest leaderboard history pays for.
"""

from __future__ import annotations

import os
import sqlite3
import time
from datetime import date
from pathlib import Path

from .config import Config

DAY = 86_400
TIDY_EVERY = DAY
WAITS_DAYS = 14
GUESSES_DAYS = 90
HISTORY_DAYS = 370
STEP_SLOTS = 60          # over the limit: drop the oldest month at a time
KEEP = {
    "usage": "GPU time per person, model and half-day: 370 days",
    "activity": "submissions and preemptions per half-day: 370 days",
    "waits": "how long jobs waited, as counts without names: 14 days",
    "guesses": "when your jobs were expected to start, and did: 90 days",
    "trend": "free GPUs every 5 minutes: 24 hours",
    "place": "your jobs' places in line: 1 hour",
}


def has(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is not None


def used(conn: sqlite3.Connection) -> int:
    """Bytes that hold data; the file itself may be larger until it is compacted."""
    pages, free, size = (conn.execute(f"PRAGMA {name}").fetchone()[0] for name in ("page_count", "freelist_count", "page_size"))
    return (pages - free) * size


def oldest_slot(conn: sqlite3.Connection) -> int:
    """History before this was dropped to save space, and must not be read again."""
    if not has(conn, "marks"):
        return 0
    row = conn.execute("SELECT value FROM marks WHERE name = 'oldest_slot'").fetchone()
    return row[0] if row else 0


def shrink(conn: sqlite3.Connection, limit: int) -> int:
    """Drop the oldest history until the data fits; returns how many slots went."""
    dropped = 0
    while used(conn) > limit and has(conn, "slots"):
        first, last = conn.execute("SELECT MIN(slot), MAX(slot) FROM slots").fetchone()
        if first is None or last - first < 2 * STEP_SLOTS:
            break  # always keep the last month
        floor = first + STEP_SLOTS
        with conn:
            for table in ("usage", "activity"):
                conn.execute(f"DELETE FROM {table} WHERE slot < ?", (floor,))
            dropped += conn.execute("DELETE FROM slots WHERE slot < ?", (floor,)).rowcount
            conn.execute("INSERT OR REPLACE INTO marks VALUES ('oldest_slot', ?)", (floor,))
    return dropped


def expire(conn: sqlite3.Connection, now: float) -> None:
    """The age limits, whether or not the leaderboard is still on."""
    today = 2 * date.fromtimestamp(now).toordinal()  # how board.py numbers half-days
    with conn:
        for table, days in (("usage", HISTORY_DAYS), ("activity", HISTORY_DAYS), ("slots", HISTORY_DAYS), ("waits", WAITS_DAYS + 1)):
            if has(conn, table):
                conn.execute(f"DELETE FROM {table} WHERE slot < ?", (today - 2 * days,))
        if has(conn, "guesses"):
            conn.execute("DELETE FROM guesses WHERE made < ?", (now - GUESSES_DAYS * DAY,))
        if has(conn, "names"):  # people and models that no total mentions any more
            conn.execute("""DELETE FROM names WHERE id NOT IN
                            (SELECT user FROM usage UNION SELECT gpu FROM usage UNION SELECT user FROM activity)""")
            # An id may be given out again, and must not bring someone else's alias.
            conn.execute("DELETE FROM aliases WHERE user NOT IN (SELECT id FROM names)")


def compact(conn: sqlite3.Connection) -> bool:
    """Give deleted space back, when there is enough of it to be worth a rewrite."""
    pages, free, size = (conn.execute(f"PRAGMA {name}").fetchone()[0] for name in ("page_count", "freelist_count", "page_size"))
    if free * size < 1_000_000 or free < pages / 4:
        return False
    conn.execute("VACUUM")
    return True


def tidy(cfg: Config, conn: sqlite3.Connection, now: float, force: bool = False) -> bool:
    """Once a day: enforce the limits and sweep up after interrupted writes."""
    last = conn.execute("SELECT value FROM marks WHERE name = 'tidied'").fetchone()
    if not force and last and now - last[0] < TIDY_EVERY:
        return False
    with conn:
        conn.execute("INSERT OR REPLACE INTO marks VALUES ('tidied', ?)", (int(now),))
    expire(conn, now)
    shrink(conn, cfg.max_mb * 1_000_000)
    compact(conn)
    for left in cfg.state_dir.glob(".*.json.*"):
        if now - left.stat().st_mtime > DAY:
            left.unlink(missing_ok=True)
    return True


def size(path: Path) -> int:
    return path.stat().st_size if path.exists() else 0


def report(cfg: Config, conn: sqlite3.Connection) -> list[str]:
    lines = [f"{cfg.state_dir}", f"  arena.db          {_mb(size(cfg.db))}  of at most {cfg.max_mb} MB"]
    for table, what in KEEP.items():
        if has(conn, table):
            rows = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            lines.append(f"    {table:<10}{rows:>12,} rows  {what}")
    for kind in ("status", "leaderboard"):
        file = cfg.state_dir / f"{kind}.json"
        if file.exists():
            age = int(time.time() - file.stat().st_mtime) // 60
            lines.append(f"  {file.name:<18}{_mb(size(file))}  the latest only, {age} min old")
    total = sum(size(Path(root, name)) for root, _, names in os.walk(cfg.state_dir) for name in names)
    return lines + [f"  everything        {_mb(total)}"]


def _mb(n: int) -> str:
    return f"{n / 1e6:8.2f} MB"
