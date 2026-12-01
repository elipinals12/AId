"""Tiny JSON settings file. Missing/corrupt file = defaults."""
import json

from .paths import config_dir

DEFAULTS = {
    "speak": True,         # read answers aloud
    "screen_mode": False,  # beta: vision model + "Show my screen" button
    "text_size": 1,        # 0 normal, 1 large, 2 extra large
    "model": "auto",       # "auto" or a tier key from models.TIERS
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
