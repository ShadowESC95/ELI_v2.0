"""The GPU pack of a finished ELI: the build of its own llama.cpp that runs this computer's graphics card.

The app carries the build for the processor, which starts on every machine. The pack is the same build with the card's
library in it, at exactly the version the app carries, in
    <ELI root>/runtime/gpu/llama_cpp
which the runtime hook puts first on sys.path. Like models, it is a download per computer, never part of the installer.

Two packs, from ELI v2's own `gpu-packs` release:
  cuda     an NVIDIA card whose driver serves CUDA 12
  vulkan   every maker's cards: AMD, Intel, Qualcomm, and NVIDIA's older ones and older drivers
A Mac's app carries its graphics library itself (Metal, or Vulkan on an Intel Mac) and has no pack.

A pack stays only when it started here and a card gave right answers with it (eli.core.card_check). When the first one
for a card does not, the next one is tried.

An install from source takes the vulkan pack, or its like for a Mac, as its whole engine (scripts/eli_env.py llama).

Invoked via:  ELI --install-gpu-pack [--vulkan | --cuda] [--force]
              (ELI-Server.exe on Windows shows progress)
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import urllib.request
import zipfile
from pathlib import Path

PACK_REPOSITORY = "ShadowESC95/ELI_v2.0"
GPU_PACKS_DOWNLOAD = f"https://github.com/{PACK_REPOSITORY}/releases/download/gpu-packs"
_PACKS = {"cuda": ("linux_x86_64", "win_amd64"), "vulkan": ("linux_x86_64", "win_amd64", "linux_aarch64")}
CUDA_BUILT_WITH = (12, 6)
CUDA_NEEDED = (12, 0)
NOT_FETCHED, DOES_NOT_RUN = 1, 2


def _log_path() -> "Path | None":
    """Install log location — inside the user root, next to the pack itself, unless
    ELI_GPU_PACK_LOG names the file."""
    import os
    named = os.environ.get("ELI_GPU_PACK_LOG")
    if named:
        try:
            Path(named).parent.mkdir(parents=True, exist_ok=True)
            return Path(named)
        except OSError:
            return None
    root = os.environ.get("ELI_PROJECT_ROOT")
    if not root:
        return None
    try:
        p = Path(root) / "runtime"
        p.mkdir(parents=True, exist_ok=True)
        return p / "gpu-pack.log"
    except Exception:
        return None


def _record(line: str) -> None:
    """Append to the install log. Frozen GUI builds have no visible console, so
    without this a failure leaves the user (and a bug report) with nothing but
    'could not be installed or verified' and no way to find out why."""
    p = _log_path()
    if p is None:
        return
    try:
        import time
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
    except Exception:
        pass


_watching = None                                             # a window's label: told how far an installation is


def _say(msg: str) -> None:
    print(f"[gpu-pack] {msg}", flush=True)
    _record(msg)
    if _watching:
        _watching(msg)


def _fail(msg: str, code: int = NOT_FETCHED) -> int:
    print(f"[gpu-pack] ERROR: {msg}", file=sys.stderr, flush=True)
    _record(f"ERROR: {msg}")
    return code


def _windows_refused(detail: str) -> str:
    """The loader's line saying Windows refused a file (Smart App Control, an Application Control policy),
    or '' when it did not."""
    try:
        from eli.core.llama_cpu_compat import runtime_failure
    except Exception:
        return ""
    return next((ln.strip() for ln in str(detail or "").splitlines() if runtime_failure(ln) == "blocked"), "")


def last_failure() -> str:
    """The most recent recorded ERROR line, for the GUI to show the user."""
    p = _log_path()
    if p is None or not p.is_file():
        return ""
    try:
        errors = [l for l in p.read_text(encoding="utf-8", errors="replace").splitlines()
                  if " ERROR: " in l]
        return errors[-1].split(" ERROR: ", 1)[1].strip() if errors else ""
    except Exception:
        return ""


def _eli_root() -> Path:
    import os
    env = os.environ.get("ELI_PROJECT_ROOT")
    if env:
        return Path(env)
    raise RuntimeError("ELI_PROJECT_ROOT not set — run via the ELI executable")


def _cuda_from_driver(drv: tuple[int, int]) -> tuple[int, int] | None:
    """The newest CUDA an NVIDIA driver serves, coarse: enough to tell whether it is CUDA 12."""
    major = drv[0]
    for min_drv, cuda in ((550, (12, 4)), (545, (12, 3)), (535, (12, 2)), (525, (12, 1))):
        if major >= min_drv:
            return cuda
    return None


def _driver_cuda_version() -> tuple[int, int] | None:
    """The newest CUDA the NVIDIA driver here serves: as nvidia-smi says it, else by the driver's own version, for
    hybrid laptops and very new drivers leave that line out. None without a driver that answers."""
    from eli.core import hardware_profile as hardware
    smi = hardware.nvidia_smi_path()
    for args in ([smi], [smi, "-q"]) if smi else ():
        try:
            said = subprocess.run(args, capture_output=True, text=True, timeout=20, env=hardware._external_tool_env()).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        m = re.search(r"CUDA Version\s*:?\s*(\d+)\.(\d+)", said or "")
        if m:
            return int(m.group(1)), int(m.group(2))
    driver = Path("/proc/driver/nvidia/version")
    said = (hardware._nvidia_cards(timeout=20) or [{}])[0].get("driver") if smi else (
        driver.read_text(errors="replace") if driver.is_file() else "")
    m = re.search(r"\b(\d{3})\.(\d+)", said or "")
    return _cuda_from_driver((int(m.group(1)), int(m.group(2)))) if m else None


def _platform_tag() -> str:
    """The wheel platform of the Python running this: on Windows for ARM an x64 app runs emulated and takes x64 files."""
    return re.sub(r"[-.]", "_", sysconfig.get_platform())


def ways_for(served: tuple[int, int] | None, has_card: bool, platform_tag: str) -> list[str]:
    """The packs for a computer whose NVIDIA driver serves CUDA `served`, the fastest first; [] with no card."""
    ways = ["cuda"] if served and served >= CUDA_NEEDED else []
    if ways or has_card:
        ways.append("vulkan")
    return [way for way in ways if platform_tag in _PACKS[way]]


def _ways() -> list[str]:
    from eli.core.hardware_profile import detect_hardware
    return ways_for(_driver_cuda_version(), detect_hardware().has_gpu, _platform_tag())


def pack_backend_for() -> str:
    """The pack this machine is offered first."""
    return (_ways() or ["vulkan"])[0]


def _has_library(libdir: Path, backend: str) -> bool:
    return any(libdir.glob(f"*ggml-{backend}.*"))


def _cuda_runtime_missing(libdir: Path) -> str:
    """The NVIDIA libraries a CUDA pack still needs beside it, "" when it has them: without them it loads only where the
    whole CUDA toolkit is installed."""
    return ", ".join(name for name in ("cudart", "cublas") if _has_library(libdir, "cuda") and not any(libdir.glob(f"*{name}*")))


def _bundled_gpu_dir() -> Path | None:
    """Directory of GPU-pack wheels shipped inside the bundle or portable tar."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass:
            candidates.append(Path(meipass) / "gpu-packs")
    try:
        root = _eli_root()
        candidates.append(root / "gpu-packs")
    except RuntimeError:
        pass
    for d in candidates:
        try:
            if d.is_dir() and any(d.glob("*.whl")):
                return d
        except Exception:
            continue
    return None


