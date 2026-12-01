import os
import socket
import sys

# windowed builds have no console: libraries that print/progress-bar would crash on None
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

if getattr(sys, "frozen", False) and sys.platform.startswith("linux"):
    # mic library ships inside the app; use the system's if it has one
    import ctypes.util

    _find = ctypes.util.find_library
    _bundled = os.path.join(getattr(sys, "_MEIPASS", ""), "libportaudio.so.2")
    ctypes.util.find_library = lambda name: _find(name) or (
        _bundled if name == "portaudio" and os.path.exists(_bundled) else None)

from aid import install


def main():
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
    from aid.ui import run
    run()


if __name__ == "__main__":
    main()
