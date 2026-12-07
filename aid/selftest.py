"""Full self-test: runs every part of AId for real, no clicks. AID_SELFTEST=1 ./AId (CI runs it on every OS).

Writes selftest.log in the settings folder (windowed builds have no console) and exits non-zero on a failure.
AID_SELFTEST=quick skips the AI model (the multi-GB download).
"""
import os
import platform
import sys
import time
import traceback

from .paths import config_dir

LOG = None
results: list = []


def say(msg: str) -> None:
    try:
        print(msg, flush=True)
    except Exception:
        pass
    LOG.write(msg + "\n")
    LOG.flush()


HEADLESS = bool(os.environ.get("AID_SELFTEST_HEADLESS"))  # dev box: no window, keys or sound on the real desktop


def step(name, optional=False, desktop=False):
    """optional: allowed to fail where the machine lacks it (CI has no speakers / screen permission).
    desktop: touches the real screen/keyboard/speakers; skipped with AID_SELFTEST_HEADLESS."""
    def wrap(fn):
        if desktop and HEADLESS:
            say(f"SKIP  {name}")
            return fn
        t0 = time.time()
        try:
            note = fn()
            results.append((name, True, optional))
            say(f"PASS  {name}  ({time.time() - t0:.1f}s){'  ' + str(note) if note else ''}")
        except Exception as e:
            results.append((name, False, optional))
            say(f"{'WARN' if optional else 'FAIL'}  {name}  ({time.time() - t0:.1f}s)  {type(e).__name__}: {e}")
            if not optional:
                LOG.write(traceback.format_exc())
        return fn
    return wrap


def check(cond, msg="check failed"):
    if not cond:
        raise AssertionError(msg)


