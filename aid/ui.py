"""Small always-on-top window. Modern flat dark look, big buttons up front, everything else in Settings."""
import math
import os
import platform
import re
import subprocess
import threading
import time
import tkinter as tk

import customtkinter as ctk

from . import chats, control, hardware, i18n, install, llm, pipeline, search, tts, update
from .i18n import t
from .paths import asset
from .llm import LLM
from .models import TIERS, auto_tier, fit
from .settings import Settings
from .stt import STT
from .translate import Translator
from .tts import TTS

SENTENCE_END = re.compile(r"[.!?:;](?=\s)|\n")  # where a streamed English answer can be translated
SILENCE_SEND = 5.0  # seconds of quiet that ends a Talk turn
SIZES = {"Small": 13, "Normal": 15, "Large": 19, "Extra large": 24}  # body text, before screen scaling
ALPHA = 0.95          # slight see-through

# soft dark palette: ink purples, dusk blues, a little wine red
BG, CARD, FIELD = "#15141c", "#1e1c28", "#29263a"
TEXT, MUTED = "#ece9f4", "#9d98ae"
AI_BUBBLE, USER_BUBBLE = "#4e2a40", "#262a4d"  # AI wine on the left, you indigo on the right
GREEN, GREEN_HI = "#2f7a5c", "#38906c"      # only "Yes, do it" (the AI calls it the green button)
PURPLE, PURPLE_HI = "#5e4890", "#6d56a4"    # Talk, switches
RED, RED_HI = "#8e3a4f", "#a3455c"
BLUE, BLUE_HI = "#34508c", "#3e5ea2"
GREY, GREY_HI = "#2d2a3d", "#3a3650"
CODE_BG = "#100f16"  # code boxes
MONO = {"Windows": "Consolas", "Darwin": "Menlo"}.get(platform.system(), "DejaVu Sans Mono")
FAINT = "#77718c"   # the small "under the hood" line
LINK = "#8fb4ff"     # clickable source links
BORDER = "#4b4664"  # thin edge on every button
RADIUS = 8  # slightly rounded
WELCOME = ("Hi! I'm AId.\nType a question below, or press Talk and say it.\n"
           "Press \"Show my screen\" and I can see what you see.")
BUSY = "busy"  # progress value: animated bar, no percentage


def _font_box(b):
    """(ascent, descent, pixel size) of the button label's real font. CustomTkinter scales fonts for the
    screen, so the CTkFont object itself has the wrong size on high-DPI screens."""
    lab = b._text_label
    f = lab.cget("font")
    tkc = lab.tk.call
    a, d = int(tkc("font", "metrics", f, "-ascent")), int(tkc("font", "metrics", f, "-descent"))
    size = int(tkc("font", "actual", f, "-size"))
    return a, d, (-size if size < 0 else size * lab.winfo_fpixels("1p"))


def _optical_center(b):
    """Tk centres the ascent+descent box, and the room below the baseline (for g, p, y) makes text sit high.
    Pad the label so mixed-case text looks centred, and make the button tall enough that it never spills out."""
    if getattr(b, "_text_label", None) is None:
        return
    try:
        a, d, px = _font_box(b)
        shift = round(d + 0.71 * px - a)  # 0.71 em: cap height of common sans fonts
        top, bottom = max(0, shift), max(0, -shift)
        b._text_label.grid_configure(pady=(top, bottom))
        k = b._apply_widget_scaling(1.0)
        need = (a + d + top + bottom + 8) / k + 2 * max(b._border_width + 1, b._border_spacing)
        if b._desired_height < need:
            b.configure(height=math.ceil(need))
    except Exception:
        pass


def _patch_buttons():
    for cls in (ctk.CTkButton, ctk.CTkOptionMenu):
        for name in ("_create_grid", "_update_font"):  # every layout or font change re-centres
            orig = getattr(cls, name)

            def patched(self, *a, _orig=orig, **k):
                _orig(self, *a, **k)
                _optical_center(self)
            setattr(cls, name, patched)
    th = ctk.ThemeManager.theme
    th["CTkButton"]["corner_radius"] = RADIUS
    th["CTkSegmentedButton"].update(corner_radius=RADIUS, fg_color=[FIELD] * 2, unselected_color=[FIELD] * 2,
                                    unselected_hover_color=[GREY_HI] * 2, selected_color=[BLUE] * 2,
                                    selected_hover_color=[BLUE_HI] * 2)
    th["CTkSwitch"].update(progress_color=[PURPLE] * 2)
    th["CTkSlider"].update(button_color=[PURPLE] * 2, button_hover_color=[PURPLE_HI] * 2, progress_color=[PURPLE] * 2)


_patch_buttons()


def countdown(words: str, quiet: float):
    """Seconds left before a spoken question sends itself; None = no countdown.
    Only once real words have been understood: silence or noise never counts down or sends."""
    if not re.search(r"\w", words or "") or quiet < 1.0:
        return None
    return max(0, math.ceil(SILENCE_SEND - quiet))


