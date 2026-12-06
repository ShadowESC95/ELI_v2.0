"""Frozen-app entry point for PyInstaller builds.

The console scripts in pyproject.toml (`eli = eli.gui.app:main`) are used for
source/venv installs; PyInstaller needs a real script file. This wrapper is
that script; all launch logic stays in eli.gui.app / api.server so the frozen
build and a source install run identical code.

Modes:
  (default)     the ELI GUI (eli.gui.app:main)
  --server      the phone/web server (api.server:main) — also the default when
                the executable is named ELI-Server (second EXE in ELI.spec,
                built console=True so server logs + the phone URL are visible)
  --selftest    boot the runtime stack + verify every mutable path resolves
                OUTSIDE the read-only bundle, then exit 0/1. CI runs this on
                the built bundle for every platform before anything ships.
  --license     print the licence (AGPL-3.0 and its NOTICE) ELI ships under, then
                exit. The Windows installer has a licence pane of its own; the
                dmg, AppImage and portable zip do not, so this is how the terms
                stay reachable from every download.
  python args   python-compatible passthrough: interpreter switches, then
                -c CODE, -m MODULE, - (stdin) or a .py script. ELI spawns
                `sys.executable …` helpers (import smoke tests, sandbox runs of
                generated code, test and eval reports, self-upgrade checks); in
                a frozen app sys.executable is ELI itself, and a helper this
                did not recognise started a whole GUI instance, which met the
                single-instance guard and showed "ELI is already running" once
                per helper (the coding agent's sandbox ran `ELI script.py` for
                every candidate it tried). An uncaught error in a helper is
                printed and exits 1 rather than reaching the bootloader, whose
                windowed builds show it as a dialog too.

multiprocessing.freeze_support() must run before anything else: ELI spawns
helper processes and without it a frozen child on Windows/macOS re-executes
the whole GUI.
"""
import multiprocessing
import os
import re
import sys
from pathlib import Path

multiprocessing.freeze_support()

# None/True/False get a reference reserve, so an extension that drops references to them cannot
# abort the app (eli/core/singleton_refs.py). First, before anything else is imported.
try:
    from eli.core.singleton_refs import pin_singletons as _pin_singletons
    _pin_singletons()
except Exception as _pin_exc:
    print(f"[ELI] could not reserve references for None: {_pin_exc}", file=sys.stderr)

# GNOME/KDE set QT_STYLE_OVERRIDE=adwaita; PySide6 only ships Fusion/Windows.
os.environ.pop("QT_STYLE_OVERRIDE", None)
# The Linux bundle carries Qt and no GTK (packaging/linux/trim_bundle.py says why). File dialogs
# are the desktop's own, asked for through its portal; where there is none Qt shows its own.
if sys.platform.startswith("linux"):
    os.environ["QT_QPA_PLATFORMTHEME"] = "xdgdesktopportal"

# Programs ELI starts get the machine's environment, not the bundle's libraries and paths
# (eli/core/host_env.py). Before -c/-m, so helper processes are covered too.
try:
    from eli.core.host_env import install as _install_host_env
    _install_host_env()
except Exception as _host_env_exc:
    print(f"[ELI] host environment for child programs not installed: {_host_env_exc}", file=sys.stderr)

# A library Windows refuses is reported to ELI, which says why, not by a "Bad Image" box per attempt; before
# -c/-m, so the probes ELI starts are covered.
try:
    from eli.core.llama_cpu_compat import quiet_loader_errors as _quiet_loader_errors
    _quiet_loader_errors()
except Exception as _loader_exc:
    print(f"[ELI] loader error mode left as it was: {_loader_exc}", file=sys.stderr)

# Interpreter switches a helper may put first, as `python` takes them (-I, -u, -B, -X utf8, ...). In a
# frozen app only -u changes anything; -I and -P also keep the script's folder off sys.path.
_PY_SWITCHES = re.compile(r"-[IuBEsSOqbdvxRP]+")
_PY_VALUED = ("-X", "-W")


def _python_invocation(argv):
    """What `python <argv>` would run, when argv is a python command line: (kind, target, rest,
    switches) with kind "c" (code), "m" (module), "path" (a .py script) or "stdin"; None for anything
    else, ELI's own flags included."""
    switches = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in _PY_VALUED and i + 1 < len(argv):
            switches += argv[i:i + 2]
            i += 2
        elif (arg.startswith(_PY_VALUED) and len(arg) > 2) or _PY_SWITCHES.fullmatch(arg):
            switches.append(arg)
            i += 1
        else:
            break
    if i >= len(argv):
        return None
    arg, rest = argv[i], argv[i + 1:]
    if arg in ("-c", "-m") and rest:
        return (arg[1], rest[0], rest[1:], switches)
    if arg == "-":
        return ("stdin", "-", rest, switches)
    if not arg.startswith("-") and arg.lower().endswith((".py", ".pyw")):
        return ("path", arg, rest, switches)
    return None


def _run_python_invocation(kind, target, rest, switches):
    """Run a python command line in this process and exit with its status, as python would."""
    import runpy
    import traceback
    flags = "".join(s[1:] for s in switches if not s.startswith(_PY_VALUED))
    if "u" in flags:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(line_buffering=True, write_through=True)
    try:
        if kind == "c":
            sys.argv = ["-c"] + rest
            exec(compile(target, "<string>", "exec"), {"__name__": "__main__"})
        elif kind == "m":
            sys.argv = [target] + rest
            runpy.run_module(target, run_name="__main__", alter_sys=True)
        elif kind == "path":
            script = os.path.abspath(target)
            if not os.path.isfile(script):
                print(f"{sys.argv[0]}: can't open file {target!r}: [Errno 2] No such file or directory",
                      file=sys.stderr)
                sys.exit(2)
            sys.argv = [target] + rest
            if "I" not in flags and "P" not in flags:
                sys.path.insert(0, os.path.dirname(script))
            runpy.run_path(script, run_name="__main__")
        else:
            sys.argv = ["-"] + rest
            exec(compile(sys.stdin.read(), "<stdin>", "exec"), {"__name__": "__main__"})
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc()
        sys.exit(1)
    sys.exit(0)


