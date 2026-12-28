"""One llama.cpp build per process, on every OS.

v2.5.0 crashed on launch wherever a GPU pack was installed:
  libllama.so: undefined symbol: ggml_rope_set_offset
The release resolved "llama-cpp-python>=0.2" to the newest upstream (0.3.36,
published 2026-10-01) while the GPU packs were built at 0.3.35. A pack and the
bundled runtime share native library names, so once one libggml is loaded it
serves both. Then the failed activation deleted the pack's verified marker.

Fixed at both ends: releases pin the bundled version to the packs', and at runtime
a pack is only activated, accepted as installed, or downloaded when it is the
bundled runtime's exact version.
"""
import json
import re
import sys
import types
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CONSTRAINTS = ROOT / "packaging" / "llama_cpp_constraints.txt"


def _pinned() -> str:
    pins = re.findall(r"^llama-cpp-python==(\S+)\s*$", CONSTRAINTS.read_text(), re.M)
    assert len(pins) == 1, pins
    return pins[0]


# ── the pin, everywhere it has to agree ──────────────────────────────────────

def test_release_builds_install_the_pinned_runtime():
    wf = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    assert any(f.endswith("/packaging/llama_cpp_constraints.txt") for f in wf["env"]["PIP_CONSTRAINT"].split())


def test_release_builds_keep_to_the_lock_and_every_job_writes_it_before_pip():
    """2.5.11's bundle took the newest PyAV, which refuses an argument faster-whisper 1.2.1 passes:
    every transcription in the packaged app failed. The build now installs under the lock."""
    wf = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    files = wf["env"]["PIP_CONSTRAINT"].split()
    # absolute: one step builds from a clean export of the committed tree, where this file is not
    assert "${{github.workspace}}/.build-constraints/lock.txt" in files
    for name, job in wf["jobs"].items():
        runs = [str(step.get("run") or "") for step in job.get("steps", [])]
        uses_pip = [i for i, r in enumerate(runs) if "pip " in r or "build_packages.sh" in r]
        if not uses_pip:
            continue
        writes = [i for i, r in enumerate(runs) if "lock_constraints.py .build-constraints/lock.txt" in r]
        assert writes and writes[0] < uses_pip[0], f"{name} runs pip before the lock constraints are written"


def test_the_lock_constraints_leave_out_only_what_the_build_tools_do_not_allow(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("lock_constraints", ROOT / "packaging" / "lock_constraints.py")
    lc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lc)
    lock = tmp_path / "lock.txt"
    lock.write_text('av==17.0.1\nsetuptools==81.0.0\nPillow==11.0.0\ncomtypes==1.4.17 ; sys_platform == "win32"\n')
    build = tmp_path / "build.txt"
    build.write_text("# tools\npyinstaller>=6.13,<7\nsetuptools>=70,<81\nPillow>=10.0\n")
    assert lc.constraints(lock, build) == ["av==17.0.1", "Pillow==11.0.0", 'comtypes==1.4.17 ; sys_platform == "win32"']
    real = lc.constraints(ROOT / "requirements.lock.txt", ROOT / "requirements-build.txt")
    assert any(x.startswith("av==") for x in real) and not any(x.startswith("setuptools==") for x in real)


def test_gpu_packs_are_built_at_the_pinned_version():
    """The packs and the bundles come from one source, whose version is the pin."""
    text = (ROOT / ".github/workflows/gpu-packs.yml").read_text()
    assert text.count('llama_src="$(python packaging/llama_source.py)"') == 2
    assert text.count('pip wheel "$llama_src"') == 2
    assert not re.search(r"llama-cpp-python==\d", text), "the version is read from the constraints, never written here"
    assert text.count("actions/checkout") == 3


def test_each_pack_is_checked_for_its_backends_library():
    """Every wheel carries include/ggml-vulkan.h, so a check for any name with "vulkan" in it passed a
    processor-only build as a Vulkan pack."""
    steps = [s for job in yaml.safe_load((ROOT / ".github/workflows/gpu-packs.yml").read_text())["jobs"].values()
             for s in job.get("steps", [])]
    sanity = [str(s["run"]) for s in steps if str(s.get("name", "")).startswith("Sanity")]
    vulkan = [run for run in sanity if "vulkan-*.whl" in run]
    assert len(vulkan) == 1 and 'endswith((".so", ".dll"))' in vulkan[0]


