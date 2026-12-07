"""Tiny JSON settings file. Missing/corrupt file = defaults."""
import json

from .paths import config_dir

DEFAULTS = {
    "language": "",        # "en" / "es" / "fr"; "" = take the computer's language on first launch
    "speak": True,         # read answers aloud
    "voice_mode": True,    # hands-free: listen on start and after every answer, send after 5 s of quiet
    "voice_speed": 1.0,    # 0.25 - 3, in 0.25 steps
    "allow_keys": False,   # said yes once to the AI pressing keys / typing
    "allow_look": False,   # said yes once to the AI looking at the screen
    "web": True,           # search the web when a question needs fresh facts
    "double_check": True,  # the Checker reads every answer before it's spoken (a little slower)
    "text_size": "Normal", # Small / Normal / Large / Extra large
    "model": "auto",       # "auto" or a tier key from models.TIERS
    "side": "right",       # window docked to the left or right edge of the screen
    "width": 0,            # window width in px; 0 = automatic
}


class Settings(dict):
    def __init__(self):
        super().__init__(DEFAULTS)
        self.path = config_dir() / "settings.json"
        try:
            saved = json.loads(self.path.read_text())
            self.update({k: v for k, v in saved.items() if k in DEFAULTS})
        except Exception:
            pass

    def set(self, key, value):
        self[key] = value
        try:
            self.path.write_text(json.dumps(self, indent=1))
        except Exception:
            pass
