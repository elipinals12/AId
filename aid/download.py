"""Model download with % progress, resume, and a disk-space check."""
import shutil
import threading
from collections import defaultdict
import time
import urllib.request
from pathlib import Path
from typing import Callable

from .i18n import t
from .paths import models_dir

CHUNK = 1 << 20
_locks: dict = defaultdict(threading.Lock)  # one downloader per file; others wait, then reuse it


def _eta(secs: float) -> str:
    if secs < 90:
        return f"{max(1, round(secs))} sec"
    if secs < 5400:
        return f"{round(secs / 60)} min"
    return f"{secs / 3600:.1f} hours"


def _rel(repo: str, file: str) -> str:
    return repo.replace("/", "__") + "/" + file


def cached(repo: str, file: str) -> bool:
    return (models_dir() / _rel(repo, file)).exists()


def fetch(repo: str, file: str, label: str, status: Callable) -> Path:
    """File from a Hugging Face repo."""
    return fetch_url(f"https://huggingface.co/{repo}/resolve/main/{file}", _rel(repo, file), label, status)


def fetch_url(url: str, rel: str, label: str, status: Callable) -> Path:
    dest = models_dir() / rel
    with _locks[rel]:
        if dest.exists():
            return dest
        return _download(url, dest, label, status)


def _download(url: str, dest: Path, label: str, status: Callable) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    have = part.stat().st_size if part.exists() else 0

    req = urllib.request.Request(url, headers={"User-Agent": "AId", **({"Range": f"bytes={have}-"} if have else {})})
    with urllib.request.urlopen(req, timeout=60) as r:
        if have and r.status != 206:  # server ignored resume: start over
            have = 0
        total = have + int(r.headers.get("Content-Length", 0))
        if total and shutil.disk_usage(dest.parent).free < (total - have) + 2e9:
            raise RuntimeError(f"not enough disk space for {label}")
        done, shown, speed = have, 0.0, 0.0
        t_last, d_last = time.monotonic(), done
        with open(part, "ab" if have else "wb") as f:
            while chunk := r.read(CHUNK):
                f.write(chunk)
                done += len(chunk)
                now = time.monotonic()
                if now - t_last >= 1.0:  # speed: smoothed over the last seconds
                    inst = (done - d_last) / (now - t_last)
                    speed = inst if not speed else 0.8 * speed + 0.2 * inst
                    t_last, d_last = now, done
                if now - shown >= 0.5:
                    shown = now
                    frac = done / total if total else 0.0
                    eta = t(", about {eta} left", eta=_eta((total - done) / speed)) if speed and total else ""
                    size = t("{a:.1f} of {b:.1f} GB", a=done / 1e9, b=total / 1e9) if total else f"{done / 1e9:.1f} GB"
                    status(t("Getting {label} (first time only): {pct}%, {size}{eta}", label=label, pct=int(frac * 100),
                             size=size, eta=eta), frac)
    if total and part.stat().st_size != total:  # truncated or doubled: throw away, retry next time
        part.unlink()
        raise RuntimeError(f"download of {label} was damaged")
    part.rename(dest)
    return dest
