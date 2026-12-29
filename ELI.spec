# -*- mode: python ; coding: utf-8 -*-
"""
ELI v2 — PyInstaller build specification (Windows / macOS / Linux).

Build:  pyinstaller --noconfirm ELI.spec
Output: dist/ELI/            (onedir bundle; dist/ELI.app on macOS)

Design notes
------------
* One-dir build. The full dependency stack is multi-GB; a one-file build
  would re-extract it on every launch.
* Version, metadata and the Windows version resource are all derived from
  pyproject.toml — nothing is hardcoded here.
* Data files are taken from `git ls-files` ONLY. The working tree contains
  user-personal files (config/settings.json, config/api_token, certs) and
  ~100 GB of local models that must never ship; the git index is the
  authoritative "safe to redistribute" manifest.
* The eli/ source tree ships as data as well as compiled modules: ELI
  self-inspects its own code (code examiner, truth report, plugin discovery,
  self-upgrade) and resolves its project root by locating that tree.
* Chat GGUF models and diffusion weights are runtime downloads, never bundled
  (size). The Piper voices of the project's local-assets-v2.1 release and the
  nomic text embedder ARE bundled (below; ELI_REQUIRE_VOICES / ELI_REQUIRE_EMBEDDER
  make a build without them fail), as are gpu-packs/*.whl when present. The
  voices' licences: models/MODEL_LICENSES.md.
* Mutable-state routing for frozen installs lives in
  packaging/pyinstaller/rthook_eli_frozen_paths.py.
"""

import os
import platform
import re
import subprocess
import sys
from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
    copy_metadata,
)

ROOT = Path(SPECPATH).resolve()  # noqa: F821 — SPECPATH is provided by PyInstaller
sys.path.insert(0, str(ROOT))

APP_NAME = "ELI"


def _fail(msg: str) -> None:
    raise SystemExit(f"\n[ELI.spec] BUILD FAILED: {msg}\n")


# ── Version — single source of truth is pyproject.toml ──────────────────────
sys.path.insert(0, str(ROOT / "packaging" / "pyinstaller"))
import gen_version_info  # noqa: E402

APP_VERSION = gen_version_info.project_version(ROOT)
print(f"[ELI.spec] building {APP_NAME} {APP_VERSION}")

# ── Sanity checks (fail early, fail loud) ────────────────────────────────────
if not (ROOT / "eli" / "gui" / "app.py").is_file():
    _fail(f"eli package not found under {ROOT} — run PyInstaller from the repo root.")

ICON_ICO = ROOT / "packaging" / "desktop" / "Eli_Icon.ico"
ICON_PNG = ROOT / "packaging" / "desktop" / "eli-256.png"  # 256px master; Eli_Icon.png is only 175px and renders fuzzy
for icon in (ICON_ICO, ICON_PNG):
    if not icon.is_file():
        _fail(f"application icon missing: {icon}")

ENTRY = ROOT / "packaging" / "pyinstaller" / "eli_entry.py"
RTHOOK = ROOT / "packaging" / "pyinstaller" / "rthook_eli_frozen_paths.py"
for req in (ENTRY, RTHOOK):
    if not req.is_file():
        _fail(f"required build file missing: {req}")


# ── Data files — git index is the redistribution manifest ───────────────────
def _tracked(prefix: str) -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z", "--", prefix],
            capture_output=True, text=True, check=True, cwd=ROOT,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        _fail(
            "data-file manifest requires `git ls-files` (the working tree holds "
            f"personal files that must not ship). git failed: {exc}"
        )
    return [ROOT / rel for rel in out.split("\0") if rel]


DATA_PREFIXES = [
    "eli",                # source tree — self-inspection + project-root detection
    "api",                # REST server + web chat UI (api.server)
    "config",             # tracked seeds only: settings.example.json, templates/, gpu_profiles.json
    "blueprints",         # capability/actions reference read at runtime
    "docs",               # user docs surfaced from the GUI
    "packaging/desktop",  # app icons (eli/gui/branding.py)
    "pyproject.toml",     # runtime version detection (_eli_app_version)
    "LICENSE",
    "NOTICE",
    "THIRD_PARTY_NOTICES.md",
    "README.md",
    "models/README.txt",
    "models/MODEL_LICENSES.md",
    "packaging/notices",  # terms of libraries compiled into a package that does not name them
]