def test_a_published_pack_is_never_rebuilt_over():
    """2.5.31's tag rebuilt the Linux CUDA pack while installed apps were downloading it: half a file,
    then a 404, and the app went to the CPU. Only the packs a version does not have are built."""
    jobs = yaml.safe_load((ROOT / ".github/workflows/gpu-packs.yml").read_text())["jobs"]
    for name, backend in (("build", "vulkan"), ("build-cuda", "cuda")):
        assert jobs[name]["needs"] == "plan"
        assert jobs[name]["strategy"]["matrix"]["os"] == "${{ fromJSON(needs.plan.outputs.%s) }}" % backend
    text = (ROOT / ".github/workflows/gpu-packs.yml").read_text()
    assert "group: gpu-packs" in text and "cancel-in-progress: false" in text


@pytest.mark.parametrize("path, installs", [(".github/workflows/release.yml", 2), ("packaging/ci_linux_deps.sh", 1),
                                            (".github/workflows/cross-platform-smoke.yml", 1)])
def test_everything_that_installs_the_runtime_takes_it_from_that_source(path, installs):
    text = (ROOT / path).read_text()
    assert text.count('llama_src="$(python packaging/llama_source.py)"') == installs
    assert len(re.findall(r'(?:pip install|\bget) "\$llama_src"', text)) == installs
    assert "pip install llama-cpp-python" not in text


def test_the_linux_and_windows_apps_carry_cpu_code_for_each_processor_level():
    """Every release build sets SOURCE_DATE_EPOCH, which turns llama.cpp's tuning for the build machine
    off, and nothing else named a target: the bundled engine ran SSE2 code only on Linux and Windows
    (an embedding about 15 times slower than with AVX2). It now carries a CPU backend for each level of
    x86 instructions, and the bindings load the best this processor runs. The GPU packs keep their
    backends linked in."""
    flags = ("-DGGML_BACKEND_DL=ON", "-DGGML_CPU_ALL_VARIANTS=ON", "-DGGML_NATIVE=OFF")
    wf = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8"))
    runs = "\n".join(str(step.get("run") or "") for step in wf["jobs"]["build-windows"]["steps"])
    (line,) = [ln for ln in runs.splitlines() if 'pip install "$llama_src"' in ln]
    assert all(f in line for f in flags), line
    (line,) = [ln for ln in (ROOT / "packaging/ci_linux_deps.sh").read_text(encoding="utf-8").splitlines()
               if 'pip install "$llama_src"' in ln]
    assert all(f in line for f in flags), line
    assert "GGML_BACKEND_DL" not in (ROOT / ".github/workflows/gpu-packs.yml").read_text(encoding="utf-8")


def test_the_bindings_load_backends_kept_in_libraries_of_their_own():
    """A GGML_BACKEND_DL build keeps its backends in libraries llama.cpp looks for only beside the
    program, never in llama_cpp/lib: the bindings load them from there, and the build installs them."""
    src = _source_module()
    changes = {(f, old): new for f, old, new in src.BINDING_CHANGES}
    loads = changes[("llama_cpp/llama_cpp.py", "ctypes_function = ctypes_function_for_shared_library(_lib)\n")]
    assert "ggml_backend_load_all_from_path(os.fsencode(_base_path))" in loads and "ggml_backend_reg_count() == 0" in loads
    installs = changes[("CMakeLists.txt", "    llama_cpp_python_install_target(ggml-vulkan)\n")]
    assert "GGML_AVAILABLE_BACKENDS" in installs