def _pack_name(way: str, version: str, tag: str = "") -> str:
    return f"{way}-llama_cpp_python-{version}-py3-none-{tag or _platform_tag()}.whl"


def engine_wheel(version: str) -> str:
    """The published build that serves this whole kind of computer, every processor and every maker's cards; "" where
    there is none."""
    if sys.platform == "darwin":
        return _pack_name("metal", version, "macosx_14_0_arm64") if platform.machine() == "arm64" else (
            _pack_name("vulkan", version, "macosx_13_0_x86_64"))
    return _pack_name("vulkan", version) if _platform_tag() in _PACKS["vulkan"] else ""


def _bundled_wheel(way: str) -> Path | None:
    """The pack of this build's version in a folder beside the app, for a computer without internet."""
    folder, version = _bundled_gpu_dir(), _wanted_pack_version()
    wheel = folder / _pack_name(way, version) if folder and version else None
    return wheel if wheel and wheel.is_file() else None


def _activate_staged_gpu_pack(
    staging: Path,
    *,
    dest: Path,
    backend: str,
    version: str,
    source: str,
    allow_download: bool = True,
) -> int:
    """Fetch the CUDA runtime if needed, move the pack into dest, check it, write its markers.

    The NVIDIA runtime (cudart, cublas) is fetched only when the pack does not carry it, and only
    when ``allow_download``: the start-up hook installs a bundled pack before ELI's network guard
    exists and without anyone having asked for a download, so there it never fetches anything."""
    if not (staging / "llama_cpp").is_dir():
        return _fail("wheel did not contain a llama_cpp package")

    libdir = staging / "llama_cpp" / "lib"
    missing = _cuda_runtime_missing(libdir)
    if missing and not allow_download:
        return _fail(f"the pack does not carry NVIDIA's {missing}. Fetching them is a download, so it is left for an install "
                     "you ask for (the model load screen, or ELI --install-gpu-pack).")
    if missing:
        try:
            with tempfile.TemporaryDirectory() as td:
                _vendor_cuda_runtime(libdir, Path(td))
        except Exception as exc:
            return _fail(f"could not fetch the CUDA runtime libraries: {exc}")

    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True, exist_ok=True)
    for item in staging.iterdir():
        shutil.move(str(item), str(dest / item.name))

    _say(f"starting the {backend} pack on this computer, and comparing the card's answers with the processor's…")
    ok, why = _verify(dest)
    if not ok:
        shutil.rmtree(dest, ignore_errors=True)
        refused = _windows_refused(why)
        return _fail(f"the {backend} pack is no use here and was removed: "
                     + (f"Windows refused to load it ({refused})" if refused else why), DOES_NOT_RUN)

    (dest / ".gpu_pack.json").write_text(
        json.dumps({"version": version, "backend": backend, "source": source}, indent=2),
        encoding="utf-8",
    )
    (dest / ".gpu_pack_ok").write_text("verified", encoding="utf-8")
    (dest.parent / _BUNDLE_FAILED).unlink(missing_ok=True)
    record_gpu_choice(dest.parent)
    _say(f"installed and verified at {dest}")
    _say("done — the model loader will now offload layers to the GPU.")
    return 0


