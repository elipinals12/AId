"""Offline translation for languages the AI isn't strong in: NLLB-200 (200 languages, 600M, int8).

Runs on ctranslate2, which faster-whisper already brings along. ~620 MB, downloaded only when such a
language is picked. Licence CC-BY-NC 4.0: fine for AId (free, non-profit).
"""
import re
import threading
from typing import Callable

from .download import fetch
from .i18n import t

REPO = "JustFrederik/nllb-200-distilled-600M-ct2-int8"
FILES = ["config.json", "shared_vocabulary.txt", "tokenizer.json", "model.bin"]  # biggest last
_SPLIT = re.compile(r"(?<=[.!?。！？।])\s+|\n+")  # sentences / lines; NLLB was trained on sentences


class Translator:
    def __init__(self, threads: int, status: Callable):
        self.threads, self.status = threads, status
        self.model = self.tok = None
        self.lock = threading.Lock()

    def load(self):
        with self.lock:
            if self.model is None:
                import ctranslate2
                from tokenizers import Tokenizer

                paths = [fetch(REPO, f, t("the translator"), self.status) for f in FILES]
                self.tok = Tokenizer.from_file(str(paths[2]))
                self.model = ctranslate2.Translator(str(paths[0].parent), device="cpu", compute_type="int8",
                                                    intra_threads=self.threads)
        return self

    def __call__(self, text: str, src: str, tgt: str) -> str:
        """src/tgt: NLLB codes like 'spa_Latn'. Keeps line breaks; empty pieces pass through."""
        return self.many([text], src, tgt)[0]

    def many(self, texts: list[str], src: str, tgt: str) -> list[str]:
        """Several texts in one go (much faster than one by one)."""
        if src == tgt or not any(x.strip() for x in texts):
            return list(texts)
        self.load()
        shape = [[[s for s in _SPLIT.split(line) if s.strip()] for line in text.split("\n")] for text in texts]
        flat = [s for lines in shape for p in lines for s in p]
        batch = [[src] + self.tok.encode(s, add_special_tokens=False).tokens + ["</s>"] for s in flat]
        with self.lock:
            res = self.model.translate_batch(batch, target_prefix=[[tgt]] * len(batch), beam_size=2,
                                             max_batch_size=32, max_decoding_length=256, repetition_penalty=1.1)
        out = iter(self.tok.decode([self.tok.token_to_id(x) for x in r.hypotheses[0][1:]]) for r in res)
        return ["\n".join(" ".join(next(out) for _ in p) for p in lines) for lines in shape]