# python passthrough for self-spawned helpers (see module docstring), before anything heavy loads.
if __name__ == "__main__":
    _helper = _python_invocation(sys.argv[1:])
    if _helper is not None:
        _run_python_invocation(*_helper)


def _assert_paths_outside_bundle() -> None:
    """Every mutable path must resolve outside the read-only bundle — the
    v2.1.0 AppImage shipped with vector store / voice mirror / pending-state
    writes all pointed into the squashfs mount."""
    if not getattr(sys, "frozen", False):
        return
    from eli.core import paths as _paths
    from eli.runtime import grounded_remediation as _grem
    bundle = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)).resolve()
    exe_dir = Path(sys.executable).resolve().parent
    from eli.cognition import persona as _persona
    from eli.tools.image_engine import runtime_paths as _img_paths
    checks = {
        "project_root": Path(_paths.project_root()),
        "data_dir": Path(_paths.data_dir()),
        "config_dir": Path(_paths.config_dir()),
        "models_dir": Path(_paths.models_dir()),
        "remediation_root": _grem._root(),
        # runtime WRITE targets that shipped broken once each — keep gated
        "persona_auto_file": Path(_persona._PERSONA_AUTO_FILE),
        "code_examiner_root": __import__("eli.runtime.self_improvement", fromlist=["PROJECT_ROOT"]).PROJECT_ROOT,
        "image_artifacts_dir": Path(_img_paths.artifacts_dir()),
        "custom_agents_dir": Path(os.environ.get("ELI_CUSTOM_AGENTS_DIR", "")) if os.environ.get("ELI_CUSTOM_AGENTS_DIR") else Path(_paths.project_root()) / "eli",
    }
    for name, p in checks.items():
        rp = p.resolve()
        for ro in (bundle, exe_dir):
            if rp == ro or str(rp).startswith(str(ro) + os.sep):
                raise RuntimeError(
                    f"selftest: {name} resolves inside the read-only bundle: {rp}"
                )
    probe = Path(_paths.data_dir()) / ".selftest_write_probe"
    probe.parent.mkdir(parents=True, exist_ok=True)
    probe.write_text("ok", encoding="utf-8")
    probe.unlink()
    # Speech input: a recording is read here into the 16 kHz samples faster-whisper is given, so it
    # never opens the file itself (PyAV 18 refused the argument faster-whisper 1.2.1 passes, and
    # every transcription in 2.5.11 failed with nothing at build time to say so).
    import tempfile
    import wave
    from eli.perception.local_whisper_stt import _audio_for_whisper
    with tempfile.TemporaryDirectory() as _tmp:
        _wav = Path(_tmp) / "speech.wav"
        with wave.open(str(_wav), "wb") as _w:
            _w.setnchannels(2)
            _w.setsampwidth(2)
            _w.setframerate(44100)
            _w.writeframes(b"\x00\x00" * 2 * 44100)
        _samples = _audio_for_whisper(_wav)
        if isinstance(_samples, str) or not (15900 <= len(_samples) <= 16100):
            raise RuntimeError("selftest: a recording cannot be read into 16 kHz samples for speech input")
    print("selftest: speech input reads a recording into 16 kHz samples")
    if os.environ.get("ELI_REQUIRE_VOICES") == "1":
        if not list((bundle / "tts_piper" / "piper").glob("*.onnx")):
            raise RuntimeError("selftest: no Piper voices bundled (tts_piper/piper/*.onnx)")
    # Neural voice engine: assert the FROZEN app can actually import it, not merely
    # that pip installed it on the runner. v2.1.65 and v2.1.66 both shipped
    # coqui_tts-*.dist-info with no usable TTS package — the spec's bare
    # `__import__("TTS")` raised on a transformers incompatibility ELI already
    # carries a shim for, so collection was skipped and every cloned voice fell back
    # to Piper. A directory listing cannot settle this: collect_submodules puts pure
    # Python in the PYZ inside the executable, so `_internal/TTS/` legitimately holds
    # only data files. The import is the only honest check.
    if os.environ.get("ELI_REQUIRE_NEURAL_VOICE") == "1":
        from eli.perception import tts_xtts as _tx
        if not _tx.xtts_available():
            why = ""
            try:
                why = _tx.xtts_import_error()
            except Exception:
                pass
            raise RuntimeError(
                "selftest: the neural voice engine is NOT usable in this bundle — "
                "cloned/natural voices would silently fall back to Piper. "
                f"Import failed with: {why or 'unknown (no reason recorded)'}. "
                "Check that ELI.spec collected TTS and its transitive imports."
            )
        print("selftest: neural voice engine usable (XTTS-v2 importable in the bundle)")