def test_a_push_asks_for_no_more_mac_runners_than_github_gives_at_once():
    """GitHub gives about two Apple-silicon runners at a time; a push to main asked the smoke check for
    one per Python version (three), and the ones left waiting were dropped after fifteen minutes
    unstarted, a red cross each time. On a push macOS runs the Python the Mac app ships; the others run
    weekly and by hand."""
    wf = yaml.safe_load((ROOT / ".github/workflows/cross-platform-smoke.yml").read_text(encoding="utf-8"))
    matrix = wf["jobs"]["smoke"]["strategy"]["matrix"] if "smoke" in wf["jobs"] else \
        next(j["strategy"]["matrix"] for j in wf["jobs"].values() if "strategy" in j)
    app_python = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8"))["env"]["PYTHON_VERSION"]
    excluded = {str(e["python"]) for e in matrix.get("exclude") or []
                if "github.event_name == 'push'" in str(e.get("os")) and "macos-latest" in str(e.get("os"))}
    on_push = [v for v in matrix["python"] if str(v) not in excluded]
    assert on_push == [app_python], on_push
    triggers = wf.get("on") or wf.get(True)
    assert "schedule" in triggers, "the Mac combinations a push leaves out still run"


def test_the_mac_app_carries_cpu_code_for_the_processor_it_runs_on():
    """Every release job sets SOURCE_DATE_EPOCH, which turns llama.cpp's tuning for the build machine
    off, and nothing else named a target: the Mac's bundled engine was plain ARMv8.0, without the
    dot-product instructions ggml's quantised kernels use. Every arm64 Mac runs Apple M1's, and every Intel
    Mac on macOS 13 has AVX2."""
    wf = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8"))
    runs = "\n".join(str(step.get("run") or "") for step in wf["jobs"]["build-macos"]["steps"])
    (line,) = [ln for ln in runs.splitlines() if ln.rstrip().endswith('"$llama_src"')]
    assert "-DGGML_NATIVE=OFF ${{ matrix.engine }}" in line
    macs = {m["kind"]: m["engine"] for m in wf["jobs"]["build-macos"]["strategy"]["matrix"]["include"]}
    assert all(f"-DCMAKE_{c}_FLAGS=-mcpu=apple-m1" in macs["arm64"] and f"-DCMAKE_{c}_FLAGS=-march=x86-64-v3" in macs["intel"]
               for c in ("C", "CXX")) and "GGML_METAL" not in macs["arm64"]      # Metal and Accelerate as upstream sets them


@pytest.mark.parametrize("path", [".github/workflows/release.yml", "packaging/ci_linux_deps.sh"])
def test_the_runtime_goes_in_before_the_extra_that_asks_for_it(path):
    """Held to a version PyPI does not have, the llm extra only finds it already installed."""
    lines = (ROOT / path).read_text().splitlines()
    source = [i for i, line in enumerate(lines) if "packaging/llama_source.py" in line]
    extras = [i for i, line in enumerate(lines) if "REQUIRED_EXTRAS | tr" in line]
    assert len(source) == len(extras) and all(0 < e - s <= 2 for s, e in zip(source, extras))


