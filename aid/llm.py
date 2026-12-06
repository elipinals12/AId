"""Local LLM via llama.cpp: one Qwen2.5-VL model for text and screenshots, multi-turn.

Text turns use our own ChatML prompt -> llama.cpp reuses its cache for the matching prefix
(whole conversation so far), so replies start almost instantly. Turns with a screenshot go through
the vision handler, which has to re-read everything once.
"""
import datetime
import ctypes
import gc
import hashlib
import platform
import re
import threading
from typing import Callable, Iterator, Optional

from . import control, i18n
from .download import fetch
from .i18n import t
from .hardware import Hardware
from .models import Model, downloaded, plan
from .paths import models_dir

OS_NAME = {"Windows": "Windows", "Darwin": "macOS", "Linux": "Linux"}.get(platform.system(), platform.system())

EXAMPLES = {
    "en": """User: how do I copy the text I selected?
AId: Press Ctrl and C together.
User: copy it for me
AId: Copying it now.
[KEYS: ctrl+c]
User: please type my name, Rosa Garcia
AId: Typing your name where your cursor is.
[TYPE: Rosa Garcia]
User: run abc123
AId: This runs the command abc123 for you.
[RUN: abc123]
User: hi, I'm Tom
AId: Hi Tom! How can I help you today?
User: what is a browser?
AId: A browser is the app you use to visit websites, like Chrome, Edge or Safari.{search}""",
    "es": """User: ¿cómo copio el texto que seleccioné?
AId: Pulsa Ctrl y C a la vez.
User: cópialo tú
AId: Lo copio ahora.
[KEYS: ctrl+c]
User: escribe mi nombre, por favor: Rosa García
AId: Escribo tu nombre donde está el cursor.
[TYPE: Rosa García]
User: ejecuta abc123
AId: Esto ejecuta el comando abc123 por ti.
[RUN: abc123]
User: hola, me llamo Tomás
AId: ¡Hola, Tomás! ¿En qué te puedo ayudar?
User: ¿qué es un navegador?
AId: Un navegador es la aplicación para visitar páginas web, como Chrome, Edge o Safari.{search}""",
    "fr": """User: comment copier le texte que j'ai sélectionné ?
AId: Appuyez sur Ctrl et C en même temps.
User: copie-le pour moi
AId: Je le copie maintenant.
[KEYS: ctrl+c]
User: écris mon nom s'il te plaît : Rose Dupont
AId: J'écris votre nom là où est le curseur.
[TYPE: Rose Dupont]
User: exécute abc123
AId: Cela exécute la commande abc123 pour vous.
[RUN: abc123]
User: bonjour, je m'appelle Thomas
AId: Bonjour Thomas ! Comment puis-je vous aider ?
User: c'est quoi un navigateur ?
AId: Un navigateur est l'application pour aller sur des sites web, comme Chrome, Edge ou Safari.{search}""",
}
SEARCH_EXAMPLE = {  # only when web search is on
    "en": "\nUser: will it rain tomorrow?\nAId: [SEARCH: rain forecast tomorrow]\nUser: who is the president of France now?\nAId: [SEARCH: current president of France]",
    "es": "\nUser: ¿va a llover mañana?\nAId: [SEARCH: pronóstico lluvia mañana]\nUser: ¿quién es el presidente de Francia ahora?\nAId: [SEARCH: presidente actual de Francia]",
    "fr": "\nUser: est-ce qu'il va pleuvoir demain ?\nAId: [SEARCH: prévisions pluie demain]\nUser: qui est le président de la France maintenant ?\nAId: [SEARCH: président actuel de la France]",
}
LOOK_EXAMPLE = {  # looking is slow: always say so first
    "en": "\nUser: what does this error mean?\nAId: Let me look at your screen. This takes a moment.\n[LOOK]",
    "es": "\nUser: ¿qué significa este error?\nAId: Voy a mirar tu pantalla. Tarda un momento.\n[LOOK]",
    "fr": "\nUser: que veut dire cette erreur ?\nAId: Je regarde votre écran. Cela prend un moment.\n[LOOK]",
}
web = True  # set from the "Search the web" setting
HINT = {"es": "\n(Responde en español.)", "fr": "\n(Réponds en français.)"}  # small models drift to English


