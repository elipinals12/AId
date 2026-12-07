"""Local LLM via llama.cpp: one Qwen2.5-VL model, worn by the whole team in roles.py (Router, Googler, Eyes,
Hands, Terminal, Coder, Talker, Checker).

Speed: every role's rules are read once and their state kept (in memory, and on disk for the next start), and
the Talker's whole conversation is kept too. Switching roles restores the saved state, so each step only reads
what's new (the task, the notes). Screenshots go through the vision handler with just the Eyes' rules + task.
"""
import ctypes
import gc
import hashlib
import threading
import time
from typing import Callable, Iterator, Optional

import numpy as np

from . import i18n, roles
from .download import fetch
from .i18n import t
from .hardware import Hardware
from .models import Model, downloaded, plan
from .paths import models_dir

N_CTX = 8192
REPLY_RESERVE = 1200  # tokens kept free for the answer
END = ["<|im_end|>", "<|im_start|>"]
STATE_BUDGET = 1200 << 20  # bytes of saved role states kept in memory
web = True  # set from the "Search the web" setting
HINT = {"es": "\n(Responde en español.)", "fr": "\n(Réponds en français.)"}  # small models drift to English


def lang_hint(code: str = None) -> str:
    code = code or i18n.lang()
    if not i18n.native(code):
        return "\n(Reply in English.)"  # it gets translated; without this it may pick a neighbour language
    if code == "en":
        return "\n(Reply in English.)" if i18n.lang() != "en" else ""
    return HINT.get(code, f"\n(Reply in {i18n.english_name(code)}.)")


def talker_lang_rule() -> str:
    lang = i18n.english_name()
    if i18n.native():
        return f"The user speaks {lang}. Reply in {lang}, or in the language they use in their message."
    return (f"The user speaks {lang}. A translator turns their words into English for you and your reply into {lang}. "
            f"Reply in short, simple English sentences, no idioms. When they want something in another language "
            f"(a translation, a word, a name), write that part in double quotes so it stays as is.")


def chatml(system: str, turns: list, prefill: Optional[str] = "") -> str:
    """turns: [(role, text)]. prefill None = no assistant turn opened."""
    p = f"<|im_start|>system\n{system}<|im_end|>\n"
    for role, text in turns:
        p += f"<|im_start|>{role}\n{text}<|im_end|>\n"
    return p if prefill is None else p + "<|im_start|>assistant\n" + prefill


def _lcp(a: np.ndarray, b: np.ndarray) -> int:
    n = min(len(a), len(b))
    if not n:
        return 0
    diff = np.nonzero(a[:n] != b[:n])[0]
    return int(diff[0]) if len(diff) else n


