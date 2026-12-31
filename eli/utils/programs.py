"""Where an outside program is on this machine: PATH first, then ELI's own install, then the folders installers
use that an app opened from the Finder or the Start Menu does not have on its PATH (Homebrew and MacPorts on
macOS, each program's folder under Program Files and WinGet's links on Windows), then where the system itself
records a program: Windows' App Paths, and the apps in the Applications folders on macOS."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

from eli.utils.log import get_logger

log = get_logger(__name__)


def _install_dirs() -> list[str]:
    exe_parent = Path(sys.executable).resolve().parent
    dirs = [str(exe_parent)] if exe_parent.is_dir() else []
    for root_key in ("ELI_INSTALL_ROOT", "ELI_PROJECT_ROOT"):
        root = os.environ.get(root_key)
        if not root:
            continue
        for sub in ("bin", "Scripts", ".venv/bin", "venv/bin", ".venv/Scripts", "venv/Scripts"):
            p = Path(root) / sub
            if p.is_dir():
                dirs.append(str(p))
    return dirs


def _windows_roots() -> list[str]:
    roots = [os.environ.get(k) for k in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)")]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(str(Path(local) / "Programs"))
    seen: list[str] = []
    for r in roots:
        if r and r not in seen and os.path.isdir(r):
            seen.append(r)
    return seen


def _path_folders() -> list[str]:
    """Folders that belong on PATH and are missing from it when ELI is opened from the Finder or the Start Menu:
    Homebrew's and MacPorts' on macOS, WinGet's links on Windows."""
    if sys.platform == "darwin":
        folders = ["/opt/homebrew/bin", "/opt/homebrew/sbin", "/usr/local/bin", "/opt/local/bin"]
    elif os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        folders = [str(Path(os.environ["LOCALAPPDATA"]) / "Microsoft" / "WinGet" / "Links")]
    else:
        folders = []
    return [d for d in folders if os.path.isdir(d)]


def put_on_path() -> None:
    """Add the _path_folders() PATH lacks, after what it has, so a program found there runs by name for ELI and
    for the programs ELI starts. A program's own folder under Program Files is not added: other programs would
    load its DLLs. find_program finds those."""
    have = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    extra = [d for d in _path_folders() if d not in have]
    if extra:
        os.environ["PATH"] = os.pathsep.join(have + extra)


_SYSTEM_DIRS: dict = {}


def _system_install_dirs() -> list[str]:
    """The installers' folders. Listing Program Files is read again only when one of its roots changes (a
    program installed or removed changes the root's time)."""
    if os.name != "nt":
        return _path_folders()
    roots = _windows_roots()
    key = tuple((r, os.stat(r).st_mtime_ns) for r in roots)
    if key in _SYSTEM_DIRS:
        return _SYSTEM_DIRS[key]
    found = _path_folders()
    for root in roots:
        try:
            programs = sorted(Path(root).iterdir())
        except OSError:
            continue
        for program in programs:
            for d in (program / "bin", program):
                if d.is_dir():
                    found.append(str(d))
    _SYSTEM_DIRS.clear()
    _SYSTEM_DIRS[key] = found
    return found


def program_dirs() -> list[str]:
    """The folders searched after PATH, in order, each once."""
    out: list[str] = []
    for d in _install_dirs() + _system_install_dirs():
        if d not in out:
            out.append(d)
    return out


def _names(tool: str) -> list[str]:
    if os.name != "nt" or Path(tool).suffix:
        return [tool]
    exts = [e for e in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(os.pathsep) if e]
    return [tool + e.lower() for e in exts]


_STARTS: dict = {}
_ANSWERS_IN_S = 30


def _starts(path: str) -> bool:
    """A script tool whose Python or package is gone still looks executable but cannot run: it is tried
    once (per file version) and passed over when it fails, not when a busy machine is slow to answer; anything else
    is trusted as found."""
    try:
        with open(path, "rb") as f:
            first = f.read(256).split(b"\n", 1)[0]
        key = (path, os.stat(path).st_mtime_ns)
    except OSError:
        return True
    if not (first.startswith(b"#!") and b"python" in first):
        return True
    if key not in _STARTS:
        try:
            _STARTS[key] = subprocess.run([path, "--version"], capture_output=True, timeout=_ANSWERS_IN_S).returncode == 0
        except subprocess.TimeoutExpired:
            _STARTS[key] = True
        except OSError:
            _STARTS[key] = False
        if not _STARTS[key]:
            log.debug("%s does not start; passed over", path)
    return _STARTS[key]


def _app_path(tool: str) -> Optional[str]:
    """Where Windows' App Paths (the programs Run and the Start Menu open by name, off PATH) says `tool` is."""
    if os.name != "nt":
        return None
    import winreg
    exe = tool if tool.lower().endswith(".exe") else tool + ".exe"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{exe}") as key:
                value = str(winreg.QueryValue(key, None) or "").strip().strip('"')
        except OSError:
            continue
        value = os.path.expandvars(value)
        if value and os.path.isfile(value):
            return value
    return None


def _app_bundle(tool: str) -> Optional[str]:
    """`tool` inside an app in /Applications or ~/Applications on macOS (Contents/MacOS/<tool>)."""
    if sys.platform != "darwin":
        return None
    for root in (Path("/Applications"), Path.home() / "Applications"):
        try:
            apps = sorted(root.glob("*.app"))
        except OSError:
            continue
        for app in apps:
            cand = app / "Contents" / "MacOS" / tool
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
    return None


def find_program(name: str) -> Optional[str]:
    """The path of `name` that starts, or None: PATH first, then program_dirs(), then where the system records
    it (_app_path, _app_bundle). A broken copy earlier on PATH does not hide a working one later."""
    tool = str(name or "").strip()
    if not tool:
        return None
    first = shutil.which(tool)
    if first and _starts(first):
        return first
    dirs = [d for d in os.environ.get("PATH", "").split(os.pathsep) if d] if first else []
    seen: set[str] = set()
    for d in dirs + program_dirs():
        for n in _names(tool):
            cand = str(Path(d) / n)
            if cand in seen:
                continue
            seen.add(cand)
            if os.path.isfile(cand) and os.access(cand, os.X_OK) and _starts(cand):
                return cand
    return _app_path(tool) or _app_bundle(tool)