def run() -> int:
    global LOG
    LOG = open(config_dir() / "selftest.log", "w", encoding="utf-8")
    quick = os.environ.get("AID_SELFTEST") == "quick"
    say(f"AId self-test on {platform.platform()} / Python {sys.version.split()[0]} / frozen={getattr(sys, 'frozen', False)}")
    ctx: dict = {}

    @step("native libraries load")
    def _():
        import ctranslate2, faster_whisper, mss, numpy, onnxruntime, pyautogui, pyperclip, sounddevice  # noqa
        import espeakng_loader, kokoro_onnx  # noqa
        from phonemizer.backend.espeak.wrapper import EspeakWrapper
        EspeakWrapper.set_library(espeakng_loader.get_library_path())
        import llama_cpp
        return f"llama.cpp GPU offload: {llama_cpp.llama_supports_gpu_offload()}"

    @step("hardware detect + model pick")
    def _():
        from . import hardware
        from .models import auto_tier
        ctx["hw"] = hw = hardware.detect()
        return f"{hw.describe()} -> {auto_tier(hw).name}"

    @step("languages + settings + chats")
    def _():
        from . import chats, i18n
        from .settings import Settings
        i18n.set_lang("es")
        check(i18n.t("Send") == "Enviar", "Spanish text")
        i18n.set_lang("en")
        s = Settings()
        s.set("speak", s["speak"])
        c = chats.Chat()
        c.add("user", "hi", "hi")
        c.add("assistant", "hello", "hello")
        c.add("note", "Done\n- Press Ctrl + C", "")
        check([m["role"] for m in c.history] == ["user", "assistant"], "notes must not go to the AI")
        c.save()
        check(chats.load(c.id).messages[0]["text"] == "hi", "chat round trip")
        chats.delete(c.id) if hasattr(chats, "delete") else None

    @step("countdown only after real words")
    def _():
        from .ui import countdown
        check(countdown("", 9) is None, "empty box must not count down")
        check(countdown("  . ", 9) is None, "noise must not count down")
        check(countdown("hello", 0.5) is None, "no countdown while still talking")
        check(countdown("hello", 1.2) == 4 and countdown("hello", 5.0) == 0, "countdown 4..0")

    @step("action tags parse")
    def _():
        from . import control
        acts = control.parse("Copying it now.\n[KEYS: ctrl+c]", "copy it for me")
        check(len(acts) == 1 and acts[0].kind == "keys", f"got {acts}")
        check(control.visible("Typing.\n[TYPE: abc]").strip() == "Typing.", "tags hidden")
        shown = control.visible("Here it is.\n```python\nprint([1])\n```\nPress Copy.")
        segs = [(c, v.strip()) for c, v in control.segments(shown)]
        check(segs == [(False, "Here it is."), (True, "print([1])"), (False, "Press Copy.")],
              f"code box: {control.segments(shown)}")
        check(control.speech(shown) == "Here it is.\nPress Copy.", "code never read aloud")
        check(not control.parse("[CODE]\n[KEYS: ctrl+c]\n[/CODE]", "copy it for me"), "tags in code are code")

    @step("press a key (shift)", optional=True, desktop=True)
    def _():
        from . import control
        control.run(control.parse("ok\n[KEYS: shift]", "press shift for me", strict=False)[0])

    @step("screenshot", optional=True)
    def _():
        from .screen import capture
        path, uri, img = capture()
        check(uri.startswith("data:image") and img.width > 0, "image")
        ctx["shot"], ctx["shot_path"] = uri, path
        return f"{img.width}x{img.height}"

    @step("web search")
    def _():
        from . import search
        check(search.wants("weather in London tomorrow") and not search.wants("how do I copy text today"),
              "search only when needed")
        found = search.gather("weather London")
        check(found, "no results")
        return f"{len(found)} results"

    @step("voice: speak (synthesize)")
    def _():
        from .tts import TTS
        tts = TTS(lambda *a: None)
        eng = tts._engine("en")
        check(eng.name == "neural", f"natural voice didn't load (got {type(eng).__name__})")
        ctx["audio"] = eng.synth("Hello, how are you today?", "en")
        ctx["tts"] = tts
        return f"{len(ctx['audio'][0]) / ctx['audio'][1]:.1f}s of audio"

    @step("voice: play on speakers", optional=True, desktop=True)
    def _():
        import sounddevice as sd
        sd.query_devices(kind="output")
        ctx["tts"]._engine("en").play(ctx["audio"], lambda: True)

    @step("speech to text (hears the voice)")
    def _():
        import numpy as np
        from . import i18n
        from .stt import STT
        samples, rate = ctx["audio"]
        x = np.asarray(samples, np.float32)
        x16 = np.interp(np.arange(0, len(x), rate / 16000), np.arange(len(x)), x).astype(np.float32)
        stt = STT(ctx["hw"], lambda *a: None)
        stt.lang, stt.text = i18n.cur().whisper, ""
        heard = stt._transcribe(x16)
        check("hello" in heard.lower(), f"heard {heard!r}")
        ctx["stt"] = stt
        return repr(heard)

    @step("mic is deaf while AId talks (+1 s after)")
    def _():
        import numpy as np
        from .stt import STT
        tts = ctx["tts"]
        loud = np.full((480, 1), 0.3, np.float32)
        stt = STT(ctx["hw"], lambda *a: None, deaf=tts.speaking)
        stt.chunk, stt.quiet, stt.voiced, stt.noise, stt.last_voice = [], 0, False, 0.004, None
        tts.talking = True
        stt._on_audio(loud)
        check(stt.last_voice is None and not stt.chunk, "heard itself while talking")
        tts.talking, tts.ended = False, time.monotonic()
        stt._on_audio(loud)
        check(stt.last_voice is None, "heard its own echo right after talking")
        time.sleep(1.1)
        stt._on_audio(loud)
        check(stt.last_voice is not None, "mic should work again after the voice stopped")
        tts.begin()  # a spoken answer marks it as talking until done
        check(tts.speaking(), "speaking during an answer")
        tts.stop()

    @step("microphone opens", optional=True)
    def _():
        import sounddevice as sd
        sd.query_devices(kind="input")
        stt = ctx["stt"]
        stt.start()
        time.sleep(0.5)
        stt.cancel()

    @step("update check (GitHub)", optional=True)
    def _():
        from . import update
        check(update._ver("v0.2.10") > update._ver("0.2.9") > update._ver("0.0.0"), "version order")
        import json
        import urllib.request
        req = urllib.request.Request(update.API, headers={"User-Agent": "AId-updater"})
        with urllib.request.urlopen(req, timeout=30) as r:
            rel = json.load(r)
        names = [a["name"] for a in rel.get("assets", [])]
        check(update._asset() in names, f"{update._asset()} not in latest release {names}")
        return rel.get("tag_name")

    if not quick:
        @step("AI: download + load")
        def _():
            from .llm import LLM
            ctx["llm"] = llm = LLM(ctx["hw"], "small", lambda *a: None)
            llm.load()
            return f"{llm.model.name} on {'GPU' if llm.ngl else 'CPU'}"

        @step("AI: read every role's rules + save them")
        def _():
            from . import pipeline
            llm = ctx["llm"]
            t0 = time.time()
            rules = pipeline.all_rules()
            llm.warm(rules)
            ctx["first"] = time.time() - t0
            missing = [r for r in rules if not llm._disk(r).exists()]
            check(not missing, f"no saved rules for {missing}")

        @step("AI: cached start is fast")
        def _():
            from .llm import LLM
            ctx["llm"].unload()
            llm = ctx["llm"] = LLM(ctx["hw"], "small", lambda *a: None)
            llm.load()
            t0 = time.time()
            from . import pipeline
            llm.warm(pipeline.all_rules())
            took = time.time() - t0
            check(llm.from_disk >= 9, f"only {llm.from_disk} saved rules were reused")
            check(took < max(8.0, ctx.get("first", 99) / 2), f"cached {took:.1f}s vs first {ctx.get('first', 0):.1f}s")
            return f"{took:.1f}s (first time {ctx.get('first', 0):.1f}s)"

        @step("AI: answers")
        def _():
            out = "".join(ctx["llm"].chat([], "Say hello in three words.", None, lambda: False))
            check(out.strip(), "empty answer")
            return repr(out[:60])

        @step("AI team: the Router picks the right helper")
        def _():
            from . import pipeline
            cases = {"how do I copy text?": "chat", "copy it for me": "do", "how much free disk space do I have?": "run",
                     "write me a python line that prints hello": "code", "what is a keyboard?": "chat"}
            got = {q: pipeline.Pipeline(ctx["llm"], pipeline.Hooks(), False, False).route([], q, True, [])[0]
                   for q in cases}
            wrong = {q: g for q, g in got.items() if g != cases[q]}
            check(len(wrong) <= 1, f"wrong routes: {wrong}")
            return f"{len(cases) - len(wrong)}/{len(cases)} right"

        @step("AI team: a command's result comes back in plain words, never the command")
        def _():
            from . import pipeline
            asked = []
            hooks = pipeline.Hooks(run=lambda cmd, why: asked.append((cmd, why)) or
                                   (0, "Filesystem  Size  Used Avail Use% Mounted on\n/dev/sda2  468G  350G  95G  79% /"))
            r = pipeline.Pipeline(ctx["llm"], hooks, False, True).run([], "how much space is left on my computer?")
            check(asked, f"no command was asked for (route {r.route})")
            check("95" in r.talk, f"said {r.talk!r}")
            check(not pipeline.lint(r.talk)[1], f"not plain: {r.talk!r}")
            return repr(r.talk[:70])

        @step("AI team: code goes in the box, the reply stays plain")
        def _():
            from . import control, pipeline
            r = pipeline.Pipeline(ctx["llm"], pipeline.Hooks(), False, True).run(
                [], "write me a python line that prints hello")
            check("print" in r.code, f"code {r.code!r}")
            check("print(" not in control.speech(r.talk), f"said {r.talk!r}")
            return repr(r.talk[:60])

        @step("AI: Stop interrupts at once")
        def _():
            t0 = time.time()
            stop_at = t0 + 0.5
            hist = [{"role": "user", "content": "word " * 1500}, {"role": "assistant", "content": "ok"}]
            "".join(ctx["llm"].chat(hist, "Write a very long story.", None, lambda: time.time() > stop_at))
            check(time.time() - t0 < 3, f"took {time.time() - t0:.1f}s to stop")
            out = "".join(ctx["llm"].chat([], "Say bye.", None, lambda: False))
            check(out.strip(), "no answer after a stop")

        @step("AI: looks at a picture")
        def _():
            import base64
            import io
            from PIL import Image, ImageDraw
            img = Image.new("RGB", (640, 360), "white")
            ImageDraw.Draw(img).rectangle((200, 100, 440, 260), fill="red")
            buf = io.BytesIO()
            img.save(buf, "PNG")
            uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
            out = "".join(ctx["llm"].chat([], "What colour is the box? One word.", uri, lambda: False))
            check("red" in out.lower(), f"said {out!r}")
            return repr(out[:40])

    if not quick:
        _languages(ctx)

    @step("window: opens, Send hint, settings + model buttons", desktop=True)
    def _():
        os.environ["AID_SMOKE"] = "1"  # don't load the model inside the window
        from .ui import App
        app = App()
        r = app.root
        r.update()
        app.on_send()  # empty box: says what to do, never silent
        r.update()
        check("Type your question" in app.status.cget("text"), f"status {app.status.cget('text')!r}")
        app.open_settings()
        r.update()
        import customtkinter as ctk
        radios = []

        def walk(w):
            for c in w.winfo_children():
                if isinstance(c, ctk.CTkRadioButton):
                    radios.append(c)
                walk(c)
        walk(app.settings_win)
        check(len(radios) == 5, f"{len(radios)} model choices")
        for b in app.buttons:  # text fits inside every button
            if b.winfo_exists() and getattr(b, "_text_label", None):
                check(b.winfo_reqheight() <= b._apply_widget_scaling(b._desired_height) + 1,
                      f"'{b.cget('text')}' text taller than its button")
        app.chat_rec.add("user", "hi", "hi")
        app.chat_rec.add("note", "I looked at your screen", "", ctx.get("shot_path"))
        app.chat_rec.add("assistant", "hello", "hello")
        app.chat_rec.messages[-1]["links"] = [[1, "bbc.com", "https://www.bbc.com"]]
        app.render_chat()  # chat with a screenshot note, keys note and a source link
        check(app.stop_btn.cget("text") == "Interrupt" and app.quit_btn.cget("text") == "Stop", "buttons")
        r.update()
        app.new_chat()
        app.on_stop()
        r.update()
        r.destroy()

    fails = [n for n, ok, opt in results if not ok and not opt]
    say(f"\n{len(results) - len(fails)}/{len(results)} passed" + (f"; FAILED: {', '.join(fails)}" if fails else ""))
    LOG.close()
    return 1 if fails else 0


