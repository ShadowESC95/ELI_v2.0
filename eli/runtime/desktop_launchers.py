"""Redistribution-safe desktop / Start Menu launchers.

Never embed a versioned extract path
(e.g. ``~/Downloads/ELI_v2-2.4.29-linux-portable``) in ``.desktop``,
``.command``, or Start Menu shortcuts. Those paths die on the next upgrade
and GNOME fails before our guard can even run (``Failed to change to
directory`` when ``Path=`` points at a deleted folder).

Instead:
  1. Write the current install root to a stable per-user pointer file under
     ``~/.local/share/ELI_v2`` (or ``ELI_v3``).
  2. Menu / Desktop entries ``Exec`` only ``~/.local/bin/eli-v2-run <action>`` (``eli-v3-run`` for v3)
     — no ``Path=``, no extract-folder absolute path.
  3. That script reads the pointer and launches scripts from that tree.

Every file this writes is named for its own version (eli-v2*.desktop, eli-v2-run, the eli-v2 icon), and
clean-up only ever touches entries of its own version: other ELI products (v3, the first version, ELI
Legal, ELI VR) are separate and their launchers are never replaced or removed from here.
  4. Setup and every GUI start from a source tree refresh the pointer + rewrite
     stale entries (including copies dragged onto ``~/Desktop``).

A frozen build writes none of these (they start a source tree's scripts): the AppImage keeps its own
``--integrate`` path (``Exec`` = the AppImage file), and Setup / the .app make the Windows and macOS ones.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Iterable, Optional

log = logging.getLogger(__name__)

__all__ = [
    "ensure_desktop_launchers",
    "install_desktop_launchers",
    "install_root_pointer_path",
    "read_install_root",
    "write_install_root",
    "product_line",
    "scrub_stale_eli_desktops",
    "windows_shortcuts",
]


def product_line() -> str:
    """``v2`` or ``v3`` — drives share dir + .desktop filenames."""
    env = (os.environ.get("ELI_PRODUCT_LINE") or "").strip().lower()
    if env in ("v2", "v3", "2", "3"):
        return "v3" if env in ("v3", "3") else "v2"
    try:
        root = _discover_root()
        if root is not None:
            text = (root / "pyproject.toml").read_text(encoding="utf-8", errors="ignore")
            m = re.search(r'(?m)^name\s*=\s*["\']([^"\']+)["\']', text)
            if m and "v3" in m.group(1).lower():
                return "v3"
    except Exception:
        log.debug("suppressed exception", exc_info=True)
    # Imported package path fallback
    try:
        here = Path(__file__).resolve()
        if any(p.name.lower().startswith("eli_v3") for p in here.parents):
            return "v3"
    except Exception:
        log.debug("suppressed exception", exc_info=True)
    return "v2"


def _share_dirname() -> str:
    return "ELI_v3" if product_line() == "v3" else "ELI_v2"


def _display_name() -> str:
    return "ELI v3.0" if product_line() == "v3" else "ELI v2.0"


def _desktop_stem() -> str:
    return "eli-v3" if product_line() == "v3" else "eli-v2"


def stable_user_root() -> Path:
    """Per-user data root outside any extract folder (redistribution-safe)."""
    from eli.core.paths import platform_data_home
    return (platform_data_home(sys.platform) / _share_dirname()).expanduser().resolve()


def install_root_pointer_path() -> Path:
    return stable_user_root() / "runtime" / "install_root"


def write_install_root(root: Path | str) -> Path:
    root_p = Path(root).expanduser().resolve()
    marker = install_root_pointer_path()
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(str(root_p) + "\n", encoding="utf-8")
    return marker


def read_install_root() -> Optional[Path]:
    marker = install_root_pointer_path()
    try:
        raw = marker.read_text(encoding="utf-8", errors="ignore").strip()
    except Exception:
        return None
    if not raw:
        return None
    p = Path(raw).expanduser()
    try:
        p = p.resolve()
    except Exception:
        log.debug("suppressed exception", exc_info=True)
    return p if p.is_dir() else None


def _discover_root(explicit: Optional[Path | str] = None) -> Optional[Path]:
    if explicit is not None:
        p = Path(explicit).expanduser().resolve()
        return p if p.is_dir() else None
    env = os.environ.get("ELI_PROJECT_ROOT") or os.environ.get("ELI_ROOT")
    if env:
        p = Path(env).expanduser().resolve()
        if p.is_dir() and (p / "eli").is_dir():
            return p
    try:
        from eli.core.paths import project_root
        p = Path(project_root()).resolve()
        if p.is_dir() and (p / "eli").is_dir():
            return p
    except Exception:
        log.debug("suppressed exception", exc_info=True)
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file() and (parent / "eli").is_dir():
            return parent
    return None


def _bundle_version(root: Optional[Path] = None) -> str:
    try:
        from eli.core.toml_util import load_toml
        r = root or _discover_root()
        if r is None:
            return ""
        return str((load_toml(r / "pyproject.toml").get("project") or {}).get("version") or "")
    except Exception:
        return ""


def _eli_run_path() -> Path:
    if sys.platform == "win32":
        return stable_user_root() / "eli-run.cmd"
    bindir = Path.home() / ".local" / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    return bindir / f"{_desktop_stem()}-run"


def _linux_guard_script() -> str:
    """The runner the launchers call. It reads the install pointer where it is written
    (install_root_pointer_path): on a Mac that is under ~/Library/Application Support, and the runner
    looked under ~/.local/share, so every shortcut said ELI was not installed."""
    import shlex
    marker = shlex.quote(str(install_root_pointer_path()))
    return f'''#!/usr/bin/env bash
# ELI launcher (redistribution-safe). Desktop entries must call:
#   {_desktop_stem()}-run <gui|serve|setup|uninstall>
# Legacy (stale icons): <script> <install_root> <action> — still accepted.
set -euo pipefail
MARKER={marker}
_err(){{
  command -v zenity >/dev/null 2>&1 && zenity --error --title="ELI" --width=420 --text="$1" 2>/dev/null \\
    || {{ command -v notify-send >/dev/null 2>&1 && notify-send "ELI" "$1" 2>/dev/null; }} \\
    || {{ printf '%s\\n' "$1"; sleep 6; }}
}}
R=""; A=""
if [ "$#" -ge 2 ] && [ -d "$1" ]; then
  R="$1"; A="$2"
else
  A="${{1:-}}"
  if [ -f "$MARKER" ]; then
    R="$(tr -d '\\r\\n' < "$MARKER" 2>/dev/null || true)"
  fi
fi
[ -n "$A" ] || {{ _err "ELI launcher: missing action (gui|serve|setup|uninstall)."; exit 2; }}
[ -n "$R" ] && [ -d "$R" ] || {{ _err "ELI install not found.

Re-run ELI Setup from your current ELI folder (or reinstall the latest release).
The menu icon no longer stores a Downloads/…-portable path — Setup refreshes it."; exit 1; }}
if [ -f "$R/scripts/eli_isolate_env.sh" ]; then
  # shellcheck disable=SC1091
  source "$R/scripts/eli_isolate_env.sh"
  eli_isolate_env "$R" || true
fi
T="$R/scripts/eli_term.sh"
case "$A" in
  gui)       S="$R/scripts/eli_launch.sh";    RUN=(gui) ;;
  serve)     S="$R/scripts/eli_serve.sh";     RUN=(--lan --https) ;;
  setup)     S="$R/scripts/eli_setup.sh";     RUN=() ;;
  uninstall) S="$R/scripts/eli_uninstall.sh"; RUN=() ;;
  *) _err "Unknown ELI action: $A"; exit 2 ;;
esac
if [ "$A" = "gui" ]; then
  [ -x "$S" ] || [ -f "$S" ] || {{ _err "ELI is damaged (missing launcher) at:
$R

Reinstall the latest release."; exit 1; }}
  chmod +x "$S" 2>/dev/null || true
  exec "$S" "${{RUN[@]}}"
fi
{{ [ -f "$T" ] && [ -f "$S" ]; }} || {{ _err "ELI is damaged (missing scripts) at:
$R

Re-run ELI Setup, or reinstall the latest release."; exit 1; }}
chmod +x "$T" "$S" 2>/dev/null || true
exec "$T" "$S" "${{RUN[@]}}"
'''


def _write_eli_run() -> Path:
    dest = _eli_run_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        marker = str(install_root_pointer_path()).replace("%", "%%")
        body = (
            "@echo off\r\n"
            "setlocal\r\n"
            f'set "MARKER={marker}"\r\n'
            "set \"A=%~1\"\r\n"
            "if \"%A%\"==\"\" (\r\n"
            "  echo ELI launcher: missing action & exit /b 2\r\n"
            ")\r\n"
            "set \"R=\"\r\n"
            "if exist \"%MARKER%\" set /p R=<\"%MARKER%\"\r\n"
            "if not defined R (\r\n"
            "  echo ELI install not found. Re-run ELI Setup. & exit /b 1\r\n"
            ")\r\n"
            "if not exist \"%R%\\\" (\r\n"
            "  echo ELI install not found at %R%. Re-run ELI Setup. & exit /b 1\r\n"
            ")\r\n"
            "if /I \"%A%\"==\"gui\" (\r\n"
            "  if exist \"%R%\\eli.bat\" (cd /d \"%R%\" & \"%R%\\eli.bat\" & exit /b %ERRORLEVEL%)\r\n"
            "  if exist \"%R%\\scripts\\eli_launch.ps1\" (\r\n"
            "    powershell -ExecutionPolicy Bypass -File \"%R%\\scripts\\eli_launch.ps1\" gui & exit /b %ERRORLEVEL%\r\n"
            "  )\r\n"
            ")\r\n"
            "if /I \"%A%\"==\"serve\" (\r\n"
            "  powershell -ExecutionPolicy Bypass -NoExit -File \"%R%\\scripts\\eli_serve.ps1\" -Lan & exit /b %ERRORLEVEL%\r\n"
            ")\r\n"
            "if /I \"%A%\"==\"uninstall\" (\r\n"
            "  powershell -ExecutionPolicy Bypass -NoExit -File \"%R%\\scripts\\uninstall.ps1\" & exit /b %ERRORLEVEL%\r\n"
            ")\r\n"
            "echo Unknown ELI action: %A% & exit /b 2\r\n"
        )
        dest.write_text(body, encoding="utf-8")
        return dest
    dest.write_text(_linux_guard_script(), encoding="utf-8")
    dest.chmod(0o755)
    return dest


def _icon_for(root: Path) -> str:
    try:
        from eli.gui.branding import prepare_launcher_icons
        return str(prepare_launcher_icons(root=root) or "eli")
    except Exception:
        for rel in (
            "packaging/desktop/Eli_Icon.png",
            "blueprints/Eli_Icon.png",
            "packaging/desktop/eli-256.png",
        ):
            cand = root / rel
            if cand.is_file():
                return str(cand)
    return "eli"


def _apps_dir() -> Path:
    from eli.core.paths import platform_data_home
    return platform_data_home("linux") / "applications"


def _desktop_search_dirs() -> list[Path]:
    dirs = [_apps_dir()]
    # User-dragged copies on the Desktop stay stale unless we rewrite them too.
    for key in ("XDG_DESKTOP_DIR",):
        raw = os.environ.get(key)
        if raw:
            dirs.append(Path(raw).expanduser())
    desk = Path.home() / "Desktop"
    if desk.is_dir():
        dirs.append(desk)
    # user-dirs.dirs
    try:
        cfg = Path.home() / ".config" / "user-dirs.dirs"
        if cfg.is_file():
            for line in cfg.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("XDG_DESKTOP_DIR="):
                    val = line.split("=", 1)[1].strip().strip('"').replace("$HOME", str(Path.home()))
                    dirs.append(Path(val))
    except Exception:
        log.debug("suppressed exception", exc_info=True)
    # dedupe
    out: list[Path] = []
    seen = set()
    for d in dirs:
        try:
            r = d.resolve()
        except Exception:
            r = d
        if r in seen:
            continue
        seen.add(r)
        out.append(d)
    return out


def _desktop_is_stale(text: str, eli_run: Path, version: str) -> bool:
    if re.search(r"(?m)^Path=", text):
        return True
    if str(eli_run) not in text and eli_run.name not in text:
        return True
    if re.search(r"linux-portable|/ELI_v[23]-[\d.]+", text):
        return True
    if version:
        m = re.search(r"(?m)^X-ELI-Version=(.*)$", text)
        if not m or m.group(1).strip() != version:
            return True
    for line in text.splitlines():
        if not line.startswith("Exec="):
            continue
        raw = line.split("=", 1)[1].strip()
        if eli_run.name in raw:
            continue
        tok = raw.split(None, 1)[0].strip().strip('"').strip("'")
        if tok.lower().endswith(".appimage") and not os.path.isfile(tok):
            return True
        if ("ELI_v" in tok or "linux-portable" in tok) and not os.path.exists(tok):
            return True
    return False


def _entry_product(text: str) -> str:
    """Which ELI version a launcher belongs to, from what it says: its X-ELI-Version, or the version
    named in its paths or title. "" when it cannot be told."""
    m = re.search(r"(?m)^X-ELI-Version=\s*(\d+)\.", text)
    if m:
        return f"v{m.group(1)}"
    for line in ("v3", "v2"):
        n = line[1]
        if re.search(rf"ELI_v{n}\b|ELI v{n}(?:\.0)?\b|eli-v{n}\b", text, re.I):
            return line
    return ""


def _is_own_entry(text: str, path: Path) -> bool:
    """A launcher this version installed (and may replace or remove). Named with its own stem, or
    one of its older entries whose contents name it. Never another product's."""
    stem = _desktop_stem()
    name = path.name.lower()
    if name.startswith(stem + ".") or name.startswith(stem + "-"):
        return True
    return _entry_product(text) == product_line()


