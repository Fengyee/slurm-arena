"""Talk to your own Cloudflare Worker: push documents, or erase them."""

from __future__ import annotations

import base64
import gzip
import urllib.request

from .config import Config


class NotDeployed(Exception):
    pass


def _call(cfg: Config, method: str, query: str = "", body: bytes | None = None) -> None:
    keys = cfg.secrets()
    if not keys.get("CLOUD_URL"):
        raise NotDeployed("no cloud dashboard: run `slurm-arena deploy` first")
    if not keys["CLOUD_URL"].startswith(("https://", "http://127.0.0.1:")):
        raise ValueError("CLOUD_URL must be https")
    request = urllib.request.Request(
        keys["CLOUD_URL"].rstrip("/") + "/api/data" + query, method=method, data=body,
        headers={"Authorization": f"Bearer {keys.get('PUSH_KEY', '')}",
                 "Content-Type": "text/plain", "User-Agent": "slurm-arena"})
    with urllib.request.urlopen(request, timeout=30) as response:
        response.read()


def push(cfg: Config, kind: str, document: str) -> None:
    """Compressed, since one D1 value holds 2 MB; base64, since D1 is slow with blobs."""
    _call(cfg, "POST", f"?kind={kind}", base64.b64encode(gzip.compress(document.encode())))


def purge(cfg: Config, kind: str | None = None) -> None:
    _call(cfg, "DELETE", f"?kind={kind}" if kind else "")