def _source_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("llama_source", ROOT / "packaging" / "llama_source.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_pin_is_not_a_version_upstream_publishes_and_every_parser_reads_it():
    """Under upstream's number an installed pack of the old build would look current and be mixed in."""
    sys.path.insert(0, str(ROOT / "packaging" / "pyinstaller"))
    import eli_gpu_pack as gp
    pin = _source_module().pinned_version()
    assert pin == _pinned() and pin != "0.3.36"
    assert ".".join(str(n) for n in gp._ver_tuple(pin)) == pin
    assert re.fullmatch(r"\d+(?:\.\d+)+", pin)  # the wheel patterns in eli_gpu_pack stop at anything else


def test_a_download_is_tried_again_when_the_server_is_down_and_not_when_the_file_is_missing(monkeypatch):
    """One 504 from a download server ended the Linux job of a release."""
    from urllib.error import HTTPError
    source = _source_module()
    monkeypatch.setattr(source.time, "sleep", lambda _s: None)
    answers = [504, 503, None]

    def opened(url, timeout=None):
        code = answers.pop(0)
        if code:
            raise HTTPError(url, code, "x", {}, None)
        return "the file"
    monkeypatch.setattr(source.urllib.request, "urlopen", opened)
    assert source._open("https://files.example/a") == "the file"
    answers[:] = [404, None]
    with pytest.raises(HTTPError):
        source._open("https://files.example/b")


def test_the_gpu_pack_is_switched_on_before_the_model_library_is_loaded():
    """ELI without its window (the terminal, the API) loaded the processor-only library first, and a GPU pack that was
    installed was never used."""
    import subprocess
    import sys
    seen = subprocess.run([sys.executable, "-c", (
        "import sys\n"
        "from eli.core import gpu_pack_runtime as pack\n"
        "pack.try_activate_gpu_pack = lambda **k: print('switched on', 'llama_cpp' in sys.modules)\n"
        "import eli.cognition.gguf_inference\n")], capture_output=True, text=True, cwd=ROOT)
    assert "switched on False" in seen.stdout, seen.stdout + seen.stderr


def test_a_binding_change_that_no_longer_applies_stops_the_build(tmp_path):
    source = _source_module()
    (tmp_path / "llama_cpp").mkdir()
    for name, old, _new in source.BINDING_CHANGES:
        path = tmp_path / name
        path.write_text((path.read_text() if path.exists() else "") + old)
    source.apply_binding_changes(tmp_path)
    text = (tmp_path / "llama_cpp" / "llama_cpp.py").read_text()
    # two of what llama.cpp v1.1.1's headers changed: a ggml type, and the sequence-state version a saved state carries
    assert "GGML_TYPE_F8_E4M3 = 43" in text and "LLAMA_STATE_SEQ_VERSION = 4" in text
    with pytest.raises(SystemExit):
        source.apply_binding_changes(tmp_path)


@pytest.mark.parametrize("filters", [True, False])
def test_the_source_unpacks_with_or_without_extraction_filters(tmp_path, monkeypatch, filters):
    """The last 3.10 with installers (macOS, Windows) has no filter=, and the source was never unpacked there."""
    import io
    import tarfile
    source = _source_module()
    if not filters:
        monkeypatch.delattr(tarfile, "data_filter")

    def archive(name, *entries):
        path = tmp_path / name
        with tarfile.open(path, "w:gz") as tar:
            for entry, data in entries:
                tar.addfile(entry, io.BytesIO(data) if data else None)
        return path

    def entry(name, data=b"", link=""):
        info = tarfile.TarInfo(name)
        info.size = len(data)
        if link:
            info.type, info.linkname = tarfile.SYMTYPE, link
        return info, data

    source._unpack(archive("good.tar.gz", entry("top/setup.py", b"x"), entry("top/latest", link="setup.py")),
                   tmp_path / "out")
    assert (tmp_path / "out" / "top" / "setup.py").read_bytes() == b"x"
    for bad in (entry("../escaped", b"z"), entry("top/away", link="../../escaped")):
        with pytest.raises((SystemExit, tarfile.TarError)):
            source._unpack(archive("bad.tar.gz", bad), tmp_path / "bad")
    assert not (tmp_path / "escaped").exists()


def test_the_version_is_stamped_on_the_source(tmp_path):
    source = _source_module()
    (tmp_path / "llama_cpp").mkdir()
    (tmp_path / "llama_cpp" / "__init__.py").write_text('__version__ = "0.3.36"\n')
    source.stamp_version(tmp_path, "9.9.9.1")
    assert '__version__ = "9.9.9.1"' in (tmp_path / "llama_cpp" / "__init__.py").read_text()


def test_offline_fallback_assets_are_the_packs_of_this_runtime(monkeypatch):
    """The names were a hand-kept list of every version ever built, which the move to a new runtime left
    behind; they are this runtime's, and none when its version is not known."""
    sys.path.insert(0, str(ROOT / "packaging" / "pyinstaller"))
    import eli_gpu_pack as gp
    assert sorted(gp._fallback_assets(_pinned())) == sorted(
        f"{kind}-llama_cpp_python-{_pinned()}-py3-none-{plat}.whl"
        for kind in ("cuda", "vulkan") for plat in ("linux_x86_64", "win_amd64"))
    monkeypatch.setattr(gp, "_wanted_pack_version", lambda: None)
    assert gp._fallback_assets() == []


# ── the runtime guard ────────────────────────────────────────────────────────

@pytest.fixture()
def gp(tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT / "packaging" / "pyinstaller"))
    import eli_gpu_pack
    meipass = tmp_path / "bundle"
    (meipass / "llama_cpp").mkdir(parents=True)
    (meipass / "llama_cpp" / "__init__.py").write_text('__version__ = "0.3.36"\n')
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
    # not through ELI_PROJECT_ROOT: the process's first load_settings() removes a path outside the install
    monkeypatch.setattr(eli_gpu_pack, "_eli_root", lambda: tmp_path / "root")
    return eli_gpu_pack


