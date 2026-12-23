#!/usr/bin/env python3
"""Look for private details in what git would publish.

    python3 scripts/leakcheck.py            files git tracks or would add
    python3 scripts/leakcheck.py --history  also every past commit
    python3 scripts/leakcheck.py --authors  also who made the commits, with their addresses

Besides the built-in patterns it reads your own list of forbidden words, one per
line, from ~/.config/slurm-arena/denylist.txt (host names, usernames, project
names). That list stays on your machine. Exit code 1 means something was found.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

PATTERNS = {
    "e-mail address": r"[\w.+-]+@(?!users\.noreply\.github\.com|(?<=noreply@)(github|anthropic)\.com)[\w-]+\.[\w.]*[a-z]{2,}",
    "school host": r"\b[\w-]+(\.[\w-]+)*\.(edu|ac\.[a-z]{2}|edu\.[a-z]{2})\b",
    "home folder": r"/(\w*homes?\d*|Users)/(?!you\b|USER\b)\w+",
    "Worker address": r"https://[\w-]+\.[\w-]+\.workers\.dev",
    "private key": r"BEGIN [A-Z ]*PRIVATE KEY",
    "token": r"\b(ghp_|github_pat_|sk-|xox[abp]-)[\w-]{16,}",
    "filled-in key": r"(?i)\b\w*(token|secret|_key|password)\s*=\s*['\"]?[\w-]{24,}",
    "real database id": r"database_id = \"(?!0{8})[0-9a-f-]{36}",
}


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, errors="replace", check=True).stdout


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--history", action="store_true")
    parser.add_argument("--authors", action="store_true")
    args = parser.parse_args()
    os.chdir(git("rev-parse", "--show-toplevel").strip())

    patterns = {name: re.compile(p) for name, p in PATTERNS.items()}
    denylist = Path(os.environ.get("SLURM_ARENA_CONFIG", Path.home() / ".config/slurm-arena")) / "denylist.txt"
    if denylist.exists():
        words = [w.strip() for w in denylist.read_text().splitlines() if w.strip() and not w.startswith("#")]
        if words:
            patterns["your denylist"] = re.compile(r"(?i)(?<![a-z0-9])(" + "|".join(map(re.escape, words)) + r")(?![a-z0-9])")

    sources = {}
    for name in git("ls-files", "-co", "--exclude-standard").splitlines():
        try:
            content = Path(name).read_bytes()
        except OSError:
            continue
        sources[f"{name} (file name)"] = name
        if b"\0" in content:
            print(f"{name}: not text, so look at it yourself", file=sys.stderr)
        else:
            sources[name] = content.decode(errors="replace")
    if args.history:
        log = git("log", "--all", "-p", "--format=%s%n%b")
        sources["git history"] = re.sub(r"(?mi)^ *(co-authored|signed-off)-by: .*$", "", log)
    if args.authors:
        sources["git authors"] = git("log", "--all", "--format=%an <%ae>%n%cn <%ce>%n%(trailers)")

    found = 0
    for name, text in sources.items():
        for number, line in enumerate(text.splitlines(), 1):
            for kind, pattern in patterns.items():
                for match in pattern.finditer(line):
                    found += 1
                    print(f"{name}:{number}: {kind}: {match.group(0)[:60]}")
    print(f"{found} possible leak(s) in {len(sources)} sources"
          + ("" if denylist.exists() else f"; no denylist at {denylist}"), file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