def _pack_backend(dest: Path) -> str:
    try:
        meta = json.loads((dest / ".gpu_pack.json").read_text(encoding="utf-8"))
        return str((meta or {}).get("backend") or "").strip().lower()
    except Exception:
        return ""


def _version_from_init(init_py: Path) -> str | None:
    try:
        m = re.search(r"""__version__\s*=\s*["']([^"']+)""",
                      Path(init_py).read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    return m.group(1) if m else None


def _is_pack_path(entry) -> bool:
    """A sys.path entry that is an installed GPU pack (<ELI root>/runtime/gpu)."""
    return "runtime/gpu" in str(entry).replace("\\", "/")


def bundled_runtime_version() -> str | None:
    """The llama_cpp version this ELI runs without a pack, read from disk (importing
    it would load its native libraries): the frozen build's own or, run from source,
    the one installed for this Python (the first on sys.path that is not a pack).
    None when there is none. Run from source this used to be None, and then every
    pack counted as matching: one left from an earlier llama.cpp was put in front
    of the newer runtime packaging/llama_source.py had installed."""
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        return _version_from_init(Path(meipass) / "llama_cpp" / "__init__.py")
    for entry in sys.path:
        init = Path(entry or ".") / "llama_cpp" / "__init__.py"
        if not _is_pack_path(entry) and init.is_file():
            return _version_from_init(init)
    return None


def pack_version(dest: Path) -> str | None:
    found = _version_from_init(Path(dest) / "llama_cpp" / "__init__.py")
    if found:
        return found
    try:
        meta = json.loads((Path(dest) / ".gpu_pack.json").read_text(encoding="utf-8"))
    except Exception:
        return None
    return str(meta.get("version") or "") or None


def pack_matches_runtime(dest: Path) -> bool:
    """True unless both versions are known and differ."""
    want = bundled_runtime_version()
    try:
        have = pack_version(dest)
    except Exception:
        have = None
    return not want or not have or want == have


def outdated_pack(dest: Path | None = None) -> str | None:
    """The version of an installed pack that came with an earlier ELI whose llama.cpp this
    build no longer runs; None when there is no such pack."""
    try:
        dest = dest or (_eli_root() / "runtime" / "gpu")
    except RuntimeError:
        return None
    if not (dest / "llama_cpp").is_dir() or not (dest / ".gpu_pack.json").is_file():
        return None
    return None if pack_matches_runtime(dest) else pack_version(dest)


def _wanted_pack_version() -> str | None:
    """The only pack version this build may install: its own runtime's."""
    return bundled_runtime_version()


def gpu_pack_operational(dest: Path | None = None) -> bool:
    """True when a verified pack loads and reports GPU offload in THIS environment.

    Matches the frozen runtime hook: a pack whose backend cannot bind here is
    treated as not installed.
    """
    try:
        root = _eli_root()
    except RuntimeError:
        return False
    dest = dest or (root / "runtime" / "gpu")
    if not (dest / "llama_cpp").is_dir() or not pack_matches_runtime(dest):
        return False
    had_marker = (dest / ".gpu_pack_ok").is_file()
    if not had_marker and not (dest / ".gpu_pack.json").is_file():
        return False
    ok, _detail = _verify(dest)
    if ok and not had_marker:
        try:
            (dest / ".gpu_pack_ok").write_text("verified", encoding="utf-8")
        except OSError:
            pass
    return bool(ok)


def record_gpu_choice(runtime: Path) -> None:
    """Installing a pack is choosing the GPU. Without this, a "Use CPU only" answer
    from an earlier launch stayed in runtime/.gpu_choice, switched the new pack off
    again at every boot, the load screen said "GPU backend: not installed", and the
    next Install downloaded the same ~1.2 GB again (live: three times in a day)."""
    try:
        runtime.mkdir(parents=True, exist_ok=True)
        (runtime / ".gpu_choice").write_text("gpu-installed", encoding="utf-8")
    except Exception:
        pass


def record_does_not_run(runtime: Path) -> None:
    """No pack of this build runs here: it is not offered again until there is another build."""
    try:
        runtime.mkdir(parents=True, exist_ok=True)
        (runtime / ".gpu_choice").write_text(f"cpu-install-failed {_wanted_pack_version() or ''}".strip(), encoding="utf-8")
    except OSError:
        _record("the result was not recorded; the pack is offered again at the next start")


def stays_on_processor(runtime: Path) -> bool:
    """The user chose the processor, or this build's packs were tried here and none ran. A card put in since, and a
    newer build, are offered."""
    try:
        choice, _, build = (runtime / ".gpu_choice").read_text(encoding="utf-8", errors="replace").strip().partition(" ")
    except OSError:
        return False
    return choice == "cpu-user-choice" or (choice == "cpu-install-failed" and build == _wanted_pack_version())


def pack_switched_off_by_cpu_choice(root: Path | None = None) -> bool:
    """A verified pack is on disk, but an earlier CPU-only choice keeps it from loading."""
    try:
        root = root or _eli_root()
    except RuntimeError:
        return False
    marker = root / "runtime" / ".gpu_choice"
    try:
        choice = marker.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return False
    return choice.startswith("cpu") and gpu_pack_looks_installed(root / "runtime" / "gpu")


def enable_installed_pack(root: Path | None = None) -> bool:
    """Switch an installed pack back on without downloading it. Takes effect next launch."""
    try:
        root = root or _eli_root()
    except RuntimeError:
        return False
    if not gpu_pack_looks_installed(root / "runtime" / "gpu"):
        return False
    record_gpu_choice(root / "runtime")
    return True


def gpu_pack_looks_installed(dest: Path | None = None) -> bool:
    """Cheap, non-invasive check: was this pack verified before, and are its
    files still there? Does NOT spawn a subprocess or touch the GPU/driver.

    ``gpu_pack_operational()`` re-proves offload live every call, which is
    right at install time but wrong on every normal boot: a transient driver
    hiccup or busy GPU makes the live probe fail even when the pack is fine,
    and treating that as "not installed" deleted a working pack and
    re-downloaded it on the next launch. Boot-time callers should use this
    check first and only fall back to the live probe when it can't confirm
    the pack (missing marker/files) — see ``ensure_gpu_pack_for_hardware``
    and ``eli.core.gpu_pack_runtime.try_activate_gpu_pack``.
    """
    try:
        root = _eli_root()
    except RuntimeError:
        return False
    dest = dest or (root / "runtime" / "gpu")
    if not (dest / ".gpu_pack_ok").is_file() or not (dest / "llama_cpp").is_dir():
        return False
    if not pack_matches_runtime(dest):
        return False
    meta_path = dest / ".gpu_pack.json"
    if not meta_path.is_file():
        return False
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        return False
    backend = str((meta or {}).get("backend") or "").strip().lower()
    lib = dest / "llama_cpp" / "lib"
    return backend in _PACKS and _has_library(lib, backend)


def _install_pack(way: str, dest: Path, *, allow_download: bool = True) -> int:
    """Install one pack at this build's version: the one beside the app, else downloaded."""
    from eli.core.hardware_profile import _vulkan_loader_present
    if way == "vulkan" and not _vulkan_loader_present():
        return _fail(
            "the system's Vulkan loader is missing. Install your graphics card's driver (Windows) or the "
            "distribution's package (Debian/Ubuntu: libvulkan1, Fedora: vulkan-loader) and try again."
        )
    version = _wanted_pack_version()
    if not version:
        return _fail("no llama.cpp is installed for ELI here, so no pack can match it (scripts/eli_env.py llama)")
    wheel = _bundled_wheel(way)
    source = str(wheel or f"{GPU_PACKS_DOWNLOAD}/{_pack_name(way, version)}")
    with tempfile.TemporaryDirectory() as td:
        if wheel is None:
            _say(f"downloading llama-cpp-python {version} ({way}, {_platform_tag()})…")
            wheel = Path(td) / "pack.whl"
            try:
                _download(source, wheel)
            except Exception as exc:
                return _fail(f"download failed: {exc} ({source})")
        else:
            _say(f"using the pack beside the app: {wheel.name}")
        staging = Path(td) / "unpacked"
        try:
            with zipfile.ZipFile(wheel) as z:
                z.extractall(staging)
        except Exception as exc:
            return _fail(f"wheel unpack failed: {exc}")
        return _activate_staged_gpu_pack(staging, dest=dest, backend=way, version=version, source=source,
                                         allow_download=allow_download)


_BUNDLE_FAILED = ".gpu_bundle_failed"


def _bundle_stamp(path: Path) -> dict:
    st = path.stat()
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns}


