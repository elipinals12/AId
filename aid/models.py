"""Six model tiers and the 'best that fits with headroom' picker."""
from dataclasses import dataclass
from typing import Optional

from .hardware import Hardware


@dataclass(frozen=True)
class Model:
    name: str
    repo: str
    file: str
    size_gb: float
    mmproj: Optional[str] = None  # vision projector file, same repo
    mmproj_gb: float = 0.0

    @property
    def vision(self) -> bool:
        return self.mmproj is not None

    @property
    def need_gb(self) -> float:
        # weights + projector, 15% overhead, plus room for context / image tokens
        return (self.size_gb + self.mmproj_gb) * 1.15 + (2.5 if self.vision else 1.0)


def _text(b, size):
    return Model(f"Qwen2.5 {b}", f"bartowski/Qwen2.5-{b}-Instruct-GGUF", f"Qwen2.5-{b}-Instruct-Q4_K_M.gguf", size)


def _vision(b, size):
    return Model(f"Qwen2.5-VL {b}", f"unsloth/Qwen2.5-VL-{b}-Instruct-GGUF", f"Qwen2.5-VL-{b}-Instruct-Q4_K_M.gguf",
                 size, "mmproj-F16.gguf", 1.4)


VL3, VL7, VL32, VL72 = _vision("3B", 1.93), _vision("7B", 4.68), _vision("32B", 19.85), _vision("72B", 47.42)


@dataclass(frozen=True)
class Tier:
    key: str
    label: str
    text: Model
    vision: Model  # used in screen mode

    def model(self, vision: bool) -> Model:
        return self.vision if vision else self.text


# smallest -> biggest. All Q4_K_M GGUF, Apache-2.0 / Qwen licence.
TIERS = [
    Tier("tiny",   "Tiny (fastest)",      _text("1.5B", 0.99), VL3),
    Tier("small",  "Small",               _text("3B", 1.93),   VL3),
    Tier("medium", "Medium",              _text("7B", 4.68),   VL7),
    Tier("large",  "Large",               _text("14B", 8.99),  VL7),
    Tier("xl",     "Extra large",         _text("32B", 19.85), VL32),
    Tier("huge",   "Huge (smartest)",     _text("72B", 47.42), VL72),
]
BY_KEY = {t.key: t for t in TIERS}


def fit(hw: Hardware, m: Model) -> Optional[int]:
    """n_gpu_layers if it fits (-1 = all on GPU, 0 = CPU), else None."""
    if m.need_gb <= hw.gpu_budget_gb:
        return -1
    if not hw.unified and m.need_gb <= hw.ram_budget_gb:
        return 0
    return None


def cpu_cap(hw: Hardware) -> int:
    """On CPU only, bigger than this is painfully slow to read along with."""
    return TIERS.index(BY_KEY["large" if hw.threads >= 8 else "medium"])


def auto_tier(hw: Hardware, vision: bool) -> Tier:
    best = TIERS[0]
    for i, t in enumerate(TIERS):
        ngl = fit(hw, t.model(vision))
        if (ngl == -1 or (ngl == 0 and i <= cpu_cap(hw))) and t.model(vision) != best.model(vision):
            best = t  # tiers sharing a vision model: keep the first (lower) label
    return best


def plan(hw: Hardware, vision: bool, choice: str) -> list[tuple[Model, int]]:
    """[(model, n_gpu_layers)] to try in order. Loader walks down until one loads."""
    start = BY_KEY.get(choice) or auto_tier(hw, vision)
    out, seen = [], set()
    for t in reversed(TIERS[: TIERS.index(start) + 1]):
        m = t.model(vision)
        if m in seen:
            continue
        seen.add(m)
        ngl = fit(hw, m)
        out.append((m, 0 if ngl is None else ngl))  # manual pick that doesn't "fit": still try, on CPU
    return out


def whisper_size(hw: Hardware) -> str:
    if hw.ram_total_gb >= 32:
        return "medium"
    if hw.ram_total_gb >= 12:
        return "small"
    return "base"
