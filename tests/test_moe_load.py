"""A 20-minute launch (2026-10-03, RTX 2060 SUPER 8 GB, 32 GB RAM, Qwen3.6-35B-A3B Q4_K_M): the load hung. llama.cpp
put the 17.7 GB of expert tensors (kept in RAM by moe_offload) into pinned CUDA host memory, which stalled at 12 GB while
the machine swapped. With pinning off it repacked them instead (another 14.4 GB copy: 265 s, 1.6 tok/s). Reading them in
place from the file mapping: 2 s warm / 75 s cold, ~18 tok/s.
"""
import ctypes
import sys

import pytest



class _NewParams(ctypes.Structure):
    _fields_ = [("n_gpu_layers", ctypes.c_int), ("use_extra_bufts", ctypes.c_bool),
                ("no_host", ctypes.c_bool)]


class _OldParams(ctypes.Structure):
    _fields_ = [("n_gpu_layers", ctypes.c_int)]


def test_experts_are_neither_pinned_nor_repacked(monkeypatch):
    from eli.core.moe_offload import apply_zero_copy
    monkeypatch.delenv("ELI_MOE_PINNED_EXPERTS", raising=False)
    p = _NewParams(n_gpu_layers=40, use_extra_bufts=True, no_host=False)
    apply_zero_copy(p)
    assert p.no_host is True
    assert p.use_extra_bufts is False
    assert p.n_gpu_layers == 40


def test_an_older_build_without_the_fields_is_left_alone(monkeypatch):
    from eli.core.moe_offload import apply_zero_copy
    monkeypatch.delenv("ELI_MOE_PINNED_EXPERTS", raising=False)
    p = apply_zero_copy(_OldParams(n_gpu_layers=40))
    assert not hasattr(p, "no_host") and not hasattr(p, "use_extra_bufts")


def test_big_ram_machines_can_keep_llamacpp_defaults(monkeypatch):
    from eli.core.moe_offload import apply_zero_copy
    monkeypatch.setenv("ELI_MOE_PINNED_EXPERTS", "1")
    p = apply_zero_copy(_NewParams(use_extra_bufts=True, no_host=False))
    assert p.no_host is False and p.use_extra_bufts is True


@pytest.mark.parametrize("experts,blocks,expected", [(19, 40, 19), (40, 40, None), (None, 40, "no override")])
def test_the_model_is_built_with_the_experts_the_plan_keeps_in_ram(monkeypatch, experts, blocks, expected):
    """Experts of the first N layers stay in RAM as the plan says; all of them when N covers every
    layer; none when the plan keeps none (the window's own loader once ignored the setting)."""
    import contextlib
    from types import SimpleNamespace
    from eli.cognition import gguf_inference as gi
    from eli.core import moe_offload
    seen = []

    @contextlib.contextmanager
    def _override(layers=None):
        seen.append(layers)
        yield
    monkeypatch.setattr(moe_offload, "expert_offload_params", _override)
    monkeypatch.setitem(sys.modules, "llama_cpp", SimpleNamespace(Llama=lambda **kw: ("model", kw)))
    plan = SimpleNamespace(experts_in_ram=experts, blocks=blocks, n_gpu_layers=blocks + 1,
                           llama_kwargs=lambda: {"model_path": "m.gguf", "n_gpu_layers": blocks + 1})
    built = gi._new_llama(plan)
    assert built[0] == "model"
    assert seen == ([] if expected == "no override" else [expected])
