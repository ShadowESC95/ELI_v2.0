"""
eli.utils.log — Central ELI logger factory.

Usage in any module:
    from eli.utils.log import get_logger
    log = get_logger(__name__)

Level is controlled at runtime via:
    ELI_LOG_LEVEL=DEBUG   (default: DEBUG — all diagnostic output)
    ELI_LOG_LEVEL=INFO    — startup/state changes only
    ELI_LOG_LEVEL=WARNING — warnings and errors only
    ELI_LOG_LEVEL=ERROR   — errors only

Set ELI_LOG_LEVEL=WARNING in production to silence diagnostic chatter.
"""
from __future__ import annotations

import logging
import os
import sys
from typing import Optional


_CONFIGURED = False
_FMT = "%(message)s"  # keep existing [TAG] prefix style intact; no extra decoration


def _configure_root() -> None:
    global _CONFIGURED
    if _CONFIGURED:
        return
    _CONFIGURED = True

    level_name = os.environ.get("ELI_LOG_LEVEL", "DEBUG").upper()
    level = getattr(logging, level_name, logging.DEBUG)

    root = logging.getLogger("eli")
    if root.handlers:
        return

    root.setLevel(logging.DEBUG)  # capture everything; handler filters by ELI_LOG_LEVEL

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(level)
    handler.setFormatter(logging.Formatter(_FMT))
    root.addHandler(handler)

    # Suppress noisy third-party loggers
    for noisy in ("urllib3", "httpx", "httpcore", "PIL", "matplotlib"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: Optional[str] = None) -> logging.Logger:
    """Return an ELI-namespaced logger. Pass __name__ from the calling module."""
    _configure_root()
    if name and not name.startswith("eli"):
        name = f"eli.{name}"
    return logging.getLogger(name or "eli")


# ── What ends ELI before Python can say anything ────────────────────────────────────────────────
# A fault in native code (the model runtime, Qt, an audio or speech library) or an abort ends the
# process at once: nothing reaches the console log, and a windowed app (Windows, a macOS app opened
# from Finder) has no terminal to show it, so the window just went. keep_crash_record() has
# faulthandler write every thread's stack to a file of ELI's own as the process goes, keeps what
# native libraries print when the process has nowhere to print it, and marks the session as running.
# A clean end clears the mark, so the next start knows the last session ended without closing and
# what was recorded of it (last_session_end, described by describe_session_end).
CRASH_LOG_NAME = "eli-crash.log"
NATIVE_LOG_NAME = "eli-native.log"
SESSION_MARK_NAME = "eli-session.running"
_LOG_SHARE_OF_FREE_DISK = 1 / 2000   # a record may use this share of the disk's free space
_crash: dict = {}

# What Windows' exception codes mean (ntstatus.h), for the codes a crashing program ends with.
_WINDOWS_EXCEPTIONS = {
    0xC0000005: "it read or wrote memory it did not own (access violation)",
    0xC000001D: "the processor met an instruction it does not have (illegal instruction)",
    0xC0000096: "it ran an instruction the processor does not allow here (privileged instruction)",
    0xC00000FD: "its stack overflowed",
    0xC0000409: "a library ended it on purpose after finding its own state broken (fail-fast, as abort() does)",
    0xC0000374: "its memory heap was corrupted",
    0xC0000094: "it divided an integer by zero",
    0x80000003: "it stopped at a breakpoint (an assertion in a library)",
}


def _null_output(fd: int) -> bool:
    """True when the descriptor leads nowhere: closed, or the null device (on Windows a character
    device that is not a console)."""
    try:
        here = os.fstat(fd)
    except OSError:
        return True
    if os.name == "nt":
        import ctypes
        import msvcrt
        try:
            handle = ctypes.c_void_p(msvcrt.get_osfhandle(fd))
        except OSError:
            return True
        k32 = ctypes.windll.kernel32
        kind = k32.GetFileType(handle)
        if kind == 0:                    # FILE_TYPE_UNKNOWN: no file behind it
            return True
        if kind == 2:                    # FILE_TYPE_CHAR: a console, or NUL
            return not k32.GetConsoleMode(handle, ctypes.byref(ctypes.c_ulong()))
        return False
    try:
        return os.path.samestat(here, os.stat(os.devnull))
    except OSError:
        return False


