"""The GPU pack of a finished ELI: which one a computer gets, when it is kept, and that it is never in the way.

The packs are real ones of a few lines (tests/_tiny_engine.py), unpacked, started and asked in processes of their own.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from tests import _tiny_engine
from tests._state_env import state_env

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging" / "pyinstaller"
sys.path.insert(0, str(PACKAGING))
import eli_gpu_pack as gp  # noqa: E402

WINDOWS = sys.platform == "win32"
CUDA = ["ggml-cuda.dll", "cudart64_12.dll", "cublas64_12.dll"] if WINDOWS else ["libggml-cuda.so", "libcudart.so.12", "libcublas.so.12"]
VULKAN = ["ggml-vulkan.dll" if WINDOWS else "libggml-vulkan.so"]
OLDER = "1.2.3.3"
takes_packs = pytest.mark.skipif(sys.platform == "darwin", reason="a Mac's app carries its card's library itself")


@pytest.fixture()
def eli(tmp_path, monkeypatch):
    """A finished ELI: its own folder, the engine it carries, and a folder for packs beside it."""
    for name, value in {**state_env(tmp_path / "state"), "ELI_PROJECT_ROOT": str(tmp_path / "ELI_v3")}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("ELI_DISABLE_GPU_PACK", raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(_tiny_engine.folder(tmp_path / "app")), raising=False)
    (tmp_path / "ELI_v3" / "gpu-packs").mkdir(parents=True)
    return tmp_path / "ELI_v3"


def _beside(eli, way="cuda", version=_tiny_engine.VERSION, **about) -> Path:
    about.setdefault("libs", CUDA if way == "cuda" else VULKAN)
    return _tiny_engine.wheel(eli / "gpu-packs" / gp._pack_name(way, version), version=version, **about)


def _installed(eli, way="cuda", version=_tiny_engine.VERSION, choice="gpu-installed", **about) -> Path:
    """A pack an earlier start installed and proved."""
    dest = _tiny_engine.folder(eli / "runtime" / "gpu", version=version, libs=CUDA if way == "cuda" else VULKAN, **about)
    (dest / ".gpu_pack.json").write_text(json.dumps({"version": version, "backend": way}))
    (dest / ".gpu_pack_ok").write_text("verified")
    (dest.parent / ".gpu_choice").write_text(choice)
    return dest


def _in_eli(eli, code: str, *, frozen: bool = False) -> list:
    """`code` in a process of its own that carries ELI's engine: what it put in `told`."""
    start = (f"import json, os, sys; from pathlib import Path; told = []; app = {sys._MEIPASS!r}\n"
             f"sys.path[:0] = [app, {str(PACKAGING)!r}, {str(ROOT)!r}]; sys._MEIPASS = app; sys.frozen = {frozen}\n"
             "import eli_gpu_pack as gp\ndest = gp._eli_root() / 'runtime' / 'gpu'\n")
    got = subprocess.run([sys.executable, "-c", start + code + "\nprint(json.dumps(told))"], cwd=eli, text=True,
                         capture_output=True, timeout=120)
    assert got.returncode == 0, got.stdout + got.stderr
    return json.loads(got.stdout.splitlines()[-1])


@pytest.mark.parametrize("served,has_card,tag,ways", [
    ((12, 8), True, "linux_x86_64", ["cuda", "vulkan"]),
    ((13, 2), True, "win_amd64", ["cuda", "vulkan"]),
    ((12, 4), False, "linux_x86_64", ["cuda", "vulkan"]),                         # the driver answers, its card was not read
    ((11, 4), True, "linux_x86_64", ["vulkan"]),                                  # NVIDIA, a driver from before CUDA 12
    (None, True, "win_amd64", ["vulkan"]),
    ((12, 8), True, "linux_aarch64", ["vulkan"]),
    (None, True, "win_arm64", []),
    (None, False, "linux_x86_64", []),
])
def test_a_computer_gets_the_fastest_pack_its_card_and_driver_serve(served, has_card, tag, ways):
    assert gp.ways_for(served, has_card, tag) == ways