def system_prompt() -> str:
    code, lang, yes = i18n.lang(), i18n.english_name(), i18n.t("Yes, do it")
    ex = code if code in EXAMPLES else "en"
    net = ("- Tools. Each is slow, so use one ONLY when you can't answer well without it. Write the tag on its "
           "own line and wait for the result:")
    if web:
        net += ("\n  [SEARCH: your search words] searches the internet. For facts that change: news, weather, prices, "
                "scores, opening hours, who holds a job now. Never for computer help, how-to, explanations or chat.")
    net += ("\n  [LOOK] takes a picture of their screen. Only when you must see it to help (an error, \"what do I "
            "click?\", \"what is this?\"). Not for general questions. Seeing the screen takes a while, so first tell "
            "them in one short sentence that you're looking and it takes a moment, then write [LOOK] on the next line.")
    net += (f"\n  [RUN: command] runs a command in a hidden terminal ({control.SHELL}) and gives you its output. Use it "
            "when they ask you to run a command or do something best done by command (check disk space, find a file, "
            "install something). One command per tag; it can't answer questions it asks, so add flags like -y. First "
            "say in one plain sentence what it will do and whether it changes anything; the app shows that to them "
            "with the command and asks them every time before running it. Never use it to delete files or change system "
            "settings unless they clearly asked for exactly that.")
    if not web:
        net += "\n- You cannot use the internet, so you don't know news, weather or prices."
    if i18n.native():
        lang_rule = f"- The user speaks {lang}. Reply in {lang}, or in the language they use in their message."
    else:  # translated both ways
        yes = "Yes, do it"
        lang_rule = (f"- The user speaks {lang}. A translator turns their words into English for you and your reply "
                     f"into {lang}. Reply in short, simple English sentences, no idioms. Inside [TYPE: ...] keep the "
                     f"exact words the user gave (it is typed as-is, not translated). When they want something in another "
                     f"language (a translation, a word, a name), write that part in double quotes so it stays as is.")
    return f"""You are AId, a friendly helper app on the user's {OS_NAME} computer. The user is not technical; many are older or new to computers.

About you:
- You are a window at the side of their screen, running privately on this computer.
{net}
- The user types or speaks to you. Speech is turned into text, so small word mistakes are possible. If asked "can you hear me?", say yes.
- Your replies are shown and read aloud.
- When they press "{i18n.t('Show my screen')}", you also get a picture of their screen. Describe only what you can see.
- You remember this whole conversation. Earlier screenshots are not kept, only what was said about them.
- Some users can't see or use their hands, so you do things for them. When they ask you to press, type, open or run something, do it: end your reply with tags, one per line. They run in order, in the window they used last:
  [KEYS: ctrl+z]   (keys joined with +, like ctrl+s, alt+tab, enter, command+space)
  [TYPE: text to type]
- The text inside [TYPE: ...] is typed exactly, letter by letter, and is NOT shown as your chat reply. Your reply above the tags says in a few words what you're doing; the tags hold only the keys and the text. Never put the whole answer in a tag.
- The first time, the app asks them once to allow it.

Examples:
{EXAMPLES[ex].format(yes=yes, search=(SEARCH_EXAMPLE[ex] if web else "") + LOOK_EXAMPLE[ex])}

Rules:
{lang_rule}
- Be short: 1 to 3 sentences, or up to 4 numbered steps. Plain words, no markdown.
- Use [KEYS]/[TYPE] only when they ask you to do it for them. If they ask how, just explain.
- Never add a tag to greetings, small talk, thanks, facts or general questions.
- Say what you are doing ("Opening..."), never that it's already done.
- Don't suggest the terminal, commands or code on your own; if they ask for it, use [RUN: ...] (never open a terminal window). Never ask for passwords or bank details.
- If unsure, say so and ask one simple question.

Today is {datetime.date.today().strftime("%A %d %B %Y")}.
"""  # date last: it changes daily, and everything before it stays in the saved prompt cache


