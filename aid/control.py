"""Keyboard actions the AI can propose: type text, press keys/shortcuts.

The model writes action tags in its reply, run in order. The first time the user is asked once
("yes" said or pressed); after that they just happen.
    [TYPE: hello there]     types the text
    [KEYS: ctrl+c]          presses a shortcut (keys joined with +)
    [RUN: command]          runs a shell command in the background (no terminal window); asked EVERY time
Code boxes ([CODE] ... [/CODE], or markdown ``` fences) stay in the shown text: the UI draws them, speech skips them.
The AI team and its rules: roles.py.
"""
import os
import platform
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass

from .i18n import t

MAC = platform.system() == "Darwin"
TAG = re.compile(r"\[RUN:[^\n]*(?:\]|$)|\[(TYPE|KEYS|SEARCH|LOOK)(?::\s*(.*?))?\]", re.S)  # tools (SEARCH/LOOK/RUN) never shown; RUN runs to the line's last ]
RUN_TAG = re.compile(r"\[RUN:[ \t]*(.+)\][ \t]*(?:\n|$)")  # finished: whole line written (commands may hold ] themselves)
PARTIAL_TAG = re.compile(r"\[(T(Y(P(E)?)?)?|K(E(Y(S)?)?)?|S(E(A(R(C(H)?)?)?)?)?|L(O(O(K)?)?)?|R(U(N)?)?|/?C(O(D(E)?)?)?|/)?(:[^\n]*)?$")  # tag still being written
FENCE = re.compile(r"```[^\n`]*\n?(.*?)(```|$)", re.S)  # markdown code -> [CODE] box
CODE = re.compile(r"\[CODE\][ \t]*\n?(.*?)(\n?[ \t]*\[/CODE\]|$)", re.S)  # open box (still streaming) runs to the end

KEY_ALIASES = {
    "control": "ctrl", "cmd": "command", "win": "win", "windows": "win", "super": "win",
    "option": "alt", "opt": "alt", "return": "enter", "esc": "escape", "del": "delete",
    "plus": "+", "minus": "-", "equals": "=", "pgup": "pageup", "pgdn": "pagedown", "arrowup": "up", "arrowdown": "down",
    "arrowleft": "left", "arrowright": "right", "spacebar": "space",
}
SAFE_KEYS = {
    "ctrl", "alt", "shift", "command", "win", "enter", "tab", "escape", "backspace", "delete", "space",
    "up", "down", "left", "right", "home", "end", "pageup", "pagedown", "printscreen",
    *[f"f{i}" for i in range(1, 13)], *"abcdefghijklmnopqrstuvwxyz0123456789",
    *list("`-=[];',./\\"), "+",
}
NICE = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "command": "Cmd", "win": "Windows key",
        "enter": "Enter", "tab": "Tab", "escape": "Esc", "backspace": "Backspace", "delete": "Delete",
        "space": "Space"}


@dataclass
class Action:
    kind: str     # "type" or "keys"
    value: object  # str for type, list[str] for keys

    def describe(self) -> str:
        if self.kind == "type":
            v = self.value if len(self.value) <= 80 else self.value[:77] + "..."
            return t('Type "{v}"', v=v)
        return t("Press {keys}", keys=" + ".join(NICE.get(k, k.upper() if len(k) == 1 else k.title()) for k in self.value))


def parse_keys(combo: str):
    keys = []
    for k in re.split(r"\s*\+\s*(?=.)", combo.strip().lower()):
        k = KEY_ALIASES.get(k, k)
        if k not in SAFE_KEYS:
            return None
        keys.append(k)
    return keys or None


ASKED_TO_TYPE = re.compile(r"\b(type|typ|write|enter|fill|put|paste|spell|run|search|go to|open"  # en
                           r"|escrib\w*|tecle\w*|pon\w*|ingres\w*|rellen\w*|ejecut\w*|corre|busca\w*|abr\w*"  # es
                           r"|[ée]cri\w*|tape\w*|saisi\w*|mets|mettre|rempli\w*|ex[ée]cut\w*|lance\w*|cherche\w*|ouvr\w*"  # fr
                           r"|schreib\w*|tipp\w*|eingeb\w*|ausfüll\w*"                    # de
                           r"|escrev\w*|digit\w*|preench\w*|scriv\w*|inser\w*"            # pt, it
                           r"|schrijf\w*|invul\w*)\b", re.I)                               # nl