@pytest.mark.skipif(WINDOWS, reason="a shell script stands where the driver's program is")
@pytest.mark.parametrize("smi,served", [
    ("echo '| NVIDIA-SMI 550.54   Driver Version: 550.54   CUDA Version: 12.4 |'", (12, 4)),
    ("[ \"$1\" = -q ] && echo 'CUDA Version                          : 13.2'", (13, 2)),
    ("case \"$1\" in --query-gpu*) echo 'NVIDIA A, 8192, 10, 8182, 0, 30, 10, 100, 535.183';; esac", (12, 2)),
    ("echo 'Failed to initialize NVML: Driver/library version mismatch'; echo 'NVML library version: 595.91'; exit 18", None),
])
def test_the_drivers_cuda_is_read_from_what_it_says(tmp_path, monkeypatch, smi, served):
    (tmp_path / "nvidia-smi").write_text(f"#!/bin/sh\n{smi}\n")
    (tmp_path / "nvidia-smi").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    assert gp._driver_cuda_version() == served


@takes_packs
def test_a_pack_whose_card_answers_rightly_is_kept_and_used(eli):
    _beside(eli, card="right")
    assert gp.install(["--cuda"]) == 0, gp.last_failure()
    dest = eli / "runtime" / "gpu"
    assert gp.gpu_pack_looks_installed(dest) and gp._pack_backend(dest) == "cuda"
    assert (eli / "runtime" / ".gpu_choice").read_text() == "gpu-installed"
    assert _in_eli(eli, "told += [gp.activate_gpu_pack_runtime(dest, verify=False), sys.modules['llama_cpp'].__file__]") == [
        True, str(dest / "llama_cpp" / "__init__.py")]


@takes_packs
@pytest.mark.parametrize("about,said", [
    ({"card": "wrong"}, "A card: wrong"), ({}, "it finds no card it can use"),
    ({"package": "raise OSError('libvulkan.so.1: cannot open shared object file')"}, "it did not start: "),
])
def test_a_pack_that_is_no_use_here_is_removed_and_said(eli, about, said):
    """One that was kept took the app's own engine's place: no card, and no newer models either."""
    _beside(eli, **about)
    assert gp.install(["--cuda"]) == gp.DOES_NOT_RUN
    assert not (eli / "runtime" / "gpu").exists() and said in gp.last_failure()
    gp.record_does_not_run(eli / "runtime")
    assert gp.stays_on_processor(eli / "runtime")


@takes_packs
def test_the_next_pack_is_tried_when_the_first_is_no_use(eli):
    from eli.core.hardware_profile import _vulkan_loader_present
    if not _vulkan_loader_present():
        pytest.skip("this computer has no Vulkan loader")
    _beside(eli, card="wrong")
    _beside(eli, "vulkan", card="right")
    assert gp.install(["--cuda", "--vulkan"]) == 0
    assert gp._pack_backend(eli / "runtime" / "gpu") == "vulkan"


@takes_packs
def test_the_start_up_install_downloads_nothing_and_does_not_retry_a_pack_that_failed(eli, monkeypatch):
    """It runs before ELI's network guard; it unpacked the whole pack and tried pypi.org at every start."""
    monkeypatch.setattr(gp, "_ways", lambda: ["cuda"])                            # a computer with an NVIDIA card
    failing = _beside(eli, card="right", libs=CUDA[:1])
    assert [gp.ensure_gpu_pack_for_hardware(bundle_only=True) for _ in range(2)] == [1, 1]
    assert "Fetching them is a download" in gp.last_failure()
    assert gp._log_path().read_text().count("using the pack beside the app") == 1
    failing.unlink()
    _beside(eli, card="right")
    assert gp.ensure_gpu_pack_for_hardware(bundle_only=True) == 0
    assert not (eli / "runtime" / ".gpu_bundle_failed").exists()


@takes_packs
def test_only_a_pack_of_this_builds_own_version_is_installed_counted_or_loaded(eli):
    """A pack and the app's engine share their libraries' names: two versions in one process end it."""
    _beside(eli, version=OLDER, card="right")
    assert gp._bundled_wheel("cuda") is None
    dest = _installed(eli, version=OLDER, starts="raise SystemExit('the older pack was started')")
    assert not gp.gpu_pack_looks_installed(dest) and not gp.gpu_pack_operational(dest) and gp.outdated_pack(dest) == OLDER
    assert _in_eli(eli, "before = list(sys.path); told += [gp.activate_gpu_pack_runtime(dest), sys.path == before]\n"
                        "import llama_cpp; told.append(llama_cpp.__version__)") == [False, True, _tiny_engine.VERSION]