def _selftest() -> int:
    import traceback
    try:
        import eli                                    # noqa: F401
        # Replicate the real launch order: eli.gui.app:main runs the DB/schema
        # bootstrap BEFORE importing the GUI module (whose import opens the
        # memory DB).
        from eli.core.init_data import bootstrap_once
        bootstrap_once()
        import eli.gui.eli_pro_audio_gui_v2_0 as gui  # full GUI import chain (Qt, plugins, memory)
        import api.server                             # noqa: F401  web/phone server stack
        import segno                                  # noqa: F401  LAN QR codes in GUI
        import cryptography                           # noqa: F401  LAN HTTPS certs
        from eli.runtime.server_util import qr_png_bytes
        _qr = qr_png_bytes("http://127.0.0.1:8081/#token=selftest")
        if not _qr.startswith(b"\x89PNG\r\n\x1a\n"):
            raise RuntimeError("qr_png_bytes did not return a PNG (segno/QR broken in bundle)")
        # Formulas in chat, task results and saved documents: matplotlib typesets them (its maths fonts
        # must be in the bundle), python-docx writes the document where Qt cannot.
        import tempfile
        from eli.runtime.rich_document import formula_png, write_docx
        if not formula_png(r"\int \phi\, d^4x", size_pt=10.0, dpi=96.0, color="#000000").startswith(b"\x89PNG"):
            raise RuntimeError("formulas cannot be typeset (matplotlib mathtext or its fonts missing from the bundle)")
        with tempfile.TemporaryDirectory() as _doc_dir:
            write_docx("Field $\\phi$", Path(_doc_dir) / "selftest.docx")
        import llama_cpp                              # noqa: F401  native inference libs load
        # llama_cpp must import from REAL files on disk (module_collection_mode
        # "py") or the GPU pack cannot shadow it via sys.path.
        if getattr(sys, "frozen", False) and not Path(llama_cpp.__file__).is_file():
            raise RuntimeError(
                f"llama_cpp imported from the frozen archive, not from disk "
                f"({llama_cpp.__file__}) — GPU pack shadowing would be broken"
            )
        _assert_paths_outside_bundle()
        # A Qt binding that loses a reference to None on each call kills the app within the hour on
        # Python before 3.12 (PySide6 6.12.0 on 3.11). The reserve hides it; the build must not ship it.
        from eli.core.singleton_refs import none_refs_lost_per_qt_call
        _lost = none_refs_lost_per_qt_call()
        if _lost > 0.5:
            import PySide6
            raise RuntimeError(f"PySide6 {PySide6.__version__} loses {_lost:.2f} references to None per Qt call "
                               f"on Python {sys.version.split()[0]}; build with a version that does not")
        print(f"selftest OK — ELI {gui.APP_VERSION}, python {sys.version.split()[0]}")

        # Report the inference runtime and whether it can actually reach a GPU.
        # A user whose GPU silently stopped working had no single command to
        # ask; the answer was buried in a Hardware Tuning panel. This is also
        # how a GPU pack regression gets caught before it ships.
        try:
            _from_pack = "runtime/gpu" in str(llama_cpp.__file__).replace("\\", "/")
            _offload = bool(llama_cpp.llama_supports_gpu_offload())
            print(f"  llama-cpp-python : {llama_cpp.__version__} "
                  f"({'GPU pack' if _from_pack else 'bundled'})")
            print(f"  GPU offload      : {'YES' if _offload else 'NO (CPU only)'}")
            if _from_pack and not _offload:
                # The pack is the thing in the way; the bundle would be better.
                print("  WARNING: the GPU pack is active but cannot reach a GPU "
                      "backend. Reinstall it (ELI --install-gpu-pack --force) "
                      "or remove it (ELI --remove-gpu-pack).")
        except Exception as _gpu_probe_err:
            print(f"  GPU offload      : could not determine ({_gpu_probe_err})")
        return 0
    except Exception:
        tb = traceback.format_exc()
        if sys.stderr is not None:
            sys.stderr.write(tb)
        try:  # windowed exes have no visible stderr — leave a breadcrumb file
            Path("eli_selftest_error.log").write_text(tb, encoding="utf-8")
        except Exception:
            pass
        return 1


def _user_root() -> Path:
    return Path(os.environ.get("ELI_PROJECT_ROOT", "") or "")


def _qt_app():
    """One QApplication for all pre-main dialogs — avoids AppImage re-exec windows."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app


def _message_box_ask(
    *,
    title: str,
    text: str,
    informative: str = "",
    yes_text: str = "Yes",
    no_text: str = "No",
) -> bool:
    from PySide6.QtWidgets import QMessageBox
    _qt_app()
    box = QMessageBox()
    box.setWindowTitle(title)
    box.setText(text)
    if informative:
        box.setInformativeText(informative)
    yes = box.addButton(yes_text, QMessageBox.AcceptRole)
    box.addButton(no_text, QMessageBox.RejectRole)
    box.exec()
    return box.clickedButton() is yes


def _message_box_warning(title: str, text: str) -> None:
    from PySide6.QtWidgets import QMessageBox
    _qt_app()
    QMessageBox.warning(None, title, text)


def _run_progress_dialog(
    *,
    title: str,
    label: str,
    work_fn,
) -> int:
    """Run work_fn(state) on a background thread with a modal progress dialog."""
    import threading
    import time
    from PySide6.QtWidgets import QProgressDialog
    from PySide6.QtCore import Qt, QTimer

    app = _qt_app()
    dlg = QProgressDialog(label, None, 0, 100)
    dlg.setWindowTitle(title)
    dlg.setCancelButton(None)
    dlg.setWindowModality(Qt.ApplicationModal)
    dlg.setMinimumWidth(420)
    dlg.show()

    state: dict = {"rc": 1, "pct": 0, "done": False}

    def _work() -> None:
        try:
            state["rc"] = int(work_fn(state) or 0)
        except Exception:
            state["rc"] = 1
        finally:
            state["done"] = True

    threading.Thread(target=_work, daemon=True).start()
    timer = QTimer()

    def _tick() -> None:
        if state.get("label"):
            dlg.setLabelText(state["label"])
        dlg.setValue(state["pct"])
        if state["done"]:
            timer.stop()
            dlg.close()

    timer.timeout.connect(_tick)
    timer.start(300)
    while not state["done"]:
        app.processEvents()
        time.sleep(0.02)
    timer.stop()
    dlg.close()
    return int(state["rc"])


def _fresh_start(argv: list[str]) -> int:
    """Wipe per-user ELI state for a clean-slate install (game-save reset).

    Removes settings, memory DBs, artifacts and the seeded code tree, so the
    next launch reseeds + onboards from scratch. Downloaded AI models and the
    GPU pack are KEPT (static downloads, no state) unless --purge-models.
    """
    import shutil
    root = _user_root()
    if not str(root) or not root.is_dir():
        print(f"[fresh-start] nothing to reset ({root or 'no ELI data root'})")
        return 0
    purge_models = "--purge-models" in argv
    keep = set() if purge_models else {"models", "runtime"}
    if "--yes" not in argv:
        kept = "nothing kept" if purge_models else "keeping downloaded models + GPU pack"
        answer = input(f"[fresh-start] wipe ELI data in {root} ({kept})? [y/N] ").strip().lower()
        if answer not in ("y", "yes"):
            print("[fresh-start] cancelled")
            return 1
    for item in root.iterdir():
        if item.name in keep:
            continue
        (shutil.rmtree if item.is_dir() else os.unlink)(item)
    print(f"[fresh-start] done — ELI will set up fresh on next launch ({', '.join(sorted(keep)) or 'nothing'} kept)")
    return 0


# This product line. Every menu entry, icon and command the AppImage installs is named for it, and it
# only ever replaces or removes its own: v2, v3, the first version (eli-ai), ELI Legal and ELI VR are
# separate products. (Until v2.5.17 / v3.0.138 the AppImage deleted every eli*.desktop in the menu,
# other products' too, and pointed the generic ~/.local/bin/eli at itself; v3 wrote eli-v2 names.)
_LINE = "v2"
_STEM = f"eli-{_LINE}"


def _desktop_files() -> dict[str, Path]:
    apps = Path.home() / ".local" / "share" / "applications"
    return {
        "eli": apps / f"{_STEM}.desktop",
        "server": apps / f"{_STEM}-server.desktop",
        "uninstall": apps / f"{_STEM}-uninstall.desktop",
        "icon": Path.home() / ".local" / "share" / "icons" / "hicolor" / "256x256" / "apps" / f"{_STEM}.png",
    }


def _is_own_desktop_entry(path: Path) -> bool:
    """A menu entry this product line made: named {_STEM}..., or an older one whose contents name it
    (X-ELI-Version, its AppImage or its title). Another ELI product's entry is never ours."""
    name = path.name.lower()
    if name.startswith((_STEM + ".", _STEM + "-")):
        return True
    try:
        from eli.runtime.desktop_launchers import _entry_product
        return _entry_product(path.read_text(encoding="utf-8", errors="ignore")) == _LINE
    except Exception:
        return False