def _looks_like_eli_desktop(text: str, path: Path) -> bool:
    name = path.name.lower()
    if name.startswith("eli") or name.startswith("eli "):
        return True
    low = text.lower()
    return (
        "eli-run" in low
        or "eli_v2" in low
        or "eli_v3" in low
        or "linux-portable" in low
        or "name=eli" in low
        or "x-eli-version=" in low
    )


def _iter_eli_desktop_files() -> list[Path]:
    """Every ELI-related .desktop we can find (menu + Desktop + copies)."""
    found: list[Path] = []
    seen: set[Path] = set()
    for d in _desktop_search_dirs():
        if not d.is_dir():
            continue
        for pat in ("eli*.desktop", "ELI*.desktop", "*.desktop"):
            try:
                cands = list(d.glob(pat))
            except Exception:
                log.debug("suppressed exception", exc_info=True)
                continue
            for p in cands:
                try:
                    rp = p.resolve()
                except Exception:
                    rp = p
                if rp in seen:
                    continue
                try:
                    text = p.read_text(encoding="utf-8", errors="ignore")
                except Exception:
                    continue
                if pat == "*.desktop" and not _looks_like_eli_desktop(text, p):
                    continue
                seen.add(rp)
                found.append(p)
    return found


def scrub_stale_eli_desktops(*, dry_run: bool = False) -> list[Path]:
    """Delete or neutralize .desktop files that GNOME cannot launch.

    GNOME fails *before* Exec when ``Path=`` points at a missing folder
    (the classic ``Failed to change to directory …/ELI_v2-2.4.29-linux-portable``).
    Those stubs must be removed even if the user never successfully starts the
    new GUI — otherwise 2.4.34+ refresh never runs.
    """
    removed: list[Path] = []
    for path in _iter_eli_desktop_files():
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        if not _is_own_entry(text, path):
            continue  # another ELI version's launcher: not ours to judge
        kill = False
        # Any Path= to a missing directory → GNOME hard-fail
        for line in text.splitlines():
            if not line.startswith("Path="):
                continue
            raw = line.split("=", 1)[1].strip().strip('"').strip("'")
            if raw and not Path(raw).expanduser().is_dir():
                kill = True
                break
            if "linux-portable" in raw or re.search(r"/ELI_v[23]-[\d.]+", raw):
                kill = True
                break
        if not kill and re.search(r"linux-portable|/ELI_v[23]-[\d.]+-linux", text):
            # Exec still embeds an extract folder (even with Path= removed)
            kill = True
        if not kill:
            continue
        if dry_run:
            removed.append(path)
            continue
        try:
            path.unlink(missing_ok=True)
            removed.append(path)
        except Exception:
            log.debug("suppressed exception", exc_info=True)
    return removed


