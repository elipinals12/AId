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
    print(msg, flush=True)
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

        @step("AI: read instructions + save cache")
        def _():
            llm = ctx["llm"]
            t0 = time.time()
            llm.prewarm([], "")
            ctx["first"] = time.time() - t0
            llm.save_cache()
            check(llm._cache_path().exists(), "cache file")

        @step("AI: cached start is fast")
        def _():
            from .llm import LLM
            ctx["llm"].unload()
            llm = ctx["llm"] = LLM(ctx["hw"], "small", lambda *a: None)
            llm.load()
            t0 = time.time()
            llm.prewarm([], "")
            took = time.time() - t0
            check(len(getattr(llm, "_cached", None) or []) > 300, "saved instructions were not reused")
            check(took < max(8.0, ctx.get("first", 99) / 2), f"cached {took:.1f}s vs first {ctx.get('first', 0):.1f}s")
            return f"{took:.1f}s (first time {ctx.get('first', 0):.1f}s)"

        @step("AI: answers")
        def _():
            out = "".join(ctx["llm"].chat([], "Say hello in three words.", None, lambda: False))
            check(out.strip(), "empty answer")
            return repr(out[:60])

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
        app.render_chat()  # chat with a screenshot note and a keys note
        r.update()
        app.new_chat()
        app.on_stop()
        r.update()
        r.destroy()

    fails = [n for n, ok, opt in results if not ok and not opt]
    say(f"\n{len(results) - len(fails)}/{len(results)} passed" + (f"; FAILED: {', '.join(fails)}" if fails else ""))
    LOG.close()
    return 1 if fails else 0
