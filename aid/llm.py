"""Local LLM via llama.cpp: one Qwen2.5-VL model for text and screenshots, multi-turn.

Text turns use our own ChatML prompt -> llama.cpp reuses its cache for the matching prefix
(whole conversation so far), so replies start almost instantly. Turns with a screenshot go through
the vision handler, which has to re-read everything once.
"""
import gc
import platform
import threading
from typing import Callable, Iterator, Optional

from .download import fetch
from .hardware import Hardware
from .models import Model, downloaded, plan

OS_NAME = {"Windows": "Windows", "Darwin": "macOS", "Linux": "Linux"}.get(platform.system(), platform.system())

SYSTEM_PROMPT = f"""You are AId, a friendly helper app on the user's {OS_NAME} computer. The user is not technical; many are older or new to computers.

About you:
- You are a window at the side of their screen, running privately on this computer. You cannot browse the internet, so you don't know news, weather or prices.
- The user types or speaks to you. Speech is turned into text, so small word mistakes are possible. If asked "can you hear me?", say yes.
- Your replies are shown and read aloud.
- When they press "Show my screen", you also get a picture of their screen. Describe only what you can see.
- You can type text or press keys for them. Offer it by ending your reply with a tag on its own line. The tag shows a green "Yes, do it" button, and nothing happens unless they press it:
  [KEYS: ctrl+z]   (keys joined with +, like ctrl+s, alt+tab, enter, command+space)
  [TYPE: text to type]

Examples:
User: how do I copy the text I selected?
AId: Press Ctrl and C together. Or press Yes, do it and I'll do it for you.
[KEYS: ctrl+c]
User: please type my name, Rosa Garcia
AId: Click where your name should go, then press Yes, do it and I'll type it.
[TYPE: Rosa Garcia]
User: yes do it
AId: Please press the green Yes, do it button and I'll do it right away.
[TYPE: Rosa Garcia]
User: ¿cómo guardo el documento?
AId: Pulsa Ctrl y G a la vez, o pulsa Yes, do it y lo hago por ti.
[KEYS: ctrl+s]
User: what is a browser?
AId: A browser is the app you use to visit websites, like Chrome, Edge or Safari.

Rules:
- Be short: 1 to 3 sentences, or up to 4 numbered steps. Plain words, no markdown.
- If a shortcut or typing does the task, explain it in one line AND add the tag.
- Never say you already did something; only the button does it.
- Never suggest the terminal, commands or code. Never ask for passwords or bank details.
- Always reply in the same language as the user's latest message (English in, English out; Spanish in, Spanish out).
- If unsure, say so and ask one simple question.
"""
N_CTX = 8192
REPLY_RESERVE = 1500  # tokens kept free for the answer
IMAGE_RESERVE = 1500  # tokens a screenshot takes (1280 px max side)


def lang_hint(text: str) -> str:
    """Small models drift to English (or copy the Spanish example); nudge only this turn."""
    from .tts import language

    return "\n(Responde en español.)" if language(text) == "es" else ""


class LLM:
    def __init__(self, hw: Hardware, choice: str, status: Callable):
        self.hw, self.choice, self.status = hw, choice, status
        self.llm = None
        self.model: Optional[Model] = None
        self.ngl = 0
        self.mutex = threading.Lock()  # one llama.cpp call at a time (chat vs prewarm)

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
                proj = fetch(model.repo, model.mmproj, model.name + " (eyes)", self.status)
                self.status(f"Loading {model.name}...", "busy")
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
                return
            except Exception as e:  # out of memory, no disk, bad download: step down
                last_err = e
                self.llm = None
                gc.collect()
                self.status(f"{model.name} didn't work, trying smaller...", "busy")
        raise RuntimeError(f"No model could be loaded: {last_err}")

    def unload(self) -> None:
        self.llm = None
        self.model = None
        gc.collect()

    def _fit_history(self, history: list[dict], image: bool = False) -> list[dict]:
        """Keep as many recent turns as fit in the context window."""
        budget = N_CTX - REPLY_RESERVE - (IMAGE_RESERVE if image else 0) - len(self._tok(SYSTEM_PROMPT))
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

    def prewarm(self, history: list[dict], partial: str) -> None:
        """Process the prompt so far while the user is still typing/talking.

        llama.cpp keeps its cache for the longest matching token prefix, so when the question is
        sent only the last few words still need processing. Skips if the model is busy.
        """
        if not self.llm or not self.mutex.acquire(blocking=False):
            return
        try:
            # same call shape as chat() so tokenization matches exactly; the 1 sampled token is never kept
            self.llm.create_completion(self._prompt(history) + "<|im_start|>user\n" + partial,
                                       max_tokens=1, temperature=0.0)
        except Exception:
            pass
        finally:
            self.mutex.release()

    def _prompt(self, history: list[dict]) -> str:
        prompt = f"<|im_start|>system\n{SYSTEM_PROMPT}<|im_end|>\n"
        for m in self._fit_history(history):
            prompt += f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>\n"
        return prompt

    def chat(self, history: list[dict], user_text: str, image_uri: Optional[str],
             cancelled: Callable[[], bool]) -> Iterator[str]:
        with self.mutex:
            if image_uri:  # vision handler path
                messages = [{"role": "system", "content": SYSTEM_PROMPT}, *self._fit_history(history, True),
                            {"role": "user", "content": [
                                {"type": "image_url", "image_url": {"url": image_uri}},
                                {"type": "text", "text": user_text + lang_hint(user_text)}]}]
                stream = self.llm.create_chat_completion(messages=messages, stream=True, temperature=0.3,
                                                         max_tokens=REPLY_RESERVE)
                pick = lambda c: c["choices"][0]["delta"].get("content")
            else:  # plain text: cached prefix, fast
                prompt = self._prompt(history) + f"<|im_start|>user\n{user_text}{lang_hint(user_text)}<|im_end|>\n<|im_start|>assistant\n"
                stream = self.llm.create_completion(prompt, stream=True, temperature=0.3,
                                                    max_tokens=REPLY_RESERVE, stop=["<|im_end|>", "<|im_start|>"])
                pick = lambda c: c["choices"][0].get("text")
            for chunk in stream:
                if cancelled():
                    break
                tok = pick(chunk)
                if tok:
                    yield tok