def _remove_own_desktop_entries() -> None:
    apps = _desktop_files()["eli"].parent
    for old in list(apps.glob("eli*.desktop")) + list(apps.glob("ELI*.desktop")):
        if _is_own_desktop_entry(old):
            old.unlink(missing_ok=True)


def _command_shims() -> tuple[Path, Path]:
    """(this line's own command, e.g. ~/.local/bin/{_STEM}; the generic ~/.local/bin/eli)."""
    bindir = Path.home() / ".local" / "bin"
    return bindir / _STEM, bindir / "eli"


def _is_own_command_shim(path: Path) -> bool:
    """The generic ~/.local/bin/eli is ours only when it is a shim this AppImage wrote for itself."""
    import re
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")[:4096]
    except (OSError, UnicodeDecodeError):
        return False
    return bool(re.search(rf"ELI_{_LINE}-[^/\"']*\.AppImage", text))


def _resolve_appimage_path() -> str:
    """Absolute path to the .AppImage this process launched from, or "" if it can't
    be determined. The AppImage runtime sets APPIMAGE on BOTH a normal FUSE run and
    ``--appimage-extract-and-run`` (verified), with ARGV0 as a fallback. Running the
    EXTRACTED ``AppRun`` directly sets neither — a menu launcher then has nothing
    valid to point at, so integration must be skipped rather than pointed at a temp
    binary (the old ``or sys.executable`` fallback wrote a launcher that broke the
    moment the extraction dir was cleaned up)."""
    for var in ("APPIMAGE", "ARGV0"):
        v = os.environ.get(var, "").strip()
        if not v:
            continue
        p = os.path.abspath(os.path.expanduser(v))
        if os.path.isfile(p) and p.lower().endswith(".appimage"):
            return p
    return ""


def _bundle_version() -> str:
    """Packaged semver from pyproject.toml inside the frozen bundle (or repo)."""
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "pyproject.toml")
    candidates.append(Path(__file__).resolve().parents[2] / "pyproject.toml")
    for pyproject in candidates:
        try:
            if not pyproject.is_file():
                continue
            text = pyproject.read_text(encoding="utf-8")
            for line in text.splitlines():
                if line.strip().startswith("version"):
                    # version = "2.4.28"
                    return line.split("=", 1)[1].strip().strip("\"'")
        except Exception:
            continue
    return ""


def _mark_desktop_integrated(version: str = "") -> None:
    try:
        root = _user_root()
        if not str(root):
            return
        marker = Path(root) / "runtime" / ".desktop_integrated"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text((version or _bundle_version() or "asked").strip(), encoding="utf-8")
    except Exception:
        pass


def _desktop_needs_refresh(appimage: str, version: str) -> bool:
    """True when menu entries point at a missing/old AppImage or a prior version."""
    try:
        files = _desktop_files()
        apps = files["eli"].parent
        desks = [d for d in apps.glob("eli*.desktop") if _is_own_desktop_entry(d)]  # another product's are not ours
        if not desks:
            return False
        for desk in desks:
            try:
                text = desk.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                return True
            if appimage and appimage not in text:
                return True
            for line in text.splitlines():
                if not line.startswith("Exec="):
                    continue
                # Exec="/path/to/AppImage" [--flags]
                raw = line.split("=", 1)[1].strip()
                path = raw.split(None, 1)[0].strip().strip('"').strip("'")
                if path.lower().endswith(".appimage") and not os.path.isfile(path):
                    return True
        marker = Path(_user_root()) / "runtime" / ".desktop_integrated"
        if not marker.exists():
            return False
        prev = marker.read_text(encoding="utf-8", errors="ignore").strip()
        if prev in ("", "asked"):
            return True  # legacy marker — rewrite once with version + current AppImage
        if version and prev != version:
            return True
    except Exception:
        return False
    return False


