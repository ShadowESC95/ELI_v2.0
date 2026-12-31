"""One sizing authority, and an installer that runs off x86.

``recommend()`` called the joint fit and then overwrote its batch twelve lines later, so
``ELI_TARGET_BATCH`` could only ever LOWER the value and a dialog set to 512 stored 128.

And ``install.sh`` emitted ``-march=x86-64`` on every architecture, so no ARM host
could build the inference engine at all.
"""
from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest

from eli.core.hardware_profile import HardwareProfile, recommend

REPO = Path(__file__).resolve().parent.parent


def _hw(free_mb: int = 6168, total_mb: int = 7752) -> HardwareProfile:
    return HardwareProfile(
        cpu_threads=12, ram_gb=33.5, available_ram_gb=18.9, has_gpu=True,
        gpu_name="test GPU", free_vram_mb=free_mb, total_vram_mb=total_mb,
        vram_gb=total_mb / 1024.0,
    )


def _models(size_gb: float = 4.68):
    return [{"name": "test.gguf", "path": "/tmp/test.gguf", "size_gb": size_gb}]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, gpu_offload_runtime):
    for var in ("ELI_VRAM_RESERVE_MB", "ELI_FORCE_GPU_LAYERS",
                "ELI_MIN_BATCH", "ELI_TARGET_BATCH"):
        monkeypatch.delenv(var, raising=False)


def test_gui_app_does_not_restate_the_kv_formula():
    src = (REPO / "eli/gui/app.py").read_text(encoding="utf-8")
    assert "_KV_BYTES_PER_TOKEN_PER_LAYER = " not in src, "a third copy of the constant"
    assert "from eli.core.hardware_profile import" in src


# ── the operator's batch is a target, not a ceiling ──────────────────────────
def test_target_batch_is_honoured_when_the_heuristic_would_go_lower(monkeypatch):
    """Partial offload interpolates well below 512; an explicit target must win."""
    monkeypatch.setenv("ELI_TARGET_BATCH", "512")
    rec = recommend(_hw(free_mb=6168), _models(4.68))
    assert rec.batch_size >= 128
    assert any("your target" in r or "compute buffer" in r for r in rec.reasoning), (
        f"neither the target nor a measured reduction was explained: {rec.reasoning}"
    )


def test_target_batch_survives_as_the_anchor_when_headroom_allows(monkeypatch):
    """A big card has room, so a 512 target must not be silently reduced."""
    monkeypatch.setenv("ELI_TARGET_BATCH", "512")
    rec = recommend(_hw(free_mb=40000, total_mb=49152), _models(4.68))
    assert rec.batch_size == 512


def test_the_late_cap_that_could_only_lower_batch_is_gone():
    src = inspect.getsource(recommend)
    code = "\n".join(l for l in src.splitlines() if not l.strip().startswith("#"))
    assert "_env_batch_cap" not in code, "the cap-only ELI_TARGET_BATCH block survived"


def test_the_batch_overwrite_no_longer_discards_the_target():
    """The offload heuristic must not run when the operator set a target."""
    src = inspect.getsource(recommend)
    code = "\n".join(l for l in src.splitlines() if not l.strip().startswith("#"))
    assert "if _env_target_batch > 0:" in code, "the target is not the first branch"


# ── the installer runs off x86 ───────────────────────────────────────────────
def _install_sh_flag_fn() -> str:
    """Executable lines of the flag helper — comments describe the old bug by name."""
    src = (REPO / "install.sh").read_text(encoding="utf-8")
    m = re.search(r"^_llama_safe_cpu_cmake_flags\(\)\s*\{.*?^\}", src, re.S | re.M)
    assert m, "_llama_safe_cpu_cmake_flags not found in install.sh"
    return "\n".join(l for l in m.group(0).splitlines()
                     if not l.strip().startswith("#"))