TYPE_WORDS_FOR = {"en", "es", "fr", "de", "pt", "it", "nl"}  # other languages: not checked (the card still asks)


CHIT_CHAT = re.compile(r"^\W*(hi|hello|hey|hiya|yo|good (morning|afternoon|evening|night)|thanks?( you)?|thank u|ok(ay)?|"
                       r"bye|goodbye|cool|great|nice|yes|no|hola|buenas|buenos días|gracias|adiós|bonjour|salut|"
                       r"bonsoir|merci|au revoir|d'accord|oui|non|sí)\b[\w\s,'’]{0,25}\W*$", re.I)
# the question is about what's on screen, or the AI asked for a screenshot instead of using [LOOK]
ABOUT_SCREEN = re.compile(r"\b(my screen|on (the )?screen|this (error|message|window|page|box|popup|pop-up|button|"
                          r"icon|warning)|what (do|should) i (click|press|do here)|what is this|what's this|see this|"
                          r"mi pantalla|en la pantalla|este (error|mensaje)|qué es esto|mon écran|à l'écran|"
                          r"ce (message|bouton)|cette (erreur|fenêtre)|qu'est-ce que c'est)\b", re.I)
WANTS_SCREEN = re.compile(r"screenshot|show my screen|see your screen|picture of your screen|captura|pantalla|écran", re.I)
# "run abc123" / "search for x" means pressing Enter at the end
SUBMIT = re.compile(r"\b(run|send|submit|search|go|enter|ejecut\w*|env[ií]a\w*|busca\w*|ex[ée]cut\w*|envoie\w*|"
                    r"cherche\w*|lance\w*)\b", re.I)
YES = re.compile(r"^\W*(yes|yeah|yep|yup|sure|ok(ay)?|do it|go ahead|please|allow|of course|sí|si|claro|vale|hazlo|"
                 r"adelante|oui|ouais|vas-y|allez-y|d'accord|bien sûr)\b.{0,40}$", re.I | re.S)
NO = re.compile(r"^\W*(no|nope|nah|don'?t|do not|cancel|stop|never|non|pas|nunca|cancela\w*|annule\w*)\b.{0,40}$",
                re.I | re.S)
LONE_KEYS = {"enter", "tab", "space", "escape", "backspace", "delete", "up", "down", "left", "right",
             "home", "end", "pageup", "pagedown"}


def parse(reply: str, user_text: str = "", strict: bool = True, current: str = "") -> list[Action]:
    """Actions from the reply. Offered rarely: never for a greeting or small talk (current = this message),
    a lone key like Enter only if the user named it, typing only if the user asked for something to be typed
    (checked when strict and we know the words for 'type' in their language)."""
    out = []
    reply = CODE.sub("", reply)  # a tag inside code is just code
    if current and CHIT_CHAT.match(current.strip()):
        return out
    may_type = not strict or not user_text or bool(ASKED_TO_TYPE.search(user_text))
    for kind, val in TAG.findall(reply):
        val = val.strip()
        if kind == "TYPE" and val and len(val) <= 2000 and may_type:
            out.append(Action("type", val))
        elif kind == "KEYS" and (keys := parse_keys(val)):
            if len(keys) == 1 and keys[0] in LONE_KEYS and user_text and \
                    not re.search(rf"\b{keys[0]}\b", user_text, re.I) and \
                    not (keys[0] == "enter" and SUBMIT.search(user_text)):  # "press Enter" out of nowhere
                continue
            out.append(Action("keys", keys))
    return out[:8]


def visible(reply: str) -> str:
    """Reply text without action tags (also hides a tag that is still streaming in). Code boxes stay."""
    text = FENCE.sub(lambda m: f"[CODE]\n{m.group(1)}" + ("\n[/CODE]" if m.group(2) else ""), reply)
    parts = segments(text)
    text = "".join(f"[CODE]\n{v.strip(chr(10)).rstrip()}\n[/CODE]\n" if code else TAG.sub("", v).replace("`", "")
                   for code, v in parts)  # a box still streaming in is shown closed
    return PARTIAL_TAG.sub("", text).rstrip()


def segments(text: str) -> list[tuple[bool, str]]:
    """[(is_code, text)]: prose and code boxes in order (last box may still be open)."""
    out, i = [], 0
    for m in CODE.finditer(text):
        out.append((False, text[i:m.start()]))
        out.append((True, m.group(1) if m.group(2) else PARTIAL_TAG.sub("", m.group(1))))
        i = m.end()
    out.append((False, text[i:]))
    return [x for x in out if x[0] or x[1].strip()] or [(False, "")]