def _integrate(quiet: bool = False) -> int:
    """Linux: install applications-menu entries (ELI, Server, Uninstall) that
    point at THIS AppImage, with THIS version's icon — replacing any stale
    entries from older installs."""
    import shutil
    if sys.platform != "linux":
        print("[integrate] only needed on Linux")
        return 0
    appimage = _resolve_appimage_path()
    if not appimage:
        print(
            "[integrate] could not resolve the .AppImage path — are you running the "
            "EXTRACTED AppRun (or a non-AppImage build)? Launch the .AppImage file "
            "itself and retry, e.g.:  ./ELI_v2-*-x86_64.AppImage --integrate",
            file=sys.stderr,
        )
        return 1
    bundle = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    version = _bundle_version()
    files = _desktop_files()
    # replace this line's stale entries from any older install (never another product's)
    _remove_own_desktop_entries()
    files["icon"].parent.mkdir(parents=True, exist_ok=True)
    src_icon = bundle / "packaging" / "desktop" / "eli-256.png"
    if src_icon.is_file():
        shutil.copy2(src_icon, files["icon"])
    files["eli"].parent.mkdir(parents=True, exist_ok=True)
    ver_suffix = f" {version}" if version else ""
    entries = {
        "eli": (f"ELI v2.0{ver_suffix}", f'"{appimage}"', "ELI — private local AI assistant"),
        "server": (f"ELI Server (phone & web){ver_suffix}", f'"{appimage}" --server', "ELI phone/web server with console output"),
        "uninstall": (f"Uninstall ELI v2.0{ver_suffix}", f'"{appimage}" --uninstall', "Remove ELI menu entries and optionally its data"),
    }
    for key, (name, execline, comment) in entries.items():
        body = (
            "[Desktop Entry]\nType=Application\n"
            f"Name={name}\nComment={comment}\nExec={execline}\n"
            f"Icon={files['icon']}\nCategories=Utility;\n"
            f"Terminal={'true' if key != 'eli' else 'false'}\n"
        )
        if version:
            body += f"X-ELI-Version={version}\n"
        files[key].write_text(body, encoding="utf-8")
    # Keep this line's own command on PATH pointing at THIS AppImage — otherwise a leftover
    # portable wrapper (e.g. 2.4.24) keeps launching after users install a newer
    # AppImage and wonder why CUDA packs / loaders still crash. The generic ``eli``
    # is removed only when it is one this line wrote; another product's is left alone.
    try:
        shim, generic = _command_shims()
        shim.parent.mkdir(parents=True, exist_ok=True)
        if generic.is_file() and _is_own_command_shim(generic):
            generic.unlink(missing_ok=True)
        body = (
            "#!/usr/bin/env bash\n"
            f'exec "{appimage}" "$@"\n'
        )
        shim.write_text(body, encoding="utf-8")
        shim.chmod(0o755)
        if not quiet:
            print(f"[integrate] CLI shim: {shim} → {appimage}")
    except Exception as exc:
        if not quiet:
            print(f"[integrate] could not write ~/.local/bin/{_STEM} ({exc})", file=sys.stderr)
    _mark_desktop_integrated(version)
    # Kill leftover Desktop / menu stubs that still Path= to deleted portables
    # (GNOME fails before Exec — AppImage refresh alone never reaches those icons).
    try:
        from eli.runtime.desktop_launchers import scrub_stale_eli_desktops
        removed = scrub_stale_eli_desktops()
        if removed and not quiet:
            for p in removed:
                print(f"[integrate] removed stale launcher: {p}")
        # Refresh copies of the menu entries the user dragged onto ~/Desktop so they match;
        # nothing is put on the desktop that was not there.
        desk = Path.home() / "Desktop"
        if desk.is_dir():
            for key in ("eli", "server", "uninstall"):
                src = files[key]
                if src.is_file() and (desk / src.name).is_file():
                    shutil.copy2(src, desk / src.name)
    except Exception as exc:
        if not quiet:
            print(f"[integrate] desktop scrub skipped: {exc}", file=sys.stderr)
    if not quiet:
        print(f"[integrate] menu entries installed for {appimage}"
              + (f" (v{version})" if version else ""))
    return 0


def _uninstall() -> int:
    """Linux: remove menu entries; optionally wipe ELI data. The AppImage file
    itself is just a file — delete it afterwards if you want it gone."""
    import shutil
    files = _desktop_files()
    _remove_own_desktop_entries()
    files["icon"].unlink(missing_ok=True)
    for shim in _command_shims():
        if shim.is_file() and _is_own_command_shim(shim):
            shim.unlink(missing_ok=True)
    root = _user_root()
    wipe = False
    try:
        wipe = _message_box_ask(
            title="Uninstall ELI",
            text="ELI's menu entries have been removed.",
            informative=(
                f"Also delete ELI's data (settings, memory, downloaded models) in {root}?\n\n"
                "Finally, delete the .AppImage file itself to finish removal."
            ),
            yes_text="Delete data too",
            no_text="Keep data",
        )
    except Exception:
        answer = input(f"[uninstall] also delete ELI data in {root}? [y/N] ").strip().lower()
        wipe = answer in ("y", "yes")
    if wipe and str(root) and root.is_dir():
        shutil.rmtree(root, ignore_errors=True)
        print(f"[uninstall] data removed: {root}")
    print("[uninstall] menu entries removed — delete the .AppImage file to finish")
    return 0


def _first_run_integrate_offer() -> None:
    """Linux AppImage first run: offer applications-menu integration once.

    On upgrade (new version / stale Exec pointing at a deleted AppImage), rewrite
    menu entries silently so Server/Uninstall icons cannot keep launching 2.4.25.
    """
    if sys.platform != "linux":
        return
    appimage = _resolve_appimage_path()
    if not appimage:
        # Running the extracted AppRun (or not an AppImage) — nothing to point a
        # launcher at. Say so once, so "no menu icon" is diagnosable instead of a
        # silent no-op. Users on lean distros who were told to use
        # --appimage-extract-and-run are fine (that DOES set APPIMAGE); only the
        # raw extracted AppRun path lands here.
        print(
            "[ELI] app-menu integration skipped: launch the .AppImage directly "
            "(not the extracted AppRun) to get menu icons, or run:  ELI --integrate",
            file=sys.stderr,
        )
        return
    try:
        root = _user_root()
        if not str(root):
            return
        version = _bundle_version()
        marker = Path(root) / "runtime" / ".desktop_integrated"
        marker.parent.mkdir(parents=True, exist_ok=True)
        if _desktop_needs_refresh(appimage, version):
            _integrate(quiet=True)
            print(
                f"[ELI] refreshed applications-menu launchers for "
                f"{Path(appimage).name}"
                + (f" (v{version})" if version else ""),
                file=sys.stderr,
            )
            return
        if marker.exists():
            return
        if _message_box_ask(
            title="ELI - desktop integration",
            text="Add ELI to your applications menu?",
            informative=(
                "Creates launcher entries for ELI, ELI Server and Uninstall "
                "pointing at this AppImage, with the current icon. Replaces "
                "entries from older versions."
            ),
            yes_text="Add to menu (recommended)",
            no_text="Not now",
        ):
            _integrate(quiet=True)
        else:
            _mark_desktop_integrated(version or "asked")
    except Exception as exc:
        print(f"[ELI] app-menu integration offer failed: {exc}", file=sys.stderr)