def _failed_bundles(runtime: Path) -> dict:
    """{wheel name: its stamp and why it failed} of the packs beside the app that did not install."""
    try:
        said = json.loads((runtime / _BUNDLE_FAILED).read_text(encoding="utf-8"))
        return {name: stamp for name, stamp in said.items() if isinstance(stamp, dict)}
    except (OSError, ValueError, AttributeError):
        return {}


def ensure_gpu_pack_for_hardware(*, bundle_only: bool = False) -> int:
    """Install a verified GPU pack for this computer's card, the ones beside the app before the network's.

    Safe to call before llama_cpp is imported. Returns 0 when GPU offload is ready
    or when no GPU is present; non-zero only on an explicit install failure.
    """
    try:
        root = _eli_root()
    except RuntimeError:
        return 0
    if bundle_only and _bundled_gpu_dir() is None:
        return 1

    dest = root / "runtime" / "gpu"
    if gpu_pack_looks_installed(dest):
        return 0
    if gpu_pack_operational(dest):
        return 0
    if (dest / ".gpu_pack_ok").is_file():
        try:
            (dest / ".gpu_pack_ok").unlink(missing_ok=True)
        except Exception:
            pass

    runtime = root / "runtime"
    ways = _ways()
    runtime.mkdir(parents=True, exist_ok=True)
    if not ways:
        (runtime / ".gpu_choice").write_text("cpu-no-gpu-hardware", encoding="utf-8")
        return 0
    if not bundle_only:
        return install([])
    failed = _failed_bundles(runtime)
    for way in ways:
        wheel = _bundled_wheel(way)
        if wheel is None or {k: failed.get(wheel.name, {}).get(k) for k in ("size", "mtime_ns")} == _bundle_stamp(wheel):
            continue
        if _install_pack(way, dest, allow_download=False) == 0:
            return 0
        failed[wheel.name] = {**_bundle_stamp(wheel), "reason": last_failure()}
        (runtime / _BUNDLE_FAILED).write_text(json.dumps(failed, indent=2), encoding="utf-8")
    return 1


