"""Build the AId app for the current OS: python build.py

Windows: dist/AId.exe (one file)   Linux: dist/AId (one file)   macOS: dist/AId.app
"""
import platform
import plistlib
import subprocess

import PyInstaller.__main__

system = platform.system()
args = [
    "main.py",
    "--name=AId",
    "--noconfirm",
    "--clean",
    # native libs + data files these packages load at runtime
    "--collect-all=llama_cpp",
    "--collect-all=faster_whisper",
    "--collect-all=ctranslate2",
    "--collect-all=sounddevice",
    "--collect-all=customtkinter",  # theme json + fonts
    "--collect-all=onnxruntime",
    "--collect-all=kokoro_onnx",
    "--collect-all=espeakng_loader",  # bundled espeak-ng lib + data for the voice's pronunciation
    "--collect-all=phonemizer",
    "--collect-all=language_tags",
    "--collect-all=segments",
    "--collect-all=csvw",
    "--hidden-import=llama_cpp.llama_chat_format",
    "--hidden-import=PIL._tkinter_finder",
    "--add-data=icon.png:.",
    "--add-data=icon.ico:.",
    # exe/app icon: .ico on Windows, PyInstaller converts the png to .icns on macOS (needs Pillow)
    "--icon=" + ("icon.ico" if system == "Windows" else "icon.png"),
]
if system == "Linux":  # bundle the mic library: many distros don't have it installed
    import re

    out = subprocess.run(["ldconfig", "-p"], capture_output=True, text=True).stdout
    m = re.search(r"libportaudio\.so\.2 .*=> (\S+)", out)
    if m:
        args.append(f"--add-binary={m.group(1)}:.")
# macOS: .app bundle must be onedir (onefile .app is deprecated and slow to start)
args.append("--onedir" if system == "Darwin" else "--onefile")
if system != "Linux":
    args.append("--windowed")  # no console window on Win/Mac
if system == "Darwin":
    args.append("--osx-bundle-identifier=org.aid.helper")

PyInstaller.__main__.run(args)

if system == "Darwin":
    # without these keys macOS silently denies the mic / blocks automation
    plist_path = "dist/AId.app/Contents/Info.plist"
    with open(plist_path, "rb") as f:
        plist = plistlib.load(f)
    plist.update({
        "NSMicrophoneUsageDescription": "AId listens when you press Talk.",
        "NSAppleEventsUsageDescription": "AId types answers for you when you ask it to.",
        "NSHighResolutionCapable": True,
    })
    with open(plist_path, "wb") as f:
        plistlib.dump(plist, f)
    # X11 libraries PyInstaller picks up from Homebrew (screenshot library's Linux code path): never used on a
    # Mac, and Homebrew builds need the newest macOS -> drop them
    import pathlib
    import re as _re

    import shutil

    import PIL

    pil_libs = pathlib.Path(PIL.__file__).parent / ".dylibs"  # Pillow's own copies (built for old macOS): keep those
    for f in pathlib.Path("dist/AId.app/Contents").rglob("*"):
        if f.is_symlink() or not f.is_file():
            continue
        if (pil_libs / f.name).exists():
            shutil.copy2(pil_libs / f.name, f)
        elif _re.match(r"lib(X11[\w.-]*|Xau[\w.]*|Xdmcp[\w.]*|xcb|xcb-[\w.-]+)\.dylib$", f.name):
            f.unlink()
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", "dist/AId.app"], check=True)  # ad-hoc re-sign