def _first_run_model_offer() -> None:
    """First launch with no chat model installed: offer to download the
    recommended starter model (VRAM-matched via the canonical hardware
    profile) with a progress dialog — installers cannot bundle multi-GB
    weights (GitHub's 2 GiB asset limit), so first boot provides them."""
    if not getattr(sys, "frozen", False):
        return
    try:
        root = _user_root()
        if not str(root):
            return
        from eli.core.paths import models_dir
        mdir = Path(models_dir())
        has_model = any(
            "embed" not in p.name.lower() and "mmproj" not in p.name.lower()
            for p in mdir.rglob("*.gguf")
        ) if mdir.is_dir() else False
        marker = root / "runtime" / ".model_choice"
        if has_model or marker.exists():
            return
        from eli.core.hardware_profile import detect_hardware
        from eli.core.model_download import recommend_for_vram
        hp = detect_hardware()
        entry = recommend_for_vram((hp.free_vram_mb or 0) / 1024.0 if hp.has_gpu else None)
        name = entry.get("name") or entry.get("key") or "recommended model"
        size = entry.get("size_gb") or entry.get("vram_gb") or "?"
        key = entry.get("key")
        if not key:
            return
        marker.parent.mkdir(parents=True, exist_ok=True)
        if not _message_box_ask(
            title="ELI - first model",
            text="No AI model is installed yet.",
            informative=(
                f"Download the recommended starter model now?\n\n"
                f"{name} (~{size} GB) — matched to your hardware.\n\n"
                "You can add or switch models any time in the app."
            ),
            yes_text="Download now (recommended)",
            no_text="Later, in the app",
        ):
            marker.write_text("later", encoding="utf-8")
            return

        def _download_work(state: dict) -> int:
            from eli.core.model_download import download_model

            def cb(done, total):
                if total:
                    state["pct"] = int(done * 100 / total)

            res = download_model(key, progress_cb=cb)
            return 0 if res.get("ok", True) else 1

        rc = _run_progress_dialog(
            title="ELI - first model",
            label=f"Downloading {name}...",
            work_fn=_download_work,
        )
        marker.write_text("downloaded" if rc == 0 else "failed-will-retry-in-app", encoding="utf-8")
        if rc != 0:
            _message_box_warning(
                "ELI - first model",
                "The download did not finish — ELI will open anyway; use the model "
                "picker inside the app to download or choose a model.",
            )
    except Exception:
        pass  # never block the GUI boot


def _gpu_pack_module():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import eli_gpu_pack
    return eli_gpu_pack


def _verify_cpu_runtime() -> None:
    """Prove llama-cpp STARTS on this CPU before the GUI imports it.

    Source installs measure ``llama_backend_init()`` and rebuild when a prebuilt
    wheel's CPU backend is too new for the chip (install.sh / install.ps1). Frozen
    builds had no equivalent: the bundled ``libggml-cpu`` assumes AVX-VNNI-era
    instructions, ``import llama_cpp`` succeeds, and the process is then killed by
    SIGILL inside ``ggml_cpu_init()`` — from the user's side, the AppImage or the
    .exe simply vanishes with no window and no message.

    A frozen app cannot pip-install a replacement, but it has one lever the source
    path does not: an active GPU pack is the usual source of the too-new binary, and
    dropping it falls back to the bundled runtime. So: measure, retry once without
    the pack, and if it still cannot start, SAY SO instead of dying silently.

    Runs in a subprocess: a process cannot survive its own SIGILL, but it can
    watch a child take one.
    """
    if not getattr(sys, "frozen", False):
        return
    if os.environ.get("ELI_SKIP_CPU_RUNTIME_CHECK", "").strip().lower() in ("1", "true", "yes"):
        return

    # The check costs a process spawn plus a backend init, so it is paid ONCE per
    # runtime rather than on every launch. The marker is invalidated whenever the
    # GPU pack changes, because swapping the pack swaps the native binary this is
    # asserting about.
    ok_marker = None
    try:
        from eli.core.paths import project_root
        runtime_dir = Path(project_root()) / "runtime"
        ok_marker = runtime_dir / ".cpu_runtime_ok"
        pack_marker = runtime_dir / "gpu" / ".gpu_pack_ok"
        if ok_marker.is_file():
            fresh = (
                not pack_marker.is_file()
                or pack_marker.stat().st_mtime <= ok_marker.stat().st_mtime
            )
            if fresh:
                return
    except Exception:
        print("[cpu-check] could not read the cached runtime verdict; re-measuring")

    try:
        from eli.core.llama_cpu_compat import runtime_failure, runtime_failure_notice, runtime_smoke_test
    except Exception:
        # The check itself is unavailable; that is no evidence against the CPU.
        print("[cpu-check] llama_cpu_compat unavailable — skipping runtime probe")
        return

    ok, detail = runtime_smoke_test()
    if ok:
        if ok_marker is not None:
            try:
                ok_marker.parent.mkdir(parents=True, exist_ok=True)
                ok_marker.write_text("llama_backend_init ok\n", encoding="utf-8")
            except Exception:
                print("[cpu-check] could not cache the runtime verdict")
        return
    print(f"[cpu-check] llama-cpp runtime did not start: {detail}")

    # An active GPU pack shadows the bundled runtime and is the most likely source
    # of a binary built for a newer CPU. Retry with the pack switched OFF.
    #
    # It has to be the ENV switch, not deactivate_gpu_pack(): that clears sys.path
    # and sys.modules in THIS process, while the smoke test measures a CHILD, whose
    # runtime hook would re-activate the pack from disk and reproduce the same
    # crash. ELI_DISABLE_GPU_PACK is read by the hook, so the child inherits it.
    if not os.environ.get("ELI_DISABLE_GPU_PACK"):
        os.environ["ELI_DISABLE_GPU_PACK"] = "1"
        ok, detail = runtime_smoke_test()
        if ok:
            print("[cpu-check] bundled runtime starts once the GPU pack is disabled")
            # Persist it, or every launch pays the same crash and retry.
            try:
                from eli.core.paths import project_root
                _rt = Path(project_root()) / "runtime"
                _rt.mkdir(parents=True, exist_ok=True)
                (_rt / ".gpu_choice").write_text(
                    "cpu (GPU pack failed this CPU)\n", encoding="utf-8")
                (_rt / ".cpu_runtime_ok").write_text(
                    "bundled runtime ok; GPU pack rejected by this CPU\n", encoding="utf-8")
            except Exception:
                print("[cpu-check] could not persist the CPU choice for next launch")
            try:
                _message_box_warning(
                    "GPU acceleration disabled",
                    ("The downloaded GPU pack was built for a newer processor than "
                     "this one and could not start.\n\n" if runtime_failure(detail) == "cpu" else
                     f"The downloaded GPU pack could not start:\n\n{detail}\n\n")
                    + "ELI has switched to the bundled CPU runtime and will keep "
                    "working. Replies will be slower.",
                )
            except Exception:
                print("[cpu-check] could not show the GPU pack notice")
            return
        # The pack was not the problem — do not leave it disabled.
        os.environ.pop("ELI_DISABLE_GPU_PACK", None)

    # The notice names what stopped it: Windows refusing the file is not the processor (an Application
    # Control policy blocked llama.dll on a PC whose CPU runs it, and this said "not supported").
    try:
        _message_box_warning(*runtime_failure_notice(detail))
    except Exception:
        print("[cpu-check] could not show the runtime notice")


