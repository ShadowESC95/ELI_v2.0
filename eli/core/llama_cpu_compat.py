"""Whether the inference engine starts on this computer, and in plain words why not when it does not.

Every engine ELI ships carries a CPU backend per processor level (packaging/llama_source.py). One from elsewhere, or
compiled for another processor, can end the program at its first call, so a new one is started in a process of its own
once and what happened is kept.
"""
from __future__ import annotations

import hashlib
import os
import platform
import re
import subprocess
import sys
from pathlib import Path
from typing import Optional, Sequence, Tuple

from eli.utils.jsonio import read_json_dict, write_json
from eli.utils.log import get_logger

log = get_logger(__name__)


def _linux_cpu_flags() -> frozenset[str]:
    try:
        txt = Path("/proc/cpuinfo").read_text(errors="replace")
    except OSError:
        return frozenset()
    flags: set[str] = set()
    for line in txt.splitlines():
        if line.lower().startswith("flags"):
            _, _, rest = line.partition(":")
            flags.update(rest.lower().split())
    return frozenset(flags)


def runtime_smoke_test(*, timeout_s: float = 30.0) -> Tuple[bool, str]:
    """Return (ok, detail). Exercises the import (where ELI's bindings register the backends, and
    ggml picks the CPU backend of a build that carries several) and llama_backend_init()."""
    probe = (
        "from llama_cpp import llama_cpp as _lc\n"
        "_lc.llama_backend_init()\n"
        "print('llama-runtime-smoke-ok')\n"
    )
    try:
        out = subprocess.run(
            [sys.executable, "-c", probe],
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        return False, "timeout"
    except Exception as exc:
        return False, str(exc)
    if out.returncode == 0 and "llama-runtime-smoke-ok" in (out.stdout or ""):
        return True, "ok"
    detail = (out.stderr or out.stdout or "").strip()
    if out.returncode in _ILLEGAL_INSTRUCTION_EXITS:
        return False, "illegal instruction (prebuilt wheel CPU backend incompatible)"
    return False, detail[-500:] if detail else f"exit {out.returncode}"


_ILLEGAL_INSTRUCTION = "illegal instruction"
_ILLEGAL_INSTRUCTION_EXITS = (132, -4, 0xC000001D, 0xC000001D - (1 << 32))

_BLOCKED = re.compile(r"WinError (?:45[5-8]\d|1260|225)\b|application control policy|blocked by group policy|"
                      r"contains a virus", re.I)
_MISSING = re.compile(r"WinError 126\b|specified module could not be found|cannot open shared object file|"
                      r"library not loaded|image not found", re.I)
_OTHER_MACHINE = re.compile(r"WinError 193\b|not a valid win32 application|wrong elf class|"
                            r"incompatible architecture|have 'x86_64', need 'arm64|have 'arm64', need 'x86_64", re.I)

_SAC_STATES = {0: "off", 1: "on", 2: "evaluation"}


def smart_app_control() -> str:
    """'on', 'evaluation' or 'off' as Windows records Smart App Control; '' off Windows or when unreadable.
    When it is on, Windows runs only files it already trusts or that are code-signed."""
    if sys.platform != "win32":
        return ""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\CI\Policy") as key:
            value, _ = winreg.QueryValueEx(key, "VerifiedAndReputablePolicyState")
        return _SAC_STATES.get(int(value), "")
    except Exception:
        log.debug("llama_cpu_compat: Smart App Control's state is not readable", exc_info=True)
        return ""


SAC_WHERE = ("Smart App Control is in Windows Security > App & browser control > Smart App Control (read Windows' "
             "note there before switching it off: on some versions it can only be switched on again by resetting "
             "Windows)")


def gpu_pack_blocked() -> str:
    """Why ELI's GPU pack cannot be used on this PC, "" when nothing stops it. With Smart App Control on, Windows runs
    only files it trusts or that are code-signed, and the pack's are not: the pack was not offered, nothing said so,
    and a small model took tens of seconds a reply on the processor of a PC with a graphics card."""
    if smart_app_control() != "on":
        return ""
    return ("Smart App Control is on on this PC: Windows runs a program only when it already trusts it or it is "
            "code-signed, and ELI's GPU pack is not code-signed, so ELI runs its models on the processor, much slower "
            f"than on the graphics card. {SAC_WHERE}; once it is off, restart ELI and it offers the pack.")


def quiet_loader_errors() -> None:
    """Windows shows its own "Bad Image" box for every library it refuses to load, one per attempt, over
    ELI's own notice of the same thing. Loading failures are reported to the caller instead, in this process
    and the ones it starts (they inherit the mode); a crash is still reported by Windows."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.SetErrorMode(k32.GetErrorMode() | 0x0001 | 0x8000)
    except Exception:
        log.debug("llama_cpu_compat: the loader's error mode could not be set", exc_info=True)


def runtime_failure(detail: str) -> str:
    """Why the engine's library did not start: 'cpu', 'blocked', 'missing', 'machine' or 'other'."""
    said = str(detail or "")
    if _ILLEGAL_INSTRUCTION in said.lower():
        return "cpu"
    for kind, pattern in (("blocked", _BLOCKED), ("missing", _MISSING), ("machine", _OTHER_MACHINE)):
        if pattern.search(said):
            return kind
    return "other"


def runtime_failure_notice(detail: str) -> Tuple[str, str]:
    """(title, text) telling the user why the engine's library did not start and what each remedy is. The
    text quotes what was reported; ELI opens either way, without a model."""
    kind = runtime_failure(detail)
    said = str(detail or "").strip()
    after = "ELI will open, but it cannot load a model until "
    if kind == "blocked":
        who = ("Smart App Control is on on this PC: it lets a program run only when Windows already trusts it or "
               "it is code-signed, and ELI's files are not code-signed. "
               if smart_app_control() == "on" else
               "Smart App Control, or an Application Control policy set by whoever manages this PC, lets only "
               "files Windows already trusts run, and it does not trust this one yet. ")
        return ("Windows blocked ELI's inference engine",
                f"Windows did not let ELI load its inference library:\n\n{said}\n\n"
                f"{who}{after}Windows allows it.\n\n"
                f"On your own PC, {SAC_WHERE}. On a PC your organisation manages, ask its "
                "administrator to allow ELI. Or run ELI in server mode against another machine on your network.")
    if kind == "missing":
        return ("A library ELI's inference engine needs is missing",
                f"ELI's inference library could not find a library it needs:\n\n{said}\n\n"
                f"{after}it is there. Reinstalling ELI puts back the libraries it ships with.")
    if kind == "machine":
        return ("This copy of ELI was built for a different kind of computer",
                f"ELI's inference library is not for this processor or system:\n\n{said}\n\n"
                f"{after}the download for this computer is installed (x64 or ARM64).")
    if kind == "cpu":
        return ("This processor is not supported by the bundled runtime",
                f"ELI's inference engine could not start on this CPU:\n\n{said}\n\n"
                "The bundled build needs instructions this processor does not have. "
                f"{after}a compatible runtime is installed.\n\n"
                "Install from source on this machine (install.sh / install.ps1 build a runtime tuned to this "
                "CPU), or run ELI in server mode against another machine on your network.")
    return ("ELI's inference engine could not start",
            f"ELI's inference library did not start:\n\n{said}\n\n"
            f"{after}this is resolved. The same error is in ELI's log.")


def runtime_identity(package_dir=None) -> str:
    """Which llama.cpp build this is (the llama_cpp package at `package_dir`, or the one an import
    would find), told by its folder and its native libraries' names and sizes, without importing it:
    the import starts the engine (ELI's bindings register its backends then). Its version alone does
    not tell, the packaged apps' engine was built again for every level of processor under the same
    one. '' when there is none."""
    import importlib.util
    try:
        if package_dir is None:
            package_dir = Path(importlib.util.find_spec("llama_cpp").origin).parent
        libs = sorted((p.name, p.stat().st_size) for p in (Path(package_dir) / "lib").iterdir() if p.is_file())
    except Exception:
        log.debug("llama_cpu_compat: no llama.cpp build to identify", exc_info=True)
        return ""
    return f"{Path(package_dir)}|{libs}"


def _runtime_key() -> str:
    """Identity of this llama.cpp build on this CPU; a different build or CPU re-tests."""
    build = runtime_identity() or "unimportable"
    cpu = ",".join(sorted(_linux_cpu_flags())) or platform.processor() or platform.machine()
    return hashlib.sha1(f"{build}|{platform.machine()}|{cpu}".encode()).hexdigest()


def preflight_runtime() -> Optional[str]:
    """None when the engine starts on this computer, else a plain-language reason. Asked once per engine build and
    processor. Only a definite answer blocks (an instruction this processor lacks, a file refused or missing); a
    timeout or an unclear failure never does. ELI_CPU_PREFLIGHT=0 switches it off."""
    if (os.environ.get("ELI_CPU_PREFLIGHT", "1") or "1").strip().lower() in ("0", "false", "no", "off"):
        return None
    from eli.core.paths import get_paths
    kept, key = Path(get_paths().artifacts_dir) / "llama_runtime_smoke.json", _runtime_key()
    saved = read_json_dict(kept)
    if saved.get("key") == key:
        return saved.get("message") or None
    ok, detail = runtime_smoke_test()
    kind = "" if ok else runtime_failure(detail)
    if kind in ("blocked", "missing", "machine"):
        title, text = runtime_failure_notice(detail)
        return f"{title}. {text}"
    if kind == "other":
        log.debug("llama runtime smoke test inconclusive (%s); not blocking", detail)
        return None
    message = ("This processor is missing an instruction ELI's inference engine was built for (it ended with 'illegal "
               "instruction'), so a model cannot be loaded with it. Build it for this processor: "
               "python scripts/eli_env.py llama <ELI folder> --build") if kind == "cpu" else None
    write_json(kept, {"key": key, "message": message})
    return message


def _cli(argv: Optional[Sequence[str]] = None) -> int:
    args = list(argv or sys.argv[1:])
    cmd = args[0] if args else "help"
    if cmd == "preflight":
        why = preflight_runtime()
        print(why or "ok")
        return 1 if why else 0
    if cmd == "smoke":
        ok, why = runtime_smoke_test()
        if ok:
            print("ok")
            return 0
        print(why, file=sys.stderr)
        return 1
    print("usage: python -m eli.core.llama_cpu_compat {smoke|preflight}")
    return 2


if __name__ == "__main__":
    raise SystemExit(_cli())
