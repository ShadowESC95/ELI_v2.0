"""Keep a mixture-of-experts model's expert tensors in RAM and everything else on the GPU.

An MoE model uses a few of its experts per token, and the experts are most of the file. Putting whole layers on a small
GPU wastes it: the layers that fit carry mostly idle experts. Putting every layer's attention and shared weights on the GPU
and leaving the experts in system memory keeps the parts every token needs on the fast side.

Measured on an RTX 2060 SUPER (8 GB) with Qwen3.6-35B-A3B Q4_K_M, 1,500-token prompt: 8 GPU layers gave 71 tok/s prompt
and 8.3 tok/s generation; all layers with experts in RAM gave 125 tok/s and 21.8 tok/s, and loaded 13 times faster.

llama-cpp-python does not expose llama.cpp's tensor buffer overrides, so the model parameters are patched while the model
is constructed. Modes (setting `moe_expert_offload` or ELI_MOE_EXPERT_OFFLOAD):
- auto (default): every layer on the GPUs, with the experts of only as many layers in RAM as the memory free there
  requires (eli/core/load_plan.py measures it), none when the whole model fits;
- all: the experts of every layer in RAM whatever the GPUs have free. It frees VRAM for context and costs speed: the
  experts then run on the processor. Chosen by name only ("All experts in RAM" in the start-up window);
- off: split by layers.
A saved "on" (the start-up window's old name, offered as "experts in RAM, all layers on the GPU") is read as auto,
which is what that text described.
"""
from __future__ import annotations

import contextlib
import ctypes
import os
import threading
from pathlib import Path
from typing import Any, Dict, Iterator, Optional

from eli.utils.log import get_logger

log = get_logger(__name__)

EXPERT_PATTERN = rb"blk\.\d+\.ffn_(up|down|gate|gate_up)_exps"
_DEFAULT_EXPERT_FRACTION = 0.90
_patch_lock = threading.RLock()


MODES = ("auto", "all", "off")


def mode() -> str:
    """auto, all or off (see the module's text); anything else, "on" included, is auto."""
    raw = (os.environ.get("ELI_MOE_EXPERT_OFFLOAD") or "").strip().lower()
    if not raw:
        try:
            from eli.core.runtime_settings import load_settings
            raw = str((load_settings() or {}).get("moe_expert_offload") or "").strip().lower()
        except Exception:
            raw = ""
    return raw if raw in MODES else "auto"


def expert_fraction() -> float:
    try:
        return min(0.98, max(0.5, float(os.environ.get("ELI_MOE_EXPERT_FRACTION", _DEFAULT_EXPERT_FRACTION))))
    except ValueError:
        return _DEFAULT_EXPERT_FRACTION


def profile(model_path: Optional[str]):
    try:
        from eli.cognition.model_load_diagnostics import gguf_model_profile
        return gguf_model_profile(model_path) if model_path else None
    except Exception:
        log.debug("moe: model profile unavailable", exc_info=True)
        return None


def plan(model_path: Optional[str], model_size_gb: float, *, free_vram_mb: int, available_ram_gb: float,
         reserve_mb: int = 700, gpu_supported: bool = True) -> Optional[Dict[str, Any]]:
    """The expert-offload plan for this model on this machine, or None to load it the ordinary way."""
    m = mode()
    if m == "off" or not gpu_supported or int(free_vram_mb) <= 0:
        return None
    prof = profile(model_path)
    if prof is None or not getattr(prof, "is_moe", False):
        return None
    size_mb = float(model_size_gb) * 1024.0
    if m == "auto" and size_mb + int(reserve_mb) <= int(free_vram_mb):
        return None
    experts_gb = float(model_size_gb) * expert_fraction()
    resident_gb = float(model_size_gb) - experts_gb
    try:
        from eli.core import gguf_sizes
        w = gguf_sizes.weights(model_path)
        if w is not None and w.experts_total > 0:
            # the file's own tensor sizes; the fraction is only for a file whose table cannot be read
            experts_gb = w.experts_total / 1024 ** 3
            resident_gb = w.resident_total / 1024 ** 3
    except Exception:
        log.debug("moe: tensor sizes unreadable", exc_info=True)
    if float(available_ram_gb) < experts_gb * 0.75:
        return None
    return {"resident_gb": round(resident_gb, 2), "experts_gb": round(experts_gb, 2),
            "layers": int(prof.block_count or 0)}


