"""Model sizes and the 'best that fits with headroom' picker.

One model does everything: Qwen2.5-VL reads text AND screenshots, so the screen button is instant
(no second model, no swapping). It comes in 4 sizes.
"""
from dataclasses import dataclass
from typing import Optional

from .hardware import Hardware


@dataclass(frozen=True)
class Model:
    key: str
    label: str
    name: str
    repo: str
    file: str
    size_gb: float
    mmproj: str = "mmproj-F16.gguf"  # vision projector ("eyes"), same repo
    mmproj_gb: float = 1.4

    @property
    def need_gb(self) -> float:
        # weights + eyes, 10% overhead, plus context cache and room for one screenshot
        return (self.size_gb + self.mmproj_gb) * 1.10 + 1.5


def _vl(key, label, b, size):
    return Model(key, label, f"Qwen2.5-VL {b}", f"unsloth/Qwen2.5-VL-{b}-Instruct-GGUF",
                 f"Qwen2.5-VL-{b}-Instruct-Q4_K_M.gguf", size)


# smallest -> biggest. Q4_K_M GGUF, Qwen licence.
TIERS = [
    _vl("small",  "Small (fastest)", "3B", 1.93),
    _vl("medium", "Medium",          "7B", 4.68),
    _vl("large",  "Large",           "32B", 19.85),
    _vl("huge",   "Huge (smartest)", "72B", 47.42),
]
BY_KEY = {t.key: t for t in TIERS}
CPU_MAX = "medium"  # on CPU only, bigger is painfully slow to read along with


def downloaded(m: Model) -> bool:
    from .download import cached

    return cached(m.repo, m.file) and cached(m.repo, m.mmproj)


def fit(hw: Hardware, m: Model) -> Optional[int]:
    """n_gpu_layers if it fits (-1 = all on GPU, 0 = CPU), else None."""
    if m.need_gb <= hw.gpu_budget_gb:
        return -1
    if not hw.unified and m.need_gb <= hw.ram_budget_gb:
        return 0
    return None


def auto_tier(hw: Hardware) -> Model:
    best = TIERS[0]
    for i, m in enumerate(TIERS):
        ngl = fit(hw, m)
        if ngl == -1 or (ngl == 0 and i <= TIERS.index(BY_KEY[CPU_MAX])):
            best = m
    return best


def plan(hw: Hardware, choice: str) -> list[tuple[Model, int]]:
    """[(model, n_gpu_layers)] to try in order. Loader walks down until one loads."""
    start = BY_KEY.get(choice) or auto_tier(hw)
    out = []
    for m in reversed(TIERS[: TIERS.index(start) + 1]):
        ngl = fit(hw, m)
        out.append((m, 0 if ngl is None else ngl))  # manual pick that doesn't "fit": still try, on CPU
    return out


def whisper_size(hw: Hardware) -> str:
    """CPU speech model: 'small' is the sweet spot; 'medium' is ~3x slower for little gain."""
    if hw.ram_total_gb >= 12 and hw.threads >= 6:
        return "small"
    return "base"