datas: list[tuple[str, str]] = []
for prefix in DATA_PREFIXES:
    files = [f for f in _tracked(prefix) if f.is_file() and f.suffix != ".pyc"]
    if not files:
        _fail(f"no git-tracked files found for required data prefix: {prefix!r}")
    for f in files:
        datas.append((str(f), str(f.parent.relative_to(ROOT)) or "."))

# Generated (untracked) manifests ELI's introspection reads at runtime. Fresh
# checkouts create them with `python tools/bootstrap_claims_artifacts.py`
# (release.yml does this before building); absent files only degrade
# introspection detail, so warn instead of failing.
for name in ("capability_manifest.json", "capability_inventory.generated.json"):
    gen = ROOT / name
    if gen.is_file():
        datas.append((str(gen), "."))
    else:
        print(f"[ELI.spec] WARNING: {name} missing — run tools/bootstrap_claims_artifacts.py to bundle it")

# Which source this bundle was built from. The runtime hook copies eli/ into the user's data folder
# once per bundle; keyed on the version alone, a second build under the same number (a dry run, a
# release rebuilt under its tag) found the first one's copy and ran its code.
def _build_stamp() -> str:
    def _git(*args: str) -> str:
        try:
            return subprocess.run(["git", *args], capture_output=True, text=True, cwd=ROOT).stdout
        except OSError:
            return ""
    stamp = _git("rev-parse", "HEAD").strip() or "unknown"
    changed = _git("diff", "HEAD")
    if changed:
        import hashlib
        stamp += "-" + hashlib.sha1(changed.encode("utf-8", "replace")).hexdigest()[:12]
    return stamp


import tempfile as _tempfile
_stamp_file = Path(_tempfile.mkdtemp(prefix="eli_stamp_")) / "build_stamp.txt"
_stamp_file.write_text(_build_stamp() + "\n", encoding="utf-8")
datas.append((str(_stamp_file), "."))

# Piper TTS voices — full voice UX ships in the bundle. The .onnx weights are
# NOT in git (too big); CI downloads them from the project's own
# `local-assets-v2.1` release into tts_piper/piper before building (the same
# voice set previous full tarballs shipped). ELI_REQUIRE_VOICES=1 (set in CI)
# makes a voiceless build a hard failure instead of a silent regression.
_voice_dir = ROOT / "tts_piper" / "piper"
_voice_files = sorted(_voice_dir.glob("*.onnx*")) if _voice_dir.is_dir() else []
if not any(f.suffix == ".onnx" for f in _voice_files):
    if os.environ.get("ELI_REQUIRE_VOICES") == "1":
        _fail("ELI_REQUIRE_VOICES=1 but no .onnx voices in tts_piper/piper — "
              "run: gh release download local-assets-v2.1 --pattern '*.onnx*' --dir tts_piper/piper")
    print("[ELI.spec] WARNING: no Piper voices in tts_piper/piper — bundle will rely on runtime voice download")
for f in _voice_files:
    datas.append((str(f), "tts_piper/piper"))

# Text embedder (nomic-embed, ~84 MB) — REQUIRED for memory / RAG / knowledge-graph
# recall. Not in git (a GGUF weight); CI downloads it to models/embeddings/ before
# building. Bundling it means the packaged app has working semantic memory offline
# instead of degrading to keyword-only ("Embed model not found"). vector_store
# searches the frozen-bundle location when the writable data-dir copy is absent.
_embed_file = ROOT / "models" / "embeddings" / "nomic-embed-text-v1.5.Q4_K_M.gguf"
if _embed_file.is_file():
    datas.append((str(_embed_file), "models/embeddings"))
elif os.environ.get("ELI_REQUIRE_EMBEDDER") == "1":
    _fail("ELI_REQUIRE_EMBEDDER=1 but models/embeddings/nomic-embed-text-v1.5.Q4_K_M.gguf "
          "is missing — run: python -m eli.core.model_download --aux")
else:
    print("[ELI.spec] WARNING: no embedder in models/embeddings — packaged memory "
          "will fall back to keyword recall until the model is downloaded at runtime")