def _start_fresh_if_full(path) -> None:
    """A record may grow to the same share of the free disk as the console log, then starts again
    (the previous one kept once beside it)."""
    import shutil
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return                           # nothing recorded yet: it starts with the first line written
    except OSError:
        size = 0
    try:
        if size > shutil.disk_usage(str(path.parent)).free * _LOG_SHARE_OF_FREE_DISK:
            os.replace(path, path.with_name(path.name + ".1"))
    except OSError:
        logging.getLogger(__name__).debug("crash record not started afresh", exc_info=True)


def _native_output_to(path) -> bool:
    """Send what native libraries print (descriptors 1 and 2, and Windows' standard handles) to the
    file, when they lead nowhere; True when they now go there."""
    if not (_null_output(1) and _null_output(2)):
        return False
    _start_fresh_if_full(path)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    os.dup2(fd, 1)
    os.dup2(fd, 2)
    os.close(fd)
    if os.name == "nt":
        import ctypes
        import msvcrt
        for handle_id, fd_no in ((-11, 1), (-12, 2)):  # STD_OUTPUT_HANDLE, STD_ERROR_HANDLE
            ctypes.windll.kernel32.SetStdHandle(ctypes.c_ulong(handle_id & 0xFFFFFFFF),
                                                ctypes.c_void_p(msvcrt.get_osfhandle(fd_no)))
    return True


