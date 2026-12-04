"""Tests for llama-cpp CPU compatibility probing."""
from __future__ import annotations

from eli.core import llama_cpu_compat as lcc


def test_i7_8700_does_not_trust_prebuilt_wheel(monkeypatch):
    flags = (
        "flags\t\t: fpu vme de pse tsc msr pae mce cx8 apic sep mtrr pge mca cmov "
        "pat pse36 clflush dts acpi mmx fxsr sse sse2 ss ht tm pbe syscall nx pdpe1gb "
        "rdtscp lm constant_tsc art arch_perfmon pebs bts rep_good nopl xtopology "
        "nonstop_tsc cpuid aperfmperf pni pclmulqdq dtes64 monitor ds_cpl vmx smx est "
        "tm2 ssse3 sdbg fma cx16 xtpr pdcm pcid sse4_1 sse4_2 x2apic movbe popcnt "
        "tsc_deadline_timer aes xsave avx f16c rdrand lahf_lm abm 3dnowprefetch "
        "cpuid_fault epb pti ssbd ibrs ibpb stibp tpr_shadow flexpriority ept vpid "
        "ept_ad fsgsbase tsc_adjust bmi1 avx2 smep bmi2 erms invpcid mpx rdseed adx "
        "smap clflushopt intel_pt xsaveopt xsavec xgetbv1 xsaves dtherm ida arat pln "
        "pts hwp hwp_notify hwp_act_window hwp_epp vnmi md_clear flush_l1d arch_capabilities"
    )

    class _FakePath:
        def read_text(self, **_kw):
            return f"model name\t: Intel(R) Core(TM) i7-8700\n{flags}\n"

    monkeypatch.setattr(lcc, "Path", lambda *_a, **_k: _FakePath())
    assert lcc.cpu_supports_prebuilt_llama_wheel() is False


def test_alder_lake_trusts_prebuilt_wheel(monkeypatch):
    flags = "flags\t\t: fpu avx avx2 avx_vnni sse4_2"

    class _FakePath:
        def read_text(self, **_kw):
            return flags

    monkeypatch.setattr(lcc, "Path", lambda *_a, **_k: _FakePath())
    assert lcc.cpu_supports_prebuilt_llama_wheel() is True


def test_safe_cmake_flags_use_avx2_baseline(monkeypatch):
    flags = "flags\t\t: fpu avx avx2 sse4_2"

    class _FakePath:
        def read_text(self, **_kw):
            return flags

    monkeypatch.setattr(lcc, "Path", lambda *_a, **_k: _FakePath())
    out = lcc.safe_source_cmake_flags()
    assert "x86-64-v3" in out
    assert "GGML_NATIVE=OFF" in out


def test_linux_installer_probes_cpu_before_cuda_wheel():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[1] / "install.sh").read_text(encoding="utf-8")
    assert "_cpu_trusts_prebuilt_llama_wheel" in text
    nvidia = text[text.index("# NVIDIA."):]
    assert "skipping prebuilt CUDA llama-cpp wheel" in nvidia
    assert "CPU-safe source build" in nvidia or "CPU-safe flags" in nvidia


def test_startup_probes_llama_before_launch():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[1] / "scripts" / "eli_startup.sh").read_text(
        encoding="utf-8"
    )
    assert "llama_backend_init" in text
    assert "repairing CPU backend" in text


# ── preflight: report an incompatible CPU instead of dying with SIGILL ─────────

import pytest as _pytest


@_pytest.fixture
def _preflight_env(tmp_path, monkeypatch):
    monkeypatch.setenv("ELI_CPU_PREFLIGHT", "1")
    monkeypatch.setattr(lcc, "_cache_file", lambda: tmp_path / "smoke.json")
    monkeypatch.setattr(lcc, "_memo", {})
    return tmp_path


def test_illegal_instruction_blocks_with_a_plain_message(_preflight_env, monkeypatch):
    monkeypatch.setattr(lcc, "runtime_smoke_test", lambda **k: (False, "illegal instruction (x)"))
    msg = lcc.preflight_runtime()
    assert msg and "missing an instruction" in msg


def test_a_healthy_runtime_passes(_preflight_env, monkeypatch):
    monkeypatch.setattr(lcc, "runtime_smoke_test", lambda **k: (True, "ok"))
    assert lcc.preflight_runtime() is None


def test_an_inconclusive_failure_never_blocks(_preflight_env, monkeypatch):
    for detail in ("timeout", "ImportError: libfoo", ""):
        monkeypatch.setattr(lcc, "_memo", {})
        monkeypatch.setattr(lcc, "runtime_smoke_test", lambda **k: (False, detail))
        assert lcc.preflight_runtime() is None