@takes_packs
def test_a_pack_does_not_take_the_place_of_another_engine_already_running(eli):
    dest = _installed(eli)
    other = _tiny_engine.folder(eli.parent / "other", version=OLDER)
    assert _in_eli(eli, f"sys.path.insert(0, {str(other)!r}); import llama_cpp\n"
                        "told += [gp.activate_gpu_pack_runtime(dest), sys.modules['llama_cpp'].__version__]") == [False, OLDER]
    assert dest.is_dir()


def test_run_from_source_a_pack_is_held_to_the_engine_installed_for_eli(eli, monkeypatch):
    monkeypatch.delattr(sys, "_MEIPASS")
    dest = _installed(eli, version=OLDER)
    monkeypatch.setattr(sys, "path", [str(dest), str(_tiny_engine.folder(eli.parent / "site")), *sys.path])
    assert gp.bundled_runtime_version() == _tiny_engine.VERSION and gp.outdated_pack(dest) == OLDER


@takes_packs
def test_a_lost_mark_is_put_back_by_asking_the_pack_again(eli):
    dest = _installed(eli, card="right")
    (dest / ".gpu_pack_ok").unlink()
    assert gp.gpu_pack_operational(dest) and gp.gpu_pack_looks_installed(dest)


def test_a_pack_switched_off_by_a_processor_choice_is_switched_on_without_a_download(eli):
    """The load screen said "not installed" and fetched 1.2 GB again, three times in a day."""
    assert not gp.pack_switched_off_by_cpu_choice() and not gp.enable_installed_pack()
    _installed(eli, choice="cpu-user-choice")
    assert gp.pack_switched_off_by_cpu_choice() and gp.stays_on_processor(eli / "runtime")
    assert gp.enable_installed_pack() and not gp.pack_switched_off_by_cpu_choice()


_START = """
import importlib.util
s = importlib.util.spec_from_file_location("eli_entry", Path(gp.__file__).with_name("eli_entry.py"))
entry = importlib.util.module_from_spec(s); s.loader.exec_module(entry)
entry._message_box_ask = lambda **k: told.append("asked")
entry._message_box_warning = lambda *a: told.append(a[-1])
entry._run_progress_dialog = lambda label, work_fn, **k: (told.append(label), work_fn({}))[1]
entry._first_run_gpu_offer()
"""


@takes_packs
@pytest.mark.parametrize("choice", ["gpu-installed", "cpu-install-failed"])
def test_an_update_brings_the_pack_up_to_date_without_asking_again(eli, choice):
    """The first-install question came again, or a failed download was kept as the user's choice for good."""
    _installed(eli, version=OLDER, choice=choice)
    _beside(eli, card="right")
    told = _in_eli(eli, "gp._ways = lambda: ['cuda']\n" + _START, frozen=True)
    assert len(told) == 1 and f"{OLDER} → {_tiny_engine.VERSION}" in told[0]
    assert gp.gpu_pack_looks_installed(eli / "runtime" / "gpu")


@takes_packs
@pytest.mark.parametrize("version,warned", [(OLDER, False), (_tiny_engine.VERSION, True)])
def test_the_start_warns_only_of_a_pack_it_will_not_update_itself(eli, version, warned):
    """An earlier version's pack drew "installed but not active ... Retry", and the same start then updated and used it."""
    _installed(eli, version=version, choice="gpu-vulkan", package="raise ImportError('this engine does not start')")
    told = _in_eli(eli, """
import importlib.util
s = importlib.util.spec_from_file_location("hook", Path(gp.__file__).with_name("rthook_eli_frozen_paths.py"))
sys.frozen = False   # read, it runs itself in a finished app
hook = importlib.util.module_from_spec(s); s.loader.exec_module(hook)
sys.frozen = True; os.environ.pop("ELI_PROJECT_ROOT")
hook._warn, hook._user_root, hook._seed = told.append, lambda: dest.parents[1], lambda *a: None
hook._pin_frozen_root()
""", frozen=True)
    assert any("not active this session" in line for line in told) is warned, told


@takes_packs
def test_a_start_with_a_proven_pack_does_not_ask_it_again(eli):
    """It was started again in a process of its own at every launch, up to 180 s."""
    _installed(eli, card="wrong")
    assert _in_eli(eli, _START, frozen=True) == []
    assert not gp._log_path().is_file() or "starting the" not in gp._log_path().read_text()