def install(argv: list[str] | None = None, progress=None) -> int:
    """Install the GPU pack with ELI's net open for this download alone. `progress` is told each step and how far a
    download is; what goes wrong is written down, for a caller on a worker thread sees only the code returned."""
    global _watching
    _watching = progress
    try:
        try:
            from eli.core.netguard import allow_network
        except Exception:
            return _install(argv)
        with allow_network("gpu-pack install"):
            return _install(argv)
    except Exception:
        import traceback
        return _fail(f"unexpected error:\n{traceback.format_exc()}")
    finally:
        _watching = None


def _install(argv: list[str] | None = None) -> int:
    argv = argv or []
    try:
        root = _eli_root()
    except RuntimeError as exc:
        return _fail(str(exc))

    dest = root / "runtime" / "gpu"
    if (dest / "llama_cpp").is_dir() and "--force" not in argv:
        if gpu_pack_operational(dest):
            _say(f"GPU pack already installed at {dest} (use --force to reinstall)")
            return 0
        _say("GPU pack present but cannot offload — reinstalling…")

    # one the user names needs no card to be found
    ways = [way for way in _PACKS if f"--{way}" in argv and _platform_tag() in _PACKS[way]] or _ways()
    if not ways:
        if sys.platform == "darwin":
            return _fail("a Mac needs no GPU pack: its app carries the library for the card.", DOES_NOT_RUN)
        return _fail(
            f"no graphics card was found on this computer ({_platform_tag()}). If you have one the driver does not "
            "show, try it with:  ELI --install-gpu-pack --vulkan. The processor keeps working either way.", DOES_NOT_RUN)
    codes = []
    for i, way in enumerate(ways):
        if i:
            _say(f"trying the {way} pack instead…")
        codes.append(_install_pack(way, dest))
        if codes[-1] == 0:
            return 0
    _say("ELI stays on the processor (fully functional).")
    return NOT_FETCHED if NOT_FETCHED in codes else DOES_NOT_RUN