def _zero_copy_experts_wanted() -> bool:
    return (os.environ.get("ELI_MOE_PINNED_EXPERTS") or "").strip().lower() not in {"1", "true", "yes", "on"}


def apply_zero_copy(params: Any) -> Any:
    """Read the expert tensors straight from the file mapping: no pinned copy, no repack.

    Newer llama.cpp (the 0.3.35 GPU pack) puts CPU-side weights in the GPU backend's
    pinned host buffer (CUDA_Host) and, failing that, repacks them into a CPU layout.
    Both COPY the experts. Live, 2026-10-03, Qwen3.6-35B-A3B on 32 GB RAM with the
    RTX 2060 SUPER: pinning 17.7 GB stalled the load at 12 GB RSS while the system
    swapped (14 minutes, never finished); repack (14.4 GB) loaded in 265 s and
    generated 1.6 tok/s; neither loaded in 18 s and generated 18.3 tok/s.
    ELI_MOE_PINNED_EXPERTS=1 keeps llama.cpp's default, for machines with RAM to spare.
    Fields an older build doesn't have are left alone.
    """
    if not _zero_copy_experts_wanted():
        return params
    fields = {f[0] for f in getattr(type(params), "_fields_", ())}
    if "no_host" in fields:
        params.no_host = True
    if "use_extra_bufts" in fields:
        params.use_extra_bufts = False
    return params


def expert_pattern(layers: Optional[int] = None) -> bytes:
    """The tensor-name pattern for the experts of every layer, or of the first `layers` layers only."""
    if layers is None:
        return EXPERT_PATTERN
    numbers = "|".join(str(i) for i in range(max(0, int(layers))))
    return rb"blk\.(" + numbers.encode("ascii") + rb")\.ffn_(up|down|gate|gate_up)_exps"


_tables: Dict[Optional[int], Any] = {}


def override_table(layers: Optional[int] = None):
    """llama.cpp's tensor buffer override list that keeps these experts in system memory (a ctypes
    array, kept alive for the process: llama.cpp reads it whenever a model loads)."""
    with _patch_lock:
        if layers in _tables:
            return _tables[layers]
        import llama_cpp
        from llama_cpp import _ctypes_extensions as ext
        base = ext.load_shared_library("ggml-base", Path(llama_cpp.__file__).resolve().parent / "lib")
        base.ggml_backend_cpu_buffer_type.restype = ctypes.c_void_p
        cpu = base.ggml_backend_cpu_buffer_type()

        class _Override(ctypes.Structure):
            _fields_ = [("pattern", ctypes.c_char_p), ("buft", ctypes.c_void_p)]

        table = (_Override * 2)(_Override(expert_pattern(layers), cpu), _Override(None, None))
        _tables[layers] = table
        return table


@contextlib.contextmanager
def expert_offload_params(layers: Optional[int] = None) -> Iterator[None]:
    """While a model is constructed, its parameters carry the override that puts expert tensors in
    system memory: every layer's, or the first `layers` layers' (the rest stay on the GPUs)."""
    from llama_cpp import llama_cpp as lc
    table = override_table(layers)
    with _patch_lock:
        original = lc.llama_model_default_params

        def patched():
            params = original()
            params.tensor_buft_overrides = ctypes.cast(table, ctypes.c_void_p)
            return apply_zero_copy(params)
        lc.llama_model_default_params = patched
        try:
            yield
        finally:
            lc.llama_model_default_params = original
