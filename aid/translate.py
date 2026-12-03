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
# kept as written when an English answer is translated: quoted text and other scripts (the user asked
# for a translation into another language, a name, a word to type...)
_KEEP = re.compile(r'"[^"\n]{1,300}"|“[^”\n]{1,300}”|«[^»\n]{1,300}»|'
                   r"[^\x00-\u024f\u2000-\u206f\s]+(?:[\s\d,.!?;:'()-]*[^\x00-\u024f\u2000-\u206f\s]+)*")
_COMMON = set("""the a an to of in on and is are was it this that you your my for with at by from be have has do
not or but what which who how where when all can will would could should just so if then there here now new no yes
please thank thanks hello hi good morning night day welcome open close click press start stop file save print help
error message window button screen page library home settings computer phone email password name number time today
""".split())


def _english(text: str) -> bool:
    words = re.findall(r"[a-z']+", text.lower())
    return bool(words) and sum(w in _COMMON for w in words) >= max(1, len(words) * 0.4)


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

    def keep_foreign(self, text: str, src: str, tgt: str) -> str:
        """Like calling it, but quoted text and words in other scripts stay exactly as they are."""
        if not _KEEP.search(text):
            return self(text, src, tgt)
        parts, last, out = [], 0, []
        for m in _KEEP.finditer(text):
            english = m.group(0)[0] in "\"“«" and _english(m.group(0))  # quoting English words: translate them
            parts += [(text[last:m.start()], True), (m.group(0), english)]
            last = m.end()
        parts.append((text[last:], True))
        todo = [p for p, tr in parts if tr and re.search(r"\w", p)]
        done = iter(self.many(todo, src, tgt)) if todo else iter(())
        for p, tr in parts:
            if tr and re.search(r"\w", p):
                lead, trail = p[: len(p) - len(p.lstrip())], p[len(p.rstrip()):]
                out.append(lead + next(done).strip() + trail)
            else:
                out.append(p)
        return "".join(out)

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
