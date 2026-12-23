"""What works on this cluster: `slurm-arena check`. Reads no one's jobs."""

from __future__ import annotations

import shutil
import subprocess
import sys

from . import gpus, slurm
from .config import Config

OK, NOTE, BAD = "ok  ", "note", "MISS"


def judge_config(conf: dict[str, str]) -> list[tuple[str, str]]:
    """What slurm.conf means for the leaderboard."""
    found = []
    if "slurmdbd" not in conf.get("AccountingStorageType", ""):
        found.append((BAD, "no job accounting (slurmdbd): recent failures and the leaderboard will not work"))
        return found
    found.append((OK, "job accounting (slurmdbd)"))
    tracked = [t.strip().lower() for t in conf.get("AccountingStorageTRES", "").split(",")]
    if any(t.startswith("gres/gpu:") for t in tracked):
        found.append((OK, "accounting records GPU models"))
    elif "gres/gpu" in tracked:
        found.append((NOTE, "accounting records how many GPUs but not which; models are guessed from the node, and "
                            "nodes with mixed models count as \"gpu\""))
    else:
        found.append((BAD, "accounting does not record GPUs (gres/gpu is not in AccountingStorageTRES): "
                           "the leaderboard would stay empty"))
    if "jobs" in conf.get("PrivateData", "").lower():
        found.append((NOTE, "your site hides other people's jobs (PrivateData): the leaderboard would show only you"))
    else:
        found.append((OK, "slurm.conf does not hide other people's jobs; that is not permission to use them"))
    return found


def report(cfg: Config) -> list[tuple[str, str]]:
    found = [(OK if sys.version_info >= (3, 9) else BAD, f"Python {sys.version.split()[0]} (3.9 or newer needed)")]
    for tool, use in (("squeue", "your jobs"), ("sinfo", "free GPUs"), ("sacct", "failures and the leaderboard")):
        found.append((OK, f"{tool}: {use}") if shutil.which(tool) else (BAD, f"{tool} not found: no {use}"))
    try:
        models = slurm.nodes(None)
        unknown = [m for m in models if not gpus.known(m, cfg.weights)]
        if not models:
            found.append((NOTE, "sinfo reports no GPUs (gres:gpu); only your jobs will show"))
        else:
            found.append((OK, "GPU models: " + ", ".join(sorted(models, key=lambda m: gpus.sort_key(m, cfg.weights)))))
        if unknown:
            found.append((NOTE, f"no speed known for {', '.join(unknown)}: counted as one A100 each until you set "
                                f"them under [weights] in {cfg.ini}"))
    except (OSError, subprocess.SubprocessError) as err:
        found.append((BAD, f"sinfo failed: {err}"))
    try:
        found += judge_config(slurm.settings())
    except (OSError, subprocess.SubprocessError):
        found.append((NOTE, "scontrol does not answer, so the accounting setup is unknown"))
    found.append((OK, "crontab: can collect in the background") if shutil.which("crontab")
                 else (NOTE, "no crontab: data is collected only while `serve` runs"))
    found.append((OK, "npx: can deploy to Cloudflare") if shutil.which("npx")
                 else (NOTE, "no Node.js: needed only for the optional Cloudflare page"))
    return found
