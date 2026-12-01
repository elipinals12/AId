"""First-run self-install for packaged builds, and one-window-only lock.

Downloaded file is opened from anywhere -> it copies itself to the normal apps place for the OS,
adds a menu/desktop shortcut, then relaunches from there. Re-running a newer download updates it.
Running from source (python main.py) skips all of this.
"""
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

from .paths import HOME, SYSTEM, asset

LOCK_PORT = 47653
_lock = None


def single_instance() -> bool:
    """True if we are the only AId running. Stops a double-click from loading two models."""
    global _lock
    _lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        _lock.bind(("127.0.0.1", LOCK_PORT))
        _lock.listen(1)
        return True
    except OSError:
        return False


def start(cmd: list[str]) -> None:
    """Start another copy of AId (detached) and hand it the one-window lock. Caller then exits."""
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")  # child unpacks fresh, not into our temp dir
    kw = {"creationflags": 0x00000008 | 0x00000200} if SYSTEM == "Windows" else {"start_new_session": True}
    if _lock:
        _lock.close()  # let the relaunched copy take the lock
    subprocess.Popen(cmd, env=env, close_fds=True, **kw)


def _relaunch(cmd: list[str]) -> None:
    start(cmd)
    sys.exit(0)


def _windows(exe: Path) -> None:
    dest_dir = Path(os.environ.get("LOCALAPPDATA") or HOME / "AppData" / "Local") / "Programs" / "AId"
    dest = dest_dir / "AId.exe"
    here = exe.resolve() == dest.resolve()
    start_lnk = Path(os.environ.get("APPDATA") or HOME / "AppData" / "Roaming") / \
        "Microsoft" / "Windows" / "Start Menu" / "Programs" / "AId.lnk"
    if here and start_lnk.exists():
        return
    if not here:  # downloaded copy: install it
        dest_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(exe, dest)
    q = lambda p: str(p).replace("'", "''")  # PowerShell single-quote escape
    ps = (
        "$s=New-Object -ComObject WScript.Shell;"
        "foreach($d in @([Environment]::GetFolderPath('Desktop'),[Environment]::GetFolderPath('Programs'))){"
        f"$l=$s.CreateShortcut(\"$d\\AId.lnk\");$l.TargetPath='{q(dest)}';$l.WorkingDirectory='{q(dest_dir)}';$l.Save()}}"
    )
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                   creationflags=0x08000000, timeout=30)  # no console flash
    if not here:
        _relaunch([str(dest)])


def _mac(exe: Path) -> None:
    app = exe.parents[2]  # AId.app/Contents/MacOS/AId
    if app.suffix != ".app":
        return
    for apps in (Path("/Applications"), HOME / "Applications"):
        if app.resolve().parent == apps.resolve():
            return
    apps = Path("/Applications") if os.access("/Applications", os.W_OK) else HOME / "Applications"
    apps.mkdir(exist_ok=True)
    dest = apps / "AId.app"
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(app, dest, symlinks=True)
    subprocess.run(["xattr", "-dr", "com.apple.quarantine", str(dest)], timeout=60)
    _relaunch(["open", "-n", str(dest)])


def _linux(exe: Path) -> None:
    dest = HOME / ".local" / "bin" / "AId"
    here = exe.resolve() == dest.resolve()
    apps = Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local" / "share") / "applications"
    if here and (apps / "aid.desktop").exists():
        return
    if not here:  # downloaded copy: install it
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(exe, dest)
        dest.chmod(0o755)
    icon = Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local" / "share") / "AId" / "icon.png"
    icon.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(asset("icon.png"), icon)
    entry = (
        "[Desktop Entry]\nType=Application\nName=AId\nComment=Simple computer helper\n"
        f"Exec={dest}\nIcon={icon}\nStartupWMClass=Aid\nTerminal=false\nCategories=Utility;\n"
    )
    apps.mkdir(parents=True, exist_ok=True)
    (apps / "aid.desktop").write_text(entry)
    desktop = HOME / "Desktop"
    if desktop.is_dir():
        d = desktop / "aid.desktop"
        d.write_text(entry)
        d.chmod(0o755)
        subprocess.run(["gio", "set", str(d), "metadata::trusted", "true"], capture_output=True, timeout=10)
    if not here:
        _relaunch([str(dest)])


def self_install() -> None:
    if not getattr(sys, "frozen", False) or os.environ.get("AID_NO_INSTALL"):
        return
    try:
        exe = Path(sys.executable)
        {"Windows": _windows, "Darwin": _mac, "Linux": _linux}.get(SYSTEM, lambda _e: None)(exe)
    except SystemExit:
        raise
    except Exception:
        pass  # can't install (read-only, in use...): just run from where we are