def _download(url: str, path: Path) -> None:
    with urllib.request.urlopen(url, timeout=60) as r, open(path, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while chunk := r.read(1 << 20):
            f.write(chunk)
            done += len(chunk)
            mb = lambda n: f"{n / (1 << 20):.1f}" if n < (10 << 20) else f"{n // (1 << 20)}"
            far = f"{mb(done)} / {mb(total)} MB" if total else f"{mb(done)} MB"
            print(f"\r[gpu-pack] {far}", end="", flush=True)
            if _watching:
                _watching(f"Downloading: {far}")
        print(flush=True)


def _vendor_cuda_runtime(libdir: Path, tmp: Path) -> None:
    """Fetch cudart + cublas from NVIDIA's official PyPI wheels into libdir, with the licence each wheel
    carries (NVIDIA's CUDA EULA) beside them as <package>-<version>.<its name>.

    Prefer the CUDA minor the pack was built against, then newer 12.x lines — a too-old
    cudart against a newer libggml-cuda.so is what made verify delete a pack after
    ggml_cuda_init already found the GPU.
    """
    want_ext = ".dll" if sys.platform == "win32" else ".so"
    major, built = CUDA_BUILT_WITH
    minor_candidates = [f"{major}.{m}" for m in range(built, built + 8)]

    def _pick(files):
        for f in files:
            n = f["filename"]
            if not n.endswith(".whl"):
                continue
            if sys.platform == "win32":
                if "win_amd64" in n:
                    return f
            elif "manylinux" in n and "x86_64" in n:
                return f
        return None

    for pkg in ("nvidia-cuda-runtime-cu12", "nvidia-cublas-cu12"):
        with urllib.request.urlopen(f"https://pypi.org/pypi/{pkg}/json", timeout=30) as r:
            meta = json.load(r)
        hit = None
        ver = None
        for minor in minor_candidates:
            versions = sorted(
                (v for v in meta["releases"] if v.startswith(minor + ".")),
                key=lambda v: tuple(int(x) for x in v.split(".")),
                reverse=True,
            )
            for candidate in versions:
                hit = _pick(meta["releases"][candidate])
                if hit:
                    ver = candidate
                    break
            if hit:
                break
        if not hit:
            ver = meta["info"]["version"]
            hit = _pick(meta["releases"].get(ver) or [])
        if not hit:
            raise RuntimeError(f"no x86_64 wheel for {pkg} (CUDA {minor_candidates[0]}+)")
        _say(f"fetching CUDA runtime component {pkg} {ver}…")
        whl = tmp / f"{pkg}.whl"
        _download(hit["url"], whl)
        with zipfile.ZipFile(whl) as z:
            for name in z.namelist():
                base = name.rsplit("/", 1)[-1]
                if want_ext in base and ("/bin/" in name or "/lib/" in name):
                    target = libdir / base
                elif ".dist-info/" in name and base.lower().startswith(("licen", "copying", "notice")):
                    target = libdir / f"{pkg}-{ver}.{base}"
                else:
                    continue
                with z.open(name) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)


