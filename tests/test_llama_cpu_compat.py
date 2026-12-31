"""Whether the inference engine starts here, and what is said when it does not."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from eli.core import llama_cpu_compat as lcc
from tests import _tiny_engine
from tests._state_env import state_env

ROOT = Path(__file__).resolve().parents[1]


def _asked(tmp_path, starts: str, libs=("libggml-cpu.so",), **env):
    """`python -m eli.core.llama_cpu_compat preflight` with an engine whose llama_backend_init() does `starts`:
    (the answer, how often that engine was started until now)."""
    _tiny_engine.folder(tmp_path, starts="open(os.environ['STARTED'], 'a').write('x'); " + starts, libs=libs)
    got = subprocess.run([sys.executable, "-m", "eli.core.llama_cpu_compat", "preflight"], cwd=ROOT, capture_output=True,
                         text=True, timeout=120, env={**os.environ, **state_env(tmp_path / "state"), "ELI_CPU_PREFLIGHT": "1",
                                                      "PYTHONPATH": str(tmp_path), "STARTED": str(tmp_path / "started"), **env})
    started = tmp_path / "started"
    return (got.stdout.strip() if got.returncode else "ok"), len(started.read_text()) if started.is_file() else 0


@pytest.mark.skipif(sys.platform == "win32", reason="ends a process by a signal")
def test_an_engine_for_another_processor_is_said_and_started_once_per_build(tmp_path):
    """The packaged apps' engine was built again under the same version: a verdict kept by the version alone was kept
    for a build it never measured."""
    ends = "os.kill(os.getpid(), 4)"                                            # SIGILL, as the processor sends it
    said, started = _asked(tmp_path, ends)
    assert "missing an instruction" in said and "eli_env.py llama" in said and "--build" in said and started == 1
    assert _asked(tmp_path, ends) == (said, 1), "the answer is kept"
    assert _asked(tmp_path, "pass", libs=["libggml-cpu-x64.so"]) == ("ok", 2), "another build is started again"
    assert _asked(tmp_path, ends) == ("ok", 2)
    assert _asked(tmp_path, ends, libs=["libggml-cpu-icelake.so"], ELI_CPU_PREFLIGHT="0") == ("ok", 2)


def test_only_a_definite_answer_keeps_a_model_from_loading(tmp_path):
    """A file Windows refuses is said and not kept: allowing it changes nothing about the build."""
    assert _asked(tmp_path, "raise RuntimeError('something else')") == ("ok", 1)
    said, started = _asked(tmp_path, f"raise {_BLOCKED_BY_WINDOWS.partition(':')[0]}({_BLOCKED_BY_WINDOWS!r})")
    assert "Windows blocked" in said and started == 2
    assert _asked(tmp_path, "pass") == ("ok", 3)


def test_an_engine_is_told_apart_without_importing_it(tmp_path):
    _tiny_engine.folder(tmp_path, package="raise SystemExit('imported')")
    (tmp_path / "llama_cpp" / "lib").mkdir()
    before = lcc.runtime_identity(tmp_path / "llama_cpp")
    (tmp_path / "llama_cpp" / "lib" / "libggml-cpu-x64.so").write_bytes(b"xy")
    assert before and lcc.runtime_identity(tmp_path / "llama_cpp") != before
    assert lcc.runtime_identity(tmp_path / "nowhere") == ""


_BLOCKED_BY_WINDOWS = ("RuntimeError: Failed to load shared library 'C:\\ELI\\_internal\\llama_cpp\\lib\\llama.dll': "
                       "OSError: [WinError 4551] An Application Control policy has blocked this file")


def test_the_cause_is_told_from_what_loading_reported():
    assert lcc.runtime_failure(_BLOCKED_BY_WINDOWS) == "blocked"
    assert lcc.runtime_failure("OSError: [WinError 126] The specified module could not be found") == "missing"
    assert lcc.runtime_failure("OSError: [WinError 193] %1 is not a valid Win32 application") == "machine"
    assert lcc.runtime_failure("illegal instruction (prebuilt wheel CPU backend incompatible)") == "cpu"
    assert lcc.runtime_failure("timeout") == "other"
    assert 0xC000001D in lcc._ILLEGAL_INSTRUCTION_EXITS and -1073741795 in lcc._ILLEGAL_INSTRUCTION_EXITS
    title, text = lcc.runtime_failure_notice(_BLOCKED_BY_WINDOWS)
    assert "Windows blocked" in title and "processor" not in (title + text).lower()
    assert "Smart App Control" in text and "WinError 4551" in text
    assert "processor" in " ".join(lcc.runtime_failure_notice("illegal instruction")).lower()


@pytest.mark.parametrize("package,starts,said", [
    (f"raise RuntimeError({_BLOCKED_BY_WINDOWS!r})", "pass", "Windows blocked ELI's inference engine"),
    pytest.param("class Llama:\n    from_string = print\nLlamaGrammar = LogitsProcessorList = StoppingCriteriaList = Llama", "os.kill(os.getpid(), 4)", "missing an instruction", marks=pytest.mark.skipif(
        sys.platform == "win32", reason="ends a process by a signal")),
])
def test_eli_opens_with_an_engine_that_will_not_start_and_a_load_says_why(tmp_path, package, starts, said):
    """The window imports gguf_inference; a refused llama.dll raised from its import and ELI never opened."""
    _tiny_engine.folder(tmp_path, starts=starts, package=package)
    probe = ("import pathlib, sys\n"
             "import eli.cognition.gguf_inference as g\n"
             "from eli.cognition.model_load_diagnostics import ModelLoadError\n"
             "m = pathlib.Path(sys.argv[1]); m.write_bytes(b'GGUF' + bytes(64))\n"
             "g.get_model_path = lambda: m\n"
             "try:\n"
             "    g.load_model(force_reload=True)\n"
             "except ModelLoadError as e:\n"
             "    print('SAID', e)\n")
    env = {**os.environ, **state_env(tmp_path / "state"), "ELI_CPU_PREFLIGHT": "1",
           "PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    out = subprocess.run([sys.executable, "-c", probe, str(tmp_path / "m.gguf")], cwd=ROOT, env=env, capture_output=True,
                         text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    assert "SAID" in out.stdout and said in out.stdout


def test_smart_app_control_is_named_when_windows_records_it_on(monkeypatch):
    """Windows records Smart App Control's state; when it is on, the notice says that is what refused the
    engine rather than leaving the person to guess between it and a policy someone else set."""
    import sys
    import types
    monkeypatch.setattr(sys, "platform", "win32")

    class _Key:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    for value, state in ((1, "on"), (2, "evaluation"), (0, "off")):
        reg = types.SimpleNamespace(HKEY_LOCAL_MACHINE=0, OpenKey=lambda *a: _Key(),
                                    QueryValueEx=lambda key, name, v=value: (v, 4))
        monkeypatch.setitem(sys.modules, "winreg", reg)
        assert lcc.smart_app_control() == state
    monkeypatch.setattr(lcc, "smart_app_control", lambda: "on")
    assert "Smart App Control is on on this PC" in lcc.runtime_failure_notice(_BLOCKED_BY_WINDOWS)[1]
    monkeypatch.setattr(lcc, "smart_app_control", lambda: "")
    assert "or an Application Control policy" in lcc.runtime_failure_notice(_BLOCKED_BY_WINDOWS)[1]


def test_windows_refusals_are_not_also_shown_as_bad_image_boxes(monkeypatch):
    """Windows put up a "Bad Image" box for every attempt to load a library it refused, over ELI's own notice;
    the loader is told to report it to ELI instead, keeping the flags already set."""
    import sys
    import types
    calls = []
    k32 = types.SimpleNamespace(GetErrorMode=lambda: 0x0002, SetErrorMode=lambda mode: calls.append(mode))
    monkeypatch.setattr(sys, "platform", "win32")
    import ctypes
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(kernel32=k32), raising=False)
    lcc.quiet_loader_errors()
    assert calls == [0x0002 | 0x0001 | 0x8000]


def test_a_gpu_pack_windows_refused_is_not_called_fully_functional_on_the_processor():
    """When Windows blocks the pack, the first line (the one the window shows) says so."""
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "packaging" / "pyinstaller" / "eli_gpu_pack.py"
    spec = importlib.util.spec_from_file_location("_gp_for_test", path)
    gp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gp)
    said = gp._windows_refused("Traceback ...\n" + _BLOCKED_BY_WINDOWS + "\nmore")
    assert "WinError 4551" in said
    assert gp._windows_refused("ggml_cuda_init: no device") == ""


def test_a_pc_whose_windows_keeps_the_gpu_pack_off_is_told_so(monkeypatch):
    """With Smart App Control on, the first launch did not offer the GPU pack and said so only in the console: a 3B
    model took tens of seconds a reply on the processor of a PC with a graphics card, and nothing said why. What
    stops the pack is said where the pack is offered; nothing is said when nothing stops it."""
    for state in ("off", "evaluation", ""):
        monkeypatch.setattr(lcc, "smart_app_control", lambda s=state: s)
        assert lcc.gpu_pack_blocked() == ""
    monkeypatch.setattr(lcc, "smart_app_control", lambda: "on")
    why = lcc.gpu_pack_blocked()
    assert "Smart App Control is on" in why and "processor" in why and lcc.SAC_WHERE in why
    assert lcc.SAC_WHERE in lcc.runtime_failure_notice(_BLOCKED_BY_WINDOWS)[1]
