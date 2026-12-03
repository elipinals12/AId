"""Detect how much memory the machine can give to a model, leaving headroom for normal use."""
import platform
import shutil
import subprocess
from dataclasses import dataclass

import psutil


@dataclass
class Hardware:
    ram_total_gb: float
    ram_free_gb: float
    gpu_gb: float      # usable GPU memory (NVIDIA free VRAM, or unified memory on Apple Silicon)
    unified: bool      # Apple Silicon: GPU memory IS system RAM
    threads: int

    @property
    def headroom_gb(self) -> float:
        # left free for OS, browser tabs, speech model: 4 GB or 25% of RAM, whichever is more
        return max(4.0, self.ram_total_gb * 0.25)

    @property
    def ram_budget_gb(self) -> float:
        # by total memory, not what happens to be free right now: the model file is mapped from disk, so
        # other apps' memory just gets shared (free RAM swings a lot and made AId pick a too-small model)
        return max(0.0, self.ram_total_gb - self.headroom_gb)

    @property
    def gpu_budget_gb(self) -> float:
        if self.unified:  # shares RAM with everything else
            return min(self.gpu_gb, self.ram_budget_gb)
        return max(0.0, self.gpu_gb - 1.0)  # 1 GB VRAM margin for the desktop

    def describe(self) -> str:
        if self.unified:
            gpu = ", Apple GPU"
        elif self.gpu_gb:
            gpu = f", GPU {self.gpu_gb:.0f} GB"
        else:
            gpu = ", no GPU"
        return f"{self.ram_total_gb:.0f} GB memory{gpu}, {self.threads} cores"


def _nvidia_free_gb() -> float:
    if not shutil.which("nvidia-smi"):
        return 0.0
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
        ).stdout.split()
        return max(float(x) for x in out) / 1024
    except Exception:
        return 0.0


def _gpu_offload_supported() -> bool:
    try:
        import llama_cpp
        return bool(llama_cpp.llama_supports_gpu_offload())
    except Exception:
        return False


def detect() -> Hardware:
    vm = psutil.virtual_memory()
    total, free = vm.total / 1e9, vm.available / 1e9
    unified = platform.system() == "Darwin" and platform.machine() == "arm64"
    if unified:
        gpu = total * 0.70  # Metal working-set limit
    elif _gpu_offload_supported():
        gpu = _nvidia_free_gb()
    else:
        gpu = 0.0
    threads = psutil.cpu_count(logical=False) or psutil.cpu_count() or 4
    return Hardware(total, free, gpu, unified, threads)