# ---------------------------------------------------------------- languages
import re  # noqa: E402

SCRIPT = {"zh": r"[\u4e00-\u9fff]", "ja": r"[\u3040-\u30ff\u4e00-\u9fff]", "ar": r"[\u0600-\u06ff]",
          "ru": r"[\u0400-\u04ff]", "uk": r"[\u0400-\u04ff]", "hi": r"[\u0900-\u097f]", "ta": r"[\u0b80-\u0bff]"}
WORDS = {"es": {"es", "un", "una", "el", "la", "de", "que", "y", "en", "hola", "estás", "como", "cómo", "hoy", "biblioteca"},
         "de": {"ist", "ein", "eine", "der", "die", "das", "und", "mit", "hallo", "wie", "geht", "dir", "heute"},
}
SAY = {"es": "Hola, ¿cómo estás hoy?", "de": "Hallo, wie geht es dir heute?", "ru": "Привет, как у тебя дела сегодня?",
       "zh": "你好，你今天怎么样？", "ar": "مرحبا، كيف حالك اليوم؟", "ja": "こんにちは、今日はお元気ですか？",
       "hi": "नमस्ते, आज आप कैसे हैं?", "ta": "வணக்கம், இன்று நீங்கள் எப்படி இருக்கிறீர்கள்?",
       "sw": "Habari, unaendeleaje leo?", "uk": "Привіт, як у тебе справи сьогодні?"}
