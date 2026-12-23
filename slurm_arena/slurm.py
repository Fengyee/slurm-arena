"""Read-only Slurm queries and their parsers. Nothing here changes a job."""

from __future__ import annotations

import os
import re
import subprocess
from datetime import datetime
from typing import Iterable

# Node states whose idle GPUs can be scheduled. "alloc" means every CPU is
# taken, so its spare GPUs are out of reach.
SCHEDULABLE = {"idle", "mix"}
FAILED = {"BOOT_FAIL", "DEADLINE", "FAILED", "NODE_FAIL", "OUT_OF_MEMORY", "PREEMPTED", "TIMEOUT"}
GRES_GPU = re.compile(r"gpu(?::([^:=(),\s]+))?[:=](\d+)")
TYPED_GPU = re.compile(r"gres/gpu:([^=,]+)=(\d+)")
ANY_GPU = re.compile(r"gres/gpu=(\d+)")


def environment() -> dict[str, str]:
    """Your shell's settings may filter or reformat what Slurm prints; drop them."""
    kept = {k: v for k, v in os.environ.items() if not k.startswith(("SQUEUE_", "SINFO_", "SACCT_"))}
    return {**kept, "SLURM_TIME_FORMAT": "standard"}


def run(*command: str, timeout: float = 60) -> list[str]:
    done = subprocess.run(command, capture_output=True, text=True, errors="replace",
                          timeout=timeout, check=True, env=environment())
    return done.stdout.splitlines()


def parse_time(text: str) -> float | None:
    """Slurm prints the login node's wall clock; None for Unknown and N/A."""
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def parse_duration(text: str) -> int | None:
    """[days-][hours:]minutes:seconds; None for UNLIMITED and INVALID."""
    match = re.fullmatch(r"(?:(\d+)-)?(?:(\d+):)?(\d+):(\d+)", text.strip())
    if not match:
        return None
    days, hours, minutes, seconds = (int(g or 0) for g in match.groups())
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def allocated_gpus(tres: str) -> dict[str, int]:
    """AllocTRES -> {model: count}; an untyped GPU is called "gpu"."""
    typed: dict[str, int] = {}
    for name, n in TYPED_GPU.findall(tres):
        typed[name] = typed.get(name, 0) + int(n)
    if typed:
        return typed
    total = ANY_GPU.search(tres)
    return {"gpu": int(total.group(1))} if total and int(total.group(1)) else {}