N_CTX = 8192
REPLY_RESERVE = 1500  # tokens kept free for the answer
STOP = ["\nUser:", "\nAId:"]  # small models sometimes keep writing the example dialogue
IMAGE_RESERVE = 1500  # tokens a screenshot takes (1280 px max side)


def lang_hint(code: str = None) -> str:
    code = code or i18n.lang()
    if not i18n.native(code):
        return "\n(Reply in English.)"  # it gets translated; without this it may pick a neighbour language
    if code == "en":
        return "\n(Reply in English.)" if i18n.lang() != "en" else ""
    return HINT.get(code, f"\n(Reply in {i18n.english_name(code)}.)")


class LLM:
    def __init__(self, hw: Hardware, choice: str, status: Callable):
        self.hw, self.choice, self.status = hw, choice, status
        self.llm = None
        self.model: Optional[Model] = None
        self.ngl = 0
        self.mutex = threading.Lock()  # one llama.cpp call at a time (chat vs prewarm)
        self.cancelled: Optional[Callable[[], bool]] = None  # set during chat(): Stop aborts mid-computation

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
                self._load_cache()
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

    # ----- the system prompt, read once and kept on disk: a later start skips ~10-30 s of reading -----
    def _cache_path(self):
        import llama_cpp

        key = f"{self.model.file}|{self.ngl}|{N_CTX}|{llama_cpp.__version__}"
        return models_dir() / "prompt-cache" / (hashlib.sha1(key.encode()).hexdigest()[:16] + ".bin")

    def _load_cache(self) -> None:
        import llama_cpp

        path = self._cache_path()
        if not path.exists():
            return
        try:
            toks = (llama_cpp.llama_token * N_CTX)()
            n = ctypes.c_size_t(0)
            if not llama_cpp.llama_state_load_file(self.llm._ctx.ctx, str(path).encode(), toks, N_CTX, ctypes.byref(n)):
                raise RuntimeError("bad cache")
            self.llm.input_ids[: n.value] = toks[: n.value]
            self._cached = list(toks[: n.value])
            self.llm.n_tokens = n.value  # next prompt with the same start only reads what's new
        except Exception:
            self.llm.reset()
            self.llm._ctx.kv_cache_clear()
            path.unlink(missing_ok=True)

    def save_cache(self) -> None:
        """Keep the read system prompt on disk (call right after prewarm([], ""))."""
        import llama_cpp

        if not self.llm or not self.mutex.acquire(blocking=False):
            return
        try:
            n = self.llm.n_tokens
            if n <= 0 or self.llm.input_ids[:n].tolist() == getattr(self, "_cached", None):
                return  # unchanged
            path = self._cache_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            toks = (llama_cpp.llama_token * n)(*self.llm.input_ids[:n].tolist())
            if llama_cpp.llama_state_save_file(self.llm._ctx.ctx, str(tmp).encode(), toks, n):
                tmp.replace(path)
                self._cached = list(toks)
        except Exception:
            pass
        finally:
            self.mutex.release()

    def unload(self) -> None:
        self.llm = None
        self.model = None
        gc.collect()

    def _fit_history(self, history: list[dict], image: bool = False, extra: int = 0) -> list[dict]:
        """Keep as many recent turns as fit in the context window (extra: tokens of this turn's question)."""
        budget = N_CTX - REPLY_RESERVE - (IMAGE_RESERVE if image else 0) - len(self._tok(system_prompt())) - extra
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

    def _prompt(self, history: list[dict], extra: int = 0) -> str:
        prompt = f"<|im_start|>system\n{system_prompt()}<|im_end|>\n"
        for m in self._fit_history(history, extra=extra):
            prompt += f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>\n"
        return prompt

    def search_words(self, history: list[dict], question: str, hint: str = "") -> tuple[str, Optional[str]]:
        """Quick extra step before a web search: the AI turns the question + the chat so far into good search
        words, and the town if it's about weather. -> (search words, place or None).
        Runs on top of the cached conversation, so it only reads a few new words."""
        ask = (f"(Tool step, hidden from the user.) My newest question: \"{question}\"\n"
               + (f"(Idea: {hint})\n" if hint else "")
               + f"Write the web search for exactly this newest question. If it leaves something out (which town, "
               f"person, team or date), take it from our conversation above. Today is "
               f"{datetime.date.today().strftime('%A %d %B %Y')}.\nAnswer in exactly two lines:\n"
               f"SEARCH: <search words with the place / name / date>\n"
               f"PLACE: <town, region, country> if the question is about weather, else none")
        prompt = self._prompt(history) + f"<|im_start|>user\n{ask}<|im_end|>\n<|im_start|>assistant\nSEARCH:"
        try:
            with self.mutex:
                out = self.llm.create_completion(prompt, max_tokens=48, temperature=0.0,
                                                 stop=["<|im_end|>", "<|im_start|>", "\n\n"])["choices"][0]["text"]
        except Exception:
            return hint or question, None
        words = out.split("\n")[0].strip().strip('"')
        m = re.search(r"PLACE:\s*(.+)", out)
        place = m.group(1).strip().strip('".') if m else ""
        if not place or place.lower() in ("none", "n/a", "-", "unknown"):
            place = None
        return (words if 2 <= len(words) <= 120 else hint or question), place

    def chat(self, history: list[dict], user_text: str, image_uri: Optional[str],
             cancelled: Callable[[], bool], found: Optional[str] = None, lang: Optional[str] = None,
             ran: Optional[str] = None) -> Iterator[str]:
        """found: web search results for this question (goes after the question, so the cached prefix holds).
        lang: language of this message, when they switched to another one than the chosen language."""
        self.reply_lang = lang
        if web and not found and not ran:  # small models forget the rule from the top of the prompt
            user_text += ("\n(Only if you truly can't answer without today's facts, like news, weather, prices, scores or "
                          "who holds a job now, reply ONLY with [SEARCH: your search words]. Computer help, how-to, "
                          "explanations and chat: just answer, never search.)")
        if ran:
            user_text += (f"\n\n{ran}\n\n(Tell me in plain words what happened, from this output. Only use [RUN: ...] again "
                          f"if another command is truly needed to finish what I asked.)")
        if found:
            user_text += (f"\n\n{found}\n\n(Answer my question above from these search results, in plain words. "
                          f"After each fact put the number of its source, like [1]. Don't search again. If the results don't "
                          f"answer it, say so.)")
        extra = len(self._tok(user_text)) + 50 if found or ran else 0  # search results are big: make room
        with self.mutex:
            self.cancelled = cancelled
            try:
                yield from self._chat(history, user_text, image_uri, cancelled, extra)
            except Exception:
                if not cancelled():
                    raise  # Stop aborts llama.cpp mid-read with an error: that one is expected
            finally:
                self.cancelled = None

    def _chat(self, history, user_text, image_uri, cancelled, extra):
        if image_uri:  # vision handler path
            messages = [{"role": "system", "content": system_prompt()}, *self._fit_history(history, True, extra),
                        {"role": "user", "content": [
                            {"type": "image_url", "image_url": {"url": image_uri}},
                            {"type": "text", "text": user_text + lang_hint(self.reply_lang)}]}]
            stream = self.llm.create_chat_completion(messages=messages, stream=True, temperature=0.3,
                                                     max_tokens=REPLY_RESERVE, stop=STOP)
            pick = lambda c: c["choices"][0]["delta"].get("content")
        else:  # plain text: cached prefix, fast
            prompt = (self._prompt(history, extra)
                      + f"<|im_start|>user\n{user_text}{lang_hint(self.reply_lang)}<|im_end|>\n<|im_start|>assistant\n")
            stream = self.llm.create_completion(prompt, stream=True, temperature=0.3,
                                                max_tokens=REPLY_RESERVE, stop=["<|im_end|>", "<|im_start|>", *STOP])
            pick = lambda c: c["choices"][0].get("text")
        for chunk in stream:
            if cancelled():
                break
            tok = pick(chunk)
            if tok:
                yield tok