# GPU acceleration packs (CUDA/Vulkan llama-cpp wheels) — bundled when present in
# gpu-packs/ before PyInstaller. CI deliberately omits them from the AppImage build
# (GitHub 2 GiB asset cap); portable tarballs bundle via package_desktop_app.sh.
_gpu_pack_dir = ROOT / "gpu-packs"
_gpu_pack_files = sorted(_gpu_pack_dir.glob("*.whl")) if _gpu_pack_dir.is_dir() else []
if _gpu_pack_files:
    for f in _gpu_pack_files:
        datas.append((str(f), "gpu-packs"))
    print(f"[ELI.spec] bundling {len(_gpu_pack_files)} GPU pack wheel(s)")
elif os.environ.get("ELI_REQUIRE_GPU_PACKS") == "1":
    _fail("ELI_REQUIRE_GPU_PACKS=1 but gpu-packs/*.whl missing — "
          "run: gh release download gpu-packs --pattern '*.whl' --dir gpu-packs")
else:
    print("[ELI.spec] WARNING: no gpu-packs/*.whl — AppImage will download GPU pack at first launch")


# ── Hidden imports ───────────────────────────────────────────────────────────
def _optional_collect(package: str, *, data: bool = False, libs: bool = False):
    """Collect an optional dependency if installed; report and skip otherwise."""
    try:
        __import__(package)
    except Exception:
        print(f"[ELI.spec] optional dependency not installed — skipped: {package}")
        return []
    if libs:
        return collect_dynamic_libs(package)
    if data:
        return collect_data_files(package)
    return collect_submodules(package)


hiddenimports = []
# ELI loads its own modules dynamically everywhere (plugin loader via
# pkgutil.iter_modules, kernel pipeline, executor via importlib) — collect all.
hiddenimports += collect_submodules("eli")
hiddenimports += collect_submodules("api")
# numpy 2.x: the standard hook missed numpy._core._exceptions on Linux and
# the frozen app died importing numpy — collect the whole package explicitly.
hiddenimports += collect_submodules("numpy")
# Dynamic-dispatch third-party packages PyInstaller cannot trace statically.
# segno + cryptography are lazy-imported for LAN QR / HTTPS phone mic — without
# an explicit collect the frozen Windows GUI shows "QR unavailable" / no certs.
# markdown loads its extensions (tables, fenced code) by name when a reply or document is laid out.
for pkg in (
    "pyttsx3", "plyer.platforms", "uvicorn",
    "fastapi", "starlette", "segno", "cryptography",
    "websockets", "httptools", "anyio", "sniffio", "markdown",
):
    hiddenimports += _optional_collect(pkg)
try:
    import segno as _segno_probe  # noqa: F401
    import cryptography as _crypto_probe  # noqa: F401
except ImportError as _e:
    _fail(f"web-server packaging requires segno + cryptography in the build venv: {_e}")
# Scientific / simulation + 3D-mesh stack: meshio loads a submodule per file
# format at runtime and matplotlib/plotly/pandas pull dynamic backends, so the
# standard hooks miss pieces and the frozen app's mesh analysis / plotting /
# simulations would fail. Collect them whole so 2D/3D/(time-evolving) 4D plots,
# graphs and mesh inspection work in the packaged build, not just from source.
for pkg in ("meshio", "matplotlib", "mpl_toolkits", "pandas", "plotly", "scipy"):
    hiddenimports += _optional_collect(pkg)
# Coqui XTTS-v2 — the neural voice-clone engine. `eli/perception/tts_xtts.py`
# imports `TTS` LAZILY, inside xtts_available(), so PyInstaller's static analysis
# never sees it. The v2.1.65 AppImage proved the consequence: pip installed
# coqui-tts on the runner (coqui_tts-0.27.5.dist-info is in the bundle) but the
# TTS/ package itself was never collected, so `import TTS` failed at runtime and
# every cloned voice fell back to Piper — with the extra bundled and unusable.
# `trainer` is imported by coqui-tts at load time and has the same problem.
# coqui-tts cannot be imported bare: it reaches for
# `transformers.pytorch_utils.isin_mps_friendly`, which transformers>=5 removed.
# ELI carries a shim for exactly this (tts_xtts._patch_transformers_compat) and
# applies it before its own probe. The spec did not, so `__import__("TTS")` raised,
# _optional_collect reported "optional dependency not installed" and collected
# nothing — v2.1.66 shipped trainer/ and torch/ but no TTS/, with pip having
# installed coqui-tts perfectly well. Reuse the project's shim rather than
# duplicating it; if it is unavailable the collect below simply skips as before.
try:
    from eli.perception.tts_xtts import _patch_transformers_compat as _eli_tts_shim
    _eli_tts_shim()
    print("[ELI.spec] applied transformers compat shim before collecting TTS")