def _verify(dest: Path) -> tuple[bool, str]:
    """Whether the pack starts here and a card of it answers as the processor does: (yes, why not)."""
    from eli.core import card_check
    missing = _cuda_runtime_missing(dest / "llama_cpp" / "lib")
    why = f"it lacks NVIDIA's {missing}" if missing else card_check.pack_fails(dest)
    return not why, why


def preload_native_libs(pack_dir: str | Path) -> None:
    """Open the pack's own libraries before the bindings do. A finished app has its folder on LD_LIBRARY_PATH, and there
    the pack's libllama took the app's own libggml: a pack that says it has no card. Each is opened by its path here, so
    whatever asks for it by name afterwards gets this one."""
    import ctypes
    import os
    lib = Path(pack_dir) / "llama_cpp" / "lib"
    if not lib.is_dir():
        return
    from eli.core.hardware_profile import a_separate_card_beside_nvidia
    os.environ.pop("ELI_ENGINE_WITHOUT", None)
    if _has_library(lib, "cuda") and not a_separate_card_beside_nvidia():
        os.environ["ELI_ENGINE_WITHOUT"] = "vulkan"
    if sys.platform == "win32":
        os.add_dll_directory(str(lib))
        wanted = [f for name in ("cudart64*.dll", "cublasLt64*.dll", "cublas64*.dll") for f in sorted(lib.glob(name))]
    else:
        wanted = [f for name in ("libcudart.so*", "libcublasLt.so*", "libcublas.so*") for f in sorted(lib.glob(name))]
        if _has_library(lib, "vulkan"):
            # an app's own XDG_DATA_DIRS hides the drivers' lists from the loader
            drivers = [str(f) for d in ("/usr/share/vulkan/icd.d", "/etc/vulkan/icd.d", "/usr/lib/x86_64-linux-gnu/GL/vulkan/icd.d")
                       for f in sorted(Path(d).glob("*.json"))]
            if drivers:
                os.environ.setdefault("VK_ICD_FILENAMES", ":".join(drivers))
            wanted.append("libvulkan.so.1")
        wanted += [lib / "libggml-base.so", lib / "libggml.so"]
    for f in wanted:
        try:
            ctypes.CDLL(str(f), mode=getattr(ctypes, "RTLD_GLOBAL", 0))
        except OSError as exc:
            _record(f"{f} could not be opened first: {exc}")


