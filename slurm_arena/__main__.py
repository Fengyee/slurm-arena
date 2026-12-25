"""slurm-arena: a private dashboard for your Slurm jobs, free GPUs and a GPU leaderboard."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
from pathlib import Path

from . import __version__, board, check, cloud, config, demo, deploy, forecast, server, slurm, status, storage

REPO = Path(__file__).resolve().parent.parent
RETRY_S = 1800
CRON = ("# BEGIN SLURM ARENA", "# END SLURM ARENA")


def log(text: str) -> None:
    print(f"{time.strftime('%F %T')} {text}", file=sys.stderr, flush=True)


def database(cfg: config.Config) -> sqlite3.Connection:
    config.private_dir(cfg.state_dir)
    if not cfg.db.exists():
        config.write_private(cfg.db, "")
    # The default rollback journal, not WAL: home folders are often on NFS.
    return sqlite3.connect(cfg.db, timeout=30)


def save(cfg: config.Config, document: dict) -> None:
    """Where `serve` reads it and `sync` picks it up."""
    config.write_private(cfg.state_dir / f"{document['kind']}.json", json.dumps(document, separators=(",", ":")))


def sync(cfg: config.Config) -> None:
    """Bring the cloud dashboard, if there is one, in line with the saved documents."""
    url = cfg.secrets().get("CLOUD_URL")
    for kind in ("status", "leaderboard"):
        file, pushed = cfg.state_dir / f"{kind}.json", cfg.state_dir / f"{kind}.pushed"
        if not url:
            pushed.unlink(missing_ok=True)
        elif file.exists():
            version = f"{file.stat().st_mtime_ns} {url}"
            if not pushed.exists() or pushed.read_text() != version:
                # Written first: a push that fails half-way may still have arrived.
                config.write_private(pushed, "unfinished")
                cloud.push(cfg, kind, file.read_text(encoding="utf-8"))
                config.write_private(pushed, version)
        elif pushed.exists():
            cloud.purge(cfg, kind)
            pushed.unlink()


def board_settings(cfg: config.Config) -> str:
    """Changes whenever a setting that shapes the leaderboard does."""
    shape = (cfg.board, cfg.real_names, cfg.me, cfg.preemptible, cfg.history_days, sorted(cfg.weights.items()))
    return hashlib.sha256(repr(shape).encode()).hexdigest()[:16]


def withdraw_board(cfg: config.Config) -> None:
    """Take down a leaderboard made under other settings, such as real names,
    without waiting for the next one."""
    file, made_with = cfg.state_dir / "leaderboard.json", cfg.state_dir / "leaderboard.settings"
    if file.exists() and not (cfg.board and made_with.exists() and made_with.read_text() == board_settings(cfg)):
        file.unlink()


class Busy(Exception):
    pass


def lock(cfg: config.Config, name: str):
    """Hold a lock until the returned file is closed; Busy if another run has it."""
    file = open(config.private_dir(cfg.state_dir) / f"{name}.lock", "w")
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        file.close()
        raise Busy(name)
    except OSError as err:
        file.close()
        raise ValueError(f"cannot lock files in {cfg.state_dir} ({err.strerror}); "
                         "set SLURM_ARENA_STATE to a folder on another file system")
    return file


# --- commands ---------------------------------------------------------------

def init(cfg: config.Config, args) -> int:
    if cfg.ini.exists():
        print(f"{cfg.ini} already exists; edit it there.")
        return 0
    try:
        found = slurm.partitions()
    except (OSError, subprocess.SubprocessError) as err:
        print(f"Cannot run sinfo here ({err}). Run this on a login node, or try `demo`.", file=sys.stderr)
        return 1
    biggest = sorted(found, key=lambda p: -found[p])[:3]
    config.private_dir(cfg.config_dir)
    config.write_private(cfg.ini, config.TEMPLATE.format(partitions=", ".join(biggest)))
    print("GPU partitions here: " + (", ".join(f"{p} ({n})" for p, n in sorted(found.items(), key=lambda kv: -kv[1]))
                                     or "none reported by sinfo"))
    print(f"Wrote {cfg.ini}\n")
    run_check(cfg)
    print("\nEdit config.ini if you like, then run `slurm-arena serve`.")
    return 0


def run_check(cfg: config.Config, args=None) -> int:
    found = check.report(cfg)
    print("\n".join(f"  {mark}  {text}" for mark, text in found))
    try:
        lock(cfg, "check").close()
    except ValueError as err:
        print(f"  {check.BAD}  {err}")
        return 1
    return int(any(mark == check.BAD for mark, _ in found))


def collect(cfg: config.Config, args=None) -> int:
    """One round: my jobs and free GPUs now; the leaderboard if a half-day passed."""
    try:
        held = lock(cfg, "collect")
    except Busy:
        return 0
    with held:
        conn = database(cfg)
        try:
            withdraw_board(cfg)
            save(cfg, status.document(cfg, conn))
            if storage.has(conn, "marks"):
                storage.tidy(cfg, conn, time.time())
        finally:
            # Also when Slurm does not answer: a withdrawn leaderboard must go.
            conn.close()
            start_board(cfg)
            sync(cfg)
    return 0


def start_board(cfg: config.Config) -> None:
    """In the background: the first run takes minutes."""
    if cfg.board and board_due(cfg):
        with open(cfg.state_dir / "leaderboard.log", "w") as out:
            subprocess.Popen([sys.executable, "-m", "slurm_arena", "leaderboard"], cwd=REPO,
                             stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)


def board_due(cfg: config.Config) -> bool:
    stamp, attempt = cfg.state_dir / "leaderboard.stamp", cfg.state_dir / "leaderboard.attempt"
    settings = board_settings(cfg)
    if stamp.exists() and stamp.read_text() == f"{board.slot_of(time.time())} {settings}":
        return False
    return (not attempt.exists() or attempt.read_text() != settings
            or time.time() - attempt.stat().st_mtime > RETRY_S)


def leaderboard(cfg: config.Config, args=None) -> int:
    if not cfg.board:
        print(f"The leaderboard is off. Read the notes under [leaderboard] in {cfg.ini} first.", file=sys.stderr)
        return 1
    try:
        held = lock(cfg, "leaderboard")
    except Busy:
        print("Another leaderboard run is still going.", file=sys.stderr)
        return 0
    with held:
        withdraw_board(cfg)
        settings = board_settings(cfg)
        config.write_private(cfg.state_dir / "leaderboard.attempt", settings)
        slot = board.slot_of(time.time())
        conn = database(cfg)
        try:
            failed = board.refresh(conn, cfg)
            config.write_private(cfg.state_dir / "leaderboard.settings", settings)
            save(cfg, board.document(conn, time.time(), cfg))
        finally:
            conn.close()
        if not failed:
            (cfg.state_dir / "leaderboard.stamp").write_text(f"{slot} {settings}")
    # The next collection uploads it, after checking that the settings still hold.
    return 1 if failed else 0


def show(cfg: config.Config, args) -> int:
    """Print exactly what would leave this machine."""
    conn = database(cfg)
    try:
        if args.what == "status":
            document = status.document(cfg, conn)
        else:
            conn.executescript(board.SCHEMA)
            document = board.document(conn, time.time(), cfg)
    finally:
        conn.close()
    print(json.dumps(document, indent=2, ensure_ascii=False))
    return 0


def show_storage(cfg: config.Config, args) -> int:
    conn = database(cfg)
    try:
        if args.tidy:
            conn.executescript(forecast.SCHEMA)
            storage.tidy(cfg, conn, time.time(), force=True)
        print("\n".join(storage.report(cfg, conn)))
    finally:
        conn.close()
    return 0


def _serve(folder: Path, key: str, port: int, note: str) -> int:
    try:
        web = server.make(folder, key, port)
    except OSError as err:
        print(f"Port {port} is not available ({err.strerror}). Pick another with --port.", file=sys.stderr)
        return 1
    host = os.uname().nodename
    print(f"{note}\n\n  on your computer:  ssh -N -L {port}:127.0.0.1:{port} {host}\n"
          f"  then open:         http://127.0.0.1:{port}/?key={key}\n\n"
          "That link is private: whoever has it, and can log in here, can see the page. Ctrl-C stops.", flush=True)
    try:
        web.serve_forever()
    except KeyboardInterrupt:
        print()
    return 0


def serve(cfg: config.Config, args) -> int:
    def loop() -> None:
        while True:
            try:
                collect(config.load())  # so that edits to config.ini take effect
            except Exception as err:  # keep serving the last data; the page shows its age
                log(f"collect: {err}")
            time.sleep(args.every)

    if not args.no_collect:
        threading.Thread(target=loop, daemon=True).start()
    config.private_dir(cfg.state_dir)
    # A new key each time: while this is stopped, someone else on this machine could
    # take the port and collect the cookie of a page left open.
    return _serve(cfg.state_dir, secrets.token_urlsafe(24), args.port, "Serving on this machine only.")


def run_demo(cfg: config.Config, args) -> int:
    fake = config.Config(cfg.config_dir, cfg.state_dir, "demo-me", language=cfg.language)
    if args.export:
        demo.export(fake, args.export)
        print(f"Wrote {args.export}")
        return 0
    with tempfile.TemporaryDirectory() as folder:
        for name, document in demo.documents(fake).items():
            config.write_private(Path(folder) / f"{name}.json", json.dumps(document))
        return _serve(Path(folder), "demo", args.port, "Demo with invented people and jobs.")


def cron(cfg: config.Config, args) -> int:
    """Add or remove our marked block; every other crontab line is left alone."""
    now = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    if now.returncode and "no crontab" not in now.stderr.lower():
        raise ValueError(f"crontab -l failed, so nothing was changed: {now.stderr.strip()}")
    if [line for line in now.stdout.splitlines() if line in CRON] not in ([], list(CRON)):
        raise ValueError(f"the lines {CRON[0]!r} and {CRON[1]!r} in your crontab do not pair up; "
                         "fix them with `crontab -e` first")
    lines, inside = [], False
    for line in now.stdout.splitlines():
        inside = inside or line == CRON[0]
        if not inside:
            lines.append(line)
        inside = inside and line != CRON[1]
    if args.command == "install-cron":
        config.private_dir(cfg.state_dir)
        env = "".join(f"{k}='{os.environ[k]}' " for k in ("SLURM_ARENA_CONFIG", "SLURM_ARENA_STATE", "SLURM_CONF") if k in os.environ)
        path = ":".join(dict.fromkeys([str(Path(shutil.which("squeue") or "/usr/bin/squeue").parent), "/usr/bin", "/bin"]))
        lines += [CRON[0], f"*/2 * * * * cd '{REPO}' && {env}PATH='{path}' '{sys.executable}' -m slurm_arena collect "
                           f"> '{cfg.state_dir}/collect.log' 2>&1", CRON[1]]
    subprocess.run(["crontab", "-"], input="\n".join(lines) + "\n", text=True, check=True)
    print("cron block " + ("installed: collects every 2 minutes on this host"
                           if args.command == "install-cron" else "removed"))
    return 0


def purge_cloud(cfg: config.Config, args) -> int:
    cloud.purge(cfg)
    for pushed in cfg.state_dir.glob("*.pushed"):
        pushed.unlink()
    print("Erased from the cloud dashboard. The collector will fill it again unless you stop it\n"
          "(uninstall-cron) or remove CLOUD_URL from secrets.env. Cloudflare's own restore points\n"
          "expire after 7 days (30 on a paid plan); only your account can use them.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="slurm-arena", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    def command(name, run, text):
        p = sub.add_parser(name, help=text, description=text)
        p.set_defaults(run=run)
        return p

    p = command("demo", run_demo, "Try the page with invented data; needs no Slurm")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--export", type=Path, metavar="FOLDER", help="write a static copy instead of serving")
    command("init", init, "Write a config file with this cluster's GPU partitions")
    command("check", run_check, "See which parts work on this cluster; reads no one's jobs")
    p = command("serve", serve, "Collect, and serve the page on this machine only (view it over SSH)")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--every", type=int, default=120, help="seconds between collections (default 120)")
    p.add_argument("--no-collect", action="store_true", help="only serve what cron collects")
    p = command("show", show, "Print exactly what the page would receive")
    p.add_argument("what", choices=("status", "leaderboard"))
    p = command("storage", show_storage, "What is kept on disk, for how long, and how much")
    p.add_argument("--tidy", action="store_true", help="enforce the limits and compact the database now")
    command("collect", collect, "Collect once; what cron runs")
    command("leaderboard", leaderboard, "Refresh the leaderboard now")
    command("install-cron", cron, "Collect every 2 minutes from this host's crontab")
    command("uninstall-cron", cron, "Remove the crontab block")
    command("deploy", deploy.deploy, "Create or update your private Cloudflare dashboard")
    command("link", deploy.link, "Print the cloud dashboard's private unlock link")
    command("purge-cloud", purge_cloud, "Erase the data stored in the cloud dashboard")
    args = parser.parse_args()
    try:
        return args.run(config.load(), args)
    except (cloud.NotDeployed, ValueError) as err:
        print(f"slurm-arena: {err}", file=sys.stderr)
    except urllib.error.URLError as err:
        log(f"cloud: {err}")
    except subprocess.CalledProcessError as err:
        log(f"{err.cmd[0]} failed: {(err.stderr or '').strip()[:500]}")
    except (OSError, sqlite3.Error, subprocess.TimeoutExpired) as err:
        log(str(err))
    except KeyboardInterrupt:
        print("stopped", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
