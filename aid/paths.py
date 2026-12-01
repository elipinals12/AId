"""Per-OS folders for settings and downloaded models."""
import os
import platform
import sys
from pathlib import Path

SYSTEM = platform.system()
HOME = Path.home()


def asset(name: str) -> Path:
    """File shipped next to main.py (or inside the PyInstaller bundle)."""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / name


def _base(kind: str) -> Path:
    if SYSTEM == "Windows":
        return Path(os.environ.get("LOCALAPPDATA") or HOME / "AppData" / "Local") / "AId"
    if SYSTEM == "Darwin":
        return HOME / "Library" / "Application Support" / "AId"
    env, default = ("XDG_CONFIG_HOME", ".config") if kind == "config" else ("XDG_DATA_HOME", ".local/share")
    return Path(os.environ.get(env) or HOME / default) / "AId"


def config_dir() -> Path:
    p = _base("config")
    p.mkdir(parents=True, exist_ok=True)
    return p


def chats_dir() -> Path:
    p = _base("data") / "chats"
    p.mkdir(parents=True, exist_ok=True)
    return p


def models_dir() -> Path:
    p = _base("data") / "models"
    p.mkdir(parents=True, exist_ok=True)
    return p
