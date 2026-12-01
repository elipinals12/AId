"""Keyboard actions the AI can propose: type text, press keys/shortcuts.

The model writes action tags in its reply; nothing runs until the user presses "Yes, do it".
    [TYPE: hello there]     types the text
    [KEYS: ctrl+c]          presses a shortcut (keys joined with +)
"""
import platform
import re
from dataclasses import dataclass

MAC = platform.system() == "Darwin"
TAG = re.compile(r"\[(TYPE|KEYS):\s*(.*?)\]", re.S)
PARTIAL_TAG = re.compile(r"\[(T(Y(P(E)?)?)?|K(E(Y(S)?)?)?)?(:[^\]]*)?$")  # tag still being written

KEY_ALIASES = {
    "control": "ctrl", "cmd": "command", "win": "win", "windows": "win", "super": "win",
    "option": "alt", "opt": "alt", "return": "enter", "esc": "escape", "del": "delete",
    "pgup": "pageup", "pgdn": "pagedown", "arrowup": "up", "arrowdown": "down",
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
            return f'Type "{v}"'
        return "Press " + " + ".join(NICE.get(k, k.upper() if len(k) == 1 else k.title()) for k in self.value)


def parse_keys(combo: str):
    keys = []
    for k in re.split(r"\s*\+\s*(?=.)", combo.strip().lower()):
        k = KEY_ALIASES.get(k, k)
        if k not in SAFE_KEYS:
            return None
        keys.append(k)
    return keys or None


ASKED_TO_TYPE = re.compile(r"\b(type|typ|write|enter|fill|put|paste|spell|escrib\w*|tecle\w*|pon\w*|ingres\w*)\b", re.I)


def parse(reply: str, user_text: str = "") -> list[Action]:
    """Actions from the reply. Typing is only offered if the user asked for something to be typed."""
    out = []
    may_type = bool(ASKED_TO_TYPE.search(user_text)) or not user_text
    for kind, val in TAG.findall(reply):
        val = val.strip()
        if kind == "TYPE" and val and len(val) <= 2000 and may_type:
            out.append(Action("type", val))
        elif kind == "KEYS" and (keys := parse_keys(val)):
            out.append(Action("keys", keys))
    return out[:5]


def visible(reply: str) -> str:
    """Reply text without action tags (also hides a tag that is still streaming in)."""
    text = TAG.sub("", reply).replace("`", "")
    return PARTIAL_TAG.sub("", text).rstrip()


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
