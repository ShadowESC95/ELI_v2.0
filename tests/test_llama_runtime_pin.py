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
import shutil
import subprocess
import sys
from pathlib import Path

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


@pytest.mark.parametrize("path", [".github/workflows/release.yml"])
def test_the_runtime_goes_in_before_the_extra_that_asks_for_it(path):
    """Held to a version PyPI does not have, the llm extra only finds it already installed."""
    lines = (ROOT / path).read_text().splitlines()
    source = [i for i, line in enumerate(lines) if line.strip() in ('pip install "$llama_src"', 'get "engine/${engine#*-}"')]
    extras = [i for i, line in enumerate(lines) if "REQUIRED_EXTRAS | tr" in line]
    assert len(source) == len(extras) and all(0 < e - s <= 2 for s, e in zip(source, extras))


def _source_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("llama_source", ROOT / "packaging" / "llama_source.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
    seen = subprocess.run([sys.executable, "-c", (
        "import sys\n"
        "from eli.core import gpu_pack_runtime as pack\n"
        "pack.try_activate_gpu_pack = lambda **k: print('switched on', 'llama_cpp' in sys.modules)\n"
        "import eli.cognition.gguf_inference\n")], capture_output=True, text=True, cwd=ROOT)
    assert "switched on False" in seen.stdout, seen.stdout + seen.stderr


def test_a_binding_change_that_no_longer_applies_stops_the_build(tmp_path):
    source = _source_module()
    for name, old, _new in source.BINDING_CHANGES:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text((path.read_text() if path.exists() else "") + old)
    source.apply_binding_changes(tmp_path)
    with pytest.raises(SystemExit):
        source.apply_binding_changes(tmp_path)


@pytest.mark.parametrize("filters", [True, False])
def test_the_source_unpacks_with_or_without_extraction_filters(tmp_path, monkeypatch, filters):
    """The last 3.10 with installers (macOS, Windows) has no filter=, and the source was never unpacked there."""
    import io
    import tarfile
    source = _source_module()
    if not filters:
        monkeypatch.delattr(tarfile, "data_filter", raising=False)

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


def test_the_project_asks_for_the_pin_itself_and_nothing_else_of_llama_cpp_python():
    """The llm extra took "llama-cpp-python>=0.2": every pip route that had not installed ELI's own
    build first (an editable install's [full], the release wheel's [full]) took PyPI's newest."""
    from eli.core.toml_util import load_toml
    project = load_toml(ROOT / "pyproject.toml")["project"]
    asked = [r for reqs in [project["dependencies"], *project["optional-dependencies"].values()] for r in reqs
             if re.match(r"llama[-_]cpp[-_]python\b", r, re.I)]
    assert asked == [f"llama-cpp-python=={_pinned()}"] == project["optional-dependencies"]["llm"]


def test_the_pin_is_not_a_version_upstream_publishes():
    """Under upstream's number an installed pack of the old build would look current and be mixed in."""
    pin = _source_module().pinned_version()
    assert pin == _pinned() and len(pin.split(".")) == 4
    assert re.fullmatch(r"\d+(?:\.\d+)+", pin)


def test_the_engine_wheel_carries_llama_cpps_licence():
    """Upstream's wheel holds the bindings' LICENSE.md alone, while libllama, libggml and libmtmd are llama.cpp's
    (MIT, and xxHash's BSD inside libmtmd): every bundle and GPU pack passed them on without their notices.
    The source the builds use names them as the wheel's licence files, and no pack is published without them."""
    source = _source_module()
    (change,) = [new for name, _old, new in source.BINDING_CHANGES if name == "pyproject.toml"]
    assert "wheel.license-files" in change
    assert all(f in change for f in ('"vendor/llama.cpp/LICENSE"', '"vendor/llama.cpp/licenses/*"', "vendor/**/LICEN"))
    packs = (ROOT / ".github" / "workflows" / "gpu-packs.yml").read_text(encoding="utf-8")
    assert packs.count("llama.cpp's licence is not in it") == 1


def test_every_pack_and_engine_asked_for_is_one_the_workflow_builds_and_a_release_waits_for(monkeypatch):
    """A pack is looked for by the name and the place it was published under."""
    sys.path.insert(0, str(ROOT / "packaging" / "pyinstaller"))
    import eli_gpu_pack as gp
    wf = yaml.safe_load((ROOT / ".github/workflows/gpu-packs.yml").read_text(encoding="utf-8"))
    built = {(p["way"], p["tag"]) for p in json.loads(wf["env"]["PACKS"])}
    macs = set()
    for machine in ("arm64", "x86_64"):
        monkeypatch.setattr(gp.sys, "platform", "darwin")
        monkeypatch.setattr(gp.platform, "machine", lambda m=machine: m)
        way, _, rest = gp.engine_wheel("9").partition("-llama_cpp_python-9-py3-none-")
        macs.add((way, rest[:-len(".whl")]))
    assert built == {(way, tag) for way, tags in gp._PACKS.items() for tag in tags} | macs
    assert gp.GPU_PACKS_DOWNLOAD.endswith("/ShadowESC95/ELI_v2.0/releases/download/gpu-packs")
    guard = "\n".join(str(s.get("run") or "") for s in yaml.safe_load(
        (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8"))["jobs"]["guard"]["steps"])
    assert ".github/workflows/gpu-packs.yml" in guard and "refs/tags/*" in guard and "exit 1" in guard


@pytest.mark.skipif(not shutil.which("cmake"), reason="reads the settings with cmake")
@pytest.mark.parametrize("options,expected", [
    (["-DCMAKE_SYSTEM_NAME=Linux", "-DCMAKE_SYSTEM_PROCESSOR=x86_64"], "OFF/ON/ON/"),
    (["-DCMAKE_SYSTEM_NAME=Linux", "-DCMAKE_SYSTEM_PROCESSOR=aarch64"], "OFF/ON/ON/"),
    (["-DCMAKE_SYSTEM_NAME=Linux", "-DCMAKE_SYSTEM_PROCESSOR=riscv64"], "///"),
    (["-DCMAKE_SYSTEM_NAME=Linux", "-DCMAKE_SYSTEM_PROCESSOR=x86_64", "-DGGML_NATIVE=ON"], "ON///"),
    (["-DAPPLE=1", "-DCMAKE_SYSTEM_NAME=Linux", "-DCMAKE_SYSTEM_PROCESSOR=arm64"], "OFF/// -mcpu=apple-m1"),
])
def test_a_build_runs_on_every_processor_of_its_kind_unless_it_is_for_this_one(tmp_path, options, expected):
    """The bundled engine ran SSE2 code only on Linux and Windows, an embedding about 15 times slower than with AVX2, and
    had no dot-product instructions on a Mac; built for the build machine it dies on an older one."""
    (tmp_path / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.21)\nproject(x LANGUAGES NONE)\n" + _source_module()._EVERY_PROCESSOR +
        'message(STATUS "got ${GGML_NATIVE}/${GGML_BACKEND_DL}/${GGML_CPU_ALL_VARIANTS}/${CMAKE_C_FLAGS}")\n')
    out = subprocess.run(["cmake", "-S", tmp_path, "-B", tmp_path / "b", *options], capture_output=True, text=True)
    assert f"-- got {expected}\n" in out.stdout, out.stdout + out.stderr


def test_every_llama_cpp_build_option_eli_passes_is_one_the_pin_is_checked_to_define():
    """llama.cpp renamed GGML_HIPBLAS to GGML_HIP and CMake took the old name without a word, so
    install.sh's ROCm build went on succeeding as a processor-only one. Every -DGGML_/-DLLAMA_ flag in
    the installers, workflows, scripts and ELI's own advice is one BUILD_OPTIONS names, which the build
    of the pinned source checks llama.cpp still defines."""
    import subprocess
    src = _source_module()
    listed = subprocess.run(["git", "ls-files", "install.sh", "install.ps1", ".github/workflows", "scripts",
                             "packaging", "eli", "requirements*.txt"], cwd=ROOT, capture_output=True, text=True)
    files = [ROOT / f for f in listed.stdout.split() if f.endswith((".sh", ".ps1", ".yml", ".py", ".txt"))]
    assert files and (ROOT / "install.sh") in files
    passed = {m for f in files if f.is_file()
              for m in re.findall(r"-D((?:GGML|LLAMA)_[A-Z0-9_]+)=", f.read_text(encoding="utf-8", errors="replace"))}
    assert passed and passed <= set(src.BUILD_OPTIONS), sorted(passed - set(src.BUILD_OPTIONS))


def test_a_llama_cpp_that_no_longer_defines_a_build_option_eli_passes_stops_the_build(tmp_path):
    src = _source_module()
    (tmp_path / "ggml").mkdir()
    (tmp_path / "ggml" / "CMakeLists.txt").write_text(
        "".join(f'option({n} "example" OFF)\n' for n in src.BUILD_OPTIONS if n != "GGML_HIP"))
    (tmp_path / "CMakeLists.txt").write_text("llama_option_depr(WARNING LLAMA_HIP GGML_HIP)\n")
    assert src.missing_build_options(tmp_path) == ["GGML_HIP"]
    (tmp_path / "ggml" / "CMakeLists.txt").write_text(
        "".join(f'option({n} "example" OFF)\n' for n in src.BUILD_OPTIONS))
    assert src.missing_build_options(tmp_path) == []


def _installed_runtime():
    """(the folder llama_cpp is installed in, its include folder) for the real llama-cpp-python, found
    without importing it; skipped when there is none or it carries no headers."""
    import importlib.machinery
    spec = importlib.machinery.PathFinder.find_spec("llama_cpp")
    if spec is None or not spec.origin:
        pytest.skip("no llama-cpp-python installed")
    root = Path(spec.origin).resolve().parent.parent
    include = root / "include"
    if not (include / "llama.h").is_file():
        pytest.skip("this llama-cpp-python carries no headers")
    return root, include


def test_the_installed_bindings_agree_with_the_headers_they_were_built_with():
    """Upstream's bindings are not always right for the llama.cpp they ship: 0.3.38's said
    LLAMA_STATE_SEQ_VERSION 3 where its llama.h says 4, and 0.3.36's mtmd bindings were behind its
    structures. Every structure, bound function and constant is held to the installed headers."""
    root, include = _installed_runtime()
    source = _source_module()
    installed = re.search(r'__version__ = "([^"]+)"', (root / "llama_cpp" / "__init__.py").read_text())
    if not installed or installed.group(1) != _pinned():
        pytest.skip(f"the installed llama-cpp-python is not the pin {_pinned()} (python packaging/llama_source.py)")
    assert source.check_bindings(root, [include]) == []


def _ctype_class(t):
    import ctypes
    if t is None:
        return None
    if t in (ctypes.c_void_p, ctypes.c_char_p) or issubclass(t, (ctypes._Pointer, ctypes._CFuncPtr)):
        return "ptr"
    if issubclass(t, ctypes.Structure):
        return f"struct:{t.__name__}"
    return ("f" if t in (ctypes.c_float, ctypes.c_double) else "i") + str(ctypes.sizeof(t))


def test_elis_own_declarations_agree_with_the_installed_headers():
    """What ELI declares for itself, beside the bindings: the MoE expert override table, the libggml
    device functions the load planner calls, and the device types it reads."""
    _root, include = _installed_runtime()
    from eli.core import load_plan, moe_offload
    headers = _source_module().header_declarations([include])
    c = headers["structs"]["llama_model_tensor_buft_override"]
    assert c == [(name, _ctype_class(t)) for name, t in moe_offload.BufferOverride._fields_]
    for fn, (_lib, restype, argtypes) in load_plan.GGML_FUNCTIONS.items():
        assert headers["functions"][fn] == (_ctype_class(restype), [_ctype_class(a) for a in argtypes]), fn
    for own in (load_plan.ggml_backend_dev_caps, load_plan.ggml_backend_dev_props):
        assert headers["structs"][own.__name__] == [(name, _ctype_class(t)) for name, t in own._fields_]
    assert (load_plan._TYPE_GPU, load_plan._TYPE_IGPU) == (
        headers["constants"]["GGML_BACKEND_DEVICE_TYPE_GPU"], headers["constants"]["GGML_BACKEND_DEVICE_TYPE_IGPU"])


_HEADER = """
#define LLAMA_STATE_SEQ_VERSION 4
#ifdef __cplusplus
extern "C" {
#endif
    enum llama_kind { LLAMA_KIND_A = -1, LLAMA_KIND_B, LLAMA_KIND_C = 1 << 3 };
    typedef int32_t llama_token;
    typedef bool (*llama_progress)(float progress, void * user_data);
    struct llama_params {
        int32_t n_ctx;          // a comment; with a semicolon
        size_t  cache;          /* and { a brace */
        llama_progress progress;
        char    key[16];
        union {
            int64_t val_i64;
            double  val_f64;
        };
    };
    LLAMA_API struct llama_params llama_params_default(void);
    DEPRECATED(LLAMA_API int32_t llama_count(const struct llama_params * p, llama_token t),
            "use llama_params_default() instead");
#ifdef __cplusplus
}
#endif
"""


_BINDINGS = """
import ctypes
LLAMA_STATE_SEQ_VERSION = 4
LLAMA_KIND_A = -1
LLAMA_KIND_B = 0
LLAMA_KIND_C = 8
llama_token = ctypes.c_int32
llama_progress = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_float, ctypes.c_void_p)
class llama_params_value(ctypes.Union):
    _fields_ = [("val_i64", ctypes.c_int64), ("val_f64", ctypes.c_double)]
class llama_params(ctypes.Structure):
    _fields_ = [
        ("n_ctx", ctypes.c_int32),
        ("cache", ctypes.c_size_t),
        ("progress", llama_progress),
        ("key", ctypes.c_char * 16),
        ("value", llama_params_value),
    ]
@ctypes_function("llama_params_default", [], llama_params)
def llama_params_default(): ...
@ctypes_function("llama_count", [ctypes.POINTER(llama_params), llama_token], ctypes.c_int32)
def llama_count(p, t): ...
"""


def _bound(tmp_path, bindings: str):
    (tmp_path / "include").mkdir(exist_ok=True)
    (tmp_path / "include" / "llama.h").write_text(_HEADER, encoding="utf-8")
    (tmp_path / "llama_cpp").mkdir(exist_ok=True)
    (tmp_path / "llama_cpp" / "llama_cpp.py").write_text(bindings, encoding="utf-8")
    (tmp_path / "llama_cpp" / "mtmd_cpp.py").write_text("", encoding="utf-8")
    return _source_module().check_bindings(tmp_path, [tmp_path / "include"])


def test_bindings_that_agree_with_their_header_pass(tmp_path):
    assert _bound(tmp_path, _BINDINGS) == []


@pytest.mark.parametrize("old, new, said", [
    ('        ("n_ctx", ctypes.c_int32),\n        ("cache", ctypes.c_size_t),\n',
     '        ("cache", ctypes.c_size_t),\n        ("n_ctx", ctypes.c_int32),\n', "struct llama_params"),
    ('("cache", ctypes.c_size_t)', '("cache", ctypes.c_int32)', "struct llama_params"),
    ('("key", ctypes.c_char * 16)', '("key", ctypes.c_char * 8)', "struct llama_params"),
    ('        ("value", llama_params_value),\n', "", "struct llama_params"),
    ("LLAMA_STATE_SEQ_VERSION = 4", "LLAMA_STATE_SEQ_VERSION = 3", "LLAMA_STATE_SEQ_VERSION"),
    ("LLAMA_KIND_C = 8", "LLAMA_KIND_C = 4", "LLAMA_KIND_C"),
    ("[ctypes.POINTER(llama_params), llama_token]", "[ctypes.POINTER(llama_params)]", "llama_count"),
    ('[], llama_params)', '[], ctypes.c_int)', "llama_params_default"),
    ('"llama_count", ', '"llama_counted", ', "llama_counted"),
])
def test_a_binding_that_disagrees_with_its_header_is_named(tmp_path, old, new, said):
    assert _BINDINGS.count(old) == 1
    problems = _bound(tmp_path, _BINDINGS.replace(old, new))
    assert len(problems) == 1 and said in problems[0], problems


def test_the_build_stops_on_a_disagreement(tmp_path, monkeypatch):
    source = _source_module()
    monkeypatch.setattr(source, "_fetch", lambda _src, into: into.mkdir(parents=True))
    monkeypatch.setattr(source, "apply_binding_changes", lambda root: None)
    monkeypatch.setattr(source, "check_bindings", lambda root, dirs: ["struct llama_params: differs"])
    with pytest.raises(SystemExit, match="llama_params"):
        source.prepare(tmp_path / "src")


_TINY = {"width": 64, "layers": 2, "context": 128}

@pytest.fixture()
def real_runtime(tmp_path):
    """The installed llama.cpp itself (a test elsewhere may stand a Mock in for it) and a tiny model."""
    from unittest.mock import Mock
    from eli.core.gguf_file import tiny_llama
    try:
        import llama_cpp
        from llama_cpp import llama_cpp as lc
    except Exception as exc:
        pytest.skip(f"no llama.cpp runtime: {exc}")
    if isinstance(llama_cpp, Mock) or isinstance(lc, Mock):
        pytest.skip("llama_cpp is a stand-in in this process")
    return lc, tiny_llama(tmp_path / "tiny.gguf", **_TINY)


def test_the_runtime_plans_loads_and_keeps_state_through_elis_own_calls(real_runtime):
    """A field ELI writes at the wrong offset (no_alloc, load_mode, tensor_buft_overrides,
    flash_attn_type, the cache types) or a state of another layout fails here, on the processor."""
    lc, model = real_runtime
    from llama_cpp import Llama
    from eli.cognition import gguf_inference as gi
    from eli.core import gguf_sizes, load_plan
    weights = gguf_sizes.weights(str(model))
    units = _TINY["layers"] + 1
    for experts_in_ram in (None, _TINY["layers"]):
        fp = load_plan.simulate(str(model), n_ctx=_TINY["context"], n_batch=32, n_gpu_layers=0, split_mode=0,
                                main_gpu=0, tensor_split=None, type_k=lc.GGML_TYPE_Q8_0, type_v=lc.GGML_TYPE_Q8_0,
                                flash_attn=True, experts_in_ram=experts_in_ram, weights=weights, gpu_names=[])
        assert fp.ok, fp.error
        assert fp.layer_dev == {u: "CPU" for u in range(units)}
        assert sorted(fp.layer_kv_mb) == list(range(_TINY["layers"])) and fp.host_kv_mb > 0
        assert fp.host_compute_mb > 0 and fp.flash_attn is True
    cp, mp = lc.llama_context_default_params(), lc.llama_model_default_params()
    assert not cp.samplers and cp.n_samplers == 0 and not cp.ctx_other and cp.n_seq_max == 1
    assert not mp.devices and not mp.tensor_buft_overrides and not mp.kv_overrides and mp.no_alloc is False
    llm = Llama(model_path=str(model), n_ctx=_TINY["context"], n_batch=32, n_gpu_layers=0, verbose=False)
    try:
        gi._install_llama_abort_callback(llm)
        tokens = llm.tokenize(b"a b a b", add_bos=True)
        llm.eval(tokens)
        saved = gi._save_seq_state(llm)
        assert saved and saved[1] > 0
        llm.reset()
        llm._ctx.kv_cache_clear()
        assert gi._load_seq_state(llm, saved, tokens) and llm.n_tokens == len(tokens)
        llm.eval(llm.tokenize(b" a", add_bos=False))
    finally:
        llm.close()


def test_elis_own_ggml_calls_reach_the_registry_and_buffer_type_llama_cpp_uses(real_runtime, monkeypatch):
    """A wheel and a packaged app hold each ggml library under several file names (libggml-base.so,
    .so.1, .so.1.1.1), and one opened by name is another copy than the one libllama is linked with.
    The planner's copy of libggml had a registry of its own: with the backends in libraries of their
    own (the Linux and Windows apps' runtime) it held no device at all, not even the processor. The
    MoE table's copy of libggml-base had a CPU buffer type at another address, which llama.cpp, which
    recognises its own by address, did not take for its CPU buffer type."""
    lc, _model = real_runtime
    from eli.core import load_plan, moe_offload
    monkeypatch.setattr(load_plan, "_libs", {})
    monkeypatch.setattr(moe_offload, "_tables", {})
    ggml = load_plan._ggml()
    import ctypes
    names, props = {}, load_plan.ggml_backend_dev_props()
    for device in (ggml.ggml_backend_dev_get(i) for i in range(int(ggml.ggml_backend_dev_count()))):
        ggml.ggml_backend_dev_get_props(device, ctypes.byref(props))
        names[props.name] = device
    assert b"CPU" in names, names
    if sys.platform != "win32":
        dev_buffer_type = lc._lib["ggml_backend_dev_buffer_type"]
        dev_buffer_type.restype, dev_buffer_type.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
        assert moe_offload.override_table(1)[0].buft == dev_buffer_type(names[b"CPU"])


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