@takes_packs
def test_an_engine_that_ends_the_program_with_the_card_runs_without_it_from_then_on(eli, monkeypatch):
    """The program simply vanished at its start, no window and no word."""
    app = _tiny_engine.folder(eli.parent / "app", package="import os\nif os.environ.get('ELI_DISABLE_GPU_PACK') != '1': os.abort()")
    monkeypatch.setenv("PYTHONPATH", str(app))
    monkeypatch.delenv("ELI_SKIP_CPU_RUNTIME_CHECK", raising=False)
    start = _START.split("entry._run_progress_dialog")[0] + "entry._verify_cpu_runtime(); told.append(os.environ.get('ELI_DISABLE_GPU_PACK'))"
    first, second = _in_eli(eli, start, frozen=True), _in_eli(eli, start, frozen=True)
    assert len(first) == 2 and "runs on the processor instead" in first[0]
    assert first[1:] == second == ["1"]


def test_the_install_button_switches_an_installed_pack_on_before_it_downloads(eli, monkeypatch):
    from eli.gui.panels import startup
    monkeypatch.setattr(startup, "_import_eli_gpu_pack", lambda: gp)
    _installed(eli, choice="cpu-user-choice")
    said = []
    monkeypatch.setattr(startup.QMessageBox, "information", lambda *a: said.append(a[-1]))
    startup._install_gpu_pack(type("Window", (), {})(), vulkan=False, status=None, buttons=(), thread_attr="_t",
                              refresh=lambda: said.append("refreshed"), on_done=None)
    assert len(said) == 2 and "nothing needs downloading" in said[0] and gp.stays_on_processor(eli / "runtime") is False


@takes_packs
def test_an_installation_tells_the_window_how_far_it_is(eli, monkeypatch):
    from eli.gui.panels import startup
    monkeypatch.setattr(startup, "_import_eli_gpu_pack", lambda: gp)
    _beside(eli, card="wrong")
    thread, told = startup._GpuPackInstallThread(["--cuda"]), []
    thread.progress_text.connect(lambda text: told.append(text))
    thread.finished_result.connect(lambda code, why: told.append((code, why)))
    thread.run()
    assert "using the pack beside the app" in told[0] and told[-1][0] == gp.DOES_NOT_RUN and "A card: wrong" in told[-1][1]
    assert gp._watching is None


def test_the_windows_name_every_state_and_ask_for_nothing_the_installer_lacks(eli, monkeypatch):
    """The start-up window read a name the installer never had: a working pack showed as unknown and was reinstalled."""
    import ast
    from eli.gui.panels import startup
    monkeypatch.setattr(startup, "_import_eli_gpu_pack", lambda: gp)
    read = {n.attr for n in ast.walk(ast.parse(Path(startup.__file__).read_text(encoding="utf-8")))
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "gp"}
    assert read and not [name for name in read if not hasattr(gp, name)]
    monkeypatch.setattr(gp, "_ways", lambda: ["cuda"])
    assert startup._gpu_pack_state()["text"].startswith("Not installed") and startup._gpu_pack_state()["cuda"]
    dest = _installed(eli, choice="cpu-user-choice")
    monkeypatch.setattr("eli.core.hardware_profile._llama_gpu_offload_available", lambda: False)
    assert startup._gpu_pack_state()["verb"] == "Enable"
    (dest / "llama_cpp" / "__init__.py").write_text(f'__version__ = "{OLDER}"\n')
    assert startup._gpu_pack_state()["verb"] == "Update"


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("cc"), reason="builds libraries with the system's compiler")
def test_a_packs_libraries_are_its_own_inside_an_app_that_carries_others_of_the_same_name(tmp_path):
    """The app's folder is on LD_LIBRARY_PATH, and the pack's libllama took the app's libggml: a working card read as
    none."""
    for place, answer in (("app", 1), ("pack/llama_cpp/lib", 2)):
        lib = tmp_path / place
        lib.mkdir(parents=True)
        for name, code, needs in (("ggml-base", f"int which(void) {{ return {answer}; }}", []),
                                  ("ggml", "int which(void); int ggml(void) { return which(); }", ["-lggml-base"]),
                                  ("llama", "int ggml(void); int llama(void) { return ggml(); }", ["-lggml"])):
            (tmp_path / "x.c").write_text(code)
            subprocess.run(["cc", "-shared", "-fPIC", "-o", str(lib / f"lib{name}.so"), str(tmp_path / "x.c"), f"-L{lib}",
                            *needs, f"-Wl,-soname,lib{name}.so", "-Wl,-rpath,$ORIGIN", "-Wl,--enable-new-dtags"], check=True)
    ask = ("import ctypes, sys; sys.path.insert(0, sys.argv[1]); import eli_gpu_pack as gp\n"
           "if sys.argv[3]: gp.preload_native_libs(sys.argv[2])\n"
           "print(ctypes.CDLL(sys.argv[2] + '/llama_cpp/lib/libllama.so').llama())")
    said = [subprocess.run([sys.executable, "-c", ask, str(PACKAGING), str(tmp_path / "pack"), first], text=True,
                           capture_output=True, env={**os.environ, "LD_LIBRARY_PATH": str(tmp_path / "app")}).stdout.strip()
            for first in ("", "yes")]
    assert said == ["1", "2"]


