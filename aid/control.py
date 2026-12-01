"""Keyboard actions the AI can propose: type text, press keys/shortcuts.

The model writes action tags in its reply, run in order. The first time the user is asked once
("yes" said or pressed); after that they just happen.
    [TYPE: hello there]     types the text
    [KEYS: ctrl+c]          presses a shortcut (keys joined with +)
"""
import platform
import re
from dataclasses import dataclass

from .i18n import t

MAC = platform.system() == "Darwin"
TAG = re.compile(r"\[(TYPE|KEYS|SEARCH|LOOK)(?::\s*(.*?))?\]", re.S)  # SEARCH/LOOK: tools run by the app, never shown
PARTIAL_TAG = re.compile(r"\[(T(Y(P(E)?)?)?|K(E(Y(S)?)?)?|S(E(A(R(C(H)?)?)?)?)?|L(O(O(K)?)?)?)?(:[^\]]*)?$")  # tag still being written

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
                    not (keys[0] == "enter" and (out or SUBMIT.search(user_text))):  # "press Enter" out of nowhere
                continue
            out.append(Action("keys", keys))
    return out[:8]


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
