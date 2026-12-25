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
IN_SERVICE = SCHEDULABLE | {"alloc", "comp"}  # takes new jobs once its running ones end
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


def times(counts: dict[str, int], n: int) -> dict[str, int]:
    return {model: count * n for model, count in counts.items()}


def array_tasks(index: str, at_once: bool = False) -> int:
    """How many tasks one row stands for: 1-9%2 -> 9, 3,7-9 -> 4, N/A -> 1.
    With `at_once`, how many of them may run together: 1-9%2 -> 2."""
    limit = re.search(r"%(\d+)", index) if at_once else None
    total = 0
    for part in re.sub(r"%.*", "", index.strip("[]")).split(","):
        match = re.fullmatch(r"(\d+)(?:-(\d+)(?::(\d+))?)?", part.strip())
        if match:
            first, last, step = (int(g) if g else None for g in match.groups())
            total += 1 if last is None else (last - first) // (step or 1) + 1
    return max(1, min(total, int(limit.group(1))) if limit else total)


def _count(text: str) -> int:
    """%D is "2", or "2-4" for a job that accepts a range."""
    match = re.match(r"\d+", text)
    return max(1, int(match.group(0))) if match else 1


def _reason(text: str) -> str:
    """Without what follows a comma or a bracket, which can name nodes."""
    return re.split(r"[,(]", text.strip("()"))[0].strip()


def parse_queue(lines: Iterable[str]) -> list[dict]:
    """Rows of `squeue -o QUEUE_FORMAT`. The job name is last: it may hold a |."""
    jobs = []
    for line in lines:
        fields = line.split("|", 12)
        if len(fields) != 13:
            continue
        (job_id, partition, tres, state, elapsed, where, submit, limit,
         nodes, start, priority, index, name) = (f.strip() for f in fields)
        # %R is the reason for a pending job and the node list for any other.
        pending, need = state == "PENDING", _gres(tres)
        jobs.append({
            "id": job_id, "partition": partition, "state": state, "name": name,
            "need": need, "nodes": _count(nodes), "total": times(need, _count(nodes)),  # `need` is for each node
            "elapsed": parse_duration(elapsed), "limit": parse_duration(limit),
            "node": "" if pending else where, "reason": _reason(where) if pending else "",
            "submitted": parse_time(submit), "ready": parse_time(submit), "start": parse_time(start),
            "priority": int(priority) if priority.isdigit() else None,
            "tasks": array_tasks(index) if pending else 1,
        })
    return jobs


QUEUE_FORMAT = "%i|%P|%b|%T|%M|%R|%V|%l|%D|%S|%Q|%K|%j"


