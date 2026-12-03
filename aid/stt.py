"""Local speech-to-text: faster-whisper (multilingual) + sounddevice mic capture.

Streaming: while you talk, every pause (~0.5 s) closes a chunk that is transcribed right away in the
background, and the words appear as you go. Pressing Done only has to finish the last few words.
Speed: model preloaded, greedy decoding, no timestamps. Language comes from the setting: guessing it
from a 1-second chunk often picks the wrong one.
"""
import queue
import re
import threading
import time
from typing import Callable, Optional

import numpy as np

from . import i18n
from .hardware import Hardware
from .models import whisper_size

RATE = 16000
BLOCK = 480                # 30 ms mic blocks
PAUSE_BLOCKS = 17          # ~0.5 s of quiet ends a chunk
MIN_CHUNK_S, MAX_CHUNK_S = 1.0, 12.0


# what Whisper "hears" in silence or noise
_GHOSTS = re.compile(r"^(thanks for watching|thank you for watching|subtitles by.*|you|\.+|\W*)$", re.I)


def _real(piece: str) -> bool:
    return bool(re.search(r"\w", piece)) and not _GHOSTS.match(piece.strip(" .!?,"))


class STT:
    def __init__(self, hw: Hardware, status: Callable, deaf: Callable[[], bool] = lambda: False):
        self.hw, self.status, self.deaf = hw, status, deaf  # deaf(): AId is speaking, ignore the mic
        self.detected = None
        self.model = None
        self.stream = None
        self.load_lock = threading.Lock()

    def warm(self) -> None:
        """Load in the background so the first Talk doesn't wait for it."""
        threading.Thread(target=self._load, args=(False,), daemon=True).start()

    def _load(self, show: bool = True):
        with self.load_lock:
            if self.model is None:
                from faster_whisper import WhisperModel

                if show:
                    self.status(i18n.t("Getting speech ready (first time only)..."), "busy")
                self.model = WhisperModel(whisper_size(self.hw), device="cpu", compute_type="int8",
                                          cpu_threads=self.hw.threads)
                list(self.model.transcribe(np.zeros(RATE, np.float32), language="en")[0])  # warm up kernels
            return self.model

    def _detect(self, audio: np.ndarray) -> None:
        """First long-enough chunk: which language are they speaking? Switch only when Whisper is sure."""
        if self.detected is not None or len(audio) < RATE * 1.5:
            return
        try:
            lang, prob, probs = self._load().detect_language(audio)
        except Exception:
            self.detected = self.lang
            return
        chosen = dict(probs).get(self.lang, 0.0)
        # switch only when they clearly speak something else: accents easily look like English to Whisper
        self.detected = lang if lang != self.lang and prob >= 0.8 and chosen < 0.05 else self.lang

    def _transcribe(self, audio: np.ndarray) -> str:
        self._detect(audio)
        segments, _info = self._load().transcribe(
            audio,
            language=self.detected or self.lang,
            beam_size=1,
            condition_on_previous_text=False,
            without_timestamps=True,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 300},
            initial_prompt=self.text or None,  # previous words keep spelling/context consistent
        )
        return " ".join(s.text.strip() for s in segments).strip()

    def start(self, on_text: Optional[Callable[[str], None]] = None) -> None:
        """Start listening. on_text(full_text_so_far) is called as chunks finish."""
        import sounddevice as sd

        self.on_text = on_text or (lambda _t: None)
        self.lang, self.text = i18n.cur().whisper, ""
        self.detected = None  # language they actually speak (any of Whisper's 99), found on the first words
        self.chunk: list = []
        self.quiet, self.voiced = 0, False
        self.noise = 0.004
        self.last_voice = None  # time of last speech; None until they start talking
        self.chunks: queue.Queue = queue.Queue()
        self.worker = threading.Thread(target=self._work, daemon=True)
        self.worker.start()
        self.stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=BLOCK,
                                     callback=self._on_audio)
        self.stream.start()

    def _on_audio(self, data, *_):
        if self.deaf():  # its own voice from the speakers: drop it
            self.chunk, self.voiced, self.quiet = [], False, 0
            return
        block = data[:, 0].copy()
        self.chunk.append(block)
        level = float(np.sqrt(np.mean(block ** 2)))
        if level > self.noise * 3:
            self.voiced, self.quiet = True, 0
            self.last_voice = time.monotonic()
        else:
            self.quiet += 1
            self.noise = 0.95 * self.noise + 0.05 * level  # track background noise
        secs = len(self.chunk) * BLOCK / RATE
        if (self.voiced and self.quiet >= PAUSE_BLOCKS and secs >= MIN_CHUNK_S) or secs >= MAX_CHUNK_S:
            self._cut()

    def _cut(self):
        if self.chunk and self.voiced:
            self.chunks.put(np.concatenate(self.chunk))
        self.chunk, self.voiced, self.quiet = [], False, 0

    def _work(self):
        while (audio := self.chunks.get()) is not None:
            try:
                piece = self._transcribe(audio)
            except Exception:
                piece = ""
            if _real(piece):
                self.text = (self.text + " " + piece).strip()
                self.on_text(self.text)

    def silent_for(self) -> float:
        """Seconds of quiet since they last spoke (0 if they haven't spoken yet)."""
        return time.monotonic() - self.last_voice if self.last_voice else 0.0

    def cancel(self) -> None:
        """Stop listening and drop whatever was heard."""
        self.on_text = lambda _t: None
        if getattr(self, "stream", None):
            self.stream.stop()
            self.stream.close()
            self.stream = None
            self.chunks.put(None)

    def stop_and_transcribe(self) -> str:
        self.stream.stop()
        self.stream.close()
        self.stream = None
        self.voiced = True  # always send the tail
        self._cut()
        self.chunks.put(None)
        self.worker.join()
        return self.text