def _pack(root: Path, version: str, marker: bool = True) -> Path:
    dest = root / "root" / "runtime" / "gpu"
    (dest / "llama_cpp" / "lib").mkdir(parents=True)
    (dest / "llama_cpp" / "__init__.py").write_text(f'__version__ = "{version}"\n')
    (dest / "llama_cpp" / "lib" / "libggml-cuda.so").write_bytes(b"")
    (dest / ".gpu_pack.json").write_text(json.dumps({"version": version, "backend": "cuda"}))
    if marker:
        (dest / ".gpu_pack_ok").write_text("verified")
    return dest


def test_a_mismatched_pack_is_never_loaded_into_the_process(gp, tmp_path, monkeypatch):
    dest = _pack(tmp_path, "0.3.35")
    monkeypatch.setattr(gp, "preload_native_libs",
                        lambda *_: pytest.fail("loaded a mismatched pack's native libraries"))
    before = list(sys.path)
    assert gp.activate_gpu_pack_runtime(dest, verify=True) is False
    assert sys.path == before
    assert (dest / ".gpu_pack_ok").is_file()  # verified once; left alone


def test_a_mismatched_pack_does_not_count_as_installed(gp, tmp_path):
    dest = _pack(tmp_path, "0.3.35")
    assert gp.pack_matches_runtime(dest) is False
    assert gp.gpu_pack_looks_installed(dest) is False
    assert gp.gpu_pack_operational(dest) is False


def test_a_matching_pack_counts_as_installed(gp, tmp_path):
    dest = _pack(tmp_path, "0.3.36")
    assert gp.pack_matches_runtime(dest) is True
    assert gp.gpu_pack_looks_installed(dest) is True


def test_only_the_runtime_version_is_downloaded(gp, monkeypatch):
    assets = {"assets": [
        {"name": "cuda-llama_cpp_python-0.3.35-py3-none-linux_x86_64.whl", "browser_download_url": "u35"},
        {"name": "cuda-llama_cpp_python-0.3.36-py3-none-linux_x86_64.whl", "browser_download_url": "u36"},
        {"name": "cuda-llama_cpp_python-0.3.37-py3-none-linux_x86_64.whl", "browser_download_url": "u37"},
    ]}

    class _Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps(assets).encode()

    monkeypatch.setattr(gp, "_platform_tag", lambda: "linux_x86_64")
    with patch.object(gp.urllib.request, "urlopen", lambda *a, **k: _Resp()), \
            patch.object(gp.json, "load", lambda r: assets):
        assert gp._pick_vulkan_wheel(prefer_cuda=True) == ("0.3.36", "u36")  # not the newest, 0.3.37


def test_a_lost_marker_is_restored_by_reverifying_not_by_downloading(gp, tmp_path, monkeypatch):
    dest = _pack(tmp_path, "0.3.36", marker=False)
    monkeypatch.setattr(gp, "_verify", lambda *a, **k: (True, "ok"))
    assert gp.gpu_pack_operational(dest) is True
    assert (dest / ".gpu_pack_ok").is_file()


def test_a_pack_is_not_loaded_over_a_different_build_already_running(gp, tmp_path, monkeypatch):
    dest = _pack(tmp_path, "0.3.36")
    running = types.ModuleType("llama_cpp")
    running.__file__ = str(tmp_path / "elsewhere" / "llama_cpp" / "__init__.py")
    running.__version__ = "0.3.35"
    monkeypatch.setitem(sys.modules, "llama_cpp", running)
    monkeypatch.setattr(gp, "preload_native_libs",
                        lambda *_: pytest.fail("loaded a second build into the process"))
    before = list(sys.path)
    assert gp.activate_gpu_pack_runtime(dest, verify=True) is False
    assert sys.path == before and sys.modules["llama_cpp"] is running


def test_activation_is_idempotent(gp, tmp_path, monkeypatch):
    dest = _pack(tmp_path, "0.3.36")
    fake = types.ModuleType("llama_cpp")
    fake.__file__ = str(dest.resolve() / "llama_cpp" / "__init__.py")
    monkeypatch.setitem(sys.modules, "llama_cpp", fake)
    monkeypatch.setattr(gp, "preload_native_libs",
                        lambda *_: pytest.fail("re-activated an already active pack"))
    assert gp.activate_gpu_pack_runtime(dest, verify=True) is True


