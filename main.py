import os
import socket
import sys

# windowed builds have no console: libraries that print/progress-bar would crash on None
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

from aid import install


def main():
    if not install.single_instance():
        try:  # already running: ask it to come to the front, then quit
            socket.create_connection(("127.0.0.1", install.LOCK_PORT), timeout=2).close()
        except OSError:
            pass
        return
    install.self_install()
    if sys.platform == "win32":
        try:  # crisp text on high-DPI screens
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    from aid.ui import run
    run()


if __name__ == "__main__":
    main()