ASK = {"es": "¿Qué es un teclado? Responde en una frase.", "de": "Was ist eine Tastatur? Antworte in einem Satz.",
       "ru": "Что такое клавиатура? Ответь одним предложением.", "zh": "键盘是什么？用一句话回答。",
       "ar": "ما هي لوحة المفاتيح؟ أجب بجملة واحدة.", "ja": "キーボードとは何ですか？一文で答えてください。",
       "hi": "कीबोर्ड क्या है? एक वाक्य में उत्तर दें।"}


def in_lang(code: str, text: str) -> bool:
    if code in SCRIPT:
        letters = re.findall(r"\w", text)
        return bool(letters) and len(re.findall(SCRIPT[code], text)) >= len(letters) * 0.4
    words = re.findall(r"\w+", text.lower())
    from .translate import _english
    if code not in WORDS:
        return bool(words) and not _english(text)
    return bool(set(words) & WORDS[code]) and not _english(text)


def _answer(ctx, text: str, uri=None) -> str:
    """Same route as the app: languages the AI is weak in go through the translator both ways."""
    from . import i18n
    L, llm, tr = i18n.cur(), ctx["llm"], ctx["tr"]
    pivot = not i18n.native()
    asked = tr(text, L.nllb, "eng_Latn") if pivot else text
    out = "".join(llm.chat([], asked, uri, lambda: False))
    from . import control
    out = control.visible(out).strip()
    return tr.keep_foreign(out, "eng_Latn", L.nllb) if pivot else out


