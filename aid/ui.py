"""Small always-on-top window. Modern flat dark look, big buttons up front, everything else in Settings."""
import math
import platform
import re
import subprocess
import threading
import time
import tkinter as tk
import tkinter.font as tkfont

import customtkinter as ctk

from . import control, hardware, install
from .paths import asset
from .llm import LLM
from .models import TIERS, auto_tier, fit
from .settings import Settings
from .stt import STT
from .tts import TTS

SILENCE_SEND = 5.0  # seconds of quiet that ends a Talk turn
SIZES = {"Small": 15, "Normal": 18, "Large": 22, "Extra large": 27}  # body text, before screen scaling
ALPHA = 0.95          # slight see-through

BG, CARD, FIELD = "#16171b", "#202228", "#2a2d35"
TEXT, MUTED = "#e8e9ed", "#8b8f9a"
AI_BUBBLE, USER_BUBBLE = "#b3343a", "#050506"  # AI red on the left, you black on the right
GREEN, GREEN_HI = "#22a559", "#1c8a4a"
RED, RED_HI = "#d64545", "#b33838"
BLUE, BLUE_HI = "#3b7ddd", "#3168ba"
GREY, GREY_HI = "#30333b", "#3a3e48"
WELCOME = ("Hi! I'm AId.\nType a question below, or press Talk and say it.\n"
           "Press \"Show my screen\" and I can see what you see.")
BUSY = "busy"  # progress value: animated bar, no percentage


def clamp(v, lo, hi):
    return max(lo, min(hi, int(v)))


def work_area(root) -> tuple[int, int, int, int]:
    """(x, y, w, h) of the screen minus taskbar/dock/panels."""
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    system = platform.system()
    try:
        if system == "Windows":
            import ctypes
            from ctypes import wintypes

            r = wintypes.RECT()
            ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)  # SPI_GETWORKAREA
            return r.left, r.top, r.right - r.left, r.bottom - r.top
        if system == "Linux":
            out = subprocess.run(["xprop", "-root", "_NET_WORKAREA"], capture_output=True, text=True,
                                 timeout=2).stdout
            x, y, w, h = map(int, re.findall(r"\d+", out.split("=")[1])[:4])
            if h < sh:
                return x, y, w, h
            # panel doesn't reserve space (seen on Mint/Cinnamon): assume one at the bottom
            sc = max(1.0, sh / 1080)
            return x, y, w, h - int(56 * sc)
    except Exception:
        pass
    if system == "Darwin":
        return 0, 25, sw, sh - 25 - 80  # menu bar + dock
    return 0, 0, sw, sh - 48