except Exception as _e:
    print(f"[ELI.spec] transformers compat shim unavailable ({_e}); TTS may be skipped")
# `transformers` uses a LAZY module system: submodules are declared in
# `_import_structure` and imported on attribute access, which PyInstaller cannot
# trace. It reached the bundle only as a traced dependency of something else, so it
# was partial — and XTTS-v2 uses GPT-2 as its text encoder, so importing TTS in the
# frozen app died with "Could not import module 'GPT2PreTrainedModel'". That error
# took three releases to surface because xtts_available() discarded it.
# Reproduced locally in a minimal frozen probe (six CI releases could not settle it;
# two local builds did). Four separate things break XTTS in a PyInstaller bundle, and
# the FIRST one masquerades as the others:
#
#  1. `transformers.models.gpt2.modeling_gpt2` calls
#     importlib.metadata.version("torchcodec"). PyInstaller ships the package but not
#     its .dist-info, so the lookup raises PackageNotFoundError — and transformers'
#     lazy loader re-reports it as "Could not import module 'GPT2PreTrainedModel'".
#     That misleading message sent five releases chasing GPT-2 and transformers pins.
#     Fixed by copy_metadata below.
#  2. TTS reads TTS/vocoder/configs/*.py at import → needs include_py_files.
#  3. coqui-tts pulls transitive packages PyInstaller cannot trace statically.
#  4. `inflect` decorates with typeguard's @typechecked, which calls
#     inspect.getsource() at import time — impossible in a frozen app unless the .py
#     source ships as data so linecache can read it.
_NEURAL_PKGS = (
    "TTS", "trainer", "transformers",
    "ko_speech_tools", "coqpit_config", "monotonic_alignment_search",
    "num2words", "inflect", "anyascii", "librosa", "soundfile", "typeguard",
)
for pkg in _NEURAL_PKGS:
    hiddenimports += _optional_collect(pkg)
if sys.platform == "win32":
    hiddenimports += ["pyttsx3.drivers.sapi5", "comtypes.stream"]
elif sys.platform == "darwin":
    hiddenimports += ["pyttsx3.drivers.nsss"]
else:
    hiddenimports += ["pyttsx3.drivers.espeak"]
hiddenimports = [h for h in hiddenimports if h]

# `backports` is a NAMESPACE package PyInstaller cannot trace: jaraco.context
# (pulled in via the setuptools/pkg_resources chain) does
# `from backports import tarfile` on Python < 3.12, and the v2.1.0 AppImage
# shipped without it and crashed at boot (ModuleNotFoundError: backports).
# requirements-build.txt guarantees it is installed in the build venv.
for mod in ("backports", "backports.tarfile"):
    try:
        __import__(mod)
        hiddenimports.append(mod)
    except ImportError:
        if sys.version_info < (3, 12):
            _fail(f"{mod} not installed in the build venv — install requirements-build.txt")

# Native/data payloads of optional runtime deps (each has a hook in
# pyinstaller-hooks-contrib; these are belt-and-braces for hook gaps).
binaries = []
binaries += _optional_collect("llama_cpp", libs=True)

# Windows: ship the MSVC runtime app-locally. CI runners have the VC++
# redistributable installed globally, so the selftest passes there — but a
# clean end-user machine without it cannot load llama.dll/onnxruntime
# ("Could not find module ... or one of its dependencies"). App-local CRT
# deployment is Microsoft-sanctioned; the installer additionally runs
# vc_redist.x64.exe for the UCRT on older Windows 10.
if sys.platform == "win32":
    _sys32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    for _dll in ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll",
                 "msvcp140_1.dll", "msvcp140_2.dll", "concrt140.dll", "vcomp140.dll"):
        _p = _sys32 / _dll
        if _p.is_file():
            binaries.append((str(_p), "."))
        else:
            print(f"[ELI.spec] WARNING: {_dll} not found in System32 — relying on vc_redist at install time")