def _publish_desktop_copies(apps: Path, entries: dict[str, tuple]) -> list[Path]:
    """Mirror menu launchers onto ~/Desktop so dragged copies cannot stay stale."""
    written: list[Path] = []
    for desk_dir in _desktop_search_dirs():
        try:
            if desk_dir.resolve() == apps.resolve():
                continue
        except Exception:
            log.debug("suppressed exception", exc_info=True)
        if not desk_dir.is_dir():
            continue
        # Always refresh known ELI shortcuts on Desktop (create if missing).
        for fname in entries:
            src = apps / fname
            if not src.is_file():
                continue
            dest = desk_dir / fname
            try:
                shutil.copy2(src, dest)
                dest.chmod(0o755)
                written.append(dest)
            except Exception:
                log.debug("suppressed exception", exc_info=True)
        # Remove any leftover differently-named ELI stubs on Desktop
        for old in list(desk_dir.glob("eli*.desktop")) + list(desk_dir.glob("ELI*.desktop")):
            if old.name in entries:
                continue
            try:
                txt = old.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            if _is_own_entry(txt, old) and (
                re.search(r"(?m)^Path=", txt)
                or "linux-portable" in txt
                or re.search(r"/ELI_v[23]-[\d.]+", txt)
            ):
                try:
                    old.unlink(missing_ok=True)
                    written.append(old)
                except Exception:
                    log.debug("suppressed exception", exc_info=True)
    return written