def keep_crash_record(folder=None) -> Optional[dict]:
    """Start this session's crash record in `folder` (ELI's logs/ by default) and return how the
    session before it ended (last_session_end: None when it closed). Idempotent."""
    import atexit
    import faulthandler
    import json
    import time
    from pathlib import Path

    if _crash:
        return _crash.get("previous")
    if folder is None:
        try:
            from eli.core.paths import logs_dir
            folder = logs_dir()
        except Exception:
            logging.getLogger("eli").debug("crash record not kept", exc_info=True)
            return None
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    previous = last_session_end(folder)
    record_path = folder / CRASH_LOG_NAME
    _start_fresh_if_full(record_path)
    record = open(record_path, "a", encoding="utf-8")
    record.write(f"\n=== ELI session {os.getpid()} started {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
    record.flush()
    faulthandler.enable(file=record, all_threads=True)
    try:
        native = _native_output_to(folder / NATIVE_LOG_NAME)
    except OSError:
        native = False
    mark = folder / SESSION_MARK_NAME
    mark.write_text(json.dumps({"pid": os.getpid(), "started": time.time(), "record_from": record.tell(),
                                "native_from": _size(folder / NATIVE_LOG_NAME)}), encoding="utf-8")
    _crash.update(record=record, mark=mark, previous=previous, native=native, folder=folder)
    atexit.register(end_crash_record)
    return previous


def end_crash_record() -> None:
    """The session closed: clear its mark and stop the record."""
    import faulthandler
    if not _crash:
        return
    try:
        _crash["mark"].unlink()
    except OSError:
        logging.getLogger(__name__).debug("crash record mark not cleared", exc_info=True)
    try:
        faulthandler.disable()
        _crash["record"].close()
    except Exception:
        logging.getLogger(__name__).debug("crash record not closed", exc_info=True)
    _crash.clear()


def previous_session_end() -> Optional[dict]:
    """How the session before this one ended, as found when this one started (None: it closed)."""
    return _crash.get("previous")


def _size(path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _alive(pid) -> bool:
    try:
        import psutil
        return bool(pid) and psutil.pid_exists(int(pid))
    except Exception:
        return False


def _read_from(path, offset) -> list:
    """The lines of `path` written after `offset` (all of them when the file started again since)."""
    try:
        with open(path, "rb") as f:
            f.seek(int(offset or 0) if _size(path) >= int(offset or 0) else 0)
            return [ln for ln in f.read().decode("utf-8", "replace").splitlines() if ln.strip()]
    except (OSError, ValueError):
        return []


def last_session_end(folder) -> Optional[dict]:
    """How the session that left its mark in `folder` ended, or None when there is no mark (it closed)
    or its process still runs. A dict: when it started, its process id, the lines its crash record
    holds (faulthandler's stacks), what native libraries printed last, and what Windows recorded of a
    crash of that process (windows_crash_event)."""
    import json
    from pathlib import Path

    folder = Path(folder)
    mark = folder / SESSION_MARK_NAME
    try:
        info = json.loads(mark.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        info = {}
    pid = info.get("pid")
    if pid and pid != os.getpid() and _alive(pid):
        return None
    return {"started": info.get("started"), "pid": pid,
            "fault": _read_from(folder / CRASH_LOG_NAME, info.get("record_from")),
            "native": _read_from(folder / NATIVE_LOG_NAME, info.get("native_from"))[-20:],
            "windows": windows_crash_event(pid, info.get("started")) if os.name == "nt" else None}


def parse_windows_crash_events(xml_text: str, pid, program: str) -> Optional[dict]:
    """The Application Error event (Windows' record of a program that crashed) for this process, from
    wevtutil's XML: the faulting module, its exception code and what that code means. The event's
    data come in a fixed order (program, version, time stamp, module, version, time stamp, exception
    code, offset, process id), with or without names, in every language Windows speaks."""
    import re
    for event in re.findall(r"<Event[ >].*?</Event>", xml_text or "", re.S):
        data = [re.sub(r"<[^>]+>", "", d).strip() for d in re.findall(r"<Data(?:\s[^>]*)?>(.*?)</Data>", event, re.S)]
        if len(data) < 9 or data[0].lower() != program.lower():
            continue
        try:
            if pid and int(data[8], 16) != int(pid):
                continue
            code = int(data[6], 16)
        except ValueError:
            continue
        return {"module": data[3], "module_version": data[4], "code": f"0x{code:08x}",
                "meaning": _WINDOWS_EXCEPTIONS.get(code, "")}
    return None


def windows_crash_event(pid, started) -> Optional[dict]:
    """What Windows recorded of the crash of process `pid` since `started` (its Application log)."""
    import subprocess
    import sys
    import time
    from pathlib import Path

    if os.name != "nt" or not started:
        return None
    since_ms = int(max(time.time() - float(started), 0) * 1000) + 60_000
    query = f"*[System[Provider[@Name='Application Error'] and TimeCreated[timediff(@SystemTime) <= {since_ms}]]]"
    try:
        out = subprocess.run(["wevtutil", "qe", "Application", f"/q:{query}", "/f:xml", "/rd:true"],
                             capture_output=True, text=True, errors="replace", timeout=20,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_windows_crash_events(out.stdout, pid, Path(sys.executable).name)


def describe_session_end(end: Optional[dict], folder=None) -> str:
    """The owner's notice for a session that ended without closing: when it started, what stopped it
    as far as anything recorded, and where the record is. Empty when the session closed."""
    import datetime
    from pathlib import Path

    if not end:
        return ""
    when = ""
    if end.get("started"):
        when = datetime.datetime.fromtimestamp(float(end["started"])).strftime(", started %H:%M on %d %b,")
    lines = [f"ELI's last session{when} ended without closing."]
    win = end.get("windows") or {}
    fault = [ln for ln in end.get("fault") or [] if not ln.startswith("=== ELI session")]
    stops = [ln for ln in end.get("native") or [] if any(k in ln for k in ("error", "Error", "ERROR", "assert",
                                                                             "ASSERT", "abort", "fatal"))]
    if win:
        lines.append(f"Windows recorded a crash in {win['module']} (exception {win['code']}"
                     + (f": {win['meaning']}" if win.get("meaning") else "") + ").")
    if fault:
        lines.append(f"What it recorded as it went: {fault[0]}")
        frames = [ln.strip() for ln in fault if ln.strip().startswith("File ")]
        if frames:
            lines.append(f"It was running: {frames[0]}")
    if stops:
        lines.append(f"The last thing a library said: {stops[-1].strip()}")
    if not (win or fault or stops):
        lines.append("Nothing recorded a crash, so something outside ELI ended it: the task manager, a "
                     "log-out or shutdown, an antivirus, or the power.")
    where = Path(folder) / CRASH_LOG_NAME if folder else None
    if where is None and _crash.get("folder"):
        where = _crash["folder"] / CRASH_LOG_NAME
    if where is not None:
        lines.append(f"The record is in {where}")
    return "\n".join(lines)