def test_a_failed_activation_no_longer_deletes_the_marker():
    src = (ROOT / "packaging" / "pyinstaller" / "eli_entry.py").read_text()
    i = src.index("def _first_run_gpu_offer(")
    body = src[i:src.index("\ndef ", i + 10)]
    j = body.index("if not _gp.activate_gpu_pack_runtime(dest, verify=True):")
    assert ".unlink(" not in body[j:j + 400]


def test_a_pack_from_an_earlier_version_is_named_as_such(gp, tmp_path):
    dest = _pack(tmp_path, "0.3.35")
    assert gp.outdated_pack(dest) == "0.3.35"
    (dest / "llama_cpp" / "__init__.py").write_text('__version__ = "0.3.36"\n')
    assert gp.outdated_pack(dest) is None


_OFFER = """
import importlib.util, json, sys
s = importlib.util.spec_from_file_location("eli_entry", sys.argv[1])
m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
sys.frozen, sys._MEIPASS = True, sys.argv[2]
gp, calls = m._gpu_pack_module(), []
def install(argv, progress=None):
    progress("Downloading pack.whl: 1 / 2 MB", 50)
    calls.append(argv)
    return 1
def dialog(*, title, label, work_fn):
    state = {"pct": 0}
    rc = work_fn(state)
    calls.append([label, state["label"], state["pct"]])
    return rc
gp.install, m._run_progress_dialog = install, dialog
m._message_box_ask = lambda **k: calls.append("asked")
m._message_box_warning = lambda *a: None
m._first_run_gpu_offer()
print(json.dumps(calls))
"""


@pytest.mark.parametrize("backend, argv", [("cuda", ["--force"]), ("vulkan", ["--vulkan", "--force"])])
def test_an_update_brings_the_pack_up_to_date_without_asking_again(gp, tmp_path, backend, argv):
    """2.5.18 asked a 2.5.17 GPU user the first-install question again, sized from a guess."""
    import os
    import subprocess
    if sys.platform == "darwin":
        pytest.skip("macOS builds carry Metal, no pack")
    dest = _pack(tmp_path, "0.3.35")
    (dest / ".gpu_pack.json").write_text(json.dumps({"version": "0.3.35", "backend": backend}))
    (dest.parent / ".gpu_choice").write_text("gpu-installed")
    entry = ROOT / "packaging" / "pyinstaller" / "eli_entry.py"
    out = subprocess.run([sys.executable, "-c", _OFFER, str(entry), sys._MEIPASS],
                         env={**os.environ, "ELI_PROJECT_ROOT": str(tmp_path / "root")},
                         capture_output=True, text=True, timeout=120, cwd=ROOT, check=True)
    calls = json.loads(out.stdout.strip().splitlines()[-1])
    assert "asked" not in calls
    assert calls[0] == argv
    label, shown, pct = calls[1]
    assert "0.3.35 → 0.3.36" in label and shown == "Downloading pack.whl: 1 / 2 MB" and pct == 50
    # the download failed (the fake returns 1): still the person's GPU choice, tried again next start
    assert (dest.parent / ".gpu_choice").read_text() == "gpu-installed"


def test_a_failed_update_recorded_as_cpu_is_tried_again(gp, tmp_path):
    """2.5.31 recorded a failed pack download as a CPU choice and stayed on the CPU at every start."""
    import os
    import subprocess
    if sys.platform == "darwin":
        pytest.skip("macOS builds carry Metal, no pack")
    dest = _pack(tmp_path, "0.3.35")
    (dest / ".gpu_pack.json").write_text(json.dumps({"version": "0.3.35", "backend": "cuda"}))
    (dest.parent / ".gpu_choice").write_text("cpu-install-failed")
    entry = ROOT / "packaging" / "pyinstaller" / "eli_entry.py"
    out = subprocess.run([sys.executable, "-c", _OFFER, str(entry), sys._MEIPASS],
                         env={**os.environ, "ELI_PROJECT_ROOT": str(tmp_path / "root")},
                         capture_output=True, text=True, timeout=120, cwd=ROOT, check=True)
    calls = json.loads(out.stdout.strip().splitlines()[-1])
    assert calls[0] == ["--force"] and "asked" not in calls