def queue(user: str) -> list[dict]:
    jobs = parse_queue(run("squeue", "-h", "-u", user, "-o", QUEUE_FORMAT))
    # Two things `-o` cannot say: the GPUs of --gpus=N, and since when a job that
    # waited for a dependency has really been in line.
    if any(j["state"] == "PENDING" or set(j["need"]) <= {"gpu"} for j in jobs):
        try:
            rows = columns(run("squeue", "-h", "-u", user, "-O", wide(MORE)), MORE)
        except (OSError, subprocess.SubprocessError):  # an older Slurm
            rows = []
        more = {row["JobArrayID"]: row for row in rows}
        for job in jobs:
            row = more.get(job["id"])
            if row is None:
                continue
            total, eligible = allocated_gpus(row["tres-alloc"]), parse_time(row["EligibleTime"])
            if set(job["need"]) <= {"gpu"} and total:
                job["total"], job["need"] = total, {m: -(-n // job["nodes"]) for m, n in total.items()}
            if eligible and job["submitted"]:
                job["ready"] = max(eligible, job["submitted"])
    return jobs


# `squeue -O` pads or cuts each field to its width, so a row is read by position.
MORE = {"JobArrayID": 80, "tres-alloc": 400, "EligibleTime": 24}
# No user, account, job id or job name: only what decides whose turn it is.
LINE = {"Partition": 120, "State": 20, "PriorityLong": 20, "Reason": 80, "tres-per-node": 120, "tres-alloc": 400,
        "NumNodes": 12, "EndTime": 24, "ArrayTaskID": 200, "NodeList": 80}


def wide(fields: dict[str, int]) -> str:
    return ",".join(f"{name}:{width}" for name, width in fields.items())


def columns(lines: Iterable[str], fields: dict[str, int]) -> list[dict[str, str]]:
    rows = []
    for line in lines:
        row, at = {}, 0
        for name, width in fields.items():
            row[name] = line[at:at + width].strip()
            at += width
        rows.append(row)
    return rows


def parse_line(lines: Iterable[str]) -> list[dict]:
    """Everyone's jobs, as places in line and as GPUs that will come free."""
    jobs = []
    for row in columns(lines, LINE):
        if not row["State"]:
            continue
        pending = row["State"] == "PENDING"
        gpus = times(_gres(row["tres-per-node"]), _count(row["NumNodes"]))
        if set(gpus) <= {"gpu"}:  # none, or no model: the job's total may say more
            gpus = allocated_gpus(row["tres-alloc"]) or gpus
        jobs.append({
            "partitions": row["Partition"].split(","), "pending": pending, "reason": _reason(row["Reason"]),
            "priority": int(row["PriorityLong"]) if row["PriorityLong"].isdigit() else 0,
            "gpus": gpus, "tasks": array_tasks(row["ArrayTaskID"], at_once=True) if pending else 1,
            "ends": None if pending else parse_time(row["EndTime"]),
            "node": "" if pending else first_node(row["NodeList"]),
        })
    return jobs


def line() -> list[dict]:
    return parse_line(run("squeue", "-h", "-t", "PENDING,RUNNING", "-O", wide(LINE)))


def parse_finished(lines: Iterable[str], since: float) -> list[dict]:
    jobs = []
    for line in lines:
        fields = line.split("|", 6)
        if len(fields) != 7:
            continue
        job_id, job, state, start, end, exit_code, name = fields
        ended = parse_time(end)
        if ended is not None and ended >= since:
            jobs.append({"id": job_id, "state": state.split(" ")[0], "ended": ended,
                         "exit": exit_code, "name": name, "job": job, "start": parse_time(start)})
    return sorted(jobs, key=lambda j: -j["ended"])


def finished(user: str, since: float) -> list[dict]:
    start = datetime.fromtimestamp(since).strftime("%Y-%m-%dT%H:%M:%S")
    return parse_finished(run("sacct", "-X", "-n", "-P", "-u", user, "-S", start,
                              "-o", "JobIDRaw,JobID,State,Start,End,ExitCode,JobName"), since)


def parse_nodes(lines: Iterable[str]) -> dict[str, dict]:
    """`sinfo -N -O NodeHost,StateCompact,Gres,GresUsed` ->
    {model: total, free, block, hosts}. `hosts` are those in service. `block` is the most free GPUs on one
    node: eight free cards on eight nodes cannot run a job that wants two."""
    models: dict[str, dict] = {}
    seen = set()
    for line in lines:
        fields = line.split()
        if len(fields) < 4 or fields[0] in seen:
            continue
        seen.add(fields[0])  # a node repeats once per partition
        used = _gres(fields[3])
        for model, total in _gres(fields[2]).items():
            row = models.setdefault(model, {"total": 0, "free": 0, "block": 0, "hosts": set()})
            row["total"] += total
            state = fields[1].rstrip("*~#!%$@^-+")
            if state in IN_SERVICE:
                row["hosts"].add(fields[0])
            if state in SCHEDULABLE:
                free = max(0, total - used.get(model, 0))
                row["free"] += free
                row["block"] = max(row["block"], free)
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


ACCOUNTING_FIELDS = "JobIDRaw,User,Partition,State,Submit,Start,End,AllocTRES,NodeList,Eligible"


def accounting(start: datetime, end: datetime, timeout: float, user: str | None = None) -> list[str]:
    """Everyone's jobs that touch the interval, or one user's. -D keeps the earlier runs of
    requeued jobs, which sacct otherwise hides."""
    lines = run("sacct", *(["-u", user] if user else ["-a"]), "-X", "-D", "-n", "-P", "-S", start.isoformat(), "-E", end.isoformat(),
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
