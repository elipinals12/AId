"""Fail if anything in the built .app needs a newer macOS than MIN (it would crash at start there)."""
import re
import subprocess
import sys
from pathlib import Path

MIN = (11, 0)
OPTIONAL = ("espeakng_loader",)  # loaded in a try: older Macs fall back to the built-in voice
bad = []
for f in Path(sys.argv[1]).rglob("*"):
    if not f.is_file() or f.is_symlink():
        continue
    with open(f, "rb") as fh:
        if fh.read(4) not in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe"):
            continue  # not Mach-O
    out = subprocess.run(["otool", "-l", str(f)], capture_output=True, text=True).stdout
    for v in re.findall(r"(?:minos|cmd LC_VERSION_MIN_MACOSX\n\s+cmdsize \d+\n\s+version) (\d+)\.(\d+)", out):
        if tuple(map(int, v)) > MIN:
            msg = f"{f}: needs macOS {v[0]}.{v[1]}"
            if any(o in str(f) for o in OPTIONAL):
                print("ok (optional):", msg)
            else:
                bad.append(msg)
            break
print("\n".join(bad) or f"all binaries run on macOS {MIN[0]}.{MIN[1]}+")
sys.exit(1 if bad else 0)
