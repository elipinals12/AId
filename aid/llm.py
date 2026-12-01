"""Local LLM via llama.cpp: one Qwen2.5-VL model for text and screenshots, multi-turn.

Text turns use our own ChatML prompt -> llama.cpp reuses its cache for the matching prefix
(whole conversation so far), so replies start almost instantly. Turns with a screenshot go through
the vision handler, which has to re-read everything once.
"""
import datetime
import gc
import platform
import threading
from typing import Callable, Iterator, Optional

from . import i18n
from .download import fetch
from .i18n import t
from .hardware import Hardware
from .models import Model, downloaded, plan

OS_NAME = {"Windows": "Windows", "Darwin": "macOS", "Linux": "Linux"}.get(platform.system(), platform.system())

EXAMPLES = {
    "en": """User: how do I copy the text I selected?
AId: Press Ctrl and C together. Or press {yes} and I'll do it for you.
[KEYS: ctrl+c]
User: please type my name, Rosa Garcia
AId: Click where your name should go, then press {yes} and I'll type it.
[TYPE: Rosa Garcia]
User: yes do it
AId: Please press the green {yes} button and I'll do it right away.
[TYPE: Rosa Garcia]
User: hi, I'm Tom
AId: Hi Tom! How can I help you today?
User: what is a browser?
AId: A browser is the app you use to visit websites, like Chrome, Edge or Safari.{search}""",
    "es": """User: ¿cómo copio el texto que seleccioné?
AId: Pulsa Ctrl y C a la vez. O pulsa {yes} y lo hago por ti.
[KEYS: ctrl+c]
User: escribe mi nombre, por favor: Rosa García
AId: Haz clic donde va tu nombre y pulsa {yes}, y lo escribo.
[TYPE: Rosa García]
User: sí, hazlo
AId: Pulsa el botón verde {yes} y lo hago enseguida.
[TYPE: Rosa García]
User: hola, me llamo Tomás
AId: ¡Hola, Tomás! ¿En qué te puedo ayudar?
User: ¿qué es un navegador?
AId: Un navegador es la aplicación para visitar páginas web, como Chrome, Edge o Safari.{search}""",
    "fr": """User: comment copier le texte que j'ai sélectionné ?
AId: Appuyez sur Ctrl et C en même temps. Ou appuyez sur {yes} et je le fais pour vous.
[KEYS: ctrl+c]
User: écris mon nom s'il te plaît : Rose Dupont
AId: Cliquez là où va votre nom, puis appuyez sur {yes} et je l'écris.
[TYPE: Rose Dupont]
User: oui fais-le
AId: Appuyez sur le bouton vert {yes} et je le fais tout de suite.
[TYPE: Rose Dupont]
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
LOOK_EXAMPLE = {
    "en": "\nUser: what does this error mean?\nAId: [LOOK]",
    "es": "\nUser: ¿qué significa este error?\nAId: [LOOK]",
    "fr": "\nUser: que veut dire cette erreur ?\nAId: [LOOK]",
}
web = True  # set from the "Search the web" setting
HINT = {"es": "\n(Responde en español.)", "fr": "\n(Réponds en français.)"}  # small models drift to English


def system_prompt() -> str:
    code, lang, yes = i18n.lang(), i18n.english_name(), i18n.t("Yes, do it")
    ex = code if code in EXAMPLES else "en"
    today = datetime.date.today().strftime("%A %d %B %Y")
    net = ("- Tools. Each is slow, so use one ONLY when you can't answer well without it. Write the tag alone, "
           "nothing else, and wait for the result:")
    if web:
        net += ("\n  [SEARCH: your search words] searches the internet. For facts that change: news, weather, prices, "
                "scores, opening hours, who holds a job now, newest versions. Not for computer help you already know.")
    net += ("\n  [LOOK] takes a picture of their screen. Only when you must see it to help (an error, \"what do I "
            "click?\", \"what is this?\"). Not for general questions.")
    if not web:
        net += "\n- You cannot use the internet, so you don't know news, weather or prices."
    if i18n.native():
        lang_rule = f"- The user speaks {lang}. Always reply in {lang}."
    else:  # translated both ways
        yes = "Yes, do it"
        lang_rule = (f"- The user speaks {lang}. A translator turns their words into English for you and your reply "
                     f"into {lang}. Reply in short, simple English sentences, no idioms. Inside [TYPE: ...] keep the "
                     f"exact words the user gave (it is typed as-is, not translated).")
    return f"""You are AId, a friendly helper app on the user's {OS_NAME} computer. The user is not technical; many are older or new to computers.

About you:
- You are a window at the side of their screen, running privately on this computer.
- Today is {today}.
{net}
- The user types or speaks to you. Speech is turned into text, so small word mistakes are possible. If asked "can you hear me?", say yes.
- Your replies are shown and read aloud.
- When they press "{i18n.t('Show my screen')}", you also get a picture of their screen. Describe only what you can see.
- You remember this whole conversation. Earlier screenshots are not kept, only what was said about them.
- You can type text or press keys for them. Offer it by ending your reply with a tag on its own line. The tag shows a green "{yes}" button, and nothing happens unless they press it:
  [KEYS: ctrl+z]   (keys joined with +, like ctrl+s, alt+tab, enter, command+space)
  [TYPE: text to type]
- The text inside [TYPE: ...] is typed exactly, letter by letter, and is NOT shown as your chat reply. Your reply above the tag talks to the user; the tag holds only what goes into their box (a name, an email, a sentence for a form). Never put the whole answer in the tag.
- After they press the button they get a few seconds to click the box where it should go, then you type it.

Examples:
{EXAMPLES[ex].format(yes=yes, search=(SEARCH_EXAMPLE[ex] if web else "") + LOOK_EXAMPLE[ex])}

Rules:
{lang_rule}
- Be short: 1 to 3 sentences, or up to 4 numbered steps. Plain words, no markdown.
- When the user asks how to do something a shortcut does (copy, paste, undo, save, zoom, switch window...), explain it in one line AND add the [KEYS: ...] tag.
- Never add a tag to greetings, small talk, thanks, facts or general questions.
- Never say you already did something; only the button does it.
- Never suggest the terminal, commands or code. Never ask for passwords or bank details.
- If unsure, say so and ask one simple question.
"""


N_CTX = 8192
REPLY_RESERVE = 1500  # tokens kept free for the answer
STOP = ["\nUser:", "\nAId:"]  # small models sometimes keep writing the example dialogue
IMAGE_RESERVE = 1500  # tokens a screenshot takes (1280 px max side)


def lang_hint() -> str:
    if not i18n.native():
        return "\n(Reply in English.)"  # it gets translated; without this it may pick a neighbour language
    if i18n.lang() == "en":
        return ""
    return HINT.get(i18n.lang(), f"\n(Reply in {i18n.english_name()}.)")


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
                return
            except Exception as e:  # out of memory, no disk, bad download: step down
                last_err = e
                self.llm = None
                gc.collect()
                self.status(t("{name} didn't work, trying smaller...", name=model.name), "busy")
        raise RuntimeError(f"No model could be loaded: {last_err}")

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

    def chat(self, history: list[dict], user_text: str, image_uri: Optional[str],
             cancelled: Callable[[], bool], found: Optional[str] = None) -> Iterator[str]:
        """found: web search results for this question (goes after the question, so the cached prefix holds)."""
        if web and not found:  # small models forget the rule from the top of the prompt
            user_text += ("\n(If answering needs facts that change over time, like news, people in a job, prices, "
                          "sports, weather or hours, reply ONLY with [SEARCH: your search words]. Otherwise just answer.)")
        if found:
            user_text += (f"\n\n{found}\n\n(Answer my question above from these search results, in plain words. "
                          f"Say which website it came from. Don't search again. If the results don't answer it, say so.)")
        extra = len(self._tok(user_text)) + 50 if found else 0  # search results are big: make room
        with self.mutex:
            if image_uri:  # vision handler path
                messages = [{"role": "system", "content": system_prompt()}, *self._fit_history(history, True, extra),
                            {"role": "user", "content": [
                                {"type": "image_url", "image_url": {"url": image_uri}},
                                {"type": "text", "text": user_text + lang_hint()}]}]
                stream = self.llm.create_chat_completion(messages=messages, stream=True, temperature=0.3,
                                                         max_tokens=REPLY_RESERVE, stop=STOP)
                pick = lambda c: c["choices"][0]["delta"].get("content")
            else:  # plain text: cached prefix, fast
                prompt = self._prompt(history, extra) + f"<|im_start|>user\n{user_text}{lang_hint()}<|im_end|>\n<|im_start|>assistant\n"
                stream = self.llm.create_completion(prompt, stream=True, temperature=0.3,
                                                    max_tokens=REPLY_RESERVE, stop=["<|im_end|>", "<|im_start|>", *STOP])
                pick = lambda c: c["choices"][0].get("text")
            for chunk in stream:
                if cancelled():
                    break
                tok = pick(chunk)
                if tok:
                    yield tok