def activate_gpu_pack_runtime(dest: str | Path, *, verify: bool = True) -> bool:
    """Make an installed GPU pack the active llama_cpp in THIS process.

    Install-time verification runs in a throwaway subprocess; the live GUI
    process may already have imported the bundled CPU runtime, or may need
    ``llama_backend_init()`` before ``llama_supports_gpu_offload()`` is true
    (common for Vulkan on Intel iGPU inside AppImage/portable builds).
    """
    import sys

    pack = Path(dest)
    if not (pack / "llama_cpp").is_dir():
        return False
    if not pack_matches_runtime(pack):
        _say(f"GPU pack {pack_version(pack)} does not match this build's runtime "
             f"{bundled_runtime_version()} — staying on the bundled runtime until the "
             f"matching pack is installed")
        return False
    if not (pack / ".gpu_pack_ok").is_file() and not gpu_pack_operational(pack):
        return False

    pack_s = str(pack.resolve())
    _mod = sys.modules.get("llama_cpp")
    if _mod is not None and str(getattr(_mod, "__file__", "") or "").startswith(pack_s):
        return True
    _running, _have = getattr(_mod, "__version__", None), pack_version(pack)
    if _running and _have and _running != _have:
        _say(f"llama_cpp {_running} is already running in this process: GPU pack {_have} takes effect on the "
             f"next start")
        return False
    for q in list(sys.path):
        if _is_pack_path(q) and q != pack_s:
            try:
                sys.path.remove(q)
            except ValueError:
                continue
    if pack_s not in sys.path:
        sys.path.insert(0, pack_s)
    os.environ.pop("ELI_DISABLE_GPU_PACK", None)             # an engine started under it loads no card

    preload_native_libs(pack)

    for name in [k for k in list(sys.modules)
                 if k == "llama_cpp" or k.startswith("llama_cpp.")]:
        sys.modules.pop(name, None)

    try:
        import llama_cpp
        from llama_cpp import llama_cpp as _lc

        _lc.llama_backend_init()
        return not verify or bool(llama_cpp.llama_supports_gpu_offload())
    except Exception:
        return False


def deactivate_gpu_pack_runtime(dest: str | Path | None = None) -> None:
    """Drop the GPU pack from sys.path and unload llama_cpp (bundled CPU resumes)."""
    import sys

    pack_s = str(Path(dest).resolve()) if dest else ""
    for q in list(sys.path):
        if _is_pack_path(q) or (pack_s and q == pack_s):
            try:
                sys.path.remove(q)
            except ValueError:
                continue
    for name in [k for k in list(sys.modules)
                 if k == "llama_cpp" or k.startswith("llama_cpp.")]:
        sys.modules.pop(name, None)
