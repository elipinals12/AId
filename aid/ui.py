"""Small always-on-top window. Big buttons up front, everything else in Settings."""
import threading
import time
import tkinter as tk
import tkinter.font as tkfont

from . import control, hardware, install
from .llm import LLM
from .models import BY_KEY, TIERS, auto_tier, fit
from .settings import Settings
from .stt import STT
from .tts import TTS

SIZES = [12, 15, 18]  # body text pt for Normal / Large / Extra large
GREEN, RED, BLUE, GREY = "#c8f0c8", "#ffb3b3", "#cfe8ff", "#555"
WELCOME = "Hi! I'm AId.\nType a question below, or press Talk and say it.\n"


def clamp(v, lo, hi):
    return max(lo, min(hi, int(v)))


class App:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("AId")
        self.root.attributes("-topmost", True)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w, h = clamp(sw * 0.25, 340, 520), clamp(sh * 0.62, 440, 820)
        self.root.geometry(f"{w}x{h}+{max(0, sw - w - 20)}+{max(0, sh - h - 70)}")
        self.root.minsize(300, 380)

        self.cfg = Settings()
        self.hw = hardware.detect()
        self.llm = None
        self.stt = STT(self.hw, self.set_status)
        self.tts = TTS(self.set_status)
        self.history: list[dict] = []
        self.last_reply = ""
        self.lock = threading.Lock()  # held while loading or answering
        self.cancel = False
        self.recording = False
        self.load_failed = False
        self.settings_win = None

        self.f_body = tkfont.Font(family="Helvetica")
        self.f_big = tkfont.Font(family="Helvetica", weight="bold")
        self.f_small = tkfont.Font(family="Helvetica")
        self.apply_text_size()
        self._build()
        self._listen_for_second_launch()
        self.reload_model()

    # ---------- layout ----------
    def _build(self):
        r = self.root
        top = tk.Frame(r)
        top.pack(fill="x", padx=8, pady=(6, 0))
        self.status = tk.Label(top, text="Starting...", font=self.f_small, anchor="w", fg=GREY,
                               justify="left", wraplength=1)
        self.status.pack(side="left", fill="x", expand=True)
        self.status.bind("<Button-1>", lambda _e: self.load_failed and self.reload_model())
        tk.Button(top, text="Settings", font=self.f_small, command=self.open_settings).pack(side="right")
        top.bind("<Configure>", lambda e: self.status.config(wraplength=max(100, e.width - 110)))

        # bottom-up so the chat log takes whatever space is left
        bottom = tk.Frame(r)
        bottom.pack(side="bottom", fill="x", padx=8, pady=(0, 8))

        self.screen_btn = tk.Button(bottom, text="Show my screen", font=self.f_big, bg=BLUE, command=self.on_screen)

        row2 = tk.Frame(bottom)
        row2.pack(side="bottom", fill="x", pady=(6, 0))
        tk.Button(row2, text="Type it for me", font=self.f_big, command=self.on_type).pack(
            side="left", expand=True, fill="x", padx=(0, 3), ipady=4)
        tk.Button(row2, text="Stop", font=self.f_big, command=self.on_stop).pack(
            side="left", expand=True, fill="x", padx=(3, 0), ipady=4)

        self.talk_btn = tk.Button(bottom, text="Talk", font=self.f_big, bg=GREEN, command=self.on_talk)
        self.talk_btn.pack(side="bottom", fill="x", pady=(6, 0), ipady=10)

        row = tk.Frame(bottom)
        row.pack(side="bottom", fill="x")
        tk.Button(row, text="Send", font=self.f_big, command=self.on_send).pack(side="right", padx=(6, 0))
        self.entry = tk.Entry(row, font=self.f_body, width=1)
        self.entry.pack(side="left", fill="x", expand=True, ipady=6)
        self.entry.bind("<Return>", lambda _e: self.on_send())

        self.log = tk.Text(r, wrap="word", font=self.f_body, state="disabled", height=6, padx=6, pady=6)
        self.log.pack(fill="both", expand=True, padx=8, pady=6)
        self.append(WELCOME)
        self.show_screen_button()
        self.entry.focus_set()

    def show_screen_button(self):
        if self.cfg["screen_mode"]:
            self.screen_btn.pack(side="bottom", fill="x", pady=(6, 0), ipady=4)
        else:
            self.screen_btn.pack_forget()

    def apply_text_size(self):
        s = SIZES[self.cfg["text_size"]]
        self.f_body.configure(size=s)
        self.f_big.configure(size=s + 1)
        self.f_small.configure(size=max(10, s - 3))

    # ---------- helpers ----------
    def ui(self, fn):
        self.root.after(0, fn)

    def set_status(self, text: str):
        self.ui(lambda: self.status.config(text=text))

    def append(self, text: str):
        self.log.config(state="normal")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.config(state="disabled")

    def run_bg(self, fn):
        threading.Thread(target=fn, daemon=True).start()

    def bring_to_front(self):
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.focus_force()

    def _listen_for_second_launch(self):
        sock = install._lock
        if not sock:
            return

        def loop():
            while True:
                try:
                    conn, _ = sock.accept()
                    conn.close()
                    self.ui(self.bring_to_front)
                except OSError:
                    return
        self.run_bg(loop)

    # ---------- model ----------
    def reload_model(self):
        self.cancel = True
        self.load_failed = False
        vision, choice = self.cfg["screen_mode"], self.cfg["model"]

        def work():
            with self.lock:
                self.cancel = False
                if self.llm:
                    self.llm.unload()
                    self.llm = None
                try:
                    llm = LLM(self.hw, vision, choice, self.set_status)
                    llm.load()
                    self.llm = llm
                    self.set_status(self.ready_text())
                    if self.cfg["speak"]:
                        self.warm_voice()
                except Exception as e:
                    self.load_failed = True
                    self.set_status(f"Couldn't start ({e}). Check internet and disk space, then click here.")
        self.set_status("Getting ready...")
        self.run_bg(work)

    def warm_voice(self):
        self.tts.warm(lambda: self.lock.locked() or self.set_status(self.ready_text()))

    def ready_text(self) -> str:
        return "Ready. Ask me anything." if self.llm else "Getting ready..."

    # ---------- actions ----------
    def on_send(self):
        text = self.entry.get().strip()
        if text:
            self.entry.delete(0, "end")
            self.ask(text, with_screen=False)

    def on_screen(self):
        text = self.entry.get().strip() or "What is on my screen? Tell me simply what to do next."
        self.entry.delete(0, "end")
        self.ask(text, with_screen=True)

    def on_stop(self):
        self.cancel = True
        self.tts.stop()

    def ask(self, text: str, with_screen: bool):
        if not self.llm or not self.lock.acquire(blocking=False):
            self.set_status("One moment, I'm still busy... (your question is kept below)")
            self.entry.delete(0, "end")  # don't lose what they typed or said
            self.entry.insert(0, text)
            return
        self.cancel = False
        self.tts.stop()
        self.append(f"\nYou: {text}\n\nAId: ")
        self.run_bg(lambda: self._answer(text, with_screen))

    def _answer(self, text: str, with_screen: bool):
        try:
            uri = None
            if with_screen:
                from .screen import capture_data_uri

                self.ui(self.root.withdraw)  # hide ourselves so we are not in the shot
                time.sleep(0.6)
                try:
                    uri = capture_data_uri()
                finally:
                    self.ui(self.bring_to_front)
            self.set_status("Thinking...")
            reply = ""
            for tok in self.llm.chat(self.history, text, uri, lambda: self.cancel):
                reply += tok
                self.ui(lambda t=tok: self.append(t))
            self.ui(lambda: self.append("\n"))
            if reply:
                self.history += [{"role": "user", "content": text}, {"role": "assistant", "content": reply}]
                self.last_reply = reply
                if self.cfg["speak"] and not self.cancel:
                    self.tts.speak(reply)
            self.set_status(self.ready_text())
        except Exception as e:
            self.set_status(f"Something went wrong: {e}")
        finally:
            self.lock.release()

    def on_talk(self):
        if not self.recording:
            self.tts.stop()
            try:
                self.stt.start()
            except Exception as e:
                self.set_status(f"Microphone problem: {e}")
                return
            self.recording = True
            self.talk_btn.config(text="Done talking", bg=RED)
            self.set_status("Listening... press Done talking when finished.")
        else:
            self.recording = False
            self.talk_btn.config(text="Talk", bg=GREEN)
            self.set_status("Understanding you...")
            self.run_bg(self._transcribe)

    def _transcribe(self):
        try:
            text = self.stt.stop_and_transcribe()
        except Exception as e:
            self.set_status(f"Speech problem: {e}")
            return
        if text:
            self.ui(lambda: self.ask(text, with_screen=self.cfg["screen_mode"]))
        else:
            self.set_status("I didn't hear anything. Try again a bit louder.")

    def on_type(self):
        if not self.last_reply:
            self.set_status("Nothing to type yet. Ask me something first.")
            return
        self._countdown(4)

    def _countdown(self, n: int):
        if n > 0:
            self.set_status(f"Click where I should type... {n}")
            self.root.after(1000, lambda: self._countdown(n - 1))
        else:
            self.set_status("Typing...")
            self.run_bg(self._type)

    def _type(self):
        try:
            control.type_text(self.last_reply)
            self.set_status("Typed.")
        except Exception as e:
            self.set_status(f"Typing problem: {e}")

    def new_chat(self):
        self.on_stop()
        self.history.clear()
        self.last_reply = ""
        self.log.config(state="normal")
        self.log.delete("1.0", "end")
        self.log.config(state="disabled")
        self.append(WELCOME)

    # ---------- settings ----------
    def open_settings(self):
        if self.settings_win and self.settings_win.winfo_exists():
            self.settings_win.lift()
            return
        win = self.settings_win = tk.Toplevel(self.root)
        win.title("AId settings")
        win.attributes("-topmost", True)
        win.transient(self.root)
        pad = {"padx": 12, "pady": 4, "anchor": "w"}

        speak = tk.BooleanVar(value=self.cfg["speak"])
        tk.Checkbutton(win, text="Read answers out loud", variable=speak, font=self.f_body,
                       command=lambda: (self.cfg.set("speak", speak.get()), speak.get() and self.warm_voice())).pack(**pad)

        tk.Label(win, text="Text size", font=self.f_big).pack(padx=12, pady=(10, 0), anchor="w")
        size = tk.IntVar(value=self.cfg["text_size"])

        def set_size():
            self.cfg.set("text_size", size.get())
            self.apply_text_size()
        for i, name in enumerate(["Normal", "Large", "Extra large"]):
            tk.Radiobutton(win, text=name, variable=size, value=i, font=self.f_body, command=set_size).pack(**pad)

        tk.Button(win, text="Start a new conversation", font=self.f_body,
                  command=lambda: (self.new_chat(), win.destroy())).pack(fill="x", padx=12, pady=(10, 4))

        # ----- advanced, folded away -----
        adv = tk.Frame(win)
        adv_btn = tk.Button(win, text="Advanced  \u25b8", font=self.f_small, relief="flat", fg=GREY)
        adv_btn.pack(padx=12, pady=(10, 0), anchor="w")

        def toggle():
            if adv.winfo_ismapped():
                adv.pack_forget()
                adv_btn.config(text="Advanced  \u25b8")
            else:
                adv.pack(fill="x", padx=12, pady=(0, 8), before=close)
                adv_btn.config(text="Advanced  \u25be")
        adv_btn.config(command=toggle)

        screen = tk.BooleanVar(value=self.cfg["screen_mode"])

        def set_screen():
            self.cfg.set("screen_mode", screen.get())
            self.show_screen_button()
            self.reload_model()
        tk.Checkbutton(adv, text="Screen helper (beta): AId can look at your screen", variable=screen,
                       font=self.f_small, command=set_screen).pack(anchor="w")

        tk.Label(adv, text="AI model", font=self.f_small).pack(anchor="w", pady=(8, 0))
        vision = self.cfg["screen_mode"]
        auto = auto_tier(self.hw, vision)
        labels = {"auto": f"Automatic (recommended: {auto.label})"}
        for t in TIERS:
            m = t.model(vision)
            note = "" if fit(self.hw, m) is not None else ", may be too big"
            labels[t.key] = f"{t.label}: {m.name}, {m.need_gb:.0f} GB{note}"
        choice = tk.StringVar(value=labels.get(self.cfg["model"], labels["auto"]))

        def set_model(label):
            key = next(k for k, v in labels.items() if v == label)
            if key != self.cfg["model"]:
                self.cfg.set("model", key)
                self.reload_model()
                info.config(text=self._info_text())
        menu = tk.OptionMenu(adv, choice, *labels.values(), command=set_model)
        menu.config(font=self.f_small)
        menu["menu"].config(font=self.f_small)
        menu.pack(fill="x")

        info = tk.Label(adv, text=self._info_text(), font=self.f_small, fg=GREY, justify="left", anchor="w")
        info.pack(fill="x", pady=(6, 0))

        close = tk.Button(win, text="Close", font=self.f_big, command=win.destroy)
        close.pack(fill="x", padx=12, pady=(6, 12))

    def _info_text(self) -> str:
        cur = self.llm.model.name if self.llm and self.llm.model else "loading..."
        where = ("GPU" if self.llm.ngl else "CPU") if self.llm else ""
        return (f"This computer: {self.hw.describe()}\n"
                f"Kept free for other apps: {self.hw.headroom_gb:.0f} GB\n"
                f"Now using: {cur} {where}".rstrip())


def run():
    App().root.mainloop()
