"""Settings, paths and secrets. Everything lives under two private folders:

~/.config/slurm-arena/config.ini   what to show (yours to edit)
~/.config/slurm-arena/secrets.env  keys (generated; never share)
~/.local/state/slurm-arena/        the database and the latest documents
"""

from __future__ import annotations

import configparser
import getpass
import os
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from . import gpus

TEMPLATE = """\
# slurm-arena settings. This file stays on the cluster.

[site]
title = Slurm Arena
# Partitions whose free GPUs you want to see, in display order.
partitions = {partitions}
# Partitions matching this pattern count as preemptible.
preemptible = scavenge|preempt|spot|besteffort
# auto, en or zh
language = auto

[jobs]
# Work out your place in line while one of your jobs waits. This reads everyone's
# queue (partition, priority, GPUs, times; never who or what) and shows only totals.
queue_position = yes

[gpus]
# On preemptible partitions, fold away cards slower or faster than these.
# Leave empty to show them all; the page can also unfold them.
hide_below = titan_xp
hide_above = a100

[storage]
# The most the database may use. Over it, the oldest leaderboard history goes.
max_mb = 100

[privacy]
# What the page may show about YOUR jobs. With the cloud dashboard, whatever is
# "yes" here is uploaded to your Cloudflare account.
job_names = yes
node_names = no

[leaderboard]
# Reads every user's job accounting, so it is off by default. Before you turn it
# on, check that your site's policy allows it, and keep the page to yourself.
enabled = no
# alias: other people become made-up names before anything leaves this machine.
# real:  their real usernames are shown. Only use it if you are sure you may.
names = alias
# How you appear on your own page.
me = Me
# How far back the first run reads, in days (at most 365).
history_days = 365
# Concurrent sacct calls during that first run. Keep it low: slurmdbd is shared.
workers = 1

[weights]
# Speed relative to an A100, for GPU models slurm-arena does not know:
# my-new-gpu = 1.5
"""


def private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def write_private(path: Path, text: str) -> None:
    """Replace `path` atomically with a file only the owner can read."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


@dataclass
class Config:
    config_dir: Path
    state_dir: Path
    user: str
    title: str = "Slurm Arena"
    partitions: list[str] = field(default_factory=list)
    preemptible: str = "scavenge|preempt|spot|besteffort"
    language: str = "auto"
    job_names: bool = True
    node_names: bool = False
    board: bool = False
    real_names: bool = False
    me: str = "Me"
    history_days: int = 365
    workers: int = 1
    weights: dict[str, float] = field(default_factory=dict)
    queue_position: bool = True
    hide_below: str = "titan_xp"
    hide_above: str = "a100"
    max_mb: int = 100

    @property
    def ini(self) -> Path:
        return self.config_dir / "config.ini"

    @property
    def db(self) -> Path:
        return self.state_dir / "arena.db"

    def is_preemptible(self, partition: str) -> bool:
        return bool(self.preemptible and re.search(self.preemptible, partition, re.IGNORECASE))

    # --- keys ---------------------------------------------------------------

    @property
    def secrets_file(self) -> Path:
        return self.config_dir / "secrets.env"

    def secrets(self) -> dict[str, str]:
        if not self.secrets_file.exists():
            return {}
        pairs = (line.split("=", 1) for line in self.secrets_file.read_text().splitlines()
                 if "=" in line and not line.lstrip().startswith("#"))
        return {k.strip(): v.strip().strip("'\"") for k, v in pairs}

    def save_secrets(self, **values: str) -> dict[str, str]:
        merged = {**self.secrets(), **values}
        private_dir(self.config_dir)
        write_private(self.secrets_file, "".join(f"{k}={v}\n" for k, v in merged.items()))
        return merged

    def secret(self, name: str) -> str:
        """The key called `name`, generated on first use."""
        value = self.secrets().get(name)
        return value or self.save_secrets(**{name: secrets.token_urlsafe(32)})[name]


def folders() -> tuple[Path, Path]:
    home = Path.home()
    return (Path(os.environ.get("SLURM_ARENA_CONFIG", home / ".config/slurm-arena")),
            Path(os.environ.get("SLURM_ARENA_STATE", home / ".local/state/slurm-arena")))


def load() -> Config:
    config_dir, state_dir = folders()
    ini = configparser.ConfigParser(interpolation=None)
    ini.read(config_dir / "config.ini", encoding="utf-8")
    base = Config(config_dir, state_dir, os.environ.get("USER") or getpass.getuser())
    site = lambda key, default: ini.get("site", key, fallback=default).strip()  # noqa: E731
    names = ini.get("leaderboard", "names", fallback="alias").strip().lower()
    if names not in ("alias", "real"):
        raise ValueError(f"config.ini: [leaderboard] names must be alias or real, not {names!r}")
    weights = {k: float(v) for k, v in ini.items("weights")} if ini.has_section("weights") else {}
    hide = {key: ini.get("gpus", key, fallback=getattr(base, key)).strip() for key in ("hide_below", "hide_above")}
    for key, model in hide.items():
        if model and not gpus.known(model, weights):
            raise ValueError(f"config.ini: [gpus] {key} must be a GPU model such as titan_xp, not {model!r}")
    return Config(
        config_dir, state_dir, base.user,
        title=site("title", base.title),
        partitions=[p for p in re.split(r"[,\s]+", site("partitions", "")) if p],
        preemptible=site("preemptible", base.preemptible),
        language=site("language", base.language),
        job_names=ini.getboolean("privacy", "job_names", fallback=base.job_names),
        node_names=ini.getboolean("privacy", "node_names", fallback=base.node_names),
        board=ini.getboolean("leaderboard", "enabled", fallback=base.board),
        real_names=names == "real",
        me=ini.get("leaderboard", "me", fallback=base.me).strip() or base.me,
        history_days=max(1, min(365, ini.getint("leaderboard", "history_days", fallback=365))),
        workers=max(1, min(4, ini.getint("leaderboard", "workers", fallback=1))),
        weights=weights, **hide,
        queue_position=ini.getboolean("jobs", "queue_position", fallback=base.queue_position),
        max_mb=max(5, ini.getint("storage", "max_mb", fallback=base.max_mb)),
    )
