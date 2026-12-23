"""Create or update the private Cloudflare Worker that holds the cloud dashboard."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .config import Config

PACKAGE = Path(__file__).resolve().parent
WRANGLER = "wrangler@4.40.0"
NAME = "slurm-arena"
NOTICE = """\
This uploads to YOUR Cloudflare account, outside your institution:
  - your job ids, states, partitions, GPU counts{names}{nodes}
  - how many GPUs of each model are free
{board}Check that your site's policy allows this. `slurm-arena show status` prints the exact data.
"""


def _wrangler(folder: Path, *args: str, given: str | None = None) -> str:
    done = subprocess.run(["npx", "--yes", WRANGLER, *args], cwd=folder, input=given, text=True, capture_output=True)
    if done.returncode:
        raise ValueError(f"wrangler {args[0]} failed:\n{(done.stderr or done.stdout).strip()[-1500:]}")
    return done.stdout


def _databases(folder: Path) -> dict[str, str]:
    out = _wrangler(folder, "d1", "list", "--json")
    return {d["name"]: d["uuid"] for d in json.loads(out[out.index("["):])}


def deploy(cfg: Config, args) -> int:
    keys = cfg.secrets()
    missing = [k for k in ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID") if not keys.get(k)]
    if missing:
        raise ValueError(f"put {' and '.join(missing)} in {cfg.secrets_file} first (see README)")
    if not shutil.which("npx"):
        raise ValueError("npx not found: install Node.js 20 or newer")
    if cfg.board and cfg.real_names:
        everyone = "  - OTHER PEOPLE'S REAL USERNAMES and GPU usage (names = real)\n"
    elif cfg.board:
        everyone = "  - other people's GPU usage, under aliases\n"
    else:
        everyone = ""
    print(NOTICE.format(names=" and names" if cfg.job_names else "", nodes=", node names" if cfg.node_names else "",
                        board=everyone))
    if input("Type yes to continue: ").strip().lower() != "yes":
        return 1

    os.environ.update({k: keys[k] for k in ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID")})
    with tempfile.TemporaryDirectory() as tmp:
        # A copy, because an installed package may be read-only and the filled-in
        # settings name your database.
        shutil.copytree(PACKAGE / "web", Path(tmp, "web"))
        folder = Path(shutil.copytree(PACKAGE / "worker", Path(tmp, "worker")))
        known = _databases(folder)
        if NAME not in known:
            _wrangler(folder, "d1", "create", NAME)
            known = _databases(folder)
        settings = folder / "wrangler.toml"
        settings.write_text(re.sub(r"(?m)^database_id = .*$", f'database_id = "{known[NAME]}"', settings.read_text()))
        _wrangler(folder, "d1", "execute", NAME, "--remote", "--file", "schema.sql")
        url = re.search(r"https://\S+\.workers\.dev", _wrangler(folder, "deploy"))
        for name in ("PUSH_KEY", "VIEW_KEY"):
            _wrangler(folder, "secret", "put", name, given=cfg.secret(name))
    if not url:
        raise ValueError(f"deployed, but no workers.dev address was reported; add CLOUD_URL=... to {cfg.secrets_file}")
    cfg.save_secrets(CLOUD_URL=url.group(0))
    for pushed in cfg.state_dir.glob("*.pushed"):  # the database may be a new one
        pushed.unlink()
    print("Deployed. The next collection fills it.")
    return link(cfg, args)


def link(cfg: Config, args) -> int:
    url = cfg.secrets().get("CLOUD_URL")
    if not url:
        raise ValueError("no cloud dashboard: run `slurm-arena deploy` first")
    print(f"Open once per browser, and share it with nobody:\n\n  {url}/?key={cfg.secret('VIEW_KEY')}\n", file=sys.stdout)
    return 0
