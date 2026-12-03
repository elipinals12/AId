"""Read answers aloud with a natural local voice, best available per language:
Kokoro (en, es, fr, it, pt) -> Piper (~60 languages, one ~60 MB voice each) -> the computer's own voice.

Streaming: text is fed in as the AI writes it; each finished sentence is voiced right away
(next sentence is synthesized while the current one plays). Voice files (~350 MB) download once.
If the neural voice can't run, falls back to the OS voice and says so in the status line.
"""
import queue
import re
import shutil
import subprocess
import threading
import time
from typing import Callable

from . import i18n
from .paths import SYSTEM

KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
SPEED = 1.0  # set from the "Voice speed" setting (0.25 - 3)
NATIVE_SPEED = (0.5, 2.0)  # what the voice models do well (Kokoro's hard limit); the rest is stretched after


def split_speed() -> tuple[float, float]:
    """(speed the model makes, extra stretch afterwards)."""
    lo, hi = NATIVE_SPEED
    native = min(hi, max(lo, SPEED))
    return native, SPEED / native


def stretch(x, rate: int, f: float):
    """Speed up (f > 1) or slow down audio without changing the pitch (WSOLA)."""
    import numpy as np

    if abs(f - 1) < 0.01 or len(x) < rate // 10:
        return x
    n = int(rate * 0.03)
    hop = n // 2
    tol = n // 4
    win = np.hanning(n).astype(np.float32)
    frames = int((len(x) / f - n) / hop)
    out = np.zeros(frames * hop + n, np.float32)
    norm = np.zeros_like(out)
    x = np.concatenate([np.zeros(tol, np.float32), x.astype(np.float32), np.zeros(n + tol, np.float32)])
    prev = tol
    for k in range(max(0, frames)):
        p = tol + int(k * hop * f)
        if k:
            want = x[prev + hop: prev + hop + n]  # natural continuation of the last piece
            seg = x[p - tol: p + tol + n]
            if len(seg) == 2 * tol + n and len(want) == n:
                p += int(np.argmax(np.correlate(seg, want, "valid"))) - tol
        out[k * hop: k * hop + n] += x[p: p + n] * win
        norm[k * hop: k * hop + n] += win
        prev = p
    return out / np.maximum(norm, 1e-3)

_END = re.compile(r"(.+?[.!?:;])(\s+|$)|(.+?)\n+", re.S)  # sentence or line, then whitespace


def clean(text: str) -> str:
    text = re.sub(r"\[\d+\]", "", text)  # source numbers aren't read out
    text = re.sub(r"[*_`#>|]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


class _Neural:
    name = "neural"

    def __init__(self, status: Callable):
        from kokoro_onnx import Kokoro

        from .download import fetch_url

        model = fetch_url(KOKORO + "kokoro-v1.0.onnx", "kokoro/kokoro-v1.0.onnx", i18n.t("the voice"), status)
        voices = fetch_url(KOKORO + "voices-v1.0.bin", "kokoro/voices-v1.0.bin", i18n.t("the voice"), status)
        self.k = Kokoro(str(model), str(voices))

    def synth(self, sentence: str, lang: str):
        voice, code = i18n.KOKORO[lang]
        native, extra = split_speed()
        samples, rate = self.k.create(sentence, voice=voice, speed=native, lang=code)
        return stretch(samples, rate, extra), rate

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


PIPER = "https://huggingface.co/rhasspy/piper-voices/resolve/main/"


class _Piper(_Neural):
    """Piper voice (VITS, onnx). Phonemes from espeak-ng, the same library Kokoro already ships."""
    name = "piper"

    def __init__(self, file: str, status: Callable):
        import json

        import onnxruntime as ort

        from .download import fetch_url

        model = fetch_url(PIPER + file, "piper/" + file.rsplit("/", 1)[1], i18n.t("the voice"), status)
        cfg = fetch_url(PIPER + file + ".json", "piper/" + file.rsplit("/", 1)[1] + ".json", i18n.t("the voice"), status)
        self.cfg = json.loads(cfg.read_text(encoding="utf-8"))
        self.ids = self.cfg["phoneme_id_map"]
        self.rate = self.cfg["audio"]["sample_rate"]
        self.sess = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.sess.get_inputs()}
        self.phon = _espeak(self.cfg["espeak"]["voice"])

    def synth(self, sentence: str, lang: str):
        import unicodedata

        import numpy as np

        ph = unicodedata.normalize("NFD", self.phon.phonemize([sentence], strip=True)[0])
        pad, ids = self.ids["_"], list(self.ids["^"]) + list(self.ids["_"])
        for c in ph:
            if c in self.ids:
                ids += self.ids[c] + pad
        ids += self.ids["$"]
        inf = self.cfg.get("inference", {})
        feed = {"input": np.array([ids], np.int64), "input_lengths": np.array([len(ids)], np.int64),
                "scales": np.array([inf.get("noise_scale", 0.667), inf.get("length_scale", 1.0) / split_speed()[0],
                                    inf.get("noise_w", 0.8)], np.float32)}
        if "sid" in self.inputs:
            feed["sid"] = np.array([0], np.int64)
        audio = self.sess.run(None, feed)[0].squeeze()
        return stretch(audio.astype(np.float32), self.rate, split_speed()[1]), self.rate


def _espeak(voice: str):
    import espeakng_loader
    from phonemizer.backend import EspeakBackend
    from phonemizer.backend.espeak.wrapper import EspeakWrapper

    EspeakWrapper.set_library(espeakng_loader.get_library_path())
    EspeakWrapper.set_data_path(espeakng_loader.get_data_path())
    return EspeakBackend(voice, preserve_punctuation=True, with_stress=True, language_switch="remove-flags")


