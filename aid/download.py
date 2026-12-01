"""Model download with % progress, resume, and a disk-space check."""
import shutil
import urllib.request
from pathlib import Path
from typing import Callable

from .paths import models_dir

CHUNK = 1 << 20


def fetch(repo: str, file: str, label: str, status: Callable[[str], None]) -> Path:
    """File from a Hugging Face repo."""
    return fetch_url(f"https://huggingface.co/{repo}/resolve/main/{file}",
                     repo.replace("/", "__") + "/" + file, label, status)


def fetch_url(url: str, rel: str, label: str, status: Callable[[str], None]) -> Path:
    dest = models_dir() / rel
    if dest.exists():
        return dest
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
        done, last = have, -1
        with open(part, "ab" if have else "wb") as f:
            while chunk := r.read(CHUNK):
                f.write(chunk)
                done += len(chunk)
                pct = int(done * 100 / total) if total else 0
                if pct != last:
                    last = pct
                    status(f"Getting {label} (first time only)... {pct}%")
    if total and part.stat().st_size != total:  # truncated or doubled: throw away, retry next time
        part.unlink()
        raise RuntimeError(f"download of {label} was damaged")
    part.rename(dest)
    return dest