class LLM:
    def __init__(self, hw: Hardware, choice: str, status: Callable):
        self.hw, self.choice, self.status = hw, choice, status
        self.llm = None
        self.model: Optional[Model] = None
        self.ngl = 0
        self.mutex = threading.Lock()  # one llama.cpp call at a time
        self.cancelled: Optional[Callable[[], bool]] = None  # set during a call: Stop aborts mid-computation
        self.states: dict = {}  # key -> (tokens np.int32, state bytes): each role's rules, the Talker's chat
        self.from_disk = 0      # role rules loaded from disk at start (self-test checks it)
        self._grammars: dict = {}
        self.timings: list = []  # (role, new tokens read, seconds) of recent calls: shows where time goes

    def target(self) -> Model:
        """The model we'd ideally run (auto pick or the user's choice)."""
        return plan(self.hw, self.choice)[0][0]

    def load(self) -> None:
        """Start fast: best model already on disk; if none, the smallest (quickest to download).
        The UI fetches the target in the background and swaps it in later."""
        from llama_cpp import Llama
        from llama_cpp.llama_chat_format import Qwen25VLChatHandler

        options = plan(self.hw, self.choice)  # best first
        ready = [o for o in options if downloaded(o[0])]
        order = ready or [options[-1]]
        last_err = None
        for model, ngl in order + [o for o in reversed(options) if o not in order]:
            try:
                path = fetch(model.repo, model.file, model.name, self.status)
                proj = fetch(model.repo, model.mmproj, model.name + t(" (eyes)"), self.status)
                self.status(t("Loading {name}...", name=model.name), "busy")
                handler = Qwen25VLChatHandler(clip_model_path=str(proj), verbose=False)
                self.llm = Llama(
                    model_path=str(path),
                    chat_handler=handler,
                    n_ctx=N_CTX,
                    n_gpu_layers=ngl,
                    n_threads=self.hw.threads,
                    n_threads_batch=self.hw.threads,  # default oversubscribes: small batches got ~15x slower
                    flash_attn=True,
                    verbose=False,
                )
                self.model, self.ngl = model, ngl
                self._abort_hook()
                self._load_disk()
                return
            except Exception as e:  # out of memory, no disk, bad download: step down
                last_err = e
                self.llm = None
                gc.collect()
                self.status(t("{name} didn't work, trying smaller...", name=model.name), "busy")
        raise RuntimeError(f"No model could be loaded: {last_err}")

    def _abort_hook(self) -> None:
        """Let Stop interrupt llama.cpp in the middle of reading a long prompt or a screenshot."""
        import llama_cpp

        def abort(_data):
            try:
                return bool(self.cancelled and self.cancelled())
            except Exception:
                return False
        self._abort_cb = llama_cpp.ggml_abort_callback(abort)  # keep a reference: C holds the pointer
        try:
            llama_cpp.llama_set_abort_callback(self.llm._ctx.ctx, self._abort_cb, None)
        except Exception:
            pass

    def unload(self) -> None:
        self.llm = None
        self.model = None
        self.states = {}
        gc.collect()

    # ----- saved states: switching roles restores one instead of re-reading -----
    def _snap(self):
        import llama_cpp

        ctx, n = self.llm._ctx.ctx, self.llm.n_tokens
        size = llama_cpp.llama_state_get_size(ctx)
        buf = (ctypes.c_uint8 * size)()
        got = llama_cpp.llama_state_get_data(ctx, buf, size)
        return np.array(self.llm.input_ids[:n], dtype=np.int32), ctypes.string_at(buf, got)

    def _restore(self, state) -> None:
        import llama_cpp

        toks, data = state
        buf = (ctypes.c_uint8 * len(data)).from_buffer_copy(data)
        if llama_cpp.llama_state_set_data(self.llm._ctx.ctx, buf, len(data)) != len(data):
            raise RuntimeError("bad saved state")
        n = len(toks)
        self.llm.input_ids[:n] = toks
        self.llm.n_tokens = n
        self.llm._requires_eval = True

    def _keep(self, key: str) -> None:
        self.states[key] = self._snap()
        while sum(len(d) for _, d in self.states.values()) > STATE_BUDGET and len(self.states) > 1:
            del self.states[max((k for k in self.states if k != key), key=lambda k: len(self.states[k][1]))]

    def _ready(self, toks: np.ndarray) -> None:
        """Load the saved state that shares the longest start with this prompt, if it beats what's loaded."""
        live = _lcp(np.array(self.llm.input_ids[: self.llm.n_tokens], dtype=np.int32), toks)
        best, got = None, live + 16
        for state in self.states.values():
            n = _lcp(state[0], toks)
            if n > got:
                best, got = state, n
        if best is not None:
            try:
                self._restore(best)
            except Exception:
                self.llm.reset()

    def _disk_key(self) -> str:
        import llama_cpp

        return hashlib.sha1(f"{self.model.file}|{self.ngl}|{N_CTX}|{llama_cpp.__version__}".encode()).hexdigest()[:12]

    def _disk(self, role: str):
        return models_dir() / "prompt-cache" / f"{self._disk_key()}-{role}.npz"

    def _load_disk(self) -> None:
        folder = models_dir() / "prompt-cache"
        if not folder.exists():
            return
        for f in folder.glob(f"{self._disk_key()}-*.npz"):
            try:
                with np.load(f) as z:
                    self.states[f.stem.split("-", 1)[1]] = (z["toks"].astype(np.int32), z["state"].tobytes())
                self.from_disk += 1
            except Exception:
                f.unlink(missing_ok=True)
        for f in folder.glob("*.bin"):  # old single-prompt cache
            f.unlink(missing_ok=True)

    def _save_disk(self, key: str) -> None:
        try:
            toks, data = self.states[key]
            path = self._disk(key)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            with open(tmp, "wb") as f:
                np.savez(f, toks=toks, state=np.frombuffer(data, dtype=np.uint8))
            tmp.replace(path)
        except Exception:
            pass

    def _tok(self, text: str) -> np.ndarray:
        return np.array(self.llm.tokenize(text.encode("utf-8", "ignore"), add_bos=False, special=True), dtype=np.int32)

    def count(self, text: str) -> int:
        return len(self._tok(text))

    def _rules(self, role: str, system: str) -> None:
        """Make sure this role's rules are read and saved (memory + disk)."""
        head = self._tok(chatml(system, [], None))
        have = self.states.get(role)
        if have is not None and len(have[0]) == len(head) and _lcp(have[0], head) == len(head):
            return
        self._ready(head)
        self.llm.create_completion(head.tolist(), max_tokens=1, temperature=0.0)  # reads it; the 1 token is dropped
        self._keep(role)
        self._save_disk(role)

    def _grammar(self, text: Optional[str]):
        if not text:
            return None
        if text not in self._grammars:
            from llama_cpp import LlamaGrammar
            self._grammars[text] = LlamaGrammar.from_string(text, verbose=False)
        return self._grammars[text]

    # ----- the one way every role talks to the model -----
    def ask(self, role: str, system: str, turns: list, prefill: str = "", grammar: Optional[str] = None,
            max_tokens: int = 300, temperature: float = 0.1, stop: Optional[list] = None,
            on_text: Optional[Callable[[str], None]] = None, cancelled: Callable[[], bool] = lambda: False,
            keep: Optional[str] = None) -> str:
        """Run one role. -> its text (prefill not included). on_text(all so far) while it streams.
        keep: also save the whole state under this key (the Talker's chat continues next turn)."""
        with self.mutex:
            self.cancelled = cancelled
            try:
                t0 = time.monotonic()
                self._rules(role, system)
                toks = self._tok(chatml(system, turns, prefill))
                self._ready(toks)
                fresh = len(toks) - _lcp(np.array(self.llm.input_ids[: self.llm.n_tokens], dtype=np.int32), toks)
                out = ""
                for chunk in self.llm.create_completion(toks.tolist(), stream=True, max_tokens=max_tokens,
                                                        temperature=temperature, stop=END + (stop or []),
                                                        grammar=self._grammar(grammar)):
                    if cancelled():
                        break
                    out += chunk["choices"][0].get("text") or ""
                    if on_text:
                        on_text(out)
                if keep and not cancelled():
                    self._keep(keep)
                self.timings = (self.timings + [(role, fresh, round(time.monotonic() - t0, 1))])[-20:]
                return out
            except Exception:
                if cancelled():
                    return ""  # Stop aborts llama.cpp mid-read with an error: that one is expected
                raise
            finally:
                self.cancelled = None

    def see(self, system: str, task: str, image_uri: str, cancelled: Callable[[], bool] = lambda: False) -> str:
        """The Eyes: screenshot + task only (no chat), so there is little to read. -> description."""
        with self.mutex:
            self.cancelled = cancelled
            try:
                messages = [{"role": "system", "content": system},
                            {"role": "user", "content": [{"type": "image_url", "image_url": {"url": image_uri}},
                                                         {"type": "text", "text": task}]}]
                out = ""
                for c in self.llm.create_chat_completion(messages=messages, stream=True, temperature=0.1,
                                                         max_tokens=350):
                    if cancelled():
                        break
                    out += c["choices"][0]["delta"].get("content") or ""
                return out.strip()
            except Exception:
                if cancelled():
                    return ""
                raise
            finally:
                self.cancelled = None

    def prewarm(self, role: str, system: str, turns: list, partial: str = "", keep: Optional[str] = None) -> None:
        """Read along while they type/talk: when they send, only the last words are left to read.
        partial is added to the end of the last turn (left open). keep: save the state under this key. Skips if busy."""
        if not self.llm or not self.mutex.acquire(blocking=False):
            return
        try:
            self._rules(role, system)
            if turns:
                *done, (r, text) = turns
                toks = self._tok(chatml(system, done, None) + f"<|im_start|>{r}\n{text}{partial}")
                self._ready(toks)
                self.llm.create_completion(toks.tolist(), max_tokens=1, temperature=0.0)
                if keep:
                    self._keep(keep)
        except Exception:
            pass
        finally:
            self.mutex.release()

    def warm(self, rules: dict, stop: Callable[[], bool] = lambda: False) -> None:
        """Read every role's rules once (saved to disk: later starts skip this). rules: role -> text.
        One role per hold of the lock, so a question never waits long."""
        for role, system in rules.items():
            if stop() or not self.llm:
                return
            with self.mutex:
                try:
                    self._rules(role, system)
                except Exception:
                    pass

    # ----- single steps (self-test, simple uses) -----
    def chat(self, history: list[dict], user_text: str, image_uri: Optional[str], cancelled: Callable[[], bool],
             found: Optional[str] = None, lang: Optional[str] = None) -> Iterator[str]:
        """Talker alone. found: team notes (e.g. web results) for this question. A picture: the Eyes describe it first."""
        notes = found or ""
        if image_uri:
            seen = self.see(roles.fill(roles.EYES), f"Task: {user_text}", image_uri, cancelled)
            notes = (notes + "\nEyes see on the screen:\n" + seen).strip()
        system = roles.fill(roles.TALKER, lang=talker_lang_rule())
        turns = [(m["role"], m["content"]) for m in history if m["role"] in ("user", "assistant")]
        text = user_text + (f"\n\nTeam notes:\n{notes}" if notes else "") + lang_hint(lang)
        yield self.ask("talker", system, turns + [("user", text)], max_tokens=REPLY_RESERVE, temperature=0.3,
                       stop=["\nUser:", "\nAId:", "\nTeam notes:"], cancelled=cancelled)

    def search_words(self, history: list[dict], question: str) -> tuple[str, Optional[str]]:
        """Googler alone: question (+ the chat, for 'there' / 'it') -> (search words, weather town or None)."""
        from . import pipeline
        ctx = pipeline.recent_text([{"role": m["role"], "content": m["content"]} for m in history])
        out = self.ask("googler_query", roles.fill(roles.GOOGLER_QUERY),
                       [("user", (f"Conversation so far:\n{ctx}\n\n" if ctx else "") + f"Task: {question}")],
                       grammar=roles.GRAMMARS["googler_query"], max_tokens=60, temperature=0.0)
        return pipeline.parse_query(out, question)