def _write_linux_desktop(root: Path, *, force: bool = False) -> list[Path]:
    # Kill GNOME-dead stubs FIRST so a later copy cannot resurrect Path=.
    scrub_stale_eli_desktops()
    eli_run = _write_eli_run()
    write_install_root(root)
    version = _bundle_version(root)
    icon = _icon_for(root)
    stem = _desktop_stem()
    name = _display_name()
    ver_suffix = f" {version}" if version else ""
    entries = {
        f"{stem}.desktop": (
            f"{name}{ver_suffix}",
            f'"{eli_run}" gui',
            "Local, private AI assistant (desktop GUI)",
            False,
        ),
        f"{stem}-server.desktop": (
            f"ELI Server (phone & web){ver_suffix}",
            f'"{eli_run}" serve',
            "ELI phone/web server with console output",
            True,
        ),
        f"{stem}-setup.desktop": (
            f"ELI Setup{ver_suffix}",
            f'"{eli_run}" setup',
            "One-click install — models, database, shortcuts, then launch",
            False,
        ),
        f"{stem}-uninstall.desktop": (
            f"Uninstall {name}{ver_suffix}",
            f'"{eli_run}" uninstall',
            "Remove ELI menu entries; optionally delete this install",
            False,
        ),
    }
    written: list[Path] = []
    apps = _apps_dir()
    apps.mkdir(parents=True, exist_ok=True)
    for old in apps.glob("eli*.desktop"):
        try:
            txt = old.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        if not _is_own_entry(txt, old):
            continue  # another ELI version's launcher
        if force or _desktop_is_stale(txt, eli_run, version) or old.name in entries:
            if old.name not in entries and _desktop_is_stale(txt, eli_run, version):
                old.unlink(missing_ok=True)

    for fname, (label, execline, comment, terminal) in entries.items():
        body = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={label}\n"
            f"Comment={comment}\n"
            f"Exec={execline}\n"
            f"Icon={icon}\n"
            "Categories=Utility;\n"
            f"Terminal={'true' if terminal else 'false'}\n"
            "StartupNotify=true\n"
        )
        if "gui" in execline:
            body += "StartupWMClass=ELI\n"
        if version:
            body += f"X-ELI-Version={version}\n"
        # Never set Path= — GNOME fails hard if that directory is missing.
        dest = apps / fname
        dest.write_text(body, encoding="utf-8")
        dest.chmod(0o755)
        written.append(dest)

    written.extend(_publish_desktop_copies(apps, entries))

    try:
        subprocess_update = shutil.which("update-desktop-database")
        if subprocess_update:
            import subprocess
            subprocess.run([subprocess_update, str(apps)], capture_output=True, check=False)
    except Exception:
        log.debug("suppressed exception", exc_info=True)
    return written


