"""Read answers aloud with a natural local neural voice (Kokoro, English + Spanish).

Voice files (~350 MB) download once, in the background. Speech starts on the first sentence while the
rest is still being made. If the neural voice can't run, falls back to the OS's built-in voice.
"""
import re
import shutil
import subprocess
import threading
from typing import Callable

from .paths import SYSTEM

KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
VOICES = {"en": ("af_heart", "en-us"), "es": ("ef_dora", "es")}  # (voice, language)
SPEED = 0.95  # a touch slower than default, easier to follow

_ES = set("el la los las de que y en un una es por para con no se lo le su al del como más pero sus "
          "este esta haga clic botón pantalla puede usted primero luego después hola gracias".split())
_EN = set("the a an of to and in is it you that for on with as this be are click button screen your "
          "can first then after hello thanks".split())


def language(text: str) -> str:
    t = text.lower()
    words = re.findall(r"[a-záéíóúñü]+", t)
    es = sum(w in _ES for w in words) + 2 * len(re.findall(r"[ñ¿¡áéíóú]", t))
    en = sum(w in _EN for w in words)
    return "es" if es > en else "en"


def clean(text: str) -> str:
    text = re.sub(r"[*_`#>|]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?:;])\s+|\n+", text)
    return [p for p in (clean(x) for x in parts) if re.search(r"\w", p)]


class _Neural:
    def __init__(self, status: Callable[[str], None]):
        from kokoro_onnx import Kokoro

        from .download import fetch_url

        model = fetch_url(KOKORO + "kokoro-v1.0.onnx", "kokoro/kokoro-v1.0.onnx", "voice", status)
        voices = fetch_url(KOKORO + "voices-v1.0.bin", "kokoro/voices-v1.0.bin", "voice", status)
        self.k = Kokoro(str(model), str(voices))

    def say(self, text: str, alive: Callable[[], bool]) -> None:
        import sounddevice as sd

        voice, lang = VOICES[language(text)]
        for s in sentences(text):
            if not alive():
                return
            audio, rate = self.k.create(s, voice=voice, speed=SPEED, lang=lang)
            sd.wait()  # finish the previous sentence (next one was made while it played)
            if not alive():
                return
            sd.play(audio, rate)
        sd.wait()

    def stop(self) -> None:
        import sounddevice as sd

        sd.stop()


class _OSVoice:
    """Fallback: Windows SAPI via PowerShell, macOS `say`, Linux espeak-ng / spd-say."""
    _WIN_PS = ("Add-Type -AssemblyName System.Speech;"
               "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;$s.Rate=-1;"
               "$s.Speak([Console]::In.ReadToEnd())")

    def __init__(self):
        self.proc = None
        if SYSTEM == "Windows":
            self.cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command", self._WIN_PS]
        elif SYSTEM == "Darwin":
            self.cmd = ["say", "-r", "170", "-f", "-"]
        elif shutil.which("espeak-ng"):
            self.cmd = ["espeak-ng", "-s", "150", "--stdin"]
        elif shutil.which("spd-say"):
            self.cmd = ["spd-say", "-w", "-r", "-20", "--"]
        else:
            self.cmd = None

    def say(self, text: str, alive: Callable[[], bool]) -> None:
        if not self.cmd:
            return
        text = clean(text)
        kw = {"creationflags": 0x08000000} if SYSTEM == "Windows" else {}
        if self.cmd[0] == "spd-say":
            self.proc = subprocess.Popen(self.cmd + [text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            self.proc = subprocess.Popen(self.cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, **kw)
            self.proc.stdin.write(text.encode("utf-8"))
            self.proc.stdin.close()
        self.proc.wait()

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            if self.cmd[0] == "spd-say":  # the speech daemon keeps talking unless told
                subprocess.run(["spd-say", "-C"], timeout=5)


class TTS:
    def __init__(self, status: Callable[[str], None]):
        self.status = status
        self.engine = None
        self.gen = 0  # bumps on every speak/stop; old speech threads see it and quit
        self.load_lock = threading.Lock()

    def warm(self, done: Callable[[], None] = lambda: None) -> None:
        """Get the voice ready in the background so the first answer speaks right away."""
        def run():
            fresh = self.engine is None
            self._engine()
            if fresh:
                done()
        threading.Thread(target=run, daemon=True).start()

    def _engine(self):
        with self.load_lock:
            if self.engine is None:
                try:
                    self.engine = _Neural(self.status)
                except Exception:
                    self.engine = _OSVoice()
            return self.engine

    def speak(self, text: str) -> None:
        self.stop()
        gen = self.gen

        def run():
            try:
                self._engine().say(text, lambda: self.gen == gen)
            except Exception:
                pass
        threading.Thread(target=run, daemon=True).start()

    def stop(self) -> None:
        self.gen += 1
        try:
            if self.engine:
                self.engine.stop()
        except Exception:
            pass