def test_the_pack_on_this_computer_still_gives_the_processors_answers(machine_gpu):
    from eli.core.paths import _frozen_user_root
    dest = _frozen_user_root() / "runtime" / "gpu"
    if not (dest / ".gpu_pack_ok").is_file():
        pytest.skip("no GPU pack installed on this computer")
    ok, why = gp._verify(dest)
    assert ok, why


def test_the_cuda_runtime_it_fetches_keeps_nvidias_licence_beside_it(tmp_path, monkeypatch):
    """cudart and cuBLAS come from NVIDIA's own wheels on PyPI, onto the user's machine. Invented wheels, an invented
    index."""
    ext, tag = (".dll", "win_amd64") if WINDOWS else (".so", "manylinux2014_x86_64")
    version = "%d.%d.77" % gp.CUDA_BUILT_WITH

    def fetch(url, path):
        pkg = url.rsplit("/", 1)[1][:-4]
        with zipfile.ZipFile(path, "w") as z:
            z.writestr(f"nvidia/{pkg}/lib/lib{pkg}{ext}.12", "lib")
            z.writestr(f"{pkg}-{version}.dist-info/licenses/License.txt", f"NVIDIA licence for {pkg}")
            z.writestr(f"{pkg}-{version}.dist-info/METADATA", "Name: x")

    def index(url, timeout):
        pkg = url.split("/pypi/", 1)[1].split("/", 1)[0]
        files = [{"filename": f"{pkg}-{version}-py3-none-{tag}.whl", "url": f"https://files.example.invalid/{pkg}.whl"}]
        return io.BytesIO(json.dumps({"releases": {version: files}, "info": {"version": version}}).encode())
    monkeypatch.setattr(gp.urllib.request, "urlopen", index)
    monkeypatch.setattr(gp, "_download", fetch)
    (tmp_path / "lib").mkdir()
    gp._vendor_cuda_runtime(tmp_path / "lib", tmp_path)
    kept = {p.name: p.read_text() for p in (tmp_path / "lib").iterdir()}
    assert len(kept) == 4 and "METADATA" not in kept
    assert kept[f"nvidia-cublas-cu12-{version}.License.txt"] == "NVIDIA licence for nvidia-cublas-cu12"


@pytest.mark.parametrize("size,told,shown", [(700_000, True, "0.7 / 0.7 MB"), (12 << 20, True, "12 / 12 MB"), (700_000, False, "0.7 MB")])
def test_a_download_says_how_far_it_is(tmp_path, capsys, size, told, shown):
    """A small one said "0 / 0 MB"."""
    import http.server
    import threading

    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            if told:
                self.send_header("Content-Length", str(size))
            self.end_headers()
            self.wfile.write(b"x" * size)

        def log_message(self, *_):
            pass
    with http.server.HTTPServer(("127.0.0.1", 0), Page) as server:
        threading.Thread(target=server.handle_request, daemon=True).start()
        gp._download(f"http://127.0.0.1:{server.server_port}/pack.whl", tmp_path / "pack.whl")
    out = capsys.readouterr().out
    assert shown in out and "0 / 0" not in out and (tmp_path / "pack.whl").stat().st_size == size