def _write_macos_commands(root: Path) -> list[Path]:
    eli_run = _write_eli_run()
    write_install_root(root)
    apps = Path.home() / "Applications"
    apps.mkdir(parents=True, exist_ok=True)
    name = _display_name()
    written: list[Path] = []
    mapping = {
        f"{name}.command": "gui",
        "ELI Server (Web App).command": "serve",
        "ELI Setup.command": "setup",
        "ELI Uninstall.command": "uninstall",
    }
    for fname, action in mapping.items():
        dest = apps / fname
        dest.write_text(
            "#!/bin/bash\n"
            f'exec "{eli_run}" {action}\n',
            encoding="utf-8",
        )
        dest.chmod(0o755)
        written.append(dest)
    return written


def windows_shortcuts() -> tuple[tuple[str, str], ...]:
    """(label, eli-run action) of each Start Menu shortcut a source install gets. scripts/uninstall.ps1
    and packaging/windows/eli_launchers.iss remove the shortcuts by these names."""
    return ((_display_name(), "gui"), ("ELI Server (Web App)", "serve"), ("ELI Uninstall", "uninstall"))


def _write_windows_shortcuts(root: Path) -> list[Path]:
    write_install_root(root)
    eli_run = _write_eli_run()
    try:
        import win32com.client  # type: ignore
    except Exception:
        # Fall back: write a tiny PowerShell that creates shortcuts without pywin32
        return _write_windows_shortcuts_ps(root, eli_run)

    programs = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    programs.mkdir(parents=True, exist_ok=True)
    shell = win32com.client.Dispatch("WScript.Shell")
    icon = None
    for rel in ("packaging/desktop/Eli_Icon.ico", "packaging/desktop/Eli_Icon.png"):
        cand = root / rel
        if cand.is_file():
            icon = str(cand)
            break
    written: list[Path] = []
    for label, action in windows_shortcuts():
        path = programs / f"{label}.lnk"
        sc = shell.CreateShortcut(str(path))
        sc.TargetPath = str(eli_run)
        sc.Arguments = action
        sc.WorkingDirectory = str(stable_user_root())  # NOT the extract folder
        sc.Description = f"ELI — {action}"
        if icon:
            sc.IconLocation = icon
        sc.Save()
        written.append(path)
    return written