def _first_run_gpu_offer() -> None:
    """GPU chooser (frozen GUI builds, Windows/Linux) -- runs every launch, not
    just the first (the name is legacy; the ``.gpu_choice`` marker below is
    what actually skips re-offering once the user has chosen).

    Offers NVIDIA→CUDA or AMD/Intel→Vulkan (user confirms), or CPU-only. Runs
    BEFORE llama_cpp is imported so an installed pack takes effect the same boot.

    2026-09-19: this used to call the live subprocess ``gpu_pack_operational()``
    probe (up to 180s) unconditionally on every launch once a GPU pack had
    been chosen -- running before anything else in main(), i.e. before the
    already-fixed fast-path in ``try_activate_gpu_pack``/
    ``ensure_gpu_pack_for_hardware`` ever got a chance to run. Same bug, a
    different call site the earlier fix didn't cover. Now tries the cheap,
    non-subprocess ``gpu_pack_looks_installed()`` check first, matching the
    pattern established in ``ensure_gpu_pack_for_hardware``.
    """
    if not getattr(sys, "frozen", False) or sys.platform == "darwin":
        return
    try:
        root = Path(os.environ.get("ELI_PROJECT_ROOT", "") or "")
        if not str(root):
            return
        runtime = root / "runtime"
        dest = runtime / "gpu"
        marker = runtime / ".gpu_choice"
        _gp = _gpu_pack_module()

        if marker.is_file():
            choice = marker.read_text(encoding="utf-8", errors="replace").strip()
            # A pack the person chose that failed to update is not a choice of the CPU (2.5.31 wrote
            # this when a download failed, and every start after stayed on the CPU): tried again.
            if choice.startswith("cpu") and not (choice == "cpu-install-failed" and _gp.outdated_pack(dest)):
                return

        if _gp.gpu_pack_looks_installed(dest) or _gp.gpu_pack_operational(dest):
            # Failing to activate in THIS process is not evidence the pack is broken
            # (it was verified at install). Deleting its marker here is what made
            # 2.5.0 throw away working packs and ask for the download again.
            if not _gp.activate_gpu_pack_runtime(dest, verify=True):
                print("[gpu-pack] installed pack not active this session; "
                      "running on the bundled runtime")
            return

        old = _gp.outdated_pack(dest)
        backend = _gp._pack_backend(dest) if old else ""
        if backend:
            # Chosen under an earlier ELI whose llama.cpp this one no longer runs: the pack follows
            # the app, same backend, without asking again.
            label = (f"Updating the GPU pack to match this version of ELI "
                     f"(llama.cpp {old} → {_gp.bundled_runtime_version()})…")
        else:
            from eli.core.hardware_profile import detect_hardware, integrated_gpu_label
            from eli.core.llama_cpu_compat import smart_app_control
            if smart_app_control() == "on":
                # Windows refuses a library it does not already trust unless it is code-signed, and the pack's
                # are not: no download that cannot be used. Offered again once it is off; no choice recorded.
                print("[gpu-pack] Smart App Control is on; the GPU pack is not offered")
                return
            hp = detect_hardware()
            runtime.mkdir(parents=True, exist_ok=True)
            backend = _gp.pack_backend_for(hp)
            if not backend:
                marker.write_text("cpu-no-gpu-hardware", encoding="utf-8")
                return
            if hp.gpu_integrated:
                gpu_line = (f"{integrated_gpu_label(hp.gpu_name, hp.gpu_vendor)} "
                            f"({hp.ram_gb:.1f} GB RAM, shared memory)")
            else:
                vram_gb = max(hp.total_vram_mb, hp.free_vram_mb) / 1024.0
                gpu_line = f"{hp.gpu_name} — {vram_gb:.0f} GB VRAM"
            name = "NVIDIA CUDA" if backend == "cuda" else "Vulkan"
            if not _message_box_ask(
                title="ELI - GPU acceleration",
                text=f"ELI detected: {gpu_line}",
                informative=(
                    f"Install the {name} GPU pack now? This downloads the GPU inference engine; "
                    "the window shows its size as it downloads. CPU mode always works; you can "
                    "install or change the pack later from the model load screen or with "
                    "ELI --install-gpu-pack."
                ),
                yes_text=f"Install {name} GPU pack (recommended)",
                no_text="Use CPU only",
            ):
                marker.write_text("cpu-user-choice", encoding="utf-8")
                return
            label = "Installing GPU acceleration pack…"

        vulkan = backend == "vulkan"
        install_argv: list[str] = ["--vulkan"] if vulkan else []
        if (dest / "llama_cpp").is_dir():
            install_argv.append("--force")

        def _install_work(state: dict) -> int:
            def progress(text: str, pct) -> None:
                state["label"] = text
                if pct is not None:
                    state["pct"] = pct
            if install_argv:
                return int(_gp.install(install_argv, progress) or 0)
            return int(_gp.ensure_gpu_pack_for_hardware(progress=progress) or 0)

        rc = _run_progress_dialog(
            title="ELI - GPU acceleration",
            label=label,
            work_fn=_install_work,
        )
        if rc == 0 and _gp.gpu_pack_operational(dest):
            marker.write_text("gpu-vulkan" if vulkan else "gpu", encoding="utf-8")
            # Verified just now in its own process; if this one cannot switch to it (the bundled
            # runtime is already loaded), the next start will. Its marker stays.
            if not _gp.activate_gpu_pack_runtime(dest, verify=True):
                print("[gpu-pack] installed and verified; active from the next start")
        elif rc != 0:
            if not old:
                marker.write_text("cpu-install-failed", encoding="utf-8")
            try:
                reason = _gp.last_failure()
                log_path = _gp._log_path()
            except Exception:
                reason, log_path = "", None
            retry = (
                "ELI --install-gpu-pack --vulkan --force"
                if vulkan
                else "ELI --install-gpu-pack --force"
            )
            from eli.core.llama_cpu_compat import runtime_failure
            if runtime_failure(reason) == "blocked":
                # Not "fully functional on the processor": that build is ELI's own too, and Windows may refuse
                # it the same way; the check that follows says so if it does.
                body = ("Windows did not let the GPU acceleration pack load. ELI runs on its processor build if "
                        f"Windows allows that one; if not, the next notice says what to do. Retry with: {retry}")
            else:
                body = (
                    "ELI could not update the GPU pack for this version and runs on CPU for now "
                    f"(fully functional). It tries again at the next start, or now with: {retry}"
                    if old else
                    "ELI could not install a GPU acceleration pack for this machine "
                    f"and will run on CPU (fully functional). Retry with: {retry}"
                )
            if reason:
                body += f"\n\nReason: {reason}"
            if log_path:
                body += f"\n\nFull log: {log_path}"
            _message_box_warning("ELI - GPU acceleration", body)
    except Exception:
        pass  # never block the GUI boot on the chooser