class _OSVoice:
    """Fallback: Windows SAPI via PowerShell, macOS `say`, Linux espeak-ng / spd-say."""
    name = "basic"
    _WIN_PS = ("Add-Type -AssemblyName System.Speech;"
               "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;$s.Rate=[int]$env:AID_RATE;"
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
        return sentence, (i18n.LANGS[lang].whisper or lang.split("-")[0]) if lang in i18n.LANGS else lang

    def play(self, item, alive: Callable[[], bool]) -> None:
        text, lang = item
        if not self.cmd or not alive():
            return
        import math

        kw = {"creationflags": 0x08000000} if SYSTEM == "Windows" else {}
        cmd = list(self.cmd)
        if SYSTEM == "Windows":  # SAPI rate -10..10, roughly 3x per 10 steps
            kw["env"] = dict(__import__("os").environ,
                             AID_RATE=str(max(-10, min(10, round(-1 + 10 * math.log(SPEED, 3))))))
        elif cmd[0] in ("say", "espeak-ng"):
            cmd[2] = str(int(int(cmd[2]) * SPEED))
        elif cmd[0] == "spd-say":
            cmd[3] = str(max(-100, min(100, round(-20 + 100 * math.log(SPEED, 3)))))
        if cmd[0] == "espeak-ng":
            cmd = cmd[:1] + ["-v", lang] + cmd[1:]
        if cmd[0] == "spd-say":
            self.proc = subprocess.Popen(cmd[:1] + ["-l", lang] + cmd[1:] + [text], stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL)
        else:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, **kw)
            self.proc.stdin.write(text.encode("utf-8"))
            self.proc.stdin.close()
        self.proc.wait()

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            if self.cmd[0] == "spd-say":  # the speech daemon keeps talking unless told
                subprocess.run(["spd-say", "-C"], timeout=5)


ECHO_TAIL = 1.0  # seconds the mic stays deaf after AId stops talking


class TTS:
    def __init__(self, status: Callable):
        self.status = status
        self.engines: dict = {}  # one per voice, loaded on first use
        self.failed: dict = {}   # voice -> when it last failed to load
        self.gen = 0  # bumps on every begin/stop; stale speech threads see it and quit
        self.load_lock = threading.Lock()
        self.buf = self.prefix = ""
        self.lang = "en"
        self.text_q: queue.Queue = queue.Queue()
        self.talking = False  # an answer is being spoken (hands-free waits for it, so the mic can't hear it)
        self.ended = 0.0      # when the voice last went quiet

    def speaking(self) -> bool:
        """Talking, or just finished (speakers and the room echo for a moment)."""
        return self.talking or time.monotonic() - self.ended < ECHO_TAIL

    # ----- engine -----
    def warm(self, done: Callable[[], None] = lambda: None) -> None:
        """Get the voice ready in the background so the first answer speaks right away."""
        def run():
            fresh = self._key() not in self.engines
            self._engine()
            if fresh:
                done()
        threading.Thread(target=run, daemon=True).start()

    @staticmethod
    def _key(lang: str = None) -> str:
        lang = lang or i18n.lang()
        if lang in i18n.KOKORO:
            return "kokoro"
        return i18n.LANGS[lang].piper or "os"

    def _engine(self, lang: str = None):
        key = self._key(lang)
        with self.load_lock:
            if key == "os":
                return self.engines.setdefault("os", _OSVoice())
            if key not in self.engines:
                if time.monotonic() - self.failed.get(key, -1e9) < 600:  # failed recently (offline?): try again later
                    return self.engines.setdefault("os", _OSVoice())
                try:
                    self.engines[key] = _Neural(self.status) if key == "kokoro" else _Piper(key, self.status)
                except Exception as e:
                    self.failed[key] = time.monotonic()
                    self.status(i18n.t("Using the basic voice (natural voice couldn't load: {e})", e=e))
                    return self.engines.setdefault("os", _OSVoice())
            return self.engines[key]

    # ----- streaming -----
    def begin(self, lang: str = None) -> None:
        """Start a new spoken answer, in the chosen language."""
        self.stop()
        gen = self.gen
        self.buf, self.prefix = "", ""
        self.lang = lang if lang in i18n.LANGS else i18n.lang()  # the answer's language picks the voice
        self.text_q = text_q = queue.Queue()
        lang = self.lang
        audio_q: queue.Queue = queue.Queue(maxsize=2)
        alive = lambda: self.gen == gen
        self.talking = True

        def synth_loop():  # text -> audio, one sentence ahead of playback
            engine = self._engine(lang)
            while alive():
                s = text_q.get()
                if s is None or not alive():
                    break
                try:
                    audio_q.put((engine, engine.synth(s, self.lang)))
                except Exception:
                    pass
            audio_q.put(None)

        def play_loop():
            while alive():
                a = audio_q.get()
                if a is None or not alive():
                    break
                try:
                    a[0].play(a[1], alive)
                except Exception:
                    pass
            if alive():
                self.talking = False
                self.ended = time.monotonic()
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
        self.text_q.put(s)

    def speak(self, text: str) -> None:
        self.begin()
        self.feed(text)
        self.end()

    def stop(self) -> None:
        self.gen += 1
        if self.talking:
            self.ended = time.monotonic()
        self.talking = False
        self.text_q.put(None)
        for e in list(self.engines.values()):
            try:
                e.stop()
            except Exception:
                pass
