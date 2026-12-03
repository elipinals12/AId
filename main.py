import os
import socket
import sys

# windowed builds have no console: libraries that print/progress-bar would crash on None
# and any text (Hindi, Chinese...) a library prints must never crash it on a Windows code page
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8", errors="replace")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8", errors="replace")
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(errors="replace")
    except Exception:
        pass

if getattr(sys, "frozen", False) and sys.platform.startswith("linux"):
    # mic library ships inside the app; use the system's if it has one
    import ctypes.util

    _find = ctypes.util.find_library
    _bundled = os.path.join(getattr(sys, "_MEIPASS", ""), "libportaudio.so.2")
    ctypes.util.find_library = lambda name: _find(name) or (
        _bundled if name == "portaudio" and os.path.exists(_bundled) else None)

from aid import install
from aid.paths import config_dir

SMOKE = os.environ.get("AID_SMOKE")  # CI: start up, load every library, open the window, quit


def smoke_imports():
    import ctranslate2, faster_whisper, mss, numpy, onnxruntime, pyautogui, pyperclip, sounddevice  # noqa
    import espeakng_loader, kokoro_onnx  # noqa
    from phonemizer.backend.espeak.wrapper import EspeakWrapper
    EspeakWrapper.set_library(espeakng_loader.get_library_path())
    import llama_cpp
    llama_cpp.llama_supports_gpu_offload()


def main():
    if os.environ.get("AID_SELFTEST"):  # CI / support: run every part for real, then quit
        from aid import selftest
        os._exit(selftest.run())
    if not install.single_instance():
        try:  # already running: ask it to come to the front, then quit
            socket.create_connection(("127.0.0.1", install.LOCK_PORT), timeout=2).close()
        except OSError:
            pass
        return
    install.self_install()
    from aid import update

    if update.install_staged(os.environ.get("AID_RESUME", "")):  # downloaded last time: start the new version
        return
    try:
        update.cleanup()
    except Exception:
        pass  # old copy still closing (Windows locks it): removed next time
    if SMOKE:
        smoke_imports()
    from aid.ui import run
    run()
    if SMOKE:
        os._exit(0)  # don't wait on background threads


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()  # packaged app: a helper process must not start a second AId
    # crashes go to crash.log in the settings folder (windowed apps have no console)
    import faulthandler
    import traceback

    log = open(config_dir() / "crash.log", "w")
    faulthandler.enable(log)  # also hard crashes inside native libraries
    try:
        main()
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc(file=log)
        log.flush()
        sys.exit(1)