_SINGLETON_LOCK = None   # the open lock file; the OS holds the lock until this process ends


def _gui_singleton_or_exit() -> None:
    """Keep one GUI process — Windows Setup/desktop often starts ELI twice.

    An OS lock on a file (msvcrt on Windows, fcntl elsewhere), held for the life of the process and
    released by the OS however it ends, crash included. It replaced a PID file checked with
    os.kill with signal 0, which on Windows sends Ctrl+C instead of testing whether the process exists.

    Override with ELI_ALLOW_MULTI_INSTANCE=1 for debugging.
    """
    global _SINGLETON_LOCK
    if os.environ.get("ELI_ALLOW_MULTI_INSTANCE", "").strip().lower() in (
        "1", "true", "yes", "on",
    ):
        return
    try:
        from eli.core.paths import data_dir
        lock_dir = Path(data_dir())
    except Exception:
        lock_dir = Path.home() / ".local" / "share" / "ELI_v2"
    try:
        lock_dir.mkdir(parents=True, exist_ok=True)
        handle = open(lock_dir / ".eli_gui_singleton.lock", "a+b")
    except OSError:
        return
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        try:
            _message_box_warning(
                "ELI is already running",
                "Another ELI window is already open.\n\n"
                "Close it first, or use the existing window.\n"
                "(Set ELI_ALLOW_MULTI_INSTANCE=1 to override.)",
            )
        except Exception:
            print("ELI is already running.", file=sys.stderr)
        sys.exit(0)
    _SINGLETON_LOCK = handle


def _mode() -> str:
    argv = sys.argv[1:]
    if "--selftest" in argv:
        return "selftest"
    if "--license" in argv or "--licence" in argv:
        return "license"
    # ELI as an MCP server for other apps: `eli --mcp-config` prints this executable with
    # --mcp-server, and the frozen app opened its window instead.
    if "--mcp-server" in argv or "--mcp-config" in argv:
        return "mcp"
    if "--install-gpu-pack" in argv:
        return "gpu-pack"
    if "--remove-gpu-pack" in argv:
        return "gpu-pack-remove"
    if "--fresh-start" in argv:
        return "fresh-start"
    if "--integrate" in argv:
        return "integrate"
    if "--uninstall" in argv:
        return "uninstall"
    exe = Path(sys.argv[0]).stem.lower()
    if "--server" in argv or exe.endswith("server"):
        return "server"
    return "gui"


if __name__ == "__main__":
    mode = _mode()
    if mode == "selftest":
        sys.exit(_selftest())
    elif mode == "license":
        from eli.runtime.license_info import print_license
        sys.exit(print_license())
    elif mode == "mcp":
        from eli.__main__ import main as _cli_main
        sys.exit(_cli_main())
    elif mode == "gpu-pack":
        import eli_gpu_pack
        sys.exit(eli_gpu_pack.install([a for a in sys.argv[1:] if a != "--install-gpu-pack"]))
    elif mode == "gpu-pack-remove":
        import os as _os
        import shutil as _shutil
        _gpu = Path(_os.environ.get("ELI_PROJECT_ROOT", "")) / "runtime" / "gpu"
        _marker = _gpu.parent / ".gpu_choice"
        _shutil.rmtree(_gpu, ignore_errors=True)
        _marker.unlink(missing_ok=True)
        print(f"[gpu-pack] removed {_gpu}; ELI runs on CPU and will offer GPU again at next launch")
        sys.exit(0)
    elif mode == "server":
        sys.argv = [sys.argv[0]] + [a for a in sys.argv[1:] if a != "--server"]
        from api.server import main as server_main
        sys.exit(server_main())
    elif mode == "fresh-start":
        sys.exit(_fresh_start(sys.argv[1:]))
    elif mode == "integrate":
        sys.exit(_integrate())
    elif mode == "uninstall":
        sys.exit(_uninstall())
    else:
        _gui_singleton_or_exit()
        _first_run_gpu_offer()
        _verify_cpu_runtime()
        _first_run_model_offer()
        _first_run_integrate_offer()
        from eli.gui.app import main
        sys.exit(main())
