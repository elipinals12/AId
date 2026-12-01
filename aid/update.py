"""Auto-update from the latest GitHub release: nobody ever has to click anything.

Every few hours the installed app checks GitHub, downloads a newer build quietly in the background
and swaps it in at the next start, or right away once AId has been idle for a while (the open chat
comes back after the restart). Running from source (python main.py) never updates.
"""
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path
from typing import Optional

from .paths import SYSTEM, _base
from .version import VERSION

REPO = "elipinals12/AId"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
CHECK_EVERY = 6 * 3600


def enabled() -> bool:
    return getattr(sys, "frozen", False) and not os.environ.get("AID_NO_UPDATE")


def _ver(tag: str) -> tuple:
    out = []
    for part in tag.lstrip("vV").split("-")[0].split("."):
        out.append(int(part) if part.isdigit() else 0)
    return tuple(out)


def _asset() -> str:
    if SYSTEM == "Windows":
        return "AId.exe"
    if SYSTEM == "Darwin":
        return "AId-macos.zip" if platform.machine() == "arm64" else "AId-macos-intel.zip"
    return "AId-linux.tar.gz"


def _dir() -> Path:
    p = _base("data") / "update"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _payload() -> Path:
    return _dir() / {"Windows": "AId.exe", "Darwin": "AId.app"}.get(SYSTEM, "AId")


def staged() -> Optional[str]:
    """Version downloaded and ready to install, if newer than us."""
    try:
        v = (_dir() / "ready").read_text().strip()
        if _ver(v) > _ver(VERSION) and _payload().exists():
            return v
    except Exception:
        pass
    return None


def check() -> Optional[str]:
    """Download a newer release if there is one. Returns its version once it's ready to install."""
    if staged():
        return staged()
    req = urllib.request.Request(API, headers={"User-Agent": "AId-updater", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        rel = json.load(r)
    tag = rel.get("tag_name", "")
    if _ver(tag) <= _ver(VERSION):
        return None
    url = next((a["browser_download_url"] for a in rel.get("assets", []) if a["name"] == _asset()), None)
    if not url:
        return None  # this OS's build isn't attached yet: try again later
    d = _dir()
    for old in d.iterdir():  # a half-done or older download
        shutil.rmtree(old, ignore_errors=True) if old.is_dir() else old.unlink(missing_ok=True)
    part = d / (_asset() + ".part")
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "AId-updater"}), timeout=60) as r, \
            open(part, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    if SYSTEM == "Windows":
        part.rename(_payload())
    elif SYSTEM == "Darwin":
        subprocess.run(["ditto", "-x", "-k", str(part), str(d)], check=True, timeout=600)
        part.unlink()
    else:
        with tarfile.open(part) as tar:
            member = tar.getmember("AId")
            member.name = "AId"
            tar.extract(member, d)
        part.unlink()
        _payload().chmod(0o755)
    if not _payload().exists():
        raise RuntimeError("update download had no app in it")
    (d / "ready").write_text(tag.lstrip("vV"))
    return staged()


def _swap() -> Optional[list[str]]:
    """Put the downloaded build where the running one is. Returns the command that starts it."""
    exe = Path(sys.executable).resolve()
    new = _payload()
    if SYSTEM == "Windows":  # a running exe can't be overwritten, but it can be renamed
        old = exe.with_name("AId.old.exe")
        old.unlink(missing_ok=True)
        exe.rename(old)
        shutil.move(str(new), str(exe))
        cmd = [str(exe)]
    elif SYSTEM == "Darwin":
        app = exe.parents[2]
        if app.suffix != ".app":
            return None
        old = app.with_name("AId.old.app")
        shutil.rmtree(old, ignore_errors=True)
        app.rename(old)
        shutil.move(str(new), str(app))
        subprocess.run(["xattr", "-dr", "com.apple.quarantine", str(app)], timeout=60)
        cmd = ["open", "-n", str(app)]
    else:  # Linux: replacing the file is fine, this process keeps the old one open
        os.replace(new, exe)
        cmd = [str(exe)]
    shutil.rmtree(_dir(), ignore_errors=True)
    return cmd


def install_staged(resume_chat: str = "") -> bool:
    """Swap in a downloaded update and start it (this process must then exit). False = nothing done."""
    if not enabled() or not staged():
        return False
    try:
        cmd = _swap()
    except Exception:
        shutil.rmtree(_dir(), ignore_errors=True)  # broken download: fetch again later
        return False
    if not cmd:
        return False
    from . import install

    if resume_chat:
        os.environ["AID_RESUME"] = resume_chat
    install.start(cmd)
    return True


def cleanup() -> None:
    """Remove the previous version left behind by a swap."""
    if not enabled():
        return
    exe = Path(sys.executable).resolve()
    for old in (exe.with_name("AId.old.exe"), exe.parents[2].with_name("AId.old.app") if SYSTEM == "Darwin" else None):
        if old and old.exists():
            shutil.rmtree(old, ignore_errors=True) if old.is_dir() else old.unlink(missing_ok=True)