def _picture(text: str) -> str:
    import base64
    import io
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (900, 300), "white")
    try:
        font = ImageFont.load_default(size=56)
    except TypeError:
        font = ImageFont.load_default()
    ImageDraw.Draw(img).text((40, 110), text, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _languages(ctx) -> None:
    from . import i18n
    from .translate import Translator
    from .tts import TTS
    ctx["tr"] = Translator(ctx["hw"].threads, lambda *a: None)
    tts = TTS(lambda *a: None)

    @step("translator: English <-> Hindi, Tamil, Swahili, Ukrainian")
    def _():
        tr, got = ctx["tr"], []
        for code in ("hi", "ta", "sw", "uk"):
            L = i18n.LANGS[code]
            there = tr("Where is the start button on my computer?", "eng_Latn", L.nllb)
            back = tr(there, L.nllb, "eng_Latn")
            check(in_lang(code, there), f"{code}: {there!r}")
            check(re.search(r"start|button|computer", back, re.I), f"{code} back to English: {back!r}")
            got.append(f"{code}:{there[:20]}")
        return " ".join(got)

    @step("buttons translated (Hindi)")
    def _():
        i18n.set_lang("hi")
        i18n.translate_ui(ctx["tr"])
        send = i18n.t("Send")
        i18n.set_lang("en")
        check(in_lang("hi", send), f"Send -> {send!r}")
        return send

    for code in SAY:
        @step(f"voice + hearing: {i18n.LANGS[code].english}")
        def _(code=code):
            import numpy as np
            from .stt import STT
            eng = tts._engine(code)
            if code == "ja":  # by design: the computer's own Japanese voice (offline voices can't read kanji)
                check(eng.name == "basic", f"Japanese should use the computer's voice, got {eng.name}")
                return "computer's own voice"
            check(eng.name != "basic", f"no natural voice for {code}")
            samples, rate = eng.synth(SAY[code], code)
            x = np.asarray(samples, np.float32)
            x16 = np.interp(np.arange(0, len(x), rate / 16000), np.arange(len(x)), x).astype(np.float32)
            stt = STT(ctx["hw"], lambda *a: None)
            stt.lang, stt.text = i18n.LANGS[code].whisper, ""
            heard = stt._transcribe(x16)
            check(in_lang(code, heard), f"heard {heard!r}")
            return f"{eng.name}: {heard!r}"

    for code in ASK:
        @step(f"AI answers in {i18n.LANGS[code].english}" + ("" if i18n.native(code) else " (via translator)"))
        def _(code=code):
            i18n.set_lang(code)
            try:
                out = _answer(ctx, ASK[code])
            finally:
                i18n.set_lang("en")
            check(in_lang(code, out), f"answered {out!r}")
            return repr(out[:50])

    pic = _picture("WELCOME TO THE LIBRARY")

    @step("screen: English text -> Spanish")
    def _():
        i18n.set_lang("es")
        try:
            out = _answer(ctx, "Traduce al español el texto de esta imagen.", pic)
        finally:
            i18n.set_lang("en")
        check(re.search(r"bienvenid|biblioteca", out, re.I), f"said {out!r}")
        return repr(out[:60])

    @step("screen: English text -> Hindi (via translator)")
    def _():
        i18n.set_lang("hi")
        try:
            out = _answer(ctx, "इस तस्वीर में लिखे शब्दों का हिंदी में अनुवाद करें।", pic)
        finally:
            i18n.set_lang("en")
        check(in_lang("hi", out) and re.search("पुस्तकालय|लाइब्रेरी|स्वागत", out), f"said {out!r}")
        return repr(out[:60])

    @step("switch language mid-chat: typed message's language is recognised")
    def _():
        i18n.set_lang("en")
        for text, want in (("hola, ¿cómo estás? ¿qué es un teclado?", "es"), ("键盘是什么", "zh"),
                           ("Привіт, як справи", "uk"), ("Bonjour, comment ça va? je suis perdu", "fr")):
            check(i18n.guess(text) == want, f"{text!r} -> {i18n.guess(text)}")

    @step("speak Spanish while set to English: hear it, answer + voice in Spanish")
    def _():
        import numpy as np
        from .stt import STT
        i18n.set_lang("en")
        samples, rate = tts._engine("es").synth("Hola, ¿me puedes decir qué es un navegador de internet?", "es")
        x = np.asarray(samples, np.float32)
        x16 = np.interp(np.arange(0, len(x), rate / 16000), np.arange(len(x)), x).astype(np.float32)
        stt = STT(ctx["hw"], lambda *a: None)
        stt.lang, stt.text, stt.detected = "en", "", None
        heard = stt._transcribe(x16)
        spoken = i18n.from_whisper(stt.detected)
        check(spoken == "es" and in_lang("es", heard), f"detected {stt.detected}, heard {heard!r}")
        out = "".join(ctx["llm"].chat([], heard, None, lambda: False, None, spoken))
        check(in_lang("es", out), f"answered {out!r}")
        check(tts._engine(spoken).name != "os", "Spanish voice")
        return repr(out[:50])

    @step("search words come from the chat (weather follow-up finds the town)")
    def _():
        from . import search
        hist = [{"role": "user", "content": "I live in Bozeman, Montana."},
                {"role": "assistant", "content": "Nice! How can I help?"}]
        words, place = ctx["llm"].search_words(hist, "what's the weather tomorrow?")
        check("bozeman" in (words + " " + (place or "")).lower(), f"got {words!r} / {place!r}")
        src = search.weather("", place)
        check("Bozeman" in src.title, f"weather for {src.title}")
        return f"{words!r} / {place!r}"

    @step("web answer cites its sources [n]")
    def _():
        from . import search
        src = [search.Source("Weather in London", "https://www.bbc.com/weather/london", "Rain expected tomorrow in London, 12C.")]
        ctx_text = search.as_context("rain tomorrow London", src)
        out = "".join(ctx["llm"].chat([], "Will it rain tomorrow in London?", None, lambda: False, ctx_text))
        check("[1]" in out, f"said {out!r}")
        return repr(out[:60])

    @step("ask in English, answer in Japanese")
    def _():
        out = _answer(ctx, "Translate 'good morning' into Japanese. Reply with only the Japanese.")
        check(re.search(SCRIPT["ja"], out), f"said {out!r}")
        return repr(out[:40])

    @step("ask in Hindi for a Japanese translation (translator keeps it)")
    def _():
        i18n.set_lang("hi")
        try:
            out = _answer(ctx, "'सुप्रभात' का जापानी में अनुवाद करें।")
        finally:
            i18n.set_lang("en")
        check(re.search(r"[\u3040-\u30ff]|おはよう", out), f"said {out!r}")
        return repr(out[:40])