# Linux: Qt 6.5+ loads its xcb platform plugin (libqxcb.so), which links a whole
# family of xcb-util helper libraries at RUNTIME. None are link-time deps of the
# Python executable, and PyInstaller's PySide6 hook does NOT resolve the plugin's
# own NEEDED libs — so on a lean end-user distro (minimal Arch, Debian netinst,
# a bare desktop) that lacks them the GUI dies at startup. Qt's error message is
# misleading — it always says "libxcb-cursor0 is needed" no matter which member
# is actually missing (verified on Arch: the real culprit was libxcb-icccm.so.4).
#
# Force-bundle the full xcb-util family, placed in the Qt lib dir the plugin
# actually searches — PySide6/Qt/lib (its RUNPATH resolves them as
# plugins/platforms/../../lib/<lib>). v2.1.20 shipped only libxcb-cursor and put
# it in the bundle ROOT, which the plugin never searches, so it still failed.
# The base libxcb / libX11-xcb libs are intentionally NOT bundled — they are
# standard on every X system and mixing them with the host's risks conflicts.
if sys.platform.startswith("linux"):
    _qt_lib_dest = os.path.join("PySide6", "Qt", "lib")
    # Which ones: what the plugin itself links, read from it. A hand-written list of six missed
    # libxcb-shape (PySide6 6.11's libQt6XcbQpa needs it), so the GUI could not start on an X11 desktop
    # without it, and the xcb selftest failed the first time it really started Qt.
    import PySide6 as _pyside
    from PyInstaller.depend.bindepend import get_imports as _needed_libs
    _qt_dir = Path(_pyside.__file__).parent / "Qt"
    _xcb_needed: dict = {}
    for _so in (_qt_dir / "lib" / "libQt6XcbQpa.so.6", _qt_dir / "plugins" / "platforms" / "libqxcb.so"):
        if _so.is_file():
            for _name, _path in _needed_libs(str(_so)):
                if re.match(r"lib(?:xcb-|xkbcommon)", _name):
                    _xcb_needed.setdefault(_name, _path)
    _missing = sorted(n for n, p in _xcb_needed.items() if not p)
    if _missing:
        _fail("Qt's xcb plugin links " + ", ".join(_missing) + ", not installed on this build host; install "
              "them (Debian/Ubuntu: the matching libxcb-* / libxkbcommon packages) or the app will not start on "
              "an X11 desktop that lacks them")
    for _name, _path in sorted(_xcb_needed.items()):
        binaries.append((str(_path), _qt_lib_dest))
        print(f"[ELI.spec] bundling Qt xcb dependency: {_path} -> {_qt_lib_dest}")

# docx: the blank document python-docx starts every saved .docx from
for pkg in ("llama_cpp", "faster_whisper", "piper", "docx"):
    datas += _optional_collect(pkg, data=True)
# openWakeWord: only its feature extractor's models, the files ELI loads (FEATURE_MODELS in
# eli/perception/wakeword.py). The package's pre-trained wake-word models are CC BY-NC-SA 4.0
# (non-commercial) and ELI never loads them, so they stay out of the bundle.
from eli.perception.wakeword import feature_model_files as _wake_feature_files  # noqa: E402
datas += _wake_feature_files(_optional_collect("openwakeword", data=True))
# coqui-tts ships model/config JSON inside the package; submodules alone leave the
# engine importable but unable to build a model.
# (2) and (4): these packages are read as SOURCE at import time, so .py files must
# ship as data, not only as compiled modules in the PYZ.
for pkg in _NEURAL_PKGS:
    datas += _optional_collect(pkg, data=True)
for pkg in ("TTS", "trainer", "inflect", "typeguard"):
    try:
        datas += collect_data_files(pkg, include_py_files=True)
    except Exception as _e:
        print(f"[ELI.spec] source-data collection skipped for {pkg}: {_e}")
# (1): dist-info metadata for anything queried via importlib.metadata at import.
for _m in ("torchcodec", "torch", "torchaudio", "coqui-tts", "transformers", "numpy"):
    try:
        datas += copy_metadata(_m)
    except Exception as _e:
        print(f"[ELI.spec] no metadata for {_m} (optional): {_e}")

