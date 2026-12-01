"""Screenshot of the main monitor: saved to Pictures/AId, plus a smaller copy for the model."""
import base64
import io
import shutil
import subprocess
import time
from pathlib import Path

import mss
from PIL import Image

from .paths import HOME, SYSTEM

MAX_SIDE = 1280  # small text stays readable without exploding image tokens


def shots_dir() -> Path:
    pictures = HOME / "Pictures"
    if SYSTEM == "Linux" and shutil.which("xdg-user-dir"):  # localized folder names, e.g. "Imágenes"
        try:
            out = subprocess.run(["xdg-user-dir", "PICTURES"], capture_output=True, text=True, timeout=2).stdout.strip()
            if out and Path(out) != HOME:
                pictures = Path(out)
        except Exception:
            pass
    d = pictures / "AId"
    d.mkdir(parents=True, exist_ok=True)
    return d


def capture() -> tuple[Path, str, Image.Image]:
    """-> (saved file, data URI for the model, the image)."""
    with (mss.MSS() if hasattr(mss, "MSS") else mss.mss()) as sct:
        shot = sct.grab(sct.monitors[1])
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    path = shots_dir() / time.strftime("AId-%Y-%m-%d_%H-%M-%S.png")
    img.save(path)
    small = img.copy()
    small.thumbnail((MAX_SIDE, MAX_SIDE))
    buf = io.BytesIO()
    small.save(buf, format="PNG")
    return path, "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode(), img
