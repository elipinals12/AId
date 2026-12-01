"""Read answers aloud with a natural local neural voice (Kokoro, English + Spanish).

Streaming: text is fed in as the AI writes it; each finished sentence is voiced right away
(next sentence is synthesized while the current one plays). Voice files (~350 MB) download once.
If the neural voice can't run, falls back to the OS voice and says so in the status line.
"""
import queue
import re
import shutil
import subprocess
import threading
from typing import Callable

from .paths import SYSTEM

KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
VOICES = {"en": ("af_heart", "en-us"), "es": ("ef_dora", "es")}  # (voice, language)
SPEED = 1.0

_ES = set("el la los las de que y en un una es por para con no se lo le su al del como más pero sus "
          "este esta haga clic botón pantalla puede usted primero luego después hola gracias cómo qué "
          "mi tu yo quiero necesito ayuda".split())
_EN = set("the a an of to and in is it you that for on with as this be are click button screen your "
          "can first then after hello thanks how what my i want need help".split())
_END = re.compile(r"(.+?[.!?:;])(\s+|$)|(.+?)\n+", re.S)  # sentence or line, then whitespace


def language(text: str) -> str:
    t = text.lower()
    words = re.findall(r"[a-záéíóúñü]+", t)
    es = sum(w in _ES for w in words) + 2 * len(re.findall(r"[ñ¿¡áéíóú]", t))
    en = sum(w in _EN for w in words)
    return "es" if es > en else "en"


def clean(text: str) -> str:
    text = re.sub(r"[*_`#>|]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


class _Neural:
    name = "neural"

    def __init__(self, status: Callable):
        from kokoro_onnx import Kokoro

        from .download import fetch_url

        model = fetch_url(KOKORO + "kokoro-v1.0.onnx", "kokoro/kokoro-v1.0.onnx", "the voice", status)
        voices = fetch_url(KOKORO + "voices-v1.0.bin", "kokoro/voices-v1.0.bin", "the voice", status)
        self.k = Kokoro(str(model), str(voices))

    def synth(self, sentence: str, lang: str):
        voice, code = VOICES[lang]
        return self.k.create(sentence, voice=voice, speed=SPEED, lang=code)

    def play(self, audio, alive: Callable[[], bool]) -> None:
        import sounddevice as sd

        samples, rate = audio
        sd.play(samples, rate)
        n = len(samples) / rate
        waited = 0.0
        while waited < n and alive():  # poll so Stop is instant
            sd.sleep(50)
            waited += 0.05
        if not alive():
            sd.stop()

    def stop(self) -> None:
        import sounddevice as sd

        sd.stop()


class _OSVoice:
    """Fallback: Windows SAPI via PowerShell, macOS `say`, Linux espeak-ng / spd-say."""
    name = "basic"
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

    def synth(self, sentence: str, lang: str):
        return sentence  # nothing to precompute

    def play(self, text: str, alive: Callable[[], bool]) -> None:
        if not self.cmd or not alive():
            return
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
    def __init__(self, status: Callable):
        self.status = status
        self.engine = None
        self.gen = 0  # bumps on every begin/stop; stale speech threads see it and quit
        self.load_lock = threading.Lock()
        self.buf = self.prefix = self.hint = ""
        self.lang = "en"
        self.text_q: queue.Queue = queue.Queue()

    # ----- engine -----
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
                except Exception as e:
                    self.engine = _OSVoice()
                    self.status(f"Using the basic voice (natural voice couldn't load: {e})")
            return self.engine

    # ----- streaming -----
    def begin(self, hint: str = "") -> None:
        """Start a new spoken answer. hint = the user's question, to guess the language early."""
        self.stop()
        gen = self.gen
        self.buf, self.prefix, self.hint = "", "", hint
        self.lang = None
        self.text_q = text_q = queue.Queue()
        audio_q: queue.Queue = queue.Queue(maxsize=2)
        alive = lambda: self.gen == gen

        def synth_loop():  # text -> audio, one sentence ahead of playback
            while alive():
                s = text_q.get()
                if s is None or not alive():
                    break
                try:
                    audio_q.put(self._engine().synth(s, self.lang))
                except Exception:
                    pass
            audio_q.put(None)

        def play_loop():
            while alive():
                a = audio_q.get()
                if a is None or not alive():
                    break
                try:
                    self._engine().play(a, alive)
                except Exception:
                    pass
        threading.Thread(target=synth_loop, daemon=True).start()
        threading.Thread(target=play_loop, daemon=True).start()

    def feed(self, text: str) -> None:
        self.buf += text
        while m := _END.match(self.buf):
            if m.group(1) and not m.group(2):
                break  # punctuation at the very end: wait, it may be "1." or "3.5"
            self.buf = self.buf[m.end():]
            self._push(m.group(1) or m.group(3))

    def end(self) -> None:
        self._push(self.buf, final=True)
        self.buf = ""
        self.text_q.put(None)

    def _push(self, sentence: str, final: bool = False) -> None:
        s = (self.prefix + " " + clean(sentence)).strip()
        self.prefix = ""
        if not final and (re.fullmatch(r"\d+[.)]", s) or len(s) < 3):
            self.prefix = s  # bare list number / tiny piece: say it with the next sentence
            return
        if not re.search(r"\w", s):
            return
        if self.lang is None:
            self.lang = language(self.hint + " " + s)
        self.text_q.put(s)

    def speak(self, text: str) -> None:
        self.begin(text)
        self.feed(text)
        self.end()

    def stop(self) -> None:
        self.gen += 1
        self.text_q.put(None)
        try:
            if self.engine:
                self.engine.stop()
        except Exception:
            pass