def code_open(reply: str) -> bool:
    """A code box is still being written (reply = raw streamed text)."""
    ms = list(CODE.finditer(FENCE.sub(lambda m: "[CODE]" + m.group(1) + ("[/CODE]" if m.group(2) else ""), reply)))
    return bool(ms) and not ms[-1].group(2)


# looks like a command, code or a path: never read aloud, even when it slipped into the words
CODEISH = re.compile(r"`|^\s*\$ |\s--?[a-z][\w=-]*|\s\|\s*\w|\b(sudo|apt-get|winget|powershell|cmd\.exe|chmod|chown)\b|"
                     r"\b(apt|pip3?|npm|choco|brew) (install|remove|update|upgrade)\b|"
                     r"\b(rm|du|df|ls|cd|mkdir|grep|curl|wget|python3?|bash|cat|echo)\s+(-|~|/|\.|\$|\w+\.\w{1,4}\b)|"
                     r"[A-Za-z]:\\|(^|\s)~?/[\w.-]+/|\w+\(\)|https?://\S+|www\.\S+", re.M)


def speech(shown: str) -> str:
    """What is read aloud: the words, never the code (boxes, and any sentence that looks like code)."""
    words = "\n".join(v.strip() for code, v in segments(shown) if not code)
    return " ".join(x for x in re.split(r"(?<=[.!?:])\s+", words) if not CODEISH.search(x)) if CODEISH.search(words) \
        else words


def markdown(shown: str) -> str:
    """Code boxes as ``` fences (copying the chat)."""
    return CODE.sub(lambda m: f"```\n{m.group(1)}\n```", shown)


def type_text(text: str) -> None:
    import pyautogui

    if text.isascii():
        pyautogui.write(text, interval=0.01)
        return
    # non-ASCII (accents, other scripts): paste via clipboard
    import pyperclip

    pyperclip.copy(text)
    pyautogui.hotkey("command" if MAC else "ctrl", "v")


def run(action: Action) -> None:
    import pyautogui

    if action.kind == "type":
        type_text(action.value)
    else:
        pyautogui.hotkey(*action.value, interval=0.05)


# ---------- terminal commands: run hidden in the background, output goes back to the AI ----------
WIN = platform.system() == "Windows"
SHELL = "Windows Command Prompt (cmd)" if WIN else ("zsh/bash" if MAC else "bash")
RUN_TIMEOUT = 120   # seconds before a command is stopped
OUT_CHARS = 3000    # output kept for the AI


def run_command(cmd: str, cancelled=lambda: False) -> tuple[int, str]:
    """-> (exit code, output). No window, no stdin (a command waiting for input just times out).
    Stop / timeout kill it. Starts in the home folder."""
    kw = {"creationflags": 0x08000000} if WIN else {"start_new_session": True,  # CREATE_NO_WINDOW / own group
                                                    "executable": shutil.which("bash") or "/bin/sh"}
    p = subprocess.Popen(cmd, shell=True, cwd=os.path.expanduser("~"), stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kw)
    chunks = []
    reader = threading.Thread(target=lambda: chunks.append(p.stdout.read()), daemon=True)
    reader.start()
    end = time.monotonic() + RUN_TIMEOUT
    note = ""
    while p.poll() is None:
        if cancelled() or time.monotonic() > end:
            note = "\n(stopped)" if cancelled() else f"\n(stopped after {RUN_TIMEOUT} seconds)"
            _kill(p)
            break
        time.sleep(0.1)
    reader.join(2)
    raw = b"".join(c for c in chunks if c)
    out = raw.decode("utf-8", "replace")
    if WIN and "\ufffd" in out:  # cmd prints in the console code page
        import locale
        out = raw.decode(locale.getpreferredencoding(False), "replace")
    out = out.strip()
    if len(out) > OUT_CHARS:
        out = out[:OUT_CHARS // 3] + "\n...\n" + out[-OUT_CHARS * 2 // 3:]
    return (p.returncode if p.returncode is not None else -1), (out + note).strip()


def _kill(p) -> None:
    try:
        if WIN:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True,
                           creationflags=0x08000000)
        else:
            import signal
            os.killpg(p.pid, signal.SIGKILL)
    except Exception:
        p.kill()