def clamp(v, lo, hi):
    return int(max(lo, min(hi, v)))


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
        if not self.cfg["language"]:
            self.cfg.set("language", i18n.system_lang())
        i18n.set_lang(self.cfg["language"])
        llm.web = self.cfg["web"]
        tts.SPEED = self.cfg["voice_speed"]
        self.scale = self._screen_scale()
        self.hw = hardware.detect()
        self.llm = None
        self.tts = TTS(self.bg_progress)  # voice download is background work
        self.stt = STT(self.hw, self.set_status, deaf=self.tts.speaking)  # never hears its own voice
        self.tr = Translator(self.hw.threads, self.bg_progress)  # only used for languages the AI is weak in
        self.pack_lock = threading.Lock()
        self.chat_rec = chats.Chat()  # saved on disk after the first answer
        if os.environ.get("AID_RESUME"):  # restarted by an update: same chat as before
            try:
                self.chat_rec = chats.load(os.environ.pop("AID_RESUME"))
            except Exception:
                pass
        self.last_active = time.monotonic()
        self.heard_at = 0.0             # when the last spoken words showed up in the box
        self.queued, self.queue_job = None, None
        self.spoken_lang = None  # language of words left in the box by Done talking
        self.dots_base, self.dots_n, self.dots_job = None, 0, None  # "Loading..." dots while busy  # question sent while busy: goes out once ready
        self.chat_list = None          # the "Chats" panel, when open
        self.acting = False            # pressing keys / typing right now (mic stays shut)
        self.pending_yes = None        # consent card waiting for a spoken/typed "yes" or "no"
        self.lock = threading.Lock()  # held while loading or answering
        self.cancel = False
        self.recording = False
        self.load_failed = False
        self.settings_win = None
        self.bubbles: list = []
        self.ai_label = None
        self.ai_extra: list = []  # (is_code, row, label): code boxes and text after them, under the AI's bubble
        self.prewarm_job = None
        self.bg = None      # (text, fraction) of background downloads, shown when idle
        self.load_gen = 0   # bumps on every reload; stale background swaps are dropped

        self.f_body = ctk.CTkFont(family="Helvetica")
        self.f_big = ctk.CTkFont(family="Helvetica", weight="bold")
        self.f_small = ctk.CTkFont(family="Helvetica")
        self.f_link = ctk.CTkFont(family="Helvetica", underline=True)
        self.f_code = ctk.CTkFont(family=MONO)
        self.f_tiny = ctk.CTkFont(family="Helvetica")
        self._build()
        self.apply_text_size()
        self.render_chat()
        self.dock()
        self.root.bind("<Configure>", self._on_resize)
        self._listen_for_second_launch()
        self.root.bind_all("<Key>", self._touch, add="+")
        self.root.bind_all("<Button>", self._touch, add="+")
        if update.enabled():
            self.run_bg(self._updates)
        if os.environ.get("AID_SMOKE"):  # CI start-up test: window up, then quit
            self.root.after(4000, self.root.destroy)
        else:
            self.reload_model()

    @property
    def history(self) -> list[dict]:
        return self.chat_rec.history

    # ---------- layout ----------
    def btn(self, parent, text, cmd, color=GREY, hover=GREY_HI, font=None, **kw):
        b = ctk.CTkButton(parent, text=text, command=cmd, fg_color=color, hover_color=hover,
                          text_color=TEXT, font=font or self.f_big, corner_radius=RADIUS,
                          border_width=1, border_color=BORDER, **kw)
        self.buttons = [x for x in getattr(self, "buttons", []) if x.winfo_exists()] + [b]
        return b

    def _build(self):
        r = self.root
        pad = 12

        # status line + loading bar
        self.top = top = ctk.CTkFrame(r, fg_color="transparent")
        top.pack(fill="x", padx=pad, pady=(pad, 0))
        # grid, not pack: the buttons share the width evenly
        top.grid_columnconfigure((0, 1, 3), weight=1)
        top.grid_columnconfigure(2, weight=0)
        self.new_btn = self.btn(top, t("New chat"), self.new_chat, font=self.f_small)
        self.new_btn.grid(row=0, column=0, sticky="nsew")
        self.chats_btn = self.btn(top, t("Chats"), self.toggle_chats, font=self.f_small)
        self.chats_btn.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        self.flip_btn = self.btn(top, "\u25c0", self.flip, font=self.f_small, width=44)
        self.flip_btn.grid(row=0, column=2, sticky="ns", padx=8)
        self.settings_btn = self.btn(top, t("Settings"), self.open_settings, font=self.f_small)
        self.settings_btn.grid(row=0, column=3, sticky="nsew")
        self.status = ctk.CTkLabel(r, text=t("Starting..."), font=self.f_small, text_color=MUTED,
                                   anchor="w", justify="left")
        self.status.pack(fill="x", padx=pad + 2, pady=(6, 0))
        self.status.bind("<Button-1>", lambda _e: self.load_failed and self.reload_model())
        self.status.bind("<Configure>", lambda e: self.root.after_idle(self._wrap_status))
        # for the curious: where the question is on the assembly line (Router › Googler › Talker › Checker)
        self.trace = ctk.CTkLabel(r, text="", font=self.f_tiny, text_color=FAINT, anchor="w", justify="left")
        self.bar = ctk.CTkProgressBar(r, height=6, corner_radius=3, fg_color=FIELD, progress_color=BLUE)
        self.bar_shown = False

        # bottom-up so the chat takes whatever space is left
        bottom = ctk.CTkFrame(r, fg_color="transparent")
        bottom.pack(side="bottom", fill="x", padx=pad, pady=(0, pad))

        row2 = ctk.CTkFrame(bottom, fg_color="transparent")
        row2.pack(side="bottom", fill="x", pady=(8, 0))
        self.stop_btn = self.btn(row2, t("Interrupt"), self.on_interrupt)  # stop the answer + voice, listen again
        self.quit_btn = self.btn(row2, t("Stop"), self.quit, RED, RED_HI, width=90)  # shuts AId down
        self.quit_btn.pack(side="right", fill="y", padx=(8, 0))
        self.stop_btn.pack(side="left", fill="x", expand=True)

        self.talk_btn = self.btn(bottom, t("Talk"), self.on_talk, PURPLE, PURPLE_HI)
        self.talk_btn.pack(side="bottom", fill="x", pady=(8, 0))

        self.screen_btn = self.btn(bottom, t("Show my screen"), self.on_screen, BLUE, BLUE_HI)
        self.screen_btn.pack(side="bottom", fill="x", pady=(8, 0))

        # multi-line input that wraps; Enter sends, Shift+Enter = new line
        row = ctk.CTkFrame(bottom, fg_color=FIELD, corner_radius=RADIUS)
        row.pack(side="bottom", fill="x")
        self.btn(row, t("Send"), self.on_send, BLUE, BLUE_HI, width=90).pack(side="right", fill="y", padx=6, pady=6)
        self.entry = ctk.CTkTextbox(row, font=self.f_body, wrap="word", fg_color=FIELD, text_color=TEXT,
                                    border_width=0, corner_radius=RADIUS)
        self.entry.pack(side="left", fill="both", expand=True, padx=(4, 0), pady=4)
        self.entry.bind("<Return>", self._enter)
        self.entry.bind("<KP_Enter>", self._enter)

        self.entry.bind("<KeyRelease>", lambda _e: self.schedule_prewarm())
        self.entry.bind("<Control-a>", self._select_all_input)
        self.entry.bind("<Control-A>", self._select_all_input)
        self.root.bind_all("<Control-a>", self._copy_chat, add="+")
        self.root.bind_all("<Control-A>", self._copy_chat, add="+")
        if platform.system() == "Darwin":
            self.entry.bind("<Command-a>", self._select_all_input)
            self.root.bind_all("<Command-a>", self._copy_chat, add="+")
        self.entry.bind("<KeyPress>", self._typing, add="+")
        # grow with the text (typed, spoken or pasted) and when re-wrapped by a width change
        self.entry_lines = 0
        self.entry._textbox.bind("<<Modified>>", self._entry_changed)
        self.entry._textbox.bind("<Configure>", lambda _e: self.root.after_idle(self._grow_entry), add="+")

        # "screen added" chip above the input, shown while a screenshot is waiting to be sent
        self.chip = ctk.CTkFrame(bottom, fg_color=FIELD, corner_radius=RADIUS)
        self.chip_img = ctk.CTkLabel(self.chip, text="")
        self.chip_img.pack(side="left", padx=8, pady=6)
        self.chip_text = ctk.CTkLabel(self.chip, text=t("Screen added. Now ask about it."), font=self.f_small,
                                      text_color=TEXT, anchor="w", justify="left")
        self.chip_text.pack(side="left", fill="x", expand=True)
        self.btn(self.chip, t("Remove"), self.clear_attachment, font=self.f_small).pack(side="right", padx=8)
        self.attached = None  # (path, data_uri, PIL image)

        self.chat = ctk.CTkScrollableFrame(r, fg_color=CARD, corner_radius=14)
        self.chat.pack(fill="both", expand=True, padx=pad, pady=10)
        self.chat._parent_canvas.bind("<Configure>", lambda _e: self._rewrap(), add="+")
        self.entry.focus_set()

    # ---------- chat bubbles ----------
    def welcome(self):
        lab = ctk.CTkLabel(self.chat, text=t(WELCOME), font=self.f_body, text_color=MUTED, justify="center")
        lab.pack(pady=(16, 8), fill="x")
        self.bubbles.append(lab)  # so it re-wraps with the window
        # language right on the first screen, each in its own words
        self.lang_picker(self.chat).pack(pady=(0, 16))

    def lang_picker(self, parent):
        """Quick buttons (English, Español, Français, + the current one) and "More languages"."""
        box = ctk.CTkFrame(parent, fg_color="transparent")
        codes = list(dict.fromkeys(i18n.MAIN + [i18n.lang()]))
        names = {i18n.name(c): c for c in codes}
        pick = ctk.CTkSegmentedButton(box, values=list(names), font=self.f_body,
                                      selected_color=BLUE, selected_hover_color=BLUE_HI,
                                      command=lambda n: self.set_language(names[n]))
        pick.set(i18n.name())
        pick.pack()
        ctk.CTkButton(box, text=t("More languages") + " \u25b8", font=self.f_body, fg_color="transparent",
                      hover_color=GREY, text_color=MUTED, width=10,
                      command=self.open_languages).pack(pady=(4, 0))
        return box

    def render_chat(self):
        """Show self.chat_rec from the start (welcome if empty)."""
        for w in self.chat.winfo_children():
            w.destroy()
        self.bubbles, self.ai_label, self.ai_extra = [], None, []
        if not self.chat_rec.messages:
            self.welcome()
        for m in self.chat_rec.messages:
            if m["role"] == "note":
                self.note(m["text"], m.get("image"))
            elif m["role"] == "user":
                self.bubble(m["text"], True, m.get("image"))
            else:
                self.ai_label, self.ai_extra = self.bubble("", False, m.get("image")), []
                self.stream_to_ai(m["text"])
                self.ai_label = None
            if m["role"] != "note":
                if m.get("links"):
                    self.links_row(m["links"])

    def thumb(self, img, width: int):
        h = max(1, int(img.height * width / img.width))
        return ctk.CTkImage(light_image=img, dark_image=img, size=(width, h))

    def _shot_thumb(self, shot, width: int = 160):
        """Small picture of a screenshot file, or None if it's gone."""
        try:
            from PIL import Image

            with Image.open(shot) as im:
                small = im.convert("RGB")
            small.thumbnail((width * 2, width * 2))
            return self.thumb(small, width)
        except Exception:  # file moved or deleted
            return None

    def note(self, text: str, shot=None, before=None):
        """Small grey line in the chat: the screenshot the AI looked at, the keys it pressed. Click a picture to enlarge."""
        row = ctk.CTkFrame(self.chat, fg_color="transparent")
        row.pack(fill="x", pady=2, padx=4, **({"before": before} if before is not None and before.winfo_exists() else {}))
        img = self._shot_thumb(shot) if shot else None
        extra = {"image": img, "compound": "top"} if img else {}
        lab = ctk.CTkLabel(row, text=text, font=self.f_small, text_color=MUTED, justify="left", anchor="w",
                           fg_color=FIELD, corner_radius=10, padx=10, pady=6, **extra)
        lab.pack(side="left", padx=(8, 0))
        if img:
            lab.bind("<Button-1>", lambda _e, p=shot: self.enlarge(p))
            lab._label.configure(cursor="hand2")
        self.bubbles.append(lab)
        self._rewrap(lab)
        self.scroll_down()
        return lab

    def links_row(self, links, before=None):
        """Sources under an answer: [1] site.com, click to open it in the browser."""
        import webbrowser

        row = ctk.CTkFrame(self.chat, fg_color="transparent")
        row.pack(fill="x", pady=(0, 4), padx=(16, 4), **({"before": before} if before is not None else {}))
        ctk.CTkLabel(row, text=t("Sources:"), font=self.f_small, text_color=MUTED).pack(side="left", padx=(0, 6))
        for n, site, url in links[:6]:
            lab = ctk.CTkLabel(row, text=f"[{n}] {site}", font=self.f_link, text_color=LINK, cursor="hand2")
            lab.pack(side="left", padx=(0, 8))
            lab.bind("<Button-1>", lambda _e, u=url: webbrowser.open(u))
        self.scroll_down()
        return row

    def bubble(self, text: str, mine: bool, shot=None):
        """shot: screenshot file. Shown small; click it to see it big."""
        row = ctk.CTkFrame(self.chat, fg_color="transparent")
        row.pack(fill="x", pady=5, padx=4)
        extra = {}
        if shot:
            img = self._shot_thumb(shot)
            if img:
                extra = {"image": img, "compound": "top"}
            else:
                text = f"[{t('Screenshot')}]\n{text}"
                shot = None
        lab = ctk.CTkLabel(row, text=text, font=self.f_body, text_color=TEXT, justify="left", anchor="w",
                           fg_color=USER_BUBBLE if mine else AI_BUBBLE, corner_radius=14, padx=12, pady=8, **extra)
        lab.pack(side="right" if mine else "left")
        if shot:
            lab.bind("<Button-1>", lambda _e, p=shot: self.enlarge(p))
            lab._label.configure(cursor="hand2")
        self.bubbles.append(lab)
        self._rewrap(lab)
        self.scroll_down()
        return lab

    def enlarge(self, path):
        """Screenshot at up to 90% of the screen. Click or Esc closes it."""
        from PIL import Image, ImageTk

        try:
            with Image.open(path) as im:
                img = im.convert("RGB")
        except Exception as e:
            self.set_status(str(e))
            return
        img.thumbnail((int(self.root.winfo_screenwidth() * 0.9), int(self.root.winfo_screenheight() * 0.85)))
        win = tk.Toplevel(self.root, bg="black")
        win.title("AId")
        win.attributes("-topmost", True)
        win.photo = ImageTk.PhotoImage(img)  # keep a ref
        tk.Label(win, image=win.photo, bd=0, cursor="hand2").pack()
        x = (self.root.winfo_screenwidth() - img.width) // 2
        y = max(0, (self.root.winfo_screenheight() - img.height) // 2 - 20)
        win.geometry(f"+{x}+{y}")
        win.bind("<Button-1>", lambda _e: win.destroy())
        win.bind("<Escape>", lambda _e: win.destroy())
        win.after(50, lambda: (win.lift(), win.focus_force()))

    def _rewrap(self, only=None):
        # set on the inner tk label: real screen pixels, no ctk scaling guesswork
        w = max(100, int(self.chat._parent_canvas.winfo_width() * 0.8 - 40 * self.scale))
        for lab in [only] if only else self.bubbles:
            lab._label.configure(wraplength=w)

    def _wrap_status(self):
        self.status._label.configure(wraplength=max(80, self.top.winfo_width() - 10))
        self.trace._label.configure(wraplength=max(80, self.top.winfo_width() - 10))

    def set_trace(self, text: str):
        def show():
            self.trace.configure(text=text)
            if text and not self.trace.winfo_ismapped():
                self.trace.pack(fill="x", padx=14, pady=(0, 0), after=self.status)
            elif not text and self.trace.winfo_ismapped():
                self.trace.pack_forget()
        self.ui(show)

    def scroll_down(self):
        def go():
            canvas = self.chat._parent_canvas
            canvas.update_idletasks()
            canvas.configure(scrollregion=canvas.bbox("all"))
            canvas.yview_moveto(1.0)
        self.root.after(30, go)

    def stream_to_ai(self, text: str):
        """The AI's answer: words in its bubble, code in boxes below (with more words after them if any)."""
        if not self.ai_label:
            return
        segs = control.segments(text)
        rest = segs[1:] if not segs[0][0] else segs
        self.ai_label.configure(text=segs[0][1].strip() if not segs[0][0] else "")
        old = self.ai_extra
        for i, (code, v) in enumerate(rest):
            v = v.strip("\n").rstrip() if code else v.strip()
            if i < len(old) and old[i][0] == code:
                old[i][2].configure(text=v)
                continue
            self._drop_extra(i)
            if code:
                old.append(self.code_box(v))
            else:
                lab = self.bubble(v, False)
                old.append((False, lab.master, lab))
        self._drop_extra(len(rest))
        self.scroll_down()

    def _drop_extra(self, keep: int):
        for _code, row, lab in self.ai_extra[keep:]:
            if lab in self.bubbles:
                self.bubbles.remove(lab)
            row.destroy()
        del self.ai_extra[keep:]

    def code_box(self, code: str):
        """Code the AI wrote: monospace box with a Copy button. Never read aloud."""
        row = ctk.CTkFrame(self.chat, fg_color="transparent")
        row.pack(fill="x", pady=(0, 5), padx=4)
        box = ctk.CTkFrame(row, fg_color=CODE_BG, corner_radius=10, border_width=1, border_color=BORDER)
        box.pack(side="left", fill="x", expand=True, padx=(8, 40))
        top = ctk.CTkFrame(box, fg_color="transparent")
        top.pack(fill="x", padx=10, pady=(6, 0))
        ctk.CTkLabel(top, text=t("Code"), font=self.f_small, text_color=MUTED).pack(side="left")
        lab = ctk.CTkLabel(box, text=code, font=self.f_code, text_color=TEXT, justify="left", anchor="w")
        lab.pack(fill="x", padx=12, pady=(2, 10))

        def copy():
            self.root.clipboard_clear()
            self.root.clipboard_append(lab.cget("text"))
            b.configure(text=t("Copied!"))
            self.root.after(1500, lambda: b.winfo_exists() and b.configure(text=t("Copy")))
        b = self.btn(top, t("Copy"), copy, font=self.f_small, width=60)
        b.pack(side="right")
        self.bubbles.append(lab)
        self._rewrap(lab)
        return True, row, lab

    def _select_all_input(self, _e=None):
        """Ctrl+A in the box: select everything typed (Tk's default jumps to the line start)."""
        tb = self.entry._textbox
        tb.tag_add("sel", "1.0", "end-1c")
        tb.mark_set("insert", "end-1c")
        return "break"

    def _copy_chat(self, e=None):
        """Ctrl+A anywhere else: the whole chat goes to the clipboard (chat bubbles can't be highlighted)."""
        if e is not None and getattr(e, "widget", None) is self.entry._textbox:
            return None
        lines = []
        for m in self.chat_rec.messages:
            who = t("You") if m["role"] == "user" else "AId"
            lines.append(m["text"] if m["role"] == "note" else f"{who}: {control.markdown(m['text'])}")
        if not lines:
            return "break"
        self.root.clipboard_clear()
        self.root.clipboard_append("\n\n".join(lines))
        self.set_status(t("Copied the whole chat. Paste it with Ctrl+V."))
        return "break"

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
        self.f_big.configure(size=s + 3)
        self.f_small.configure(size=max(12, s - 2))
        self.f_link.configure(size=max(12, s - 2))
        self.f_code.configure(size=max(11, s - 2))
        self.f_tiny.configure(size=max(10, s - 4))
        self.entry_lines = 0  # force a re-measure with the new font
        self.root.after_idle(self._grow_entry)
        self.talk_btn.configure(height=int(s * 2.4))
        for b in (self.stop_btn, self.screen_btn):
            b.configure(height=int(s * 1.9))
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
        width = int(min(width, w))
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
        self.dots_base = None
        if progress == BUSY:  # no bar sliding back and forth: the text's dots move instead
            self.dots_base, self.dots_n = text.rstrip(". \u2026"), 0
            if not self.dots_job:
                self._dots()
            progress = None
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

    def _dots(self):
        self.dots_job = None
        if self.dots_base is None:
            return
        self.dots_n = self.dots_n % 3 + 1
        self.status.configure(text=self.dots_base + "." * self.dots_n)
        self.dots_job = self.root.after(450, self._dots)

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

    # ---------- updates ----------
    UPDATE_IDLE = 15 * 60  # restart into a new version only after this long untouched

    def _touch(self, _e=None):
        self.last_active = time.monotonic()

    def _updates(self):
        """Check GitHub now and then; download quietly; restart into the new version when nobody's using AId."""
        time.sleep(15)
        while True:
            try:
                update.check()
            except Exception:
                pass  # offline or GitHub busy: next time
            if update.staged():
                self.ui(self._restart_when_idle)
            time.sleep(update.CHECK_EVERY)

    def _restart_when_idle(self):
        idle = time.monotonic() - self.last_active >= self.UPDATE_IDLE
        busy = self.lock.locked() or self._talking() or self.entry.get("1.0", "end").strip() or self.attached
        if not idle or busy:
            self.root.after(60_000, self._restart_when_idle)
            return
        self.set_status(t("Updating AId..."), BUSY)
        self.tts.stop()
        if update.install_staged(self.chat_rec.id if self.chat_rec.messages else ""):
            self.root.destroy()
            os._exit(0)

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
                    self._warm(llm)
                    self.stt.warm()
                except Exception as e:
                    self.load_failed = True
                    self.set_status(t("Couldn't start ({e}). Check internet and disk space, then click here.", e=e))
                    return
            self.idle_status()
            self.ui(self._auto_listen)
            self.run_bg(lambda: self._prefetch(gen))
        self.set_status(t("Getting ready..."), BUSY)
        self.run_bg(work)

    def _warm(self, llm):
        """Each role's rules: from disk, or read once now. Router + Talker (+ the chat so far) first; the rest
        in the background so the first question doesn't wait for all of them."""
        rules = pipeline.all_rules(self.cfg["web"])
        first = {k: rules.pop(k) for k in ("router", "talker")}
        llm.warm(first)
        if self.chat_rec.messages:
            pipeline.prewarm_chat(llm, list(self.chat_rec.messages))
        self.run_bg(lambda: llm.warm(rules, lambda: self.llm is not llm))

    def schedule_prewarm(self):
        """While the user types, let the AI read along (debounced)."""
        if self.prewarm_job:
            self.root.after_cancel(self.prewarm_job)
        self.prewarm_job = self.root.after(300, self._prewarm)

    def _prewarm(self, text=None):
        self.prewarm_job = None
        text = self.entry.get("1.0", "end").strip() if text is None else text
        llm = self.llm
        if llm and text and not self.lock.locked() and i18n.native():
            msgs, web = list(self.chat_rec.messages), self.cfg["web"]
            self.run_bg(lambda: pipeline.prewarm(llm, msgs, text, web))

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
        self._language_pack()
        target = self.llm.target() if self.llm else None
        wanted = [m for m in dict.fromkeys([target, *TIERS[:2]]) if m]
        for m in wanted:
            if gen != self.load_gen:
                return
            if downloaded(m):
                continue
            try:
                fetch(m.repo, m.file, m.name, self.bg_progress)
                fetch(m.repo, m.mmproj, m.name + t(" (eyes)"), self.bg_progress)
            except Exception:
                continue  # no disk / offline: try again next launch
            if m == target and self.llm and self.llm.model != target:
                self._swap(gen)
        self.bg = None
        self.idle_status()

    def _swap(self, gen: int):
        while self._talking() or self.lock.locked():  # never interrupt them
            time.sleep(1)
        with self.lock:
            if gen != self.load_gen:
                return
            self.set_status(t("Switching to a smarter model... (one moment)"), BUSY)
            old = self.llm
            self.llm = None
            old.unload()
            try:
                llm = LLM(self.hw, self.cfg["model"], self.set_status)
                llm.load()
                self.llm = llm
                self._warm(llm)
            except Exception as e:
                self.load_failed = True  # status click retries; without this AId sat with no model
                self.set_status(t("Couldn't switch models ({e})", e=e) + " " + t("Click here to try again."))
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
            return t("Getting ready...")
        base = t("Ready ({label}). Ask me anything.", label=t(self.llm.model.label))
        return base + ("\n" + t("In the background: {what}", what=self.bg[0]) if self.bg else "")

    # ---------- actions ----------
    def _take_input(self) -> str:
        text = self.entry.get("1.0", "end").strip()
        self.entry.delete("1.0", "end")
        return text

    def on_send(self):
        if self.recording:  # still listening: finish the last words, then send
            if self._talking() or self.entry.get("1.0", "end").strip():
                self._finish_listening(send=True)
                return
            self._stop_listening()
        text = self._take_input()
        lang, self.spoken_lang = self.spoken_lang, None  # language heard when they used Done talking
        if text:
            self.ask(text, lang)
        elif self.attached:  # screen added, no question: ask the obvious one
            self.ask(t("What is on my screen? Tell me simply what to do next."))
        else:  # never a silent click
            self.set_status(t("Type your question in the box first, then press Send."))
            self.entry.focus_set()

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
            self.set_status(t("Couldn't take the screenshot: {e}", e=e))
        finally:
            self.bring_to_front()
            if self.settings_win and self.settings_win.winfo_exists():
                self.settings_win.deiconify()
        if self.attached:
            self.chip_img.configure(image=self.thumb(self.attached[2], int(90)))
            self.chip.pack(side="bottom", fill="x", pady=(0, 8), after=self.entry.master)  # just above the input
            self.set_status(t("Screen added. Type or say your question, then Send."))
            self.entry.focus_set()

    def clear_attachment(self):
        self.attached = None
        self.chip.pack_forget()

    def on_stop(self):
        """Stop everything in flight: the answer (llama.cpp aborts mid-read), looking, searching, voice, mic."""
        self.cancel = True
        self.queued = None
        self.tts.stop()
        if self.pending_yes:  # a "may I?" card waiting: that's a no
            self.pending_yes(False)
        if self.recording:
            self._stop_listening()
        if self.lock.locked() and self.llm:
            if self.ai_label and self.ai_label.cget("text") in ("...", t("Searching the web...")):
                self.stream_to_ai(t("(stopped)"))
            self.set_status(t("Stopped."))

    def on_interrupt(self):
        """Stop the answer and the voice, then listen again (hands-free)."""
        self.on_stop()
        if i18n.cur().whisper and not self.load_failed:
            self.root.after(300, lambda: self.recording or self.on_talk())

    def quit(self):
        """Shut everything down: answer, voice, mic, window."""
        self.on_stop()
        try:
            self.stt.cancel()
        except Exception:
            pass
        try:
            self.root.destroy()
        finally:
            os._exit(0)

    def ask(self, text: str, lang: str = None):
        """lang: language they spoke this in (heard by speech-to-text), when it isn't the chosen one."""
        if self.pending_yes:
            answer, self.pending_yes = self.pending_yes, None
            yes = bool(control.YES.match(text))
            answer(yes)
            if yes or control.NO.match(text):
                return
        if not self.llm or not self.lock.acquire(blocking=False):
            # still loading or busy: keep the question and send it by itself once ready
            self.set_status(t("One moment... I'll send your question as soon as I'm ready."), BUSY)
            self.entry.delete("1.0", "end")
            self.entry.insert("1.0", text)
            self.queued = text
            if not self.queue_job:
                self.queue_job = self.root.after(500, self._send_queued)
            return
        self.queued = None
        self.cancel = False
        self.tts.stop()
        if self.chat_list:
            self.toggle_chats()
        uri = self.attached[1] if self.attached else None
        shot = self.attached[0] if self.attached else None
        self.bubble(text, mine=True, shot=shot)
        self.clear_attachment()
        self.ai_label, self.ai_extra = self.bubble("...", mine=False), []
        rec = self.chat_rec
        lang = lang or i18n.guess(text) or i18n.lang()
        self.run_bg(lambda: self._answer(text, uri, shot, rec, lang))

    def _send_queued(self):
        self.queue_job = None
        text = self.queued
        if not text or self.entry.get("1.0", "end").strip() != text:  # stopped, or they changed it
            self.queued = None
            return
        if self.load_failed:
            self.queued = None
            return
        if self.llm and not self.lock.locked():
            self.entry.delete("1.0", "end")
            self.ask(text)
        else:
            self.queue_job = self.root.after(500, self._send_queued)

    def _show_look(self, path, notes: list):
        """The screenshot the AI just took: small picture in the chat, above its answer."""
        text = t("I looked at your screen (click to see it big)")
        notes.append((text, path))
        self.ui(lambda: self.ai_label and self.note(text, path, before=self.ai_label.master))

    def _search(self, query: str, place=None):
        """The Googler's search, while the user watches the sources go by. -> [search.Source], None if stopped."""
        if self.cancel:
            return None
        self.set_status(t("Searching the web: {q}", q=query + (f" ({place})" if place else "")), BUSY)
        head = t("Searching the web...")
        self.ui(lambda: self.stream_to_ai(head))
        sites: list = []

        def seen(src):
            if self.cancel:
                return
            if src.site not in sites:
                sites.append(src.site)
            self.set_status(t("Reading {site}...", site=src.site), BUSY)
            self.ui(lambda txt=head + "\n" + "\n".join("  \u2022 " + x for x in sites[-6:]): self.stream_to_ai(txt))
        box: dict = {}

        def run():
            try:
                box["found"] = search.gather(query, seen, lambda: self.cancel, place)
            except Exception:
                pass
        th = threading.Thread(target=run, daemon=True)
        th.start()
        while th.is_alive() and not self.cancel:  # slow sites keep loading on their own; Stop doesn't wait
            th.join(0.1)
        if self.cancel:
            return None
        self.ui(lambda: self.stream_to_ai("..."))
        return box.get("found") or []

    def _look(self):
        """Screenshot for the AI's [LOOK]: hide, grab, come back. From a background thread."""
        if not self._may_look() or self.cancel:
            return None
        done, box = threading.Event(), {}

        def grab():
            try:
                from .screen import capture

                if not self.cancel:
                    box["shot"] = capture()
            except Exception as e:
                self.set_status(t("Couldn't take the screenshot: {e}", e=e))
            finally:
                self.bring_to_front()
                done.set()

        def hide():
            self.root.withdraw()  # so we are not in the shot
            self.root.after(400, grab)
        self.ui(hide)
        for _ in range(150):
            if done.wait(0.1) or self.cancel:
                break
        return None if self.cancel else box.get("shot")

    def _wait_voice(self):
        while self.tts.speaking() and not self.cancel:  # let "Let me look..." finish first
            time.sleep(0.1)

    def _answer(self, text: str, uri, shot, rec, lang: str = None):
        """One question down the assembly line (pipeline.py). This side shows it, speaks it, and asks yes/no."""
        try:
            status = lambda s, p=BUSY: self.cancel or self.set_status(s, p)  # after Stop: say nothing more
            notes = []  # (text, picture) kept in the chat: screenshots the Eyes took, commands that ran
            status(t("Thinking..."))
            lang = lang if lang in i18n.LANGS else i18n.lang()  # they may speak another language than the chosen one
            L = i18n.LANGS[lang]
            pivot = not i18n.native(lang)  # weak language for the AI: it works in English, we translate
            tr_en = lambda s: self.tr.keep_foreign(s, "eng_Latn", L.nllb) if s.strip() else ""
            asked_en = self.tr(text, L.nllb, "eng_Latn") if pivot else text
            speak, check = self.cfg["speak"], self.cfg["double_check"]
            stream_voice = speak and not check  # a checked answer is read once it passes
            live = {"en": 0, "out": "", "spoken": 0, "begun": False}

            def draft(en: str):  # the Talker's words as they come in
                if self.cancel:
                    return
                shown = en
                if pivot:  # translate each finished sentence
                    ends = [m.end() for m in SENTENCE_END.finditer(en, live["en"])]
                    if not ends:
                        return
                    live["out"] = (live["out"] + " " + tr_en(en[live["en"]:ends[-1]])).strip()
                    live["en"] = ends[-1]
                    shown = live["out"]
                if stream_voice:
                    if not live["begun"]:
                        self._wait_voice()
                        self.tts.begin(lang)
                        live["begun"] = True
                    said = control.speech(shown)
                    if len(said) > live["spoken"]:
                        self.tts.feed(said[live["spoken"]:])
                        live["spoken"] = len(said)
                self.ui(lambda r=shown: self.stream_to_ai(r or "..."))

            def look():
                got = self._look()
                if not got:
                    return None
                self._show_look(got[0], notes)
                return got[1]

            def announce(line: str):
                status(line)
                if speak and not self.cancel:
                    self.tts.speak(line)

            hooks = pipeline.Hooks(status=status, trace=self.set_trace, announce=announce, look=look,
                                   search=self._search, draft=draft, cancelled=lambda: self.cancel,
                                   run=lambda cmd, why: self._run_command(cmd, tr_en(why) if pivot else why, notes))
            self.set_trace("")
            strict = pivot or lang in control.TYPE_WORDS_FOR
            res = pipeline.Pipeline(self.llm, hooks, self.cfg["web"], check).run(
                list(rec.messages), asked_en, uri, None if pivot else lang, strict)

            if self.cancel:
                final = live["out"] if pivot else res.talk
            elif pivot:
                # unchanged by the Checker: keep what was already translated, translate the rest
                final = (live["out"] + " " + tr_en(res.talk[live["en"]:])).strip() if res.checked != "fixed" \
                    else tr_en(res.talk)
            else:
                final = res.talk
            shown = final + (f"\n[CODE]\n{res.code}\n[/CODE]" if res.code and not self.cancel else "")
            actions = [] if self.cancel else res.actions
            if speak and not self.cancel and final:
                said = control.speech(final)
                if not live["begun"]:
                    self._wait_voice()
                    self.tts.begin(lang)
                    live["spoken"] = 0
                if len(said) > live["spoken"]:
                    self.tts.feed(said[live["spoken"]:] if live["begun"] and stream_voice else said)
                if actions and not self.cfg["allow_keys"]:
                    self.tts.feed(" " + t("Should I do it? Say yes or no."))
                self.tts.end()
            elif self.cancel:
                self.tts.stop()
            if shown:
                self.ui(lambda r=shown: self.stream_to_ai(r))
            if res.links and final and not self.cancel:
                self.ui(lambda: self.links_row(res.links))
            if actions:
                self.ui(lambda: self.confirm_card(actions, rec))
            if not final:
                self.ui(lambda: self.stream_to_ai(t("(stopped)")))
            else:
                rec.add("user", text, res.user_content or asked_en, shot)  # the AI gets text only; the picture stays
                for n in notes:
                    rec.add("note", n[0], "", n[1])
                rec.add("assistant", shown, res.talk)
                if res.code:
                    rec.messages[-1]["code"] = res.code
                if res.links:
                    rec.messages[-1]["links"] = [list(x) for x in res.links]
                rec.messages[-1]["route"] = res.route
                rec.save()
        except Exception as e:
            if not self.cancel:
                self.set_status(t("Something went wrong: {e}", e=e))
        finally:
            self.last_active = time.monotonic()
            self.lock.release()
            self.idle_status()
            self.ui(self._auto_listen)
            self.run_bg(self._read_ahead)

    def _read_ahead(self):
        """After an answer (once the voice is done, so it never stutters): the Router reads the chat so far,
        so the next question only has its own words left to read."""
        while self.tts.speaking() and not self.cancel:
            time.sleep(0.3)
        llm = self.llm
        if llm and not self.cancel and not self.lock.locked() and i18n.native():
            pipeline.prewarm(llm, list(self.chat_rec.messages), "", self.cfg["web"])

    def on_talk(self):
        if not self.recording and not i18n.cur().whisper:
            self.set_status(t("Speaking isn't available in {lang} yet. Please type.", lang=i18n.name()))
            return
        if not self.recording:
            if not self.cfg["voice_mode"]:
                self.cfg.set("voice_mode", True)  # pressing Talk turns hands-free back on
            self.tts.stop()
            self.entry.delete("1.0", "end")
            try:
                self.stt.start(on_text=lambda t: self.ui(lambda: self._heard(t)))
            except Exception as e:
                self.set_status(t("Microphone problem: {e}", e=e))
                return
            self.recording = True
            self.talk_btn.configure(text=t("Done talking"), fg_color=RED, hover_color=RED_HI)
            self.set_status(t("Listening... I'll send when you stop talking."))
            self.root.after(200, self._watch_silence)
        elif self.stt.last_voice is None and not self.entry.get("1.0", "end").strip():
            self.cfg.set("voice_mode", False)  # nothing said yet: they want Talk off (remembered)
            self._stop_listening()
            self.set_status(t("Talk is off. Press Talk to speak, or type."))
        else:
            self.recording = False
            self.talk_btn.configure(text=t("Talk"), fg_color=PURPLE, hover_color=PURPLE_HI)
            self._finish_listening(send=False)  # Done talking: words stay in the box to check, Send sends them

    def _talking(self) -> bool:
        """Mic open and they've actually said something."""
        return self.recording and self.stt.last_voice is not None

    def _stop_listening(self):
        self.recording = False
        self.stt.cancel()
        self.talk_btn.configure(text=t("Talk"), fg_color=PURPLE, hover_color=PURPLE_HI)

    def _auto_listen(self, force: bool = False):
        """Hands-free: open the mic once the answer has been read out (so it can't hear itself)."""
        busy = self.lock.locked() and not force  # force: a yes/no question mid-answer
        if not self.cfg["voice_mode"] or not i18n.cur().whisper or self.recording or not self.llm \
                or busy or self.load_failed or self.entry.get("1.0", "end").strip():
            return
        if self.acting:
            return  # doing keys/typing; listens again when that's done
        if self.tts.speaking():
            self.root.after(300, lambda: self._auto_listen(force))
            return
        self.root.after(400, lambda: self.acting or self.tts.speaking() or self.recording or (self.lock.locked() and not force)
                        or not self.cfg["voice_mode"] or self.on_talk())

    def _typing(self, e):
        """A key in the box while the mic is open: they'd rather type. Talk off (remembered)."""
        if self.recording and e.keysym not in ("Return", "KP_Enter") and (e.char or e.keysym == "BackSpace"):
            self.cfg.set("voice_mode", False)
            self._stop_listening()
            self.entry.delete("1.0", "end")
            self.set_status(t("Talk is off. Press Talk to speak, or type."))

    def _watch_silence(self):
        """After they stop talking: gentle countdown, then send on its own."""
        if not self.recording:
            return
        words = self.entry.get("1.0", "end").strip()
        # quiet since they last spoke AND since their last words appeared (those lag a little behind)
        quiet = min(self.stt.silent_for(), time.monotonic() - self.heard_at)
        left = countdown(words, quiet)
        if left == 0:
            self._finish_listening(send=True)  # 5 s of quiet: send by itself
            return
        if left:
            self.talk_btn.configure(text=t("Done talking ({n})", n=left))
        elif self.stt.last_voice is None and not self.entry.get("1.0", "end").strip():
            if self.talk_btn.cget("text") != t("Stop listening"):
                self.talk_btn.configure(text=t("Stop listening"))
                self.set_status(t("Listening... I'll send when you stop talking."))
        elif self.talk_btn.cget("text") != t("Done talking"):
            self.talk_btn.configure(text=t("Done talking"))
            self.set_status(t("Listening... I'll send when you stop talking."))
        self.root.after(200, self._watch_silence)

    def _heard(self, text: str):
        """Words arrive while still talking: show them and let the AI read along."""
        if self.recording:
            self.heard_at = time.monotonic()
            self.entry.delete("1.0", "end")
            self.entry.insert("1.0", text)
            self._prewarm(text)

    def _finish_listening(self, send: bool):
        """Close the mic and finish the last words. send: ask right away (Send, or 5 s of quiet)."""
        self.recording = False
        self.talk_btn.configure(text=t("Talk"), fg_color=PURPLE, hover_color=PURPLE_HI)
        self.set_status(t("Understanding you..."), BUSY)
        shown = self.entry.get("1.0", "end").strip()  # words already on screen are never lost
        self.run_bg(lambda: self._transcribe(shown, send))

    def _transcribe(self, shown: str = "", send: bool = True):
        try:
            text = self.stt.stop_and_transcribe() or shown
        except Exception as e:
            self.set_status(t("Speech problem: {e}", e=e))
            return
        spoken = i18n.from_whisper(self.stt.detected) if self.stt.detected else None
        if re.search(r"\w", text or "") and not send:
            self.spoken_lang = spoken
            self.ui(lambda: (self.entry.delete("1.0", "end"), self.entry.insert("1.0", text), self.entry.focus_set()))
            self.set_status(t("Check your words, then press Send."))
        elif re.search(r"\w", text or ""):
            self.ui(lambda: (self.entry.delete("1.0", "end"), self.ask(text, spoken)))
        else:  # nothing said: never send an empty question to the AI
            self.ui(lambda: self.entry.delete("1.0", "end"))
            self.set_status(t("I didn't hear anything. Try again a bit louder."))
            self.ui(self._auto_listen)

    # ---------- consent: asked once ("yes" said or pressed), remembered, then the AI just does it ----------
    def _ask_yes(self, text: str, done, before=None):
        """Card with Yes / No, also answered by saying (or typing) yes or no. done(yes, msg_label)."""
        row = ctk.CTkFrame(self.chat, fg_color="transparent")
        row.pack(fill="x", pady=5, padx=4, **({"before": before} if before is not None else {}))
        card = ctk.CTkFrame(row, fg_color=FIELD, corner_radius=14, border_width=2, border_color=AI_BUBBLE)
        card.pack(side="left", fill="x", expand=True, padx=(0, 40))
        msg = ctk.CTkLabel(card, text=text, font=self.f_body, text_color=TEXT, justify="left", anchor="w")
        msg.pack(fill="x", padx=12, pady=(10, 6))
        self.bubbles.append(msg)
        self._rewrap(msg)
        if done is None:
            self.scroll_down()
            return msg
        btns = ctk.CTkFrame(card, fg_color="transparent")
        btns.pack(fill="x", padx=12, pady=(0, 10))
        btns.grid_columnconfigure((0, 1), weight=1, uniform="c")

        def answer(yes: bool):
            if self.pending_yes is answer:
                self.pending_yes = None
            if btns.winfo_exists():
                btns.destroy()
                done(yes, msg)
        self.pending_yes = answer
        self.btn(btns, t("Yes, do it"), lambda: answer(True), GREEN, GREEN_HI).grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.btn(btns, t("No"), lambda: answer(False)).grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self.scroll_down()
        return msg

    def confirm_card(self, actions, rec=None):
        steps = "\n".join(f"\u2022 {a.describe()}" for a in actions)

        def go(msg):
            msg.configure(text=t("Doing it...") + f"\n{steps}")
            self.acting = True
            self.run_bg(lambda: self._do_actions(actions, msg, steps, rec=rec))
        if self.cfg["allow_keys"]:
            go(self._ask_yes(t("Doing it...") + f"\n{steps}", None))
            return

        def done(yes, msg):
            if yes:
                self.cfg.set("allow_keys", True)
                go(msg)
            else:
                msg.configure(text=t("Okay, I won't do it.") + f"\n{steps}")
                self._keep_note(rec, t("Okay, I won't do it.") + f"\n{steps}")
                self.idle_status()
                self._auto_listen()
        self._ask_yes(f"{t('I can do this on your computer:')}\n{steps}\n\n"
                      f"{t('Say or press Yes to let me. I will not ask again.')}", done)

    def _may_look(self) -> bool:
        """First time the AI wants to see the screen: ask once (by voice too). From a background thread."""
        if self.cfg["allow_look"]:
            return True
        ev, box = threading.Event(), {}
        q = t("May I look at your screen? Say or press Yes. I will not ask again.")

        def done(yes, msg):
            box["yes"] = yes
            if yes:
                self.cfg.set("allow_look", True)
            msg.configure(text=t("Looking at your screen... this takes a moment") if yes else t("Okay, I won't look."))
            ev.set()

        def show():
            self._ask_yes(q, done)
            self.set_status(q)
            if self.cfg["speak"]:
                self.tts.speak(q)
            self._auto_listen(force=True)
        self.ui(show)
        ev.wait(180)
        if not ev.is_set():
            self.ui(lambda: self.pending_yes and self.pending_yes(False))
        return box.get("yes", False)

    def _run_command(self, cmd: str, said: str, notes: list):
        """The Terminal wants to run a command: show what it will do + the command, ask EVERY time (yes said or
        pressed; the plain-words part is read aloud, never the command), then run it hidden in the background.
        From a background thread. -> (exit code, output), or None if not run."""
        ev, box = threading.Event(), {}
        what = said.strip() or t("Run a command on your computer.")
        q = t("Should I run this? Say or press Yes.")

        def done(yes, msg):
            box["yes"], box["msg"] = yes, msg
            msg.configure(text=f"{what}\n\n$ {cmd}\n\n" + (t("Running...") if yes else t("Okay, I won't run it.")))
            ev.set()

        def show():
            before = self.ai_label.master if self.ai_label and self.ai_label.winfo_exists() else None
            self._ask_yes(f"{t('I want to run a command:')}\n{what}\n\n$ {cmd}\n\n{q}", done, before)
            self.set_status(q)
            if self.cfg["speak"]:
                self._wait_voice()
                self.tts.speak(f"{what} {q}")
            self._auto_listen(force=True)
        self.ui(show)
        ev.wait(300)
        if not ev.is_set():
            self.ui(lambda: self.pending_yes and self.pending_yes(False))
            ev.wait(2)
        if not box.get("yes") or self.cancel:
            no = t("Okay, I won't run it.")
            notes.append((f"{what}\n\n$ {cmd}\n\n{no}", None))
            return None
        if self.recording and not self._talking():
            self.ui(self._stop_listening)
        self.set_status(t("Running the command..."), BUSY)
        try:
            code, out = control.run_command(cmd, lambda: self.cancel)
        except Exception as e:
            code, out = -1, f"Couldn't start it: {e}"
        preview = out if len(out) <= 600 else out[:600] + "\n..."
        result = (t("Done \u2713") if code == 0 else t("Finished with error code {n}", n=code)) + \
            (f"\n{preview}" if preview else "")
        msg = box["msg"]
        self.ui(lambda: msg.winfo_exists() and msg.configure(text=f"{what}\n\n$ {cmd}\n\n{result}"))
        notes.append((f"{what}\n\n$ {cmd}\n\n{result}", None))
        return code, out

    def _keep_note(self, rec, text: str):
        if rec is not None:
            rec.add("note", text, "")
            try:
                rec.save()
            except Exception:
                pass

    def _do_actions(self, actions, msg, steps, step_aside=True, rec=None):
        """step_aside: hide AId first so the window used before it gets the keys."""
        if self.recording and not self._talking():  # mic open from hands-free: the keys aren't for us
            self.ui(self._stop_listening)
        self.acting = True
        try:
            if step_aside:
                self.ui(self.root.withdraw)
                time.sleep(0.7)
            self.cancel = False
            done = []
            for i, a in enumerate(actions):
                if self.cancel:  # Stop / New chat: no more keys
                    break
                control.run(a)
                done.append(a)
                nxt = actions[i + 1] if i + 1 < len(actions) else None
                time.sleep(1.5 if a.kind == "keys" and nxt and nxt.kind == "type" else 0.3)  # a window may be opening
            if len(done) == len(actions):
                result = t("Done \u2713") + f"\n{steps}"
            else:
                result = t("Stopped.") + "\n" + "\n".join(f"\u2022 {a.describe()}" for a in done)
        except Exception as e:
            result = t("I couldn't do that ({e}).", e=e) + f"\n{steps}"
        finally:
            time.sleep(0.3)
            if step_aside:
                self.ui(self.bring_to_front)
        self.ui(lambda: msg.winfo_exists() and msg.configure(text=result))
        self._keep_note(rec, result)  # what was pressed / typed stays in the chat
        self.acting = False
        self.ui(self.idle_status)
        self.ui(self._auto_listen)

    def new_chat(self):
        self.on_stop()
        self.chat_rec = chats.Chat()
        self.set_trace("")
        if self.chat_list:
            self.toggle_chats()
        self.clear_attachment()
        self.render_chat()
        self._prewarm_history()

    def _prewarm_history(self):
        llm, msgs = self.llm, list(self.chat_rec.messages)
        if llm and not self.lock.locked():
            self.run_bg(lambda: pipeline.prewarm_chat(llm, msgs))

    # ---------- earlier chats ----------
    def toggle_chats(self):
        """Swap the chat area for the list of saved chats (and back)."""
        if self.chat_list:
            self.chat_list.destroy()
            self.chat_list = None
            self.chats_btn.configure(text=t("Chats"))
            self.chat.pack(fill="both", expand=True, padx=12, pady=10)
            self.scroll_down()
            return
        self.chat.pack_forget()
        self.chats_btn.configure(text=t("Back"))
        panel = self.chat_list = ctk.CTkScrollableFrame(self.root, fg_color=CARD, corner_radius=14)
        panel.pack(fill="both", expand=True, padx=12, pady=10)
        saved = chats.all_chats()
        if not saved:
            ctk.CTkLabel(panel, text=t("No saved chats yet."), font=self.f_body, text_color=MUTED).pack(pady=16)
        labels = []
        for c in saved:
            row = ctk.CTkFrame(panel, fg_color=FIELD, corner_radius=RADIUS)
            row.pack(fill="x", pady=4, padx=4)
            fmt = "%m/%d/%Y  %I:%M %p" if i18n.lang() == "en" else "%d/%m/%Y  %H:%M"
            shots = sum(1 for m in c.messages if m.get("image"))
            when = time.strftime(fmt, time.localtime(c.updated)) + (f"  \U0001f5bc {shots}" if shots else "")
            lab = ctk.CTkLabel(row, text=f"{c.title or '...'}\n{when}", font=self.f_body, text_color=TEXT,
                               justify="left", anchor="w", fg_color=BLUE if c.id == self.chat_rec.id else FIELD,
                               corner_radius=10, padx=10, pady=6)
            lab.pack(side="left", fill="x", expand=True, padx=(4, 0), pady=4)
            lab.bind("<Button-1>", lambda _e, cid=c.id: self.open_chat(cid))
            lab._label.configure(cursor="hand2")
            labels.append(lab)
            dele = self.btn(row, "\u2715", None, font=self.f_small, width=44)
            dele.configure(command=lambda cid=c.id, b=dele, r=row: self._delete_chat(cid, b, r))
            dele.pack(side="right", padx=6, pady=6)

        def wrap(_e=None):
            w = max(100, panel._parent_canvas.winfo_width() - int(110 * self.scale))
            for lab in labels:
                lab._label.configure(wraplength=w)
        panel._parent_canvas.bind("<Configure>", wrap, add="+")
        self.root.after_idle(wrap)

    def _delete_chat(self, cid, b, row):
        """Two clicks: the first turns the button into a red 'Delete?'."""
        if cid == self.chat_rec.id and self.lock.locked():
            self.set_status(t("One moment, I'm still busy... (your question is kept below)"))
            return
        if b.cget("text") == "\u2715":
            b.configure(text=t("Delete?"), fg_color=RED, hover_color=RED_HI, width=0)
            return
        chats.delete(cid)
        row.destroy()
        if cid == self.chat_rec.id:
            self.on_stop()
            self.chat_rec = chats.Chat()
            self.render_chat()

    def open_chat(self, cid: str):
        if self.lock.locked():
            self.set_status(t("One moment, I'm still busy... (your question is kept below)"))
            return
        try:
            rec = chats.load(cid)
        except Exception as e:
            self.set_status(t("Something went wrong: {e}", e=e))
            return
        self.on_stop()
        self.chat_rec = rec
        self.toggle_chats()
        self.render_chat()
        self.scroll_down()
        self._prewarm_history()  # the AI re-reads the old conversation now, not when they ask
        self.set_status(t("Opened an earlier chat. Keep talking."))

    def open_languages(self):
        """All ~200 languages, searchable, in the chat area (like Chats)."""
        if self.settings_win and self.settings_win.winfo_exists():
            self.settings_win.destroy()
        if self.chat_list:
            self.toggle_chats()
        self.chat.pack_forget()
        self.chats_btn.configure(text=t("Back"))
        panel = self.chat_list = ctk.CTkFrame(self.root, fg_color=CARD, corner_radius=14)
        panel.pack(fill="both", expand=True, padx=12, pady=10)
        search = ctk.CTkEntry(panel, font=self.f_body, fg_color=FIELD, text_color=TEXT, border_width=0,
                              placeholder_text="\U0001f50d " + t("Search"), height=int(SIZES.get(self.cfg["text_size"], 18) * 2.2))
        search.pack(fill="x", padx=8, pady=8)
        # plain Tk list: 200+ fancy buttons would take seconds to draw
        box = ctk.CTkFrame(panel, fg_color="transparent")
        box.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        # a plain Tk widget skips CTk's DPI scaling: give it the same pixel size as the rest of the app
        px = round(self.f_body.cget("size") * ctk.ScalingTracker.get_widget_scaling(box))
        lst = tk.Listbox(box, font=(self.f_body.cget("family"), -px), bg=FIELD, fg=TEXT, selectbackground=BLUE, selectforeground=TEXT,
                         highlightthickness=0, bd=0, activestyle="none", cursor="hand2", exportselection=False)
        bar = ctk.CTkScrollbar(box, command=lst.yview)
        lst.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        lst.pack(side="left", fill="both", expand=True)
        order = i18n.MAIN + sorted((c for c in i18n.LANGS if c not in i18n.MAIN), key=lambda c: i18n.LANGS[c].english)
        rows = []
        for c in order:
            L = i18n.LANGS[c]
            label = L.own if L.own.lower() == L.english.lower() else f"{L.own}  \u00b7  {L.english}"
            rows.append((f"{L.own} {L.english} {c}".lower(), label, c))
        shown: list = []

        def filt(_e=None):
            q = search.get().strip().lower()
            shown[:] = [r for r in rows if q in r[0]]
            lst.delete(0, "end")
            for i, r in enumerate(shown):
                lst.insert("end", "  " + r[1])
                if r[2] == i18n.lang():
                    lst.itemconfigure(i, bg=GREY_HI)
        filt()
        lst.bind("<<ListboxSelect>>", lambda _e: lst.curselection() and self.root.after_idle(
            lambda: self.set_language(shown[lst.curselection()[0]][2])))
        search.bind("<KeyRelease>", filt)
        search.bind("<Return>", lambda _e: shown and self.set_language(shown[0][2]))
        self.root.after(100, search.focus_set)

    def _language_pack(self):
        """For languages the AI or the screen text needs translating: get the translator, translate the
        screen text once, and get the voice. Shows progress in the background line."""
        with self.pack_lock:
            self._language_pack_locked()

    def _language_pack_locked(self):
        code = i18n.lang()
        L = i18n.cur()
        try:
            if L.nllb and (not i18n.native() or not i18n.ui_ready()):
                self.tr.load()
            if not i18n.ui_ready():
                self.bg_progress(t("Translating the buttons into {lang}...", lang=L.own), None)
                i18n.translate_ui(self.tr)
                if i18n.lang() == code:
                    self.ui(self._rebuild_when_idle)
            if self.cfg["speak"]:
                self.tts._engine()
        except Exception as e:
            self.set_status(t("Something went wrong: {e}", e=e))
        finally:
            self.bg = None
            self.idle_status()

    # ---------- language ----------
    def set_language(self, code: str):
        if code == i18n.lang():
            return
        self.cfg.set("language", code)
        i18n.set_lang(code)
        if self.recording:
            self._stop_listening()
        self.on_stop()
        self.rebuild()
        self._auto_listen()
        self.run_bg(self._language_pack)

    def _rebuild_when_idle(self):
        """Not while answering or listening: that would wipe the answer being written."""
        if self.lock.locked() or self._talking():
            self.root.after(1000, self._rebuild_when_idle)
        else:
            self.rebuild()

    def rebuild(self):
        """Every label again in the current language, keeping the chat, typed text and screenshot."""
        reopen = bool(self.settings_win and self.settings_win.winfo_exists())
        if reopen:
            self.settings_win.destroy()
        typed = self.entry.get("1.0", "end").strip()
        attached = self.attached
        # rebuild every label in the new language, keep the chat
        for w in self.root.winfo_children():
            if not isinstance(w, tk.Toplevel):
                w.destroy()
        self.buttons, self.bar_shown, self.chat_list = [], False, None
        self._build()
        self.apply_text_size()
        self.render_chat()
        self.entry.insert("1.0", typed)
        if attached:
            self.attached = attached
            self.chip_img.configure(image=self.thumb(attached[2], 90))
            self.chip.pack(side="bottom", fill="x", pady=(0, 8), after=self.entry.master)
        self.idle_status()
        self._prewarm_history()  # new language = new instructions for the AI
        if reopen:
            self.open_settings()

    # ---------- settings ----------
    def open_settings(self):
        if self.settings_win and self.settings_win.winfo_exists():
            self.settings_win.lift()
            return
        win = self.settings_win = ctk.CTkToplevel(self.root, fg_color=BG)
        win.title(t("AId settings"))
        win.attributes("-topmost", True)
        try:
            win.attributes("-alpha", ALPHA)
        except Exception:
            pass
        win.transient(self.root)
        win.minsize(400, 0)
        win.after(50, win.lift)
        close = self.btn(win, t("Close"), win.destroy, BLUE, BLUE_HI, height=44)
        close.pack(side="bottom", fill="x", padx=16, pady=(8, 16))  # packed first: always visible
        body = ctk.CTkScrollableFrame(win, fg_color=BG)  # scrolls on short screens / big text
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(body, text=t("Language"), font=self.f_big, text_color=TEXT).pack(padx=16, pady=(16, 2), anchor="w")
        self.lang_picker(body).pack(fill="x", padx=16, pady=(0, 6))

        speak = ctk.BooleanVar(value=self.cfg["speak"])

        def set_speak():
            self.cfg.set("speak", speak.get())
            if speak.get():
                self.warm_voice()
        ctk.CTkSwitch(body, text=t("Read answers out loud"), variable=speak, font=self.f_body, text_color=TEXT,
                      command=set_speak).pack(padx=16, pady=(12, 6), anchor="w")

        hands = ctk.BooleanVar(value=self.cfg["voice_mode"])

        def set_hands():
            self.cfg.set("voice_mode", hands.get())
            if hands.get():
                self._auto_listen()
            elif self.recording and not self._talking():
                self._stop_listening()
                self.idle_status()
        ask_look = ctk.BooleanVar(value=not self.cfg["allow_look"])
        ctk.CTkSwitch(body, text=t("Ask before looking at my screen"), variable=ask_look, font=self.f_body,
                      text_color=TEXT, command=lambda: self.cfg.set("allow_look", not ask_look.get())
                      ).pack(padx=16, pady=(6, 6), anchor="w")
        ask_keys = ctk.BooleanVar(value=not self.cfg["allow_keys"])
        ctk.CTkSwitch(body, text=t("Ask before pressing keys or typing"), variable=ask_keys, font=self.f_body,
                      text_color=TEXT, command=lambda: self.cfg.set("allow_keys", not ask_keys.get())
                      ).pack(padx=16, pady=(6, 6), anchor="w")
        ctk.CTkSwitch(body, text=t("Hands-free: listen again after every answer"), variable=hands, font=self.f_body,
                      text_color=TEXT, command=set_hands).pack(padx=16, pady=(6, 6), anchor="w")

        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(2, 6))
        speed_lab = ctk.CTkLabel(row, font=self.f_body, text_color=TEXT, anchor="w")
        speed_lab.pack(side="left")
        fmt = lambda v: t("Voice speed") + f": {v:g}×"
        speed_lab.configure(text=fmt(self.cfg["voice_speed"]))

        def set_speed(v):
            v = round(v * 4) / 4  # 0.25 steps
            speed_lab.configure(text=fmt(v))
            if v != self.cfg["voice_speed"]:
                self.cfg.set("voice_speed", v)
                tts.SPEED = v
        slider = ctk.CTkSlider(row, from_=0.25, to=3.0, number_of_steps=11, command=set_speed,
                               button_color=PURPLE, button_hover_color=PURPLE_HI, progress_color=PURPLE)
        slider.set(self.cfg["voice_speed"])
        slider.pack(side="left", fill="x", expand=True, padx=(10, 0))

        web = ctk.BooleanVar(value=self.cfg["web"])

        def set_web():
            self.cfg.set("web", web.get())
            llm.web = web.get()
        ctk.CTkSwitch(body, text=t("Search the web for up-to-date answers"), variable=web, font=self.f_body,
                      text_color=TEXT, command=set_web).pack(padx=16, pady=(6, 6), anchor="w")

        checked = ctk.BooleanVar(value=self.cfg["double_check"])
        ctk.CTkSwitch(body, text=t("Double-check answers before reading them out (a little slower)"),
                      variable=checked, font=self.f_body, text_color=TEXT,
                      command=lambda: self.cfg.set("double_check", checked.get())).pack(padx=16, pady=(6, 6), anchor="w")

        ctk.CTkLabel(body, text=t("Text size"), font=self.f_big, text_color=TEXT).pack(padx=16, pady=(12, 2), anchor="w")
        names = {t(n): n for n in SIZES}

        def set_size(shown):
            self.cfg.set("text_size", names[shown])
            self.apply_text_size()
        size = ctk.CTkSegmentedButton(body, values=list(names), font=self.f_body, command=set_size,
                                      selected_color=BLUE, selected_hover_color=BLUE_HI)
        size.set(t(self.cfg["text_size"] if self.cfg["text_size"] in SIZES else "Normal"))
        size.pack(fill="x", padx=16, pady=(0, 6))

        # ----- advanced, folded away -----
        adv = ctk.CTkFrame(body, fg_color=CARD, corner_radius=RADIUS)
        adv_btn = ctk.CTkButton(body, text=t("Advanced") + "  ▸", font=self.f_small, fg_color="transparent",
                                hover_color=GREY, text_color=MUTED, anchor="w", width=10)
        adv_btn.pack(padx=16, pady=6, anchor="w")

        def toggle():
            if adv.winfo_ismapped():
                adv.pack_forget()
                adv_btn.configure(text=t("Advanced") + "  ▸")
            else:
                adv.pack(fill="x", padx=16, pady=(0, 8), after=adv_btn)
                adv_btn.configure(text=t("Advanced") + "  ▾")
            fit_window()
            if adv.winfo_ismapped():  # scroll it into view
                win.after(50, lambda: body._parent_canvas.yview_moveto(1.0))
        adv_btn.configure(command=toggle)

        ctk.CTkLabel(adv, text=t("AI model"), font=self.f_small, text_color=MUTED).pack(padx=12, pady=(12, 0), anchor="w")
        auto = auto_tier(self.hw)
        labels = {"auto": t("Automatic ({label})", label=t(auto.label))}
        for m in TIERS:
            note = "" if fit(self.hw, m) is not None else t(", may be too big")
            labels[m.key] = f"{t(m.label)}: {m.need_gb:.0f} GB{note}"

        # every choice visible as its own button (a drop-down list could open behind the always-on-top window)
        choice = ctk.StringVar(value=self.cfg["model"] if self.cfg["model"] in labels else "auto")

        def set_model():
            if choice.get() != self.cfg["model"]:
                self.cfg.set("model", choice.get())
                self.reload_model()
                refresh()
        for key, label in labels.items():
            ctk.CTkRadioButton(adv, text=label, value=key, variable=choice, command=set_model, font=self.f_small,
                               text_color=TEXT, fg_color=PURPLE, hover_color=PURPLE_HI
                               ).pack(fill="x", padx=12, pady=(6, 0), anchor="w")

        info = ctk.CTkLabel(adv, text=self._info_text(), font=self.f_small, text_color=MUTED,
                            justify="left", anchor="w")
        info.pack(fill="x", padx=12, pady=(10, 12))
        adv.bind("<Configure>", lambda e: info._label.configure(wraplength=max(100, e.width - int(30 * self.scale))))

        def refresh():  # "Now using" follows loading / switching while Settings is open
            if not win.winfo_exists():
                return
            if info.cget("text") != (txt := self._info_text()):
                info.configure(text=txt)
            win.after(1000, refresh)
        refresh()


        def fit_window():  # as tall as the settings need, but never taller than the screen
            win.update_idletasks()
            room = self.root.winfo_screenheight() * 0.85 - close.winfo_reqheight() - 40
            px = min(body.winfo_reqheight(), room)
            k = ctk.ScalingTracker.get_widget_scaling(body)
            body.configure(height=max(150, px / k), width=min(body.winfo_reqwidth() + 10, self.root.winfo_screenwidth() * 0.9) / k)
        fit_window()

    def _info_text(self) -> str:
        llm = self.llm
        cur = llm.model.name if llm and llm.model else t("loading...")
        where = ("GPU" if llm.ngl else "CPU") if llm and llm.model else ""
        out = (t("This computer: {hw}", hw=self.hw.describe()) + "\n"
               + t("Kept free for other apps: {gb} GB", gb=f"{self.hw.headroom_gb:.0f}") + "\n"
               + t("Now using: {model}", model=f"{cur} {where}".rstrip()))
        try:
            want = llm.target() if llm and llm.model else None
        except Exception:
            want = None
        if want and want != llm.model:  # picked one that isn't downloaded yet
            out += "\n" + t("Switching to {model} once it has downloaded", model=want.name)
        return out


def run():
    App().root.mainloop()
