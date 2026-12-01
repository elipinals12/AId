"""Local LLM via llama.cpp. Multi-turn chat; text or (beta) screen/vision model."""
import gc
from typing import Callable, Iterator, Optional

from .download import fetch
from .hardware import Hardware
from .models import Model, plan

SYSTEM_PROMPT = (
    "You are AId, a patient helper for people who are not comfortable with computers. "
    "Use plain, short sentences and no jargon. Give one step at a time, numbered. "
    "Name buttons and menus exactly as they appear. Reply in the same language the user writes in. "
    "Remember what was said earlier in this conversation and build on it. "
    "If you are unsure, say so instead of guessing."
)
N_CTX = 8192
REPLY_RESERVE = 1500  # tokens kept free for the answer (+ image tokens in screen mode)


class LLM:
    def __init__(self, hw: Hardware, vision: bool, choice: str, status: Callable[[str], None]):
        self.hw, self.vision, self.choice, self.status = hw, vision, choice, status
        self.llm = None
        self.model: Optional[Model] = None
        self.ngl = 0

    def load(self) -> None:
        from llama_cpp import Llama

        last_err = None
        for model, ngl in plan(self.hw, self.vision, self.choice):
            try:
                path = fetch(model.repo, model.file, model.name, self.status)
                handler = None
                if model.vision:
                    from llama_cpp.llama_chat_format import Qwen25VLChatHandler

                    proj = fetch(model.repo, model.mmproj, model.name + " (eyes)", self.status)
                    handler = Qwen25VLChatHandler(clip_model_path=str(proj), verbose=False)
                self.status(f"Loading {model.name}...")
                self.llm = Llama(
                    model_path=str(path),
                    chat_handler=handler,
                    n_ctx=N_CTX,
                    n_gpu_layers=ngl,
                    n_threads=self.hw.threads,
                    verbose=False,
                )
                self.model, self.ngl = model, ngl
                return
            except Exception as e:  # out of memory, no disk, bad download: step down
                last_err = e
                self.llm = None
                gc.collect()
                self.status(f"{model.name} didn't work, trying smaller...")
        raise RuntimeError(f"No model could be loaded: {last_err}")

    def unload(self) -> None:
        self.llm = None
        self.model = None
        gc.collect()

    def _fit_history(self, history: list[dict]) -> list[dict]:
        """Keep as many recent turns as fit in the context window."""
        budget = N_CTX - REPLY_RESERVE - (1500 if self.vision else 0) - len(self._tok(SYSTEM_PROMPT))
        out = []
        for msg in reversed(history):
            budget -= len(self._tok(msg["content"])) + 8
            if budget < 0:
                break
            out.append(msg)
        out.reverse()
        while out and out[0]["role"] != "user":  # never start mid-turn
            out.pop(0)
        return out

    def _tok(self, text: str) -> list:
        return self.llm.tokenize(text.encode("utf-8", "ignore"), add_bos=False)

    def chat(self, history: list[dict], user_text: str, image_uri: Optional[str],
             cancelled: Callable[[], bool]) -> Iterator[str]:
        content = user_text
        if image_uri:
            content = [
                {"type": "image_url", "image_url": {"url": image_uri}},
                {"type": "text", "text": user_text},
            ]
        messages = [{"role": "system", "content": SYSTEM_PROMPT}, *self._fit_history(history),
                    {"role": "user", "content": content}]
        for chunk in self.llm.create_chat_completion(messages=messages, stream=True, temperature=0.3,
                                                     max_tokens=REPLY_RESERVE):
            if cancelled():
                break
            tok = chunk["choices"][0]["delta"].get("content")
            if tok:
                yield tok