def _gres(text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for name, n in GRES_GPU.findall(text):
        counts[name or "gpu"] = counts.get(name or "gpu", 0) + int(n)
    return counts


def parse_queue(lines: Iterable[str]) -> list[dict]:
    """Rows of `squeue -o QUEUE_FORMAT`. The job name is last: it may hold a |."""
    jobs = []
    for line in lines:
        fields = line.split("|", 8)
        if len(fields) != 9:
            continue
        job_id, partition, tres, state, elapsed, where, submit, limit, name = (f.strip() for f in fields)
        # %R is the reason for a pending job and the node list for any other. A
        # reason can name nodes too, after a comma or a bracket.
        pending = state == "PENDING"
        reason = re.split(r"[,(]", where.strip("()"))[0].strip()
        jobs.append({
            "id": job_id, "partition": partition, "state": state, "name": name,
            "gpus": ",".join(f"{m}:{n}" for m, n in _gres(tres).items()),
            "elapsed": parse_duration(elapsed), "limit": parse_duration(limit),
            "node": "" if pending else where, "reason": reason if pending else "",
            "submitted": parse_time(submit),
        })
    return jobs


QUEUE_FORMAT = "%i|%P|%b|%T|%M|%R|%V|%l|%j"


def queue(user: str) -> list[dict]:
    return parse_queue(run("squeue", "-h", "-u", user, "-o", QUEUE_FORMAT))


def parse_finished(lines: Iterable[str], since: float) -> list[dict]:
    jobs = []
    for line in lines:
        fields = line.split("|", 4)
        if len(fields) != 5:
            continue
        job_id, state, end, exit_code, name = fields
        ended = parse_time(end)
        if ended is not None and ended >= since:
            jobs.append({"id": job_id, "state": state.split(" ")[0], "ended": ended,
                         "exit": exit_code, "name": name})
    return sorted(jobs, key=lambda j: -j["ended"])


def finished(user: str, since: float) -> list[dict]:
    start = datetime.fromtimestamp(since).strftime("%Y-%m-%dT%H:%M:%S")
    return parse_finished(run("sacct", "-X", "-n", "-P", "-u", user, "-S", start,
                              "-o", "JobIDRaw,State,End,ExitCode,JobName"), since)


def parse_nodes(lines: Iterable[str]) -> dict[str, dict]:
    """`sinfo -N -O NodeHost,StateCompact,Gres,GresUsed` -> {model: total/free}."""
    models: dict[str, dict] = {}
    seen = set()
    for line in lines:
        fields = line.split()
        if len(fields) < 4 or fields[0] in seen:
            continue
        seen.add(fields[0])  # a node repeats once per partition
        used = _gres(fields[3])
        for model, total in _gres(fields[2]).items():
            row = models.setdefault(model, {"total": 0, "free": 0})
            row["total"] += total
            if fields[1].rstrip("*~#!%$@^-+") in SCHEDULABLE:
                row["free"] += max(0, total - used.get(model, 0))
    return models


def nodes(partition: str | None) -> dict[str, dict]:
    where = ["-p", partition] if partition else []
    return parse_nodes(run("sinfo", *where, "-N", "-h", "-O",
                           "NodeHost:80,StateCompact:20,Gres:200,GresUsed:250"))


def first_node(nodelist: str) -> str:
    """gpu[03-05,09],big1 -> gpu03"""
    match = re.match(r"([^,\[]+)(?:\[([^\],-]+)[^\]]*\]([^,]*))?", nodelist)
    return "".join(g or "" for g in match.groups()) if match else ""


def node_models() -> dict[str, str]:
    """{node: GPU model}, for the nodes that hold a single model."""
    found = {}
    for line in run("sinfo", "-N", "-h", "-O", "NodeHost:80,Gres:200"):
        fields = line.split()
        models = list(_gres(fields[1])) if len(fields) == 2 else []
        if len(models) == 1:
            found[fields[0]] = models[0]
    return found


def settings() -> dict[str, str]:
    """`scontrol show config` as a dictionary."""
    pairs = (line.split("=", 1) for line in run("scontrol", "show", "config") if "=" in line)
    return {k.strip(): v.strip() for k, v in pairs}


ACCOUNTING_FIELDS = "JobIDRaw,User,Partition,State,Submit,Start,End,AllocTRES,NodeList"


def accounting(start: datetime, end: datetime, timeout: float) -> list[str]:
    """Everyone's jobs that touch the interval. -D keeps the earlier runs of
    requeued jobs, which sacct otherwise hides."""
    lines = run("sacct", "-a", "-X", "-D", "-n", "-P", "-S", start.isoformat(), "-E", end.isoformat(),
                "-o", ACCOUNTING_FIELDS, timeout=timeout)
    rows = [f for f in (line.split("|") for line in lines) if len(f) >= 8]
    if rows and not any(parse_time(f[4]) for f in rows):
        raise OSError(f"cannot read sacct's dates, such as {rows[0][4]!r}")  # or it would look like no usage
    return lines


def partitions() -> dict[str, int]:
    """{partition: number of GPUs}, for `init`."""
    counts: dict[str, int] = {}
    for line in run("sinfo", "-h", "-N", "-O", "Partition:80,Gres:200"):
        fields = line.split()
        if len(fields) == 2:
            counts[fields[0].rstrip("*")] = counts.get(fields[0].rstrip("*"), 0) + sum(_gres(fields[1]).values())
    return {p: n for p, n in counts.items() if n}