def test_the_verdict_is_cached_across_processes(_preflight_env, monkeypatch):
    calls = []
    monkeypatch.setattr(lcc, "runtime_smoke_test", lambda **k: calls.append(1) or (False, "illegal instruction"))
    first = lcc.preflight_runtime()
    monkeypatch.setattr(lcc, "_memo", {})          # a fresh process: memo empty, file present
    assert lcc.preflight_runtime() == first and len(calls) == 1


def test_it_can_be_switched_off(_preflight_env, monkeypatch):
    monkeypatch.setenv("ELI_CPU_PREFLIGHT", "0")
    monkeypatch.setattr(lcc, "runtime_smoke_test", lambda **k: (False, "illegal instruction"))
    assert lcc.preflight_runtime() is None


def test_the_gguf_loader_raises_instead_of_crashing(_preflight_env, monkeypatch, tmp_path):
    import eli.cognition.gguf_inference as gi
    model = tmp_path / "m.gguf"
    model.write_bytes(b"GGUF" + b"\0" * 64)
    monkeypatch.setattr(gi, "get_model_path", lambda: model)
    monkeypatch.setattr(lcc, "runtime_smoke_test", lambda **k: (False, "illegal instruction"))
    monkeypatch.setattr(gi, "_llm", None)
    from eli.cognition.model_load_diagnostics import ModelLoadError
    with _pytest.raises(ModelLoadError) as ei:
        gi.load_model(force_reload=True)
    assert "missing an instruction" in str(ei.value)


# What Windows reported on a PC whose CPU runs the engine: Smart App Control refused llama.dll.
_BLOCKED_BY_WINDOWS = ("RuntimeError: Failed to load shared library 'C:\\ELI\\_internal\\llama_cpp\\lib\\llama.dll': "
                       "OSError: [WinError 4551] An Application Control policy has blocked this file")


def test_the_cause_is_told_from_what_loading_reported():
    assert lcc.runtime_failure(_BLOCKED_BY_WINDOWS) == "blocked"
    assert lcc.runtime_failure("OSError: [WinError 126] The specified module could not be found") == "missing"
    assert lcc.runtime_failure("OSError: [WinError 193] %1 is not a valid Win32 application") == "machine"
    assert lcc.runtime_failure("illegal instruction (prebuilt wheel CPU backend incompatible)") == "cpu"
    assert lcc.runtime_failure("timeout") == "other"
    # Windows' own code for an instruction the processor lacks counts as one, signed or not
    assert 0xC000001D in lcc._ILLEGAL_INSTRUCTION_EXITS and -1073741795 in lcc._ILLEGAL_INSTRUCTION_EXITS
    title, text = lcc.runtime_failure_notice(_BLOCKED_BY_WINDOWS)
    assert "Windows blocked" in title and "processor" not in (title + text).lower()
    assert "Smart App Control" in text and "WinError 4551" in text
    assert "processor" in " ".join(lcc.runtime_failure_notice("illegal instruction")).lower()


def test_a_blocked_library_is_said_and_never_kept(_preflight_env, monkeypatch):
    """Allowing the file ends it with nothing about the build or the CPU changed, so the verdict is not cached."""
    monkeypatch.setattr(lcc, "runtime_smoke_test", lambda **k: (False, _BLOCKED_BY_WINDOWS))
    assert "Windows blocked" in (lcc.preflight_runtime() or "")
    monkeypatch.setattr(lcc, "runtime_smoke_test", lambda **k: (True, "ok"))
    assert lcc.preflight_runtime() is None


def test_eli_opens_when_the_engines_library_will_not_load(tmp_path):
    """The window imports gguf_inference; a refused llama.dll raised from its import and ELI never opened,
    though the notice before it said ELI would. Now it imports, and a load says why it cannot."""
    import os
    import subprocess
    import sys
    from pathlib import Path
    stub = tmp_path / "llama_cpp"
    stub.mkdir()
    (stub / "__init__.py").write_text(f"raise RuntimeError({_BLOCKED_BY_WINDOWS!r})\n", encoding="utf-8")
    repo = Path(__file__).resolve().parents[1]
    probe = (
        "import eli.cognition.gguf_inference as g\n"
        "assert g.Llama is None and 'WinError 4551' in g.RUNTIME_ERROR\n"
        "from eli.cognition.model_load_diagnostics import ModelLoadError\n"
        "import pathlib\n"
        f"m = pathlib.Path({str(tmp_path / 'm.gguf')!r}); m.write_bytes(b'GGUF' + bytes(64))\n"
        "g.get_model_path = lambda: m\n"
        "try:\n"
        "    g.load_model(force_reload=True)\n"
        "except ModelLoadError as e:\n"
        "    print('SAID', e)\n"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(tmp_path), str(repo)])}
    out = subprocess.run([sys.executable, "-c", probe], cwd=str(repo), env=env, capture_output=True, text=True,
                         timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    assert "SAID Windows blocked ELI's inference engine" in out.stdout
