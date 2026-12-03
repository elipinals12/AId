"""Saved chats: one JSON file per chat in the data folder. Screenshots stay in Pictures/AId; we keep the path.

Each message: role, text (what the screen shows), content (what the AI is given: text only, never the
image, so old chats reload fast), image (screenshot path or None).
"""
import json
import time
from pathlib import Path
from typing import Optional

from .paths import chats_dir


class Chat:
    def __init__(self, id: str = "", title: str = "", messages: Optional[list] = None, updated: float = 0):
        self.id = id or time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
        self.title = title
        self.messages = messages or []
        self.updated = updated or time.time()

    @property
    def history(self) -> list[dict]:
        """What the AI sees: the whole conversation as text."""
        return [{"role": m["role"], "content": m["content"]} for m in self.messages if m["role"] != "note"]

    def add(self, role: str, text: str, content: str, image: Optional[Path] = None) -> None:
        self.messages.append({"role": role, "text": text, "content": content,
                              "image": str(image) if image else None})
        if not self.title and role == "user":
            t = " ".join(text.split())
            self.title = t if len(t) <= 60 else t[:57] + "..."

    def save(self) -> None:
        self.updated = time.time()
        path = chats_dir() / f"{self.id}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"id": self.id, "title": self.title, "updated": self.updated,
                                   "messages": self.messages}, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)  # never leave a half-written file


def load(id: str) -> Chat:
    d = json.loads((chats_dir() / f"{id}.json").read_text(encoding="utf-8"))
    return Chat(d["id"], d.get("title", ""), d.get("messages", []), d.get("updated", 0))


def all_chats() -> list[Chat]:
    """Newest first. Broken files are skipped."""
    out = []
    for f in chats_dir().glob("*.json"):
        try:
            out.append(load(f.stem))
        except Exception:
            pass
    return sorted(out, key=lambda c: c.updated, reverse=True)


def delete(id: str) -> None:
    (chats_dir() / f"{id}.json").unlink(missing_ok=True)