excludes = [
    # PyQt is GPL — the shipped binary must stay PySide6-only (pyproject GUI
    # binding policy). Excluding both prevents qt_compat picking up a stray
    # local PyQt install and tainting the bundle.
    "PyQt5", "PyQt6", "PySide2",
    "tkinter", "IPython", "jupyter", "pytest",
]

if sys.platform == "darwin":
    # yara-python's wheel brings its own libcrypto.3.dylib. In the .app a dylib is found by its install
    # name, so Python's _ssl (through OpenCV's bundled libssl) bound to yara's older libcrypto and
    # the app stopped at launch ("Symbol not found: _CRYPTO_calloc"). The macOS app ships without
    # YARA, and its security scan says "yara-python is not installed".
    excludes.append("yara")
    # The Linux half of the screenshot library asks for X11, and Homebrew's copy on an Intel build machine, built for a
    # newer macOS than the app is for, came along with it.
    excludes.append("mss.linux")

a = Analysis(
    [str(ENTRY)],
    pathex=[str(ROOT), str(ROOT / "packaging" / "pyinstaller")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports + ["eli_gpu_pack"],
    hookspath=[],
    runtime_hooks=[str(RTHOOK)],
    excludes=excludes,
    noarchive=False,
    # llama_cpp must live as REAL FILES on disk (not in the frozen archive):
    # the NVIDIA GPU pack shadows it via sys.path priority (see
    # rthook_eli_frozen_paths.py / eli_gpu_pack.py), which only works with
    # normal path-based imports.
    module_collection_mode={"llama_cpp": "py"},
)

pyz = PYZ(a.pure)

if sys.platform == "darwin":
    # SpeechRecognition's FLAC programs, for Intel Macs only, which app_check.py stops an Apple chip's app on. They are for online
    # recognisers ELI never calls.
    a.binaries, a.datas = ([f for f in files if not f[0].startswith("speech_recognition/flac-")] for files in (a.binaries, a.datas))

# Windows version resource — generated from pyproject.toml at build time.
version_rc = None
if sys.platform == "win32":
    version_rc = str(gen_version_info.generate(ROOT / "build" / "version.rc"))

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,               # UPX corrupts Qt/CUDA DLLs — never enable
    console=False,           # GUI app; use ELI_PROJECT_ROOT + a terminal run for debugging
    icon=str(ICON_ICO if sys.platform == "win32" else ICON_PNG),
    version=version_rc,
)

# Second executable, same code: the phone/web server with a REAL console so
# users can see logs + the phone-connect URL. eli_entry.py dispatches to
# api.server:main when the exe name ends in "server" (or --server is passed).
exe_server = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=f"{APP_NAME}-Server",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    icon=str(ICON_ICO if sys.platform == "win32" else ICON_PNG),
    version=version_rc,
)

coll = COLLECT(
    exe,
    exe_server,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name=APP_NAME,
)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name=f"{APP_NAME}.app",
        icon=str(ICON_PNG),  # PyInstaller converts to .icns via Pillow
        bundle_identifier="com.shadowesc95.eli",
        version=APP_VERSION,
        info_plist={
            "CFBundleName": "ELI",
            "CFBundleDisplayName": "ELI v2.0",
            "CFBundleShortVersionString": APP_VERSION,
            "NSHighResolutionCapable": True,
            # the oldest macOS it was built for: packaging/macos/app_check.py holds every file in the app to it
            "LSMinimumSystemVersion": os.environ.get("MACOSX_DEPLOYMENT_TARGET") or ".".join(platform.mac_ver()[0].split(".")[:2]),
            "NSMicrophoneUsageDescription":
                "ELI uses the microphone for voice conversations and wake-word listening.",
            "NSCameraUsageDescription":
                "ELI uses the camera only when you enable vision features.",
            "NSAppleEventsUsageDescription":
                "ELI automates apps you ask it to control.",
            # macOS ends an app at its first Bluetooth scan when this reason is missing
            "NSBluetoothAlwaysUsageDescription":
                "ELI looks for Bluetooth lights, speakers and other devices near you and controls the ones you ask it to.",
            "NSLocalNetworkUsageDescription":
                "ELI finds the devices on your home network, controls the ones you ask it to, and serves its "
                "phone and web app to your own devices.",
        },
    )