class App:
    def __init__(self):
        ctk.set_appearance_mode("dark")
        self.root = ctk.CTk(fg_color=BG, className="AId")  # Tk makes WM_CLASS "Aid" -> matches StartupWMClass in the Linux .desktop
        self.root.title("AId")
        self._set_icon()
        self.root.attributes("-topmost", True)
        try:
            self.root.attributes("-alpha", ALPHA)
        except Exception:
            pass
        self.cfg = Settings()
        self.scale = self._screen_scale()
        self.hw = hardware.detect()
        self.llm = None
        self.stt = STT(self.hw, self.set_status)
        self.tts = TTS(self.bg_progress)  # voice download is background work
        self.history: list[dict] = []
        self.last_reply = ""
        self.lock = threading.Lock()  # held while loading or answering
        self.cancel = False
        self.recording = False
        self.load_failed = False
        self.settings_win = None
        self.bubbles: list = []
        self.ai_label = None
        self.prewarm_job = None
        self.bg = None      # (text, fraction) of background downloads, shown when idle
        self.load_gen = 0   # bumps on every reload; stale background swaps are dropped

        self.f_body = ctk.CTkFont(family="Helvetica")
        self.f_big = ctk.CTkFont(family="Helvetica", weight="bold")
        self.f_small = ctk.CTkFont(family="Helvetica")
        self._build()
        self.apply_text_size()
        self.dock()
        self.root.bind("<Configure>", self._on_resize)
        self._listen_for_second_launch()
        self.reload_model()

    # ---------- layout ----------
    def btn(self, parent, text, cmd, color=GREY, hover=GREY_HI, font=None, **kw):
        b = ctk.CTkButton(parent, text=text, command=cmd, fg_color=color, hover_color=hover,
                          text_color=TEXT, font=font or self.f_big, corner_radius=12, **kw)
        self.buttons = [x for x in getattr(self, "buttons", []) if x.winfo_exists()] + [b]
        self._center_text(b)
        return b

    @staticmethod
    def _center_text(b):
        """Tk centres ascent+descent, so text without descenders sits ~0.12em high.
        Nudge the label down so capital letters are optically centred (top pad 2x = shift 1x in the grid)."""
        lab = getattr(b, "_text_label", None)
        if lab is None:
            return
        f = b.cget("font")
        m = f.metrics()
        em = abs(tkfont.Font.cget(f, "size"))  # real pixels (CTkFont.cget returns its unscaled size)
        cap = 0.71 * em                         # cap height of typical sans fonts (Helvetica/Arial/Segoe)
        lab.grid_configure(pady=(max(0, round(m["descent"] - m["ascent"] + cap)), 0))

    def _build(self):
        r = self.root
        pad = 12

        # status line + loading bar
        self.top = top = ctk.CTkFrame(r, fg_color="transparent")
        top.pack(fill="x", padx=pad, pady=(pad, 0))
        self.settings_btn = self.btn(top, "Settings", self.open_settings, font=self.f_small)
        self.settings_btn.pack(side="right")
        self.flip_btn = self.btn(top, "\u25c0", self.flip, font=self.f_small, width=44)
        self.flip_btn.pack(side="right", padx=(0, 8))
        self.new_btn = self.btn(top, "New chat", self.new_chat, font=self.f_small)
        self.new_btn.pack(side="left")
        self.status = ctk.CTkLabel(r, text="Starting...", font=self.f_small, text_color=MUTED,
                                   anchor="w", justify="left")
        self.status.pack(fill="x", padx=pad + 2, pady=(6, 0))
        self.status.bind("<Button-1>", lambda _e: self.load_failed and self.reload_model())
        self.status.bind("<Configure>", lambda e: self.root.after_idle(self._wrap_status))
        self.bar = ctk.CTkProgressBar(r, height=6, corner_radius=3, fg_color=FIELD, progress_color=BLUE)
        self.bar_shown = False

        # bottom-up so the chat takes whatever space is left
        bottom = ctk.CTkFrame(r, fg_color="transparent")
        bottom.pack(side="bottom", fill="x", padx=pad, pady=(0, pad))

        row2 = ctk.CTkFrame(bottom, fg_color="transparent")
        row2.pack(side="bottom", fill="x", pady=(8, 0))
        row2.grid_columnconfigure((0, 1), weight=1, uniform="b")
        self.type_btn = self.btn(row2, "Type it for me", self.on_type)
        self.type_btn.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.stop_btn = self.btn(row2, "Stop", self.on_stop)
        self.stop_btn.grid(row=0, column=1, sticky="ew", padx=(4, 0))

        self.talk_btn = self.btn(bottom, "Talk", self.on_talk, GREEN, GREEN_HI)
        self.talk_btn.pack(side="bottom", fill="x", pady=(8, 0))

        self.screen_btn = self.btn(bottom, "Show my screen", self.on_screen, BLUE, BLUE_HI)
        self.screen_btn.pack(side="bottom", fill="x", pady=(8, 0))

        # multi-line input that wraps; Enter sends, Shift+Enter = new line
        row = ctk.CTkFrame(bottom, fg_color=FIELD, corner_radius=12)
        row.pack(side="bottom", fill="x")
        self.btn(row, "Send", self.on_send, BLUE, BLUE_HI, width=90).pack(side="right", fill="y", padx=6, pady=6)
        self.entry = ctk.CTkTextbox(row, font=self.f_body, wrap="word", fg_color=FIELD, text_color=TEXT,
                                    border_width=0, corner_radius=12)
        self.entry.pack(side="left", fill="both", expand=True, padx=(4, 0), pady=4)
        self.entry.bind("<Return>", self._enter)
        self.entry.bind("<KP_Enter>", self._enter)

        self.entry.bind("<KeyRelease>", lambda _e: self.schedule_prewarm())
        # grow with the text (typed, spoken or pasted) and when re-wrapped by a width change
        self.entry_lines = 0
        self.entry._textbox.bind("<<Modified>>", self._entry_changed)
        self.entry._textbox.bind("<Configure>", lambda _e: self.root.after_idle(self._grow_entry), add="+")

        # "screen added" chip above the input, shown while a screenshot is waiting to be sent
        self.chip = ctk.CTkFrame(bottom, fg_color=FIELD, corner_radius=12)
        self.chip_img = ctk.CTkLabel(self.chip, text="")
        self.chip_img.pack(side="left", padx=8, pady=6)
        self.chip_text = ctk.CTkLabel(self.chip, text="Screen added. Now ask about it.", font=self.f_small,
                                      text_color=TEXT, anchor="w", justify="left")
        self.chip_text.pack(side="left", fill="x", expand=True)
        self.btn(self.chip, "Remove", self.clear_attachment, font=self.f_small).pack(side="right", padx=8)
        self.attached = None  # (path, data_uri, PIL image)

        self.chat = ctk.CTkScrollableFrame(r, fg_color=CARD, corner_radius=14)
        self.chat.pack(fill="both", expand=True, padx=pad, pady=10)
        self.chat._parent_canvas.bind("<Configure>", lambda _e: self._rewrap(), add="+")
        self.welcome()
        self.entry.focus_set()

    # ---------- chat bubbles ----------
    def welcome(self):
        lab = ctk.CTkLabel(self.chat, text=WELCOME, font=self.f_body, text_color=MUTED, justify="center")
        lab.pack(pady=16, fill="x")
        self.bubbles.append(lab)  # so it re-wraps with the window

    def thumb(self, img, width: int):
        h = max(1, int(img.height * width / img.width))
        return ctk.CTkImage(light_image=img, dark_image=img, size=(width, h))

    def bubble(self, text: str, mine: bool, image=None):
        row = ctk.CTkFrame(self.chat, fg_color="transparent")
        row.pack(fill="x", pady=5, padx=4)
        extra = {"image": self.thumb(image, 220), "compound": "top"} if image is not None else {}
        lab = ctk.CTkLabel(row, text=text, font=self.f_body, text_color=TEXT, justify="left", anchor="w",
                           fg_color=USER_BUBBLE if mine else AI_BUBBLE, corner_radius=14, padx=12, pady=8, **extra)
        lab.pack(side="right" if mine else "left")
        self.bubbles.append(lab)
        self._rewrap(lab)
        self.scroll_down()
        return lab

    def _rewrap(self, only=None):
        # set on the inner tk label: real screen pixels, no ctk scaling guesswork
        w = max(100, int(self.chat._parent_canvas.winfo_width() * 0.8 - 40 * self.scale))
        for lab in [only] if only else self.bubbles:
            lab._label.configure(wraplength=w)

    def _wrap_status(self):
        self.status._label.configure(wraplength=max(80, self.top.winfo_width() - 10))

    def scroll_down(self):
        def go():
            canvas = self.chat._parent_canvas
            canvas.update_idletasks()
            canvas.configure(scrollregion=canvas.bbox("all"))
            canvas.yview_moveto(1.0)
        self.root.after(30, go)

    def stream_to_ai(self, text: str):
        if self.ai_label:
            self.ai_label.configure(text=text)
            self.scroll_down()

    def _enter(self, e):
        if e.state & 0x1:  # Shift held: let the newline through
            return None
        self.on_send()
        return "break"

    def _entry_changed(self, _e=None):
        self.entry._textbox.edit_modified(False)  # re-arm: <<Modified>> only fires on the first change
        self.root.after_idle(self._grow_entry)

    def _grow_entry(self):
        """Input box height follows its wrapped lines: 3 at least, up to ~40% of the window, then it scrolls."""
        t = self.entry._textbox
        try:
            n = t.count("1.0", "end-1c", "displaylines")
            n = (n[0] if isinstance(n, tuple) else n or 0) + 1
        except tk.TclError:
            return
        line = self.f_body.metrics("linespace")
        most = max(3, int(self.root.winfo_height() * 0.4 / line))
        n = max(3, min(n, most))
        if n == self.entry_lines:
            return
        self.entry_lines = n
        pad = 2 * 12 + 4  # CTkTextbox inner padding (= corner radius) top + bottom, plus a little air
        self.entry.configure(height=n * line / self.scale + pad)  # ctk applies its scaling to height
        t.see("insert")

    def apply_text_size(self):
        s = SIZES.get(self.cfg["text_size"], SIZES["Normal"])
        self.f_body.configure(size=s)
        self.f_big.configure(size=s + 4)
        self.f_small.configure(size=max(15, s - 4))
        self.entry_lines = 0  # force a re-measure with the new font
        self.root.after_idle(self._grow_entry)
        self.talk_btn.configure(height=int(s * 2.4))
        for b in (self.type_btn, self.stop_btn, self.screen_btn):
            b.configure(height=int(s * 1.9))
        for b in getattr(self, "buttons", []):
            if b.winfo_exists():
                self._center_text(b)
        self.root.after_idle(self._rewrap)

    def _set_icon(self):
        try:
            if platform.system() == "Windows":
                self.root.iconbitmap(str(asset("icon.ico")))  # also stops CTk swapping in its own icon
            else:
                img = tk.PhotoImage(file=str(asset("icon.png")))
                self._icon = img.subsample(max(1, img.width() // 256))  # ~256px, keep a ref
                self.root.iconphoto(True, self._icon)
        except Exception:
            pass

    def _screen_scale(self) -> float:
        """Windows/macOS: customtkinter follows the OS. Linux: it doesn't, so scale up hi-res screens."""
        if platform.system() != "Linux":
            return 1.0
        dpi = self.root.winfo_fpixels("1i") / 96
        by_size = self.root.winfo_screenheight() / 1080
        s = max(1.0, round(max(dpi, by_size) * 4) / 4)  # steps of .25
        ctk.set_widget_scaling(s)
        ctk.set_window_scaling(s)
        return s

    # ---------- docking to a screen edge ----------
    def dock(self):
        """Full height, docked to the left or right edge. Width: remembered, or ~28% of the screen."""
        x, y, w, h = work_area(self.root)
        sc = self.scale
        width = self.cfg["width"] or clamp(w * 0.28, 440 * sc, 720 * sc)
        width = min(width, w)
        frame = int((40 if platform.system() != "Darwin" else 28) * sc)  # title bar
        left = x if self.cfg["side"] == "left" else x + w - width
        self.docking = True
        self.dock_gen = getattr(self, "dock_gen", 0) + 1  # a newer dock (fast double click) wins
        gen = self.dock_gen
        tk.Tk.minsize(self.root, int(360 * sc), int(480 * sc))
        tk.Tk.geometry(self.root, f"{width}x{h - frame}+{left}+{y}")  # exact pixels (skip ctk scaling)
        self.flip_btn.configure(text="\u25b6" if self.cfg["side"] == "left" else "\u25c0")
        self.root.after(300, lambda: self._fit_frame(gen, left, y, width, h, frame, retried=False))

    def _unsnap(self):
        """Clear snapped/tiled/maximized state, which makes the window manager ignore moves."""
        try:
            if platform.system() == "Linux":
                # Tk can't see a WM tile (zoomed reads 0), but toggling zoomed clears it
                self.root.attributes("-zoomed", True)
                self.root.update_idletasks()
                self.root.attributes("-zoomed", False)
            elif self.root.state() == "zoomed":  # Windows / macOS maximized
                self.root.state("normal")
        except Exception:
            pass

    def _fit_frame(self, gen, left, y, width, h, frame, retried):
        """After the WM has acted: if it ignored the move (window was snapped), unsnap and try once more.
        Then measure the real title bar and fit exactly into the work area."""
        if gen != self.dock_gen:
            return
        r = self.root
        gw, _gh, gx, _gy = map(int, re.match(r"(\d+)x(\d+)\+?(-?\d+)\+?(-?\d+)", tk.Tk.geometry(r)).groups())
        moved = abs(gx - left) <= 16 and abs(gw - width) <= 16
        if not moved and not retried:
            self._unsnap()
            r.after(200, lambda: (tk.Tk.geometry(r, f"{width}x{h - frame}+{left}+{y}"),
                                  r.after(300, lambda: self._fit_frame(gen, left, y, width, h, frame, True))))
            return
        title = max(0, r.winfo_rooty() - y)  # frame placed at y; client starts below the title bar
        if title:
            tk.Tk.geometry(r, f"{width}x{h - title}+{left}+{y}")
        r.after(300, lambda: gen == self.dock_gen and setattr(self, "docking", False))

    def flip(self):
        self.cfg.set("side", "left" if self.cfg["side"] == "right" else "right")
        self.dock()

    def _on_resize(self, e):
        if e.widget is not self.root or self.docking:
            return
        if abs(e.width - (self.cfg["width"] or 0)) > 4:  # user dragged the edge: remember it
            if getattr(self, "save_job", None):
                self.root.after_cancel(self.save_job)
            self.save_job = self.root.after(600, lambda: self.cfg.set("width", self.root.winfo_width()))

    # ---------- helpers ----------
    def ui(self, fn):
        self.root.after(0, fn)

    def set_status(self, text: str, progress=None):
        """progress: None = no bar, 0..1 = percent bar, BUSY = animated bar."""
        self.ui(lambda: self._show_status(text, progress))

    def _show_status(self, text, progress):
        self.status.configure(text=text)
        if progress is None:
            if self.bar_shown:
                self.bar.stop()
                self.bar.pack_forget()
                self.bar_shown = False
            return
        if not self.bar_shown:
            self.bar.pack(fill="x", padx=12, pady=(6, 0), after=self.status)
            self.bar_shown = True
        if progress == BUSY:
            if self.bar.cget("mode") != "indeterminate":
                self.bar.configure(mode="indeterminate")
                self.bar.start()
        else:
            if self.bar.cget("mode") != "determinate":
                self.bar.stop()
                self.bar.configure(mode="determinate")
            self.bar.set(progress)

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
        choice = self.cfg["model"]
        self.load_gen += 1
        gen = self.load_gen

        def work():
            with self.lock:
                self.cancel = False
                if self.llm:
                    self.llm.unload()
                    self.llm = None
                try:
                    llm = LLM(self.hw, choice, self.set_status)
                    llm.load()
                    self.llm = llm
                    pass  # status shown once the lock is released (below)
                    llm.prewarm(self.history, "")  # system prompt + chat so far, ready before typing
                    self.stt.warm()
                except Exception as e:
                    self.load_failed = True
                    self.set_status(f"Couldn't start ({e}). Check internet and disk space, then click here.")
                    return
            self.idle_status()
            self.run_bg(lambda: self._prefetch(gen))
        self.set_status("Getting ready...", BUSY)
        self.run_bg(work)

    def schedule_prewarm(self):
        """While the user types, let the AI read along (debounced)."""
        if self.prewarm_job:
            self.root.after_cancel(self.prewarm_job)
        self.prewarm_job = self.root.after(300, self._prewarm)

    def _prewarm(self, text=None):
        self.prewarm_job = None
        text = self.entry.get("1.0", "end").strip() if text is None else text
        llm = self.llm
        if llm and text and not self.lock.locked():
            hist = list(self.history)
            self.run_bg(lambda: llm.prewarm(hist, text))

    def warm_voice(self):
        self.tts.warm(self.idle_status)

    # ---------- background downloads: so nobody waits later ----------
    def _prefetch(self, gen: int):
        """One at a time: voice, the best model for this computer, then the 2 smallest.
        When the best model lands, switch to it (when idle), keeping the conversation."""
        from .download import fetch
        from .models import TIERS, downloaded

        if self.cfg["speak"]:
            self.tts._engine()  # voice files
        target = self.llm.target() if self.llm else None
        wanted = [m for m in dict.fromkeys([target, *TIERS[:2]]) if m]
        for m in wanted:
            if gen != self.load_gen:
                return
            if downloaded(m):
                continue
            try:
                fetch(m.repo, m.file, m.name, self.bg_progress)
                fetch(m.repo, m.mmproj, m.name + " (eyes)", self.bg_progress)
            except Exception:
                continue  # no disk / offline: try again next launch
            if m == target and self.llm and self.llm.model != target:
                self._swap(gen)
        self.bg = None
        self.idle_status()

    def _swap(self, gen: int):
        while self.recording or self.lock.locked():  # never interrupt them
            time.sleep(1)
        with self.lock:
            if gen != self.load_gen:
                return
            self.set_status("Switching to a smarter model... (one moment)", BUSY)
            old = self.llm
            self.llm = None
            old.unload()
            try:
                llm = LLM(self.hw, self.cfg["model"], self.set_status)
                llm.load()
                self.llm = llm
                llm.prewarm(self.history, "")
            except Exception as e:
                self.set_status(f"Couldn't switch models ({e})")
                return
        self.idle_status()

    def bg_progress(self, text: str, frac=None):
        self.bg = (text, frac if isinstance(frac, float) else None)
        self.idle_status()

    def idle_status(self):
        """Ready line (+ background download progress), only when nothing else is going on."""
        if self.llm and not self.lock.locked() and not self.recording:
            self.set_status(self.ready_text(), self.bg[1] if self.bg else None)

    def ready_text(self) -> str:
        if not self.llm:
            return "Getting ready..."
        base = f"Ready ({self.llm.model.label}). Ask me anything."
        return base + (f"\nIn the background: {self.bg[0]}" if self.bg else "")

    # ---------- actions ----------
    def _take_input(self) -> str:
        text = self.entry.get("1.0", "end").strip()
        self.entry.delete("1.0", "end")
        return text

    def on_send(self):
        text = self._take_input()
        if text:
            self.ask(text)
        elif self.attached:  # screen added, no question: ask the obvious one
            self.ask("What is on my screen? Tell me simply what to do next.")

    def on_screen(self):
        """One click: hide, grab the screen, come back with it attached to the next question."""
        self.root.withdraw()  # so we are not in the shot
        if self.settings_win and self.settings_win.winfo_exists():
            self.settings_win.withdraw()
        self.root.after(400, self._grab)

    def _grab(self):
        try:
            from .screen import capture

            self.attached = capture()
        except Exception as e:
            self.attached = None
            self.set_status(f"Couldn't take the screenshot: {e}")
        finally:
            self.bring_to_front()
            if self.settings_win and self.settings_win.winfo_exists():
                self.settings_win.deiconify()
        if self.attached:
            self.chip_img.configure(image=self.thumb(self.attached[2], int(90)))
            self.chip.pack(side="bottom", fill="x", pady=(0, 8), after=self.entry.master)  # just above the input
            self.set_status("Screen added. Type or say your question, then Send.")
            self.entry.focus_set()

    def clear_attachment(self):
        self.attached = None
        self.chip.pack_forget()

    def on_stop(self):
        self.cancel = True
        self.tts.stop()

    def ask(self, text: str):
        if not self.llm or not self.lock.acquire(blocking=False):
            self.set_status("One moment, I'm still busy... (your question is kept below)")
            self.entry.delete("1.0", "end")  # don't lose what they typed or said
            self.entry.insert("1.0", text)
            return
        self.cancel = False
        self.tts.stop()
        uri = self.attached[1] if self.attached else None
        self.bubble(text, mine=True, image=self.attached[2] if self.attached else None)
        self.clear_attachment()
        self.ai_label = self.bubble("...", mine=False)
        self.run_bg(lambda: self._answer(text, uri))

    def _answer(self, text: str, uri):
        try:
            self.set_status("Looking at your screen..." if uri else "Thinking...", BUSY)
            speak = self.cfg["speak"]
            if speak:
                self.tts.begin(text)  # voice starts on the first finished sentence
            reply, spoken = "", 0
            for tok in self.llm.chat(self.history, text, uri, lambda: self.cancel):
                if not reply:
                    self.set_status("Answering...", BUSY)
                reply += tok
                shown = control.visible(reply)  # action tags are hidden, not read aloud
                if speak and len(shown) > spoken:
                    self.tts.feed(shown[spoken:])
                    spoken = len(shown)
                self.ui(lambda r=shown: self.stream_to_ai(r or "..."))
            if speak:
                self.tts.stop() if self.cancel else self.tts.end()
            asked = " ".join([m["content"] for m in self.history[-2:] if m["role"] == "user"] + [text])
            actions = [] if self.cancel else control.parse(reply, asked)
            if actions:
                self.ui(lambda: self.confirm_card(actions))
            if not reply:
                self.ui(lambda: self.stream_to_ai("(stopped)"))
            else:
                said = text + ("\n(I shared a screenshot of my screen.)" if uri else "")
                self.history += [{"role": "user", "content": said}, {"role": "assistant", "content": reply}]
                self.last_reply = control.visible(reply)
            pass
        except Exception as e:
            self.set_status(f"Something went wrong: {e}")
        finally:
            self.lock.release()
            self.idle_status()

    def on_talk(self):
        if not self.recording:
            self.tts.stop()
            self.entry.delete("1.0", "end")
            try:
                self.stt.start(on_text=lambda t: self.ui(lambda: self._heard(t)))
            except Exception as e:
                self.set_status(f"Microphone problem: {e}")
                return
            self.recording = True
            self.talk_btn.configure(text="Done talking", fg_color=RED, hover_color=RED_HI)
            self.set_status("Listening... I'll send when you stop talking.")
            self.root.after(200, self._watch_silence)
        else:
            self.recording = False
            self.talk_btn.configure(text="Talk", fg_color=GREEN, hover_color=GREEN_HI)
            self.set_status("Understanding you...", BUSY)
            self.run_bg(self._transcribe)

    def _watch_silence(self):
        """After they stop talking: gentle countdown, then send on its own."""
        if not self.recording:
            return
        quiet = self.stt.silent_for()
        if quiet >= SILENCE_SEND:
            self.on_talk()
            return
        if quiet >= 1.0:
            left = math.ceil(SILENCE_SEND - quiet)
            self.talk_btn.configure(text=f"Done talking ({left})")
            self.set_status(f"Sending in {left}... keep talking to add more", (quiet - 1) / (SILENCE_SEND - 1))
        elif self.talk_btn.cget("text") != "Done talking":
            self.talk_btn.configure(text="Done talking")
            self.set_status("Listening... I'll send when you stop talking.")
        self.root.after(200, self._watch_silence)

    def _heard(self, text: str):
        """Words arrive while still talking: show them and let the AI read along."""
        if self.recording:
            self.entry.delete("1.0", "end")
            self.entry.insert("1.0", text)
            self._prewarm(text)

    def _transcribe(self):
        try:
            text = self.stt.stop_and_transcribe()
        except Exception as e:
            self.set_status(f"Speech problem: {e}")
            return
        if text:
            self.ui(lambda: (self.entry.delete("1.0", "end"), self.ask(text)))
        else:
            self.set_status("I didn't hear anything. Try again a bit louder.")

    def on_type(self):
        if not self.last_reply:
            self.set_status("Nothing to type yet. Ask me something first.")
            return
        self._countdown(4)

    def _countdown(self, n: int):
        if n > 0:
            self.set_status(f"Click where I should type... {n}", (4 - n) / 4)
            self.root.after(1000, lambda: self._countdown(n - 1))
        else:
            self.set_status("Typing...", BUSY)
            self.run_bg(self._type)

    def _type(self):
        try:
            control.type_text(self.last_reply)
            self.set_status("Typed.")
        except Exception as e:
            self.set_status(f"Typing problem: {e}")

    # ---------- keyboard actions (always need a clear yes) ----------
    def confirm_card(self, actions):
        row = ctk.CTkFrame(self.chat, fg_color="transparent")
        row.pack(fill="x", pady=5, padx=4)
        card = ctk.CTkFrame(row, fg_color=FIELD, corner_radius=14, border_width=2, border_color=AI_BUBBLE)
        card.pack(side="left", fill="x", expand=True, padx=(0, 40))
        steps = "\n".join(f"\u2022 {a.describe()}" for a in actions)
        msg = ctk.CTkLabel(card, text=f"I can do this on your computer:\n{steps}\n\n"
                                      "I'll step aside and press it in the window you used last.",
                           font=self.f_body, text_color=TEXT, justify="left", anchor="w")
        msg.pack(fill="x", padx=12, pady=(10, 6))
        self.bubbles.append(msg)
        self._rewrap(msg)
        btns = ctk.CTkFrame(card, fg_color="transparent")
        btns.pack(fill="x", padx=12, pady=(0, 10))
        btns.grid_columnconfigure((0, 1), weight=1, uniform="c")

        def answer(yes: bool):
            btns.destroy()
            if not yes:
                msg.configure(text=f"Okay, I won't do it.\n{steps}")
                return
            msg.configure(text=f"Doing it...\n{steps}")
            self.run_bg(lambda: self._do_actions(actions, msg, steps))
        self.btn(btns, "Yes, do it", lambda: answer(True), GREEN, GREEN_HI).grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.btn(btns, "No", lambda: answer(False)).grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self.scroll_down()

    def _do_actions(self, actions, msg, steps):
        try:
            self.ui(self.root.withdraw)  # give focus back to the window they were using
            time.sleep(0.7)
            for a in actions:
                control.run(a)
                time.sleep(0.3)
            result = f"Done \u2713\n{steps}"
        except Exception as e:
            result = f"I couldn't do that ({e}).\n{steps}"
        finally:
            time.sleep(0.3)
            self.ui(self.bring_to_front)
        self.ui(lambda: msg.configure(text=result))

    def new_chat(self):
        self.on_stop()
        self.history.clear()
        self.last_reply = ""
        for w in self.chat.winfo_children():
            w.destroy()
        self.bubbles, self.ai_label = [], None
        self.clear_attachment()
        self.welcome()

    # ---------- settings ----------
    def open_settings(self):
        if self.settings_win and self.settings_win.winfo_exists():
            self.settings_win.lift()
            return
        win = self.settings_win = ctk.CTkToplevel(self.root, fg_color=BG)
        win.title("AId settings")
        win.attributes("-topmost", True)
        try:
            win.attributes("-alpha", ALPHA)
        except Exception:
            pass
        win.transient(self.root)
        win.minsize(400, 0)
        win.after(50, win.lift)

        speak = ctk.BooleanVar(value=self.cfg["speak"])

        def set_speak():
            self.cfg.set("speak", speak.get())
            if speak.get():
                self.warm_voice()
        ctk.CTkSwitch(win, text="Read answers out loud", variable=speak, font=self.f_body, text_color=TEXT,
                      progress_color=GREEN, command=set_speak).pack(padx=16, pady=(16, 6), anchor="w")

        ctk.CTkLabel(win, text="Text size", font=self.f_big, text_color=TEXT).pack(padx=16, pady=(12, 2), anchor="w")
        names = list(SIZES)

        def set_size(name):
            self.cfg.set("text_size", name)
            self.apply_text_size()
        size = ctk.CTkSegmentedButton(win, values=names, font=self.f_body, command=set_size,
                                      selected_color=BLUE, selected_hover_color=BLUE_HI)
        size.set(self.cfg["text_size"] if self.cfg["text_size"] in SIZES else "Normal")
        size.pack(fill="x", padx=16, pady=(0, 6))

        # ----- advanced, folded away -----
        adv = ctk.CTkFrame(win, fg_color=CARD, corner_radius=12)
        adv_btn = ctk.CTkButton(win, text="Advanced  ▸", font=self.f_small, fg_color="transparent",
                                hover_color=GREY, text_color=MUTED, anchor="w", width=10)
        adv_btn.pack(padx=16, pady=6, anchor="w")

        def toggle():
            if adv.winfo_ismapped():
                adv.pack_forget()
                adv_btn.configure(text="Advanced  ▸")
            else:
                adv.pack(fill="x", padx=16, pady=(0, 8), before=close)
                adv_btn.configure(text="Advanced  ▾")
        adv_btn.configure(command=toggle)

        ctk.CTkLabel(adv, text="AI model", font=self.f_small, text_color=MUTED).pack(padx=12, pady=(12, 0), anchor="w")
        auto = auto_tier(self.hw)
        labels = {"auto": f"Automatic ({auto.label})"}
        for m in TIERS:
            note = "" if fit(self.hw, m) is not None else ", may be too big"
            labels[m.key] = f"{m.label}: {m.need_gb:.0f} GB{note}"

        def set_model(label):
            key = next(k for k, v in labels.items() if v == label)
            if key != self.cfg["model"]:
                self.cfg.set("model", key)
                self.reload_model()
                info.configure(text=self._info_text())
        menu = ctk.CTkOptionMenu(adv, values=list(labels.values()), command=set_model, font=self.f_small,
                                 dropdown_font=self.f_small, fg_color=FIELD, button_color=GREY,
                                 button_hover_color=GREY_HI, text_color=TEXT, dynamic_resizing=False)
        menu.set(labels.get(self.cfg["model"], labels["auto"]))
        menu.pack(fill="x", padx=12, pady=(2, 6))

        info = ctk.CTkLabel(adv, text=self._info_text(), font=self.f_small, text_color=MUTED,
                            justify="left", anchor="w")
        info.pack(fill="x", padx=12, pady=(2, 12))
        adv.bind("<Configure>", lambda e: info._label.configure(wraplength=max(100, e.width - int(30 * self.scale))))

        close = self.btn(win, "Close", win.destroy, BLUE, BLUE_HI, height=44)
        close.pack(fill="x", padx=16, pady=(8, 16))

    def _info_text(self) -> str:
        cur = self.llm.model.name if self.llm and self.llm.model else "loading..."
        where = ("GPU" if self.llm.ngl else "CPU") if self.llm else ""
        return (f"This computer: {self.hw.describe()}\n"
                f"Kept free for other apps: {self.hw.headroom_gb:.0f} GB\n"
                f"Now using: {cur} {where}".rstrip())


def run():
    App().root.mainloop()