def test_every_install_source_asks_for_a_runtime_that_can_plan_a_load():
    """requirements.txt pinned 0.3.20, whose llama.cpp aborts when a load is simulated; the other
    sources said 0.3.30 or 0.2. One floor, the one load_plan needs, everywhere."""
    from eli.core.load_plan import MIN_SIMULATION_VERSION
    floor = ".".join(str(x) for x in MIN_SIMULATION_VERSION)
    sources = ["requirements.txt", "requirements-full.txt", "requirements-windows.txt", "requirements-macos.txt",
               "pyproject.toml", "install.sh", "install.ps1"]
    for name in sources:
        text = (ROOT / name).read_text(encoding="utf-8")
        found = re.findall(r"llama[-_]cpp[-_]python\s*(==|>=)\s*([\d.]+)", text, re.I)
        found += [(">=", m) for m in re.findall(r"LLAMA_MIN(?::-|=)\"?([\d.]+)", text)]
        assert found, f"{name} names no llama-cpp-python floor"
        for op, ver in found:
            got = tuple(int(x) for x in ver.split(".")[:3])
            assert got >= MIN_SIMULATION_VERSION, f"{name}: llama-cpp-python {op}{ver} is below {floor}"


# ── moving to another llama.cpp release ─────────────────────────────────────────────────────────────────────────

def test_what_a_llama_cpp_release_reads_comes_from_its_own_source():
    source = _source_module()
    arch = '{ LLM_ARCH_LLAMA,   "llama"   },\n    { LLM_ARCH_NEW_ONE, "new-one" },'
    vocab = 'if (tokenizer_pre == "llama-bpe" ||\n    tokenizer_pre == "fresh") {'
    assert source.runtime_names(arch, vocab) == {"architectures": ["llama", "new-one"], "pre_tokenizers": ["fresh", "llama-bpe"]}


def test_a_proposed_release_moves_the_pin_the_label_and_says_what_it_adds(tmp_path):
    """--propose is the change runtime-update.yml tests and the owner applies: the archive and its digest, the
    release's name, and the build's label one up (installed packs are replaced when it moves)."""
    import shutil
    source = _source_module()
    (tmp_path / "packaging").mkdir()
    for name in ("llama_source.py", "llama_cpp_constraints.txt"):
        shutil.copy(ROOT / "packaging" / name, tmp_path / "packaging" / name)
    shutil.copy(ROOT / "pyproject.toml", tmp_path / "pyproject.toml")
    pin = source.pinned_version()

    def names(tag):
        new = tag == "v99.0.0"
        return source.runtime_names('{ LLM_ARCH_LLAMA, "llama" }' + (' { LLM_ARCH_X, "x-arch" }' if new else ""),
                                    'tokenizer_pre == "llama-bpe"' + (' tokenizer_pre == "x-pre"' if new else ""))

    out = source.propose("v99.0.0", tmp_path, commit=lambda tag: "c" * 40,
                         archive=lambda c: (f"https://github.com/ggml-org/llama.cpp/archive/{c}.tar.gz", "d" * 64),
                         names=names)
    head, _, last = pin.rpartition(".")
    assert out["version"] == f"{head}.{int(last) + 1}" and out["from"] == source.LLAMA_CPP_TAG and out["to"] == "v99.0.0"
    assert out["architectures_added"] == ["x-arch"] and out["pre_tokenizers_added"] == ["x-pre"]
    moved = (tmp_path / "packaging" / "llama_source.py").read_text(encoding="utf-8")
    assert 'LLAMA_CPP_TAG = "v99.0.0"' in moved and "c" * 40 in moved and "d" * 64 in moved
    assert f"llama-cpp-python=={out['version']}" in (tmp_path / "packaging" / "llama_cpp_constraints.txt").read_text(
        encoding="utf-8")
    # pyproject moves with it where it names the build exactly (v3); a lower bound (v2's >=) is left as it is
    if f"llama-cpp-python=={pin}" in (ROOT / "pyproject.toml").read_text(encoding="utf-8"):
        assert f"llama-cpp-python=={out['version']}" in (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
