"""CPU compatibility for llama-cpp-python — parity with GPU probe/fallback policy.

Prebuilt CUDA (and many CPU) wheels ship ``libggml-cpu.so`` compiled for recent
x86_64 features (notably AVX-VNNI). ``import llama_cpp`` succeeds; the process
SIGILLs inside ``ggml_cpu_init()`` on older chips (e.g. Intel 8th-gen Core).

ELI must *measure* runtime init — the same way GPU offload is verified — and
fall back to a source build tuned for the host CPU when a wheel is incompatible.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
import sys
from pathlib import Path
from typing import Iterable, Optional, Sequence, Tuple

from eli.utils.log import get_logger

log = get_logger(__name__)

# Kernels in current abetlen linux x86_64 wheels (0.3.30+) assume AVX-VNNI on
# the CPU backend even when GPU offload is enabled.
_PREBUILT_WHEEL_CPU_FLAGS: Sequence[str] = ("avx_vnni", "avx512vnni", "avx512_vnni")

# The instruction sets ggml compiles in by default once native tuning is off, as (GGML option, the flag
# /proc/cpuinfo names it by). In llama.cpp's ggml/CMakeLists.txt, GGML_NATIVE=OFF in a build that is not
# cross-compiled turns INS_ENB on, and with it each of these options: the CPU backend is then compiled
# with -msse4.2 -mavx -mavx2 -mbmi2 -mfma -mf16c whatever -march says, and dies with an illegal
# instruction on a CPU without one. install.sh:_GGML_X86_DEFAULT_ISA is the same list.
GGML_X86_DEFAULT_ISA: Sequence[Tuple[str, str]] = (
    ("SSE42", "sse4_2"), ("AVX", "avx"), ("AVX2", "avx2"), ("BMI2", "bmi2"), ("FMA", "fma"), ("F16C", "f16c"))

# What x86-64-v2, the level assumed when the CPU's flags cannot be read, promises.
_X86_64_V2_FLAGS = frozenset({"cx16", "lahf_lm", "popcnt", "pni", "ssse3", "sse4_1", "sse4_2"})


def _linux_cpu_flags(*, every_core: bool = False) -> frozenset[str]:
    """The flags /proc/cpuinfo lists: on any processor, or with every_core on all of them."""
    try:
        txt = Path("/proc/cpuinfo").read_text(errors="replace")
    except OSError:
        return frozenset()
    per_core: list[frozenset[str]] = []
    for line in txt.splitlines():
        if line.lower().startswith("flags"):
            _, _, rest = line.partition(":")
            per_core.append(frozenset(rest.lower().split()))
    if not per_core:
        return frozenset()
    return frozenset.intersection(*per_core) if every_core else frozenset().union(*per_core)


def _windows_cpu_has_any(substrings: Iterable[str]) -> Optional[bool]:
    """Best-effort WMI probe; None when inconclusive."""
    if not sys.platform.startswith("win"):
        return None
    try:
        out = subprocess.check_output(
            ["wmic", "cpu", "get", "Caption,Manufacturer,Name", "/format:list"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=15,
        )
    except Exception:
        log.debug("llama_cpu_compat: wmic probe failed", exc_info=True)
        return None
    blob = out.lower()
    # No reliable VNNI bit via WMI — treat as unknown so smoke test decides.
    if any(s in blob for s in substrings):
        return True
    return None


def cpu_supports_prebuilt_llama_wheel() -> bool:
    """True when this host can safely run upstream prebuilt x86_64 llama-cpp wheels."""
    machine = (platform.machine() or "").lower()
    if machine not in ("x86_64", "amd64"):
        # ARM / other arches use different wheels or source builds.
        return False
    flags = _linux_cpu_flags()
    if flags:
        return any(f in flags for f in _PREBUILT_WHEEL_CPU_FLAGS)
    win = _windows_cpu_has_any(_PREBUILT_WHEEL_CPU_FLAGS)
    if win is not None:
        return win
    # Unknown host — try wheel, but caller must still smoke-test.
    return True


def safe_source_cmake_flags() -> str:
    """Portable CPU baseline for source builds (never -march=native).

    Architecture-aware: ``-march=x86-64*`` is an x86 spelling, and emitting it on
    aarch64 hands the compiler a flag it rejects, failing the build outright. Apple
    clang rejects ``-march=`` for arm64 entirely, so Darwin gets no ISA flag. Must
    stay in step with ``install.sh:_llama_safe_cpu_cmake_flags``.
    """
    machine = (platform.machine() or "").lower()

    if sys.platform == "darwin":
        return "-DGGML_NATIVE=OFF"

    off = ""
    if machine in ("x86_64", "amd64"):
        flags = _linux_cpu_flags(every_core=True)
        if flags:
            if "avx2" in flags:
                march = "x86-64-v3"
            elif "sse4_2" in flags:
                march = "x86-64-v2"
            else:
                march = "x86-64"
        else:
            # Conservative default when /proc/cpuinfo is unavailable.
            march, flags = "x86-64-v2", _X86_64_V2_FLAGS
        # then each instruction set ggml would still compile in that this CPU lacks, switched off
        off = "".join(f" -DGGML_{option}=OFF" for option, flag in GGML_X86_DEFAULT_ISA if flag not in flags)
    elif machine in ("aarch64", "arm64"):
        march = "armv8-a"
    elif machine in ("armv7l", "armv7", "armhf"):
        march = "armv7-a"
    else:
        # Unknown or niche (ppc64le, riscv64, s390x): portable build, no ISA flag.
        return "-DGGML_NATIVE=OFF"

    return (
        f"-DGGML_NATIVE=OFF -DCMAKE_C_FLAGS=-march={march} "
        f"-DCMAKE_CXX_FLAGS=-march={march}{off}"
    )


def runtime_smoke_test(*, timeout_s: float = 30.0) -> Tuple[bool, str]:
    """Return (ok, detail). Exercises llama_backend_init(), not merely import."""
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
# A process killed by an instruction its processor lacks: SIGILL on Linux and macOS (132 from a shell,
# -4 from Python), STATUS_ILLEGAL_INSTRUCTION on Windows (0xC000001D, unsigned or signed).
_ILLEGAL_INSTRUCTION_EXITS = (132, -4, 0xC000001D, 0xC000001D - (1 << 32))

# Why the engine's native library would not start, by what loading it reported. Each is a different
# remedy, and only the first is the processor's: a file Windows refused (Smart App Control or an
# Application Control policy: the 455x/458x "system integrity" errors; a group policy, 1260; Defender,
# 225), a library missing beside it or on the system, a build for another kind of machine.
_BLOCKED = re.compile(r"WinError (?:45[5-8]\d|1260|225)\b|application control policy|blocked by group policy|"
                      r"contains a virus", re.I)
_MISSING = re.compile(r"WinError 126\b|specified module could not be found|cannot open shared object file|"
                      r"library not loaded|image not found", re.I)
_OTHER_MACHINE = re.compile(r"WinError 193\b|not a valid win32 application|wrong elf class|"
                            r"incompatible architecture|have 'x86_64', need 'arm64|have 'arm64', need 'x86_64", re.I)

# Smart App Control's state, as Windows records it (0 off, 1 on, 2 evaluating).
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


def quiet_loader_errors() -> None:
    """Windows shows its own "Bad Image" box for every library it refuses to load, one per attempt, over
    ELI's own notice of the same thing. Loading failures are reported to the caller instead, in this process
    and the ones it starts (they inherit the mode); a crash is still reported by Windows."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.SetErrorMode(k32.GetErrorMode() | 0x0001 | 0x8000)  # SEM_FAILCRITICALERRORS | SEM_NOOPENFILEERRORBOX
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
               "it is code-signed, and this build's files are not code-signed. "
               if smart_app_control() == "on" else
               "Smart App Control, or an Application Control policy set by whoever manages this PC, lets only "
               "files Windows already trusts run, and it does not trust this one yet. ")
        return ("Windows blocked ELI's inference engine",
                f"Windows did not let ELI load its inference library:\n\n{said}\n\n"
                f"{who}{after}Windows allows it.\n\n"
                "On your own PC, Smart App Control is in Windows Security > App & browser control > Smart App "
                "Control (read Windows' note there before switching it off: on some versions it can only be "
                "switched on again by resetting Windows). On a PC your organisation manages, ask its "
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
_memo: dict = {}


_memo: dict = {}


def _runtime_key() -> str:
    """Identity of this llama.cpp build on this CPU; a different build or CPU re-tests."""
    try:
        import llama_cpp
        build = f"{getattr(llama_cpp, '__version__', '?')}|{getattr(llama_cpp, '__file__', '')}"
    except Exception:
        build = "unimportable"
    cpu = ",".join(sorted(_linux_cpu_flags())) or platform.processor() or platform.machine()
    return hashlib.sha1(f"{build}|{platform.machine()}|{cpu}".encode()).hexdigest()


def _cache_file() -> Optional[Path]:
    try:
        from eli.core.paths import get_paths
        return Path(get_paths().artifacts_dir) / "llama_runtime_smoke.json"
    except Exception:
        return None


def preflight_runtime() -> Optional[str]:
    """None when the native runtime starts on this CPU, else a plain-language reason.

    Runs the smoke test in a subprocess once per (llama.cpp build, CPU) and caches the
    verdict, so a CPU missing an instruction the prebuilt wheel needs is reported
    instead of killing the app with SIGILL on the first model load. Only a definitive
    illegal-instruction result blocks; a timeout or unclear failure never does.
    Disable with ELI_CPU_PREFLIGHT=0.
    """
    if (os.environ.get("ELI_CPU_PREFLIGHT", "1") or "1").strip().lower() in ("0", "false", "no", "off"):
        return None
    key = _runtime_key()
    if key in _memo:
        return _memo[key]
    cache = _cache_file()
    try:
        if cache and cache.exists():
            saved = json.loads(cache.read_text(encoding="utf-8"))
            if saved.get("key") == key:
                _memo[key] = saved.get("message") or None
                return _memo[key]
    except Exception:
        log.debug("llama runtime smoke cache unreadable", exc_info=True)

    ok, detail = runtime_smoke_test()
    kind = "" if ok else runtime_failure(detail)
    if kind in ("blocked", "missing", "machine"):
        # Said, not kept: allowing the file or putting the library back ends it with nothing else changed.
        title, text = runtime_failure_notice(detail)
        return f"{title}. {text}"
    if ok:
        message = None
    elif kind == "cpu":
        message = (
            "This CPU is missing an instruction the bundled llama.cpp runtime needs "
            "(it crashed with 'illegal instruction'), so a model cannot be loaded with "
            "this build. Install a llama-cpp-python build compiled for this CPU "
            "(flags: python -m eli.core.llama_cpu_compat cmake-flags)."
        )
    else:
        log.debug("llama runtime smoke test inconclusive (%s); not blocking", detail)
        return None
    _memo[key] = message
    try:
        if cache:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({"key": key, "message": message}), encoding="utf-8")
    except Exception:
        log.debug("llama runtime smoke cache write failed", exc_info=True)
    return message


def _cli(argv: Optional[Sequence[str]] = None) -> int:
    args = list(argv or sys.argv[1:])
    cmd = args[0] if args else "help"
    if cmd == "trusted":
        print("yes" if cpu_supports_prebuilt_llama_wheel() else "no")
        return 0
    if cmd == "cmake-flags":
        print(safe_source_cmake_flags())
        return 0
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
    print("usage: python -m eli.core.llama_cpu_compat {trusted|cmake-flags|smoke|preflight}")
    return 2


if __name__ == "__main__":
    raise SystemExit(_cli())
