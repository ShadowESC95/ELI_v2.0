"""GGUF runtime report and preflight — portable, model-agnostic."""
from pathlib import Path

import pytest

from eli.cognition import model_load_diagnostics as mld
from eli.runtime import gguf_runtime_report as grr


def _language_model(p, arch):
    """A GGUF header of a language model: its architecture and a tokenizer (a file without one is no chat model)."""
    import struct
    kv = {"general.architecture": arch, "tokenizer.ggml.model": "gpt2"}
    with open(p, "wb") as f:
        f.write(b"GGUF" + struct.pack("<I", 3) + struct.pack("<Q", 0) + struct.pack("<Q", len(kv)))
        for k, v in kv.items():
            f.write(struct.pack("<Q", len(k)) + k.encode() + struct.pack("<I", 8) + struct.pack("<Q", len(v)) + v.encode())
    return p


def test_architecture_requires_modern_runtime_nemotron():
    assert mld.architecture_requires_modern_runtime("nemotron_h_moe") is True


def test_architecture_requires_modern_runtime_llama_legacy():
    assert mld.architecture_requires_modern_runtime("llama") is False
    assert mld.architecture_requires_modern_runtime("llama3") is False


def test_preflight_blocks_nemotron_on_old_runtime(monkeypatch, tmp_path):
    p = _language_model(tmp_path / "hybrid.gguf", "nemotron_h_moe")
    monkeypatch.setattr(mld, "installed_llama_version_tuple", lambda: (0, 3, 16))
    msg = mld.preflight_gguf_model(p)
    assert msg is not None
    assert "nemotron_h_moe" in msg
    assert "llama-cpp-python" in msg


def test_preflight_passes_on_modern_runtime(monkeypatch, tmp_path):
    p = _language_model(tmp_path / "hybrid.gguf", "nemotron_h_moe")
    monkeypatch.setattr(mld, "installed_llama_version_tuple", lambda: (0, 3, 35))
    assert mld.preflight_gguf_model(p) is None


def test_failure_log_report_mentions_executor_table(monkeypatch):
    monkeypatch.setattr(grr, "query_executor_failures", lambda limit=50: [])
    txt = grr.format_failure_log_report(limit=5)
    assert "agent.sqlite3" in txt
    assert "failures table" in txt
    assert "empty response after retry" in txt


def test_gguf_diagnostics_report_includes_runtime_version(monkeypatch):
    monkeypatch.setattr(mld, "installed_llama_version", lambda: "0.3.16")
    monkeypatch.setattr(mld, "installed_llama_version_tuple", lambda: (0, 3, 16))
    monkeypatch.setattr(mld, "gpu_pack_is_too_old", lambda: False)
    monkeypatch.setattr(
        "eli.runtime.deterministic_grounding_gate._inference_runtime_lines",
        lambda: "Inference runtime (live):",
    )
    txt = grr.format_gguf_diagnostics_report(question="nemotron")
    assert "llama-cpp-python: 0.3.16" in txt
    assert "unknown model architecture" in txt.lower() or "Common GGUF" in txt


def test_a_window_rounded_up_is_not_called_reduced(monkeypatch):
    """Asked for 14000, llama.cpp gave 14080 and the report said "reduced to fit VRAM"."""
    from eli.runtime import deterministic_grounding_gate as g
    monkeypatch.setattr(g, "_runtime_snapshot", lambda: {
        "model_name": "m.gguf", "provider": "gguf",
        "requested": {"n_ctx": 14000}, "effective": {"n_ctx": 14080, "n_gpu_layers": 9}})
    out = g._inference_runtime_lines()
    assert "14080" in out and "rounded up" in out and "reduced" not in out