def _write_windows_shortcuts_ps(root: Path, eli_run: Path) -> list[Path]:
    """Create Start Menu .lnk via PowerShell when pywin32 is unavailable."""
    import subprocess
    programs = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    programs.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for label, action in windows_shortcuts():
        path = programs / f"{label}.lnk"
        wd = str(stable_user_root())
        ps = (
            f'$ws = New-Object -ComObject WScript.Shell; '
            f'$s = $ws.CreateShortcut("{path}"); '
            f'$s.TargetPath = "{eli_run}"; '
            f'$s.Arguments = "{action}"; '
            f'$s.WorkingDirectory = "{wd}"; '
            f'$s.Save()'
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
            capture_output=True,
            check=False,
        )
        if path.is_file():
            written.append(path)
    return written


def install_desktop_launchers(
    root: Optional[Path | str] = None,
    *,
    force: bool = True,
) -> list[Path]:
    """Install / refresh launchers for *root*. Returns paths written."""
    r = _discover_root(root)
    if r is None:
        raise FileNotFoundError("ELI install root not found")
    if sys.platform == "darwin":
        return _write_macos_commands(r)
    if sys.platform == "win32":
        return _write_windows_shortcuts(r)
    if sys.platform.startswith("linux"):
        return _write_linux_desktop(r, force=force)
    return []


def ensure_desktop_launchers(root: Optional[Path | str] = None) -> bool:
    """Best-effort refresh at GUI / Setup start. No-op for AppImage (owns integrate)."""
    if os.environ.get("APPIMAGE") or os.environ.get("ELI_SKIP_DESKTOP_REFRESH") == "1":
        return False
    if getattr(sys, "frozen", False):
        # These launchers start a source tree's eli.bat / scripts/, which a frozen build does not
        # have: Setup's Start Menu entries (Windows), the .app (macOS) and eli_entry._integrate
        # (the AppImage) are a frozen build's launchers.
        return False
    try:
        # Always kill GNOME-dead Path= stubs first (even if root discovery fails).
        scrub_stale_eli_desktops()
        r = _discover_root(root)
        if r is None:
            return False
        install_desktop_launchers(r, force=True)
        return True
    except Exception:
        log.debug("suppressed exception", exc_info=True)
        return False
    return False


def main(argv: Optional[Iterable[str]] = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="eli.runtime.desktop_launchers")
    ap.add_argument(
        "command",
        choices=("install", "ensure", "show-root", "scrub"),
        help="install/ensure rewrite launchers; scrub only deletes Path=/stale stubs",
    )
    ap.add_argument("--root", default=None, help="ELI install / extract root")
    ns = ap.parse_args(list(argv) if argv is not None else None)
    if ns.command == "show-root":
        print(read_install_root() or "")
        return 0
    if ns.command == "scrub":
        removed = scrub_stale_eli_desktops()
        for p in removed:
            print(f"[scrub] removed {p}")
        print(f"[scrub] removed {len(removed)} stale launcher(s)")
        return 0
    if ns.command == "ensure":
        ok = ensure_desktop_launchers(ns.root)
        return 0 if ok or read_install_root() else 1
    written = install_desktop_launchers(ns.root, force=True)
    for p in written:
        print(p)
    print(f"[OK] install_root → {read_install_root()}")
    print(f"[OK] launcher script → {_eli_run_path()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
