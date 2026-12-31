#!/usr/bin/env python3
"""ELI's Python environment: which interpreter to build it with, whether it still works,
and how to mend it.

Standard library only, and written for any Python 3.8+, because it has to run exactly when
the environment it looks after cannot: it is started by whatever Python the launcher or the
installer can find.

    eli_env.py pick                 print the interpreter a new install should use
    eli_env.py versions             print the Python versions ELI declares, oldest first
    eli_env.py hardware             print what this computer has, as ELI itself reads it
    eli_env.py torch ROOT [BUILD]   install PyTorch into ROOT/.venv, whose Python runs this: the newest
                                    build that runs on the card here, or BUILD (cu126, cpu)
    eli_env.py status [ROOT]        exit 0 when ROOT/.venv is usable, 3 when it is not
    eli_env.py repair [ROOT]        mend ROOT/.venv if that can be done in place, else say how
    eli_env.py create [ROOT]        make ROOT/.venv on the Python running this, or say what is missing
    eli_env.py install-each ROOT FILE [pip options]
                                    install FILE's requirements one at a time; name the ones that fail
    eli_env.py llama ROOT [--cpu-only] [--build] [pip options]
                                    install ELI's own llama-cpp-python into ROOT/.venv and start it: the
                                    build ELI publishes for this system, else the pinned, checked source
                                    of packaging/llama_source.py compiled here. --build or $CMAKE_ARGS
                                    compile at once; exit 9 when there is no engine at the end
    eli_env.py extras ROOT [--without NAME ...]
                                    print the extras of ELI's [full], comma-separated, less NAME
    eli_env.py verify [ROOT] [--strict]
                                    exit 0 when ELI and everything it cannot run without are installed;
                                    with --strict, exit 8 when packages there were built for one another
                                    at other versions

Why this exists: a virtual environment is tied to the interpreter it was made with. When an
operating-system upgrade replaces that interpreter (Ubuntu 24.04 -> 26.04 swaps 3.12 for
3.14), the environment's own `python` still starts, as the new version, and cannot see one
package: every launch died with "No module named ...". The same happens on Windows and
macOS when the Python an environment was built from is removed or upgraded.

Making and filling one is here too. Debian and Ubuntu ship Python without venv; pip installs
a requirement file all or nothing; and the installer's old check passed on an empty
environment because it imported ELI from the source folder.
"""
from __future__ import annotations

import glob
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Iterable, List, Optional, Tuple

WINDOWS = os.name == "nt"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _pyproject(root: str) -> str:
    try:
        with open(os.path.join(root, "pyproject.toml"), encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def declared_minimum(root: str = ROOT) -> Optional[Tuple[int, int]]:
    """The oldest Python ELI runs on, as pyproject.toml declares it."""
    m = re.search(r'requires-python\s*=\s*["\']\s*>=\s*(\d+)\.(\d+)', _pyproject(root))
    return (int(m.group(1)), int(m.group(2))) if m else None


MINIMUM = declared_minimum() or (3, 10)


def declared_versions(root: str = ROOT) -> List[Tuple[int, int]]:
    """The Python versions pyproject.toml's classifiers say ELI runs on, oldest first."""
    found = re.findall(r'"Programming Language :: Python :: (\d+)\.(\d+)"', _pyproject(root))
    return sorted({(int(a), int(b)) for a, b in found})


def _version_of(python: str) -> Optional[Tuple[int, int]]:
    """(major, minor) of an interpreter, by asking it. None when it does not run."""
    try:
        out = subprocess.run([python, "-c", "import sys; print(sys.version_info[0], sys.version_info[1])"],
                             capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    parts = (out.stdout or "").split()
    if out.returncode != 0 or len(parts) != 2 or not all(p.isdigit() for p in parts):
        return None
    return int(parts[0]), int(parts[1])


def _is_final(python: str) -> bool:
    """Whether an interpreter is a finished release, by asking it. An alpha, beta or release
    candidate of the next Python has few ready-made packages and can still change under them."""
    try:
        out = subprocess.run([python, "-c", "import sys; print(sys.version_info[3])"],
                             capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return out.returncode == 0 and (out.stdout or "").strip() == "final"


def _real_executable(python: str) -> Optional[str]:
    """Where an interpreter really lives. "python3.12" on PATH is often a shortcut (a link, or
    a version manager's shim script); an environment has to point at the interpreter itself."""
    try:
        out = subprocess.run(
            [python, "-c", "import os, sys; print(os.path.realpath(getattr(sys, '_base_executable', None) or sys.executable))"],
            capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    path = (out.stdout or "").strip()
    return path if out.returncode == 0 and path and os.path.isfile(path) else None


def _places(dotted: str, tag: str) -> List[str]:
    """Where an interpreter of version `dotted` ("3.12", or "3.*" for any) is installed outside PATH."""
    home = os.path.expanduser("~")
    places = [
        # uv and pyenv keep whole interpreters under the home directory
        os.path.join(home, ".local", "share", "uv", "python", "cpython-%s*" % dotted, "bin", "python%s" % dotted),
        os.path.join(home, ".pyenv", "versions", "%s.*" % dotted, "bin", "python%s" % dotted),
        # Homebrew (Apple silicon, Intel) and python.org on macOS
        "/opt/homebrew/opt/python@%s/bin/python%s" % (dotted, dotted),
        "/usr/local/opt/python@%s/bin/python%s" % (dotted, dotted),
        "/Library/Frameworks/Python.framework/Versions/%s/bin/python%s" % (dotted, dotted),
        "/usr/local/bin/python%s" % dotted,
    ]
    if WINDOWS:
        local = os.environ.get("LOCALAPPDATA", os.path.join(home, "AppData", "Local"))
        places += [
            os.path.join(local, "Programs", "Python", "Python%s" % tag, "python.exe"),
            os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Python%s" % tag, "python.exe"),
            os.path.join(home, "AppData", "Roaming", "uv", "python", "cpython-%s*" % dotted, "python.exe"),
            os.path.join(home, ".pyenv", "pyenv-win", "versions", "%s.*" % dotted, "python.exe"),
        ]
    return places


_INTERPRETER = re.compile(r"^python(?:3(?:\.\d+)?)?(?:\.exe)?$", re.I)


def _candidates(minor: Optional[Tuple[int, int]] = None) -> List[str]:
    """Interpreters installed on this machine, any 3.x unless `minor` narrows it. Versions are
    asked of each interpreter (_version_of), not read from its name."""
    dotted, tag = ("%d.%d" % minor, "%d%d" % minor) if minor else ("3.*", "3*")
    found: List[str] = []
    for name in (["python%s" % dotted] if minor else ["python3", "python"]):
        hit = shutil.which(name)
        if hit:
            found.append(hit)
    if not minor:
        for folder in os.environ.get("PATH", "").split(os.pathsep):
            if folder:
                found += sorted(glob.glob(os.path.join(folder, "python3.*")), reverse=True)
    for pattern in _places(dotted, tag):
        found += sorted(glob.glob(pattern), reverse=True)
    if WINDOWS and shutil.which("py"):
        # the launcher knows every registered install
        try:
            if minor:
                out = subprocess.run(["py", "-%d.%d" % minor, "-c", "import sys; print(sys.executable)"],
                                     capture_output=True, text=True, timeout=30)
                found += [out.stdout.strip()] if out.returncode == 0 and out.stdout.strip() else []
            else:
                out = subprocess.run(["py", "-0p"], capture_output=True, text=True, timeout=30)
                found += [line.split()[-1] for line in out.stdout.splitlines() if line.strip().lower().endswith(".exe")]
        except (OSError, subprocess.SubprocessError):
            pass
    seen, unique = set(), []
    for path in found:
        key = os.path.normcase(os.path.realpath(path))
        if key not in seen and os.path.isfile(path) and _INTERPRETER.match(os.path.basename(path)):
            seen.add(key)
            unique.append(path)
    return unique


def prefer(versions: Iterable[Tuple[int, int]],
           gaps: Optional[Dict[Tuple[int, int], List[str]]] = None,
           unfinished: Iterable[Tuple[int, int]] = ()) -> Optional[Tuple[int, int]]:
    """Of the versions on offer, the one with the fewest `gaps` (wheel_gaps), newest first on a tie.
    A version only installed as an `unfinished` release (alpha, beta, candidate) is taken when
    there is no finished one. None when none will do."""
    on_offer = {v for v in versions if v and v >= MINIMUM}
    if not on_offer:
        return None
    not_yet = set(unfinished)
    return min(on_offer, key=lambda v: (v in not_yet, len((gaps or {}).get(v, [])), -v[0], -v[1]))


# ── which Pythons the locked packages come ready-made for ─────────────────────

_PYPI_RELEASE = "https://pypi.org/pypi/{name}/{version}/json"


def _lock_pins(root: str) -> List[Tuple[str, str, str]]:
    """(name, version, marker) of every package requirements.lock.txt pins."""
    try:
        lines = requirement_lines(os.path.join(root, "requirements.lock.txt"))
    except OSError:
        return []
    pins: List[Tuple[str, str, str]] = []
    for line in lines:
        req, _sep, marker = line.partition(";")
        m = re.match(r"\s*([A-Za-z0-9_.-]+)==([^\s#]+)", req)
        if m:
            pins.append((m.group(1), m.group(2), marker.strip()))
    return pins


_COMPARE = {"==": lambda a, b: a == b, "!=": lambda a, b: a != b, ">=": lambda a, b: a >= b,
            "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, "<": lambda a, b: a < b}


def _marker_holds(marker: str, version: Tuple[int, int]) -> bool:
    """A requirement's marker holds here with Python `version`. pip's reader when there is one,
    otherwise just sys_platform and python_version."""
    if not marker:
        return True
    env = {"python_version": "%d.%d" % version, "python_full_version": "%d.%d.0" % version}
    try:
        from pip._vendor.packaging.markers import Marker
        return bool(Marker(marker).evaluate(env))
    except ImportError:
        pass
    except Exception:
        return True
    for key, op, value in re.findall(r'(sys_platform|python_version)\s*(==|!=|>=|<=|>|<)\s*["\']([^"\']+)["\']', marker):
        here, there = (sys.platform, value) if key == "sys_platform" else \
            (version, tuple(int(x) for x in value.split(".")[:2] if x.isdigit()))
        if not _COMPARE[op](here, there):
            return False
    return True


def _platform_fits(platform_tags: str) -> bool:
    """A wheel's platform tag ("manylinux_2_17_x86_64", "win_amd64", "any") runs on this machine."""
    machine = platform.machine().lower()
    for tag in platform_tags.split("."):
        if tag == "any":
            return True
        if sys.platform.startswith("linux"):
            arch = {"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine)
            if tag.startswith(("manylinux", "linux")) and tag.endswith("_" + arch):
                return True
        elif sys.platform == "darwin":
            arch = "arm64" if machine == "arm64" else "x86_64"
            if tag.startswith("macosx") and tag.endswith(("_" + arch, "_universal2")):
                return True
        elif WINDOWS and tag == {"amd64": "win_amd64", "x86_64": "win_amd64", "arm64": "win_arm64"}.get(machine, "win32"):
            return True
    return False


def _python_fits(python_tags: str, abi: str, version: Tuple[int, int]) -> bool:
    """A wheel's python and ABI tags ("cp312-cp312", "cp38-abi3", "py3-none") install on `version`."""
    for tag in python_tags.split("."):
        m = re.fullmatch(r"(cp|py)(\d)(\d*)", tag)
        if not m or int(m.group(2)) != version[0]:
            continue
        minor = int(m.group(3)) if m.group(3) else None
        if m.group(1) == "py" and abi == "none" and minor in (None, version[1]):
            return True
        if m.group(1) == "cp" and minor is not None and not abi.endswith("t"):
            if (abi == "abi3" and minor <= version[1]) or minor == version[1]:
                return True
    return False


def _normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _wheel_tags(filename: str) -> Optional[List[str]]:
    """[python, abi, platform] tags of a wheel's file name, None for anything else."""
    parts = os.path.basename(filename)[:-4].split("-") if filename.endswith(".whl") else []
    return parts[-3:] if len(parts) >= 5 else None


def _cache_file() -> str:
    base = os.environ.get("XDG_CACHE_HOME") or (os.environ.get("LOCALAPPDATA") if WINDOWS else "") \
        or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "eli", "pypi_wheels.json")


def wheel_gaps(versions: Iterable[Tuple[int, int]], root: str = ROOT) -> Optional[Dict[Tuple[int, int], List[str]]]:
    """Per version, the locked packages with ready-made builds for this machine but none for that
    Python. Asked of PyPI (cached a month) plus a release's own wheelhouse. None when neither answers."""
    versions = list(versions)
    pins = [pin for pin in _lock_pins(root) if any(_marker_holds(pin[2], v) for v in versions)]
    if not pins or not versions:
        return None
    shipped: Dict[Tuple[str, str], List[List[str]]] = {}
    for folder in ("wheelhouse", os.path.join("dist", "wheelhouse")):
        for path in glob.glob(os.path.join(root, folder, "*.whl")):
            tags, parts = _wheel_tags(path), os.path.basename(path).split("-")
            if tags:
                shipped.setdefault((_normal(parts[0]), parts[1]), []).append(tags)
    try:
        with open(_cache_file(), encoding="utf-8") as fh:
            cache = json.load(fh)
    except (OSError, ValueError):
        cache = {}
    fresh = time.time() - 30 * 86400

    def wheels_of(pin: Tuple[str, str, str]) -> Optional[List[List[str]]]:
        key = "%s==%s" % (pin[0].lower(), pin[1])
        hit = cache.get(key)
        if isinstance(hit, dict) and hit.get("at", 0) > fresh:
            return hit.get("wheels")
        try:
            with urllib.request.urlopen(_PYPI_RELEASE.format(name=pin[0], version=pin[1]), timeout=20) as r:
                files = json.load(r).get("urls") or []
        except Exception:
            return None
        found = [t for t in (_wheel_tags(str(f.get("filename", ""))) for f in files) if t]
        cache[key] = {"at": time.time(), "wheels": found}
        return found

    with ThreadPoolExecutor(max_workers=16) as pool:
        answers = dict(zip(pins, pool.map(wheels_of, pins)))
    if sum(1 for w in answers.values() if w is None) * 2 > len(pins):
        if not shipped:
            return None
        answers = {pin: None for pin in pins}
    for pin in pins:
        answers[pin] = (answers[pin] or []) + shipped.get((_normal(pin[0]), pin[1]), [])
    try:
        os.makedirs(os.path.dirname(_cache_file()), exist_ok=True)
        with open(_cache_file(), "w", encoding="utf-8") as fh:
            json.dump(cache, fh)
    except OSError:
        pass
    gaps: Dict[Tuple[int, int], List[str]] = {v: [] for v in versions}
    for (name, _version, marker), wheels in sorted(answers.items()):
        here = [w for w in (wheels or []) if _platform_fits(w[2])]
        if not here:
            continue
        for v in versions:
            if _marker_holds(marker, v) and not any(_python_fits(py, abi, v) for py, abi, _plat in here):
                gaps[v].append(name)
    return gaps


def pick_python(root: str = ROOT) -> Optional[str]:
    """The installed interpreter the most locked packages come ready-made for, newest on a tie."""
    by_version: Dict[Tuple[int, int], str] = {}
    unfinished = set()
    for path in _candidates():
        version = _version_of(path)
        if not version or (version in by_version and version not in unfinished):
            continue
        final = _is_final(path)
        if version not in by_version or final:      # a finished install of a version replaces a preview of it
            by_version[version] = path
            (unfinished.discard if final else unfinished.add)(version)
    usable = sorted(v for v in by_version if v >= MINIMUM)
    gaps = wheel_gaps(usable, root) if len(usable) > 1 else None
    best = prefer(by_version, gaps, unfinished)
    if gaps and best:
        for v in sorted(gaps, reverse=True):
            missing = gaps[v]
            print("[ELI] Python %d.%d: %s" % (v[0], v[1], "every locked package comes ready-made" if not missing else
                  "%d locked packages have no ready-made build for it (%s%s)" % (
                      len(missing), ", ".join(missing[:4]), ", ..." if len(missing) > 4 else "")),
                  file=sys.stderr)
    elif len(usable) > 1:
        print("[ELI] PyPI could not be asked which Python the packages come ready-made for; taking the newest",
              file=sys.stderr)
    return by_version[best] if best else None


# ── which PyTorch build fits this machine ────────────────────────────────────

_TORCH_BUILDS = "https://download.pytorch.org/whl/torch/"
_TORCH_INDEX = "https://download.pytorch.org/whl/%s"


def _gpu_packs():
    """The finished app's own installer of the engine's builds: which there are for a computer, and where."""
    import importlib.util
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    spec = importlib.util.spec_from_file_location(
        "eli_gpu_pack", os.path.join(ROOT, "packaging", "pyinstaller", "eli_gpu_pack.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)                                      # type: ignore[union-attr]
    return module


def _detected():
    """This computer as ELI itself reads it (eli.core.hardware_profile); it needs no package installed."""
    import logging
    logging.disable(logging.WARNING)
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from eli.core.hardware_profile import detect_hardware
    return detect_hardware()


def hardware() -> List[str]:
    """What this computer has, a line each."""
    hw = _detected()
    lines = ["CPU         %d threads      RAM %.0f GB" % (hw.cpu_threads, hw.ram_gb),
             "Disk free   %.0f GB   (a model is ~2-5 GB)" % (shutil.disk_usage(ROOT).free / 1e9)]
    if not hw.has_gpu:
        return lines + ["GPU         none found: models run on the processor (slower)"]
    memory = "shares the computer's memory" if hw.gpu_integrated else "%d MiB" % hw.total_vram_mb
    return lines + ["GPU         %s   (%s)" % (hw.gpu_name, "its driver does not answer; restart after a driver update"
                                              if hw.gpu_detection_uncertain else memory)]


def _driver_cuda() -> Optional[Tuple[int, int]]:
    """The CUDA version the NVIDIA driver supports."""
    try:
        return _gpu_packs()._driver_cuda_version()
    except Exception:
        return None


def torch_indexes(kind: str) -> List[str]:
    """PyTorch indexes with a `kind` build (cuda, rocm, xpu, cpu) for this Python and machine, newest
    first, read from PyTorch's own list. CUDA builds newer than the driver are left out."""
    try:
        with urllib.request.urlopen(_TORCH_BUILDS, timeout=30) as r:
            page = r.read().decode("utf-8", "replace").replace("%2B", "+")
    except Exception:
        return []
    here = (sys.version_info[0], sys.version_info[1])
    driver = _driver_cuda() if kind == "cuda" else None
    ranked: List[Tuple[Tuple[int, ...], str]] = []
    for name in set(re.findall(r"torch-[^\"'#<>/\s]+?\.whl", page)):
        tags = _wheel_tags(name)
        local = name.split("-")[1].partition("+")[2]
        if not tags or not local or not _python_fits(tags[0], tags[1], here) or not _platform_fits(tags[2]):
            continue
        cuda = re.fullmatch(r"cu(\d+)(\d)", local)
        rocm = re.fullmatch(r"rocm([\d.]+)", local)
        if kind == "cuda" and cuda and driver and (int(cuda.group(1)), int(cuda.group(2))) <= driver:
            ranked.append(((int(cuda.group(1)), int(cuda.group(2))), local))
        elif kind == "rocm" and rocm:
            ranked.append((tuple(int(x) for x in rocm.group(1).split(".") if x), local))
        elif kind == local and kind in ("cpu", "xpu"):
            ranked.append(((0,), local))
    seen: List[str] = []
    for _version, local in sorted(set(ranked), reverse=True):
        if _TORCH_INDEX % local not in seen:
            seen.append(_TORCH_INDEX % local)
    return seen


def torch_kind() -> str:
    """Whose build of PyTorch the card here takes."""
    if _driver_cuda():
        return "cuda"
    hw = _detected()
    if hw.gpu_vendor == "amd" and (shutil.which("rocminfo") or shutil.which("rocm-smi") or os.path.exists("/dev/kfd")):
        return "rocm"
    return "xpu" if hw.gpu_vendor == "intel" and not hw.gpu_integrated else "cpu"


_TORCH_RUNS = """
import sys, torch
where = "xpu" if getattr(torch, "xpu", None) and torch.xpu.is_available() else "cuda"
sys.exit(0 if (torch.ones(1, device=where) + 1).item() == 2 else 1)
"""


def install_torch(root: str, build: str = "", options: Iterable[str] = ()) -> Dict[str, object]:
    """PyTorch for the wake word, speech, natural voices and pictures; the language model does not use it. Newer builds
    drop older cards, so where the newest does not run on the card here the oldest on offer is tried."""
    python = venv_python(root)

    def pip(*what: str) -> bool:
        return subprocess.run([python, "-m", "pip", *what, "--quiet", "--disable-pip-version-check"]).returncode == 0

    if sys.platform == "darwin":
        ok = pip("install", *options, "torch", "torchvision", "torchaudio") or pip("install", *options, "torch")
        return {"ok": ok, "say": "PyTorch installed." if ok else "PyTorch could not be installed (said above)."}
    kind = build or torch_kind()
    offered = [_TORCH_INDEX % build] if build else torch_indexes(kind) if kind != "cpu" else []
    for index in [] if kind == "cpu" else list(dict.fromkeys(offered[:1] + offered[-1:])):
        name = index.rsplit("/", 1)[-1]
        print("[ELI] Installing PyTorch's %s build..." % name, flush=True)
        if pip("install", *options, "torch", "--index-url", index, "--only-binary=:all:"):
            if subprocess.run([python, "-c", _TORCH_RUNS], capture_output=True).returncode == 0:
                return {"ok": True, "say": "PyTorch's %s build runs on the card." % name}
            pip("uninstall", "-y", "torch")
        print("[ELI] It does not run on this card.", flush=True)
    ok = pip("install", *options, "torch", "--index-url", _TORCH_INDEX % "cpu") or pip("install", *options, "torch")
    return {"ok": ok, "say": "PyTorch installed; what uses it runs on the processor." if ok else
            "PyTorch could not be installed (said above)."}


def find_python(minor: Tuple[int, int]) -> Optional[str]:
    """An interpreter of exactly this version, wherever it is installed."""
    for path in _candidates(minor):
        if _version_of(path) == minor:
            return path
    return None


# ── an existing environment ──────────────────────────────────────────────────

def venv_dir(root: str) -> str:
    return os.path.join(os.path.abspath(root), ".venv")


def venv_python(root: str) -> str:
    venv = venv_dir(root)
    return os.path.join(venv, "Scripts", "python.exe") if WINDOWS else os.path.join(venv, "bin", "python")


def _config(root: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        with open(os.path.join(venv_dir(root), "pyvenv.cfg"), encoding="utf-8") as fh:
            for line in fh:
                key, sep, value = line.partition("=")
                if sep:
                    out[key.strip().lower()] = value.strip()
    except OSError:
        pass
    return out


def built_for(root: str) -> Optional[Tuple[int, int]]:
    """The Python version the environment's packages were installed for."""
    venv = venv_dir(root)
    dirs = sorted(glob.glob(os.path.join(venv, "lib", "python3.*", "site-packages")))
    if dirs:
        name = os.path.basename(os.path.dirname(dirs[-1]))          # python3.12
        digits = name.replace("python", "").split(".")
        if len(digits) == 2 and all(d.isdigit() for d in digits):
            return int(digits[0]), int(digits[1])
    version = _config(root).get("version") or _config(root).get("version_info") or ""
    digits = version.split(".")
    if len(digits) >= 2 and digits[0].isdigit() and digits[1].isdigit():
        return int(digits[0]), int(digits[1])
    return None


_SEES_ITS_PACKAGES = (
    "import os, sys\n"
    "ok = any('site-packages' in p and os.path.isdir(p) and os.path.realpath(p).startswith(os.path.realpath(sys.prefix))\n"
    "         for p in sys.path)\n"
    "print(sys.version_info[0], sys.version_info[1], int(ok))\n"
)


def status(root: str) -> Dict[str, object]:
    """Whether ROOT/.venv can run ELI, and in plain words why not."""
    python = venv_python(root)
    made_for = built_for(root)
    if not os.path.isdir(venv_dir(root)):
        return {"ok": False, "why": "missing", "say": "ELI has not been installed here yet.", "built_for": None}
    if not os.path.lexists(python):
        return {"ok": False, "why": "no_interpreter", "built_for": made_for,
                "say": "ELI's environment has no Python in it."}
    try:
        out = subprocess.run([python, "-c", _SEES_ITS_PACKAGES], capture_output=True, text=True, timeout=60)
        parts = (out.stdout or "").split()
    except (OSError, subprocess.SubprocessError):
        out, parts = None, []
    if out is None or out.returncode != 0 or len(parts) != 3:
        return {"ok": False, "why": "dead_interpreter", "built_for": made_for,
                "say": "The Python that ELI's environment was built with is no longer on this computer."}
    running = (int(parts[0]), int(parts[1]))
    if parts[2] != "1" or (made_for and running != made_for):
        was = "%d.%d" % made_for if made_for else "another version"
        return {"ok": False, "why": "version_changed", "built_for": made_for, "running": running,
                "say": "This computer's Python changed from %s to %d.%d, and ELI's environment was built for %s."
                       % (was, running[0], running[1], was)}
    return {"ok": True, "why": "", "say": "ELI's environment is fine.", "built_for": made_for, "running": running}


def relink(root: str, python: str) -> bool:
    """Point the environment at `python`, an interpreter of the version it was built for.
    Nothing is downloaded or reinstalled: the packages are already there."""
    venv = venv_dir(root)
    python = _real_executable(python) or ""
    version = _version_of(python) if python else None
    if not version:
        return False
    cfg_path = os.path.join(venv, "pyvenv.cfg")
    try:
        with open(cfg_path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError:
        lines = []
    wrote_home = False
    for i, line in enumerate(lines):
        key = line.partition("=")[0].strip().lower()
        if key == "home":
            lines[i] = "home = %s" % os.path.dirname(python)
            wrote_home = True
        elif key in ("executable", "base-executable"):
            lines[i] = "%s = %s" % (line.partition("=")[0].strip(), python)
    if not wrote_home:
        lines.insert(0, "home = %s" % os.path.dirname(python))
    try:
        with open(cfg_path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        if not WINDOWS:
            # on Windows the environment's python.exe is a small launcher that reads `home`;
            # elsewhere it is a link to the interpreter itself
            bin_dir = os.path.join(venv, "bin")
            os.makedirs(bin_dir, exist_ok=True)
            for name in ("python", "python3", "python%d.%d" % version):
                link = os.path.join(bin_dir, name)
                if os.path.lexists(link):
                    os.remove(link)
                os.symlink(python, link)
    except OSError:
        return False
    return bool(status(root)["ok"])


def repair(root: str) -> Dict[str, object]:
    """Mend ROOT/.venv in place if an interpreter of its own version can be found. When none
    can, say what will rebuild it: that needs the installer and a download, so it is not done
    from here."""
    before = status(root)
    if before["ok"]:
        return dict(before, repaired=False)
    made_for = before.get("built_for")
    if before["why"] != "missing" and made_for:
        python = find_python(made_for)                                # type: ignore[arg-type]
        if python and relink(root, python):
            return dict(status(root), repaired=True,
                        say="ELI's environment was pointed back at Python %d.%d (%s). Nothing was reinstalled."
                            % (made_for[0], made_for[1], python))     # type: ignore[index]
    installer = "install.bat" if WINDOWS else "bash install.sh"
    return dict(before, repaired=False,
                fix="Run  %s  in %s  to rebuild it. Your models, memory and settings are not touched."
                    % (installer, os.path.abspath(root)))


def _can_make_environments(python: str) -> bool:
    """Debian and Ubuntu package venv and ensurepip apart from Python itself."""
    try:
        return subprocess.run([python, "-c", "import venv, ensurepip"],
                              capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _system_package(version: Tuple[int, int]) -> Optional[List[str]]:
    """The command that adds venv, where the system packages it separately."""
    if shutil.which("apt-get"):
        return ["apt-get", "install", "-y", "python%d.%d-venv" % version]
    return None


def _as_root(command: List[str], quiet: bool = False) -> bool:
    """Run a system command as root or through passwordless sudo. Never prompts."""
    if WINDOWS:
        return False
    try:
        if os.geteuid() != 0:
            if not shutil.which("sudo") or subprocess.run(
                    ["sudo", "-n", "true"], capture_output=True, timeout=60).returncode != 0:
                return False
            command = ["sudo", "-n"] + command
        return subprocess.run(command, capture_output=quiet, timeout=1800).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _make(python: str, target: str) -> bool:
    """Create the environment and check pip runs in it."""
    try:
        if subprocess.run([python, "-m", "venv", target], timeout=900).returncode != 0:
            return False
        inside = os.path.join(target, "Scripts", "python.exe") if WINDOWS else os.path.join(target, "bin", "python")
        return subprocess.run([inside, "-m", "pip", "--version"], capture_output=True, timeout=300).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def create(root: str, python: Optional[str] = None) -> Dict[str, object]:
    """Make ROOT/.venv with pip in it. If the system lacks venv, add it when that takes no
    password, otherwise say the command."""
    python = python or sys.executable
    target = venv_dir(root)
    version = _version_of(python) or (sys.version_info[0], sys.version_info[1])
    if version < MINIMUM:
        return {"ok": False, "say": "Python %d.%d is older than ELI runs on (%d.%d or newer)." % (version + MINIMUM),
                "fix": "Install a newer Python from https://www.python.org/downloads/ or your package manager, "
                       "then run the installer again; it finds it by itself."}
    if not _can_make_environments(python):
        command = _system_package(version)
        if command:
            # no package lists yet on a fresh system: refresh once if the first try fails
            if not _as_root(command, quiet=True) and _as_root([command[0], "update"], quiet=True):
                _as_root(command)
        if not _can_make_environments(python):
            return {"ok": False,
                    "say": "Python %d.%d on this system cannot make environments: the part that does "
                           "is packaged separately and is not installed." % version,
                    "fix": ("Run  sudo %s  and then run the installer again." % " ".join(command)) if command
                           else "Install your system's Python venv and pip packages, then run the installer again."}
    existed = os.path.isdir(target)
    if not _make(python, target):
        if not existed:
            shutil.rmtree(target, ignore_errors=True)      # no half-made environment left behind
        return {"ok": False, "say": "The Python environment could not be created at %s." % target,
                "fix": "The lines above are Python's own account of why."}
    return {"ok": True, "say": "Python environment created (Python %d.%d)." % version}


def requirement_lines(path: str) -> List[str]:
    """The requirements in a file, one per entry: no comments, no blank lines, no pip options."""
    out: List[str] = []
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line[0] in "#-":
                continue
            line = line.split(" #", 1)[0].strip()
            if line:
                out.append(line)
    return out


def _installed_version(python: str, requirement: str) -> Optional[str]:
    """The version of a requirement's package that is in the environment, if any is."""
    name = requirement.split(";", 1)[0]
    for mark in "<>=!~[ (":
        name = name.split(mark, 1)[0]
    try:
        got = subprocess.run([python, "-c", "import sys; from importlib import metadata; print(metadata.version(sys.argv[1]))",
                              name.strip()], capture_output=True, text=True, timeout=120)
        return got.stdout.strip() if got.returncode == 0 and got.stdout.strip() else None
    except (OSError, subprocess.SubprocessError):
        return None


def install_each(root: str, path: str, options: Iterable[str] = ()) -> Dict[str, object]:
    """Install each requirement by itself, so one that fails costs only itself. A failed
    requirement is not always a missing package: an older version may already be there."""
    python = venv_python(root)
    installed: List[str] = []
    failed: List[str] = []
    older: Dict[str, str] = {}
    for requirement in requirement_lines(path):
        try:
            ok = subprocess.run([python, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                                 *options, requirement], timeout=3600).returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        if ok:
            installed.append(requirement)
            continue
        have = _installed_version(python, requirement)
        if have:
            older[requirement] = have
        else:
            failed.append(requirement)
    return {"installed": installed, "failed": failed, "older": older}


def full_extras(root: str, without: Iterable[str] = ()) -> List[str]:
    """The extras pyproject.toml's `full` brings (`full = ["<name>[llm,image]"]`), less `without`."""
    found = re.search(r'^full\s*=\s*\[[^\]]*?\[([^\]]*)\]', _pyproject(root), re.M)
    leave = set(without)
    return [e.strip() for e in (found.group(1).split(",") if found else []) if e.strip() and e.strip() not in leave]


LLAMA_SOURCE = os.path.join("packaging", "llama_source.py")


def _last_line(text: Optional[str]) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return lines[-1] if lines else ""


def llama_command(root: str) -> str:
    """The command that installs the engine again, as it is typed on this system."""
    cmake = os.environ.get("CMAKE_ARGS", "").strip()
    command = '"%s" "%s" llama "%s"' % (sys.executable, os.path.join(root, "scripts", "eli_env.py"), root)
    if WINDOWS:
        return ("$env:CMAKE_ARGS = '%s'; " % cmake if cmake else "") + "& " + command
    return ("CMAKE_ARGS='%s' " % cmake if cmake else "") + command


def llama_pin(root: str, python: Optional[str] = None) -> Optional[str]:
    """The llama-cpp-python version ROOT's packaging/llama_source.py builds."""
    try:
        got = subprocess.run([python or sys.executable, os.path.join(root, LLAMA_SOURCE), "--pin"],
                             capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    return got.stdout.strip() if got.returncode == 0 and got.stdout.strip() else None


def _engine_fault(root: str) -> str:
    """Why the engine in ROOT/.venv does not start on this computer, "" when it does."""
    try:
        got = subprocess.run([venv_python(root), "-m", "eli.core.llama_cpu_compat", "smoke"], cwd=ROOT,
                             capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc)
    return "" if got.returncode == 0 else _last_line(got.stderr) or "it ended with exit status %d" % got.returncode


def _nvcc() -> Optional[str]:
    """NVIDIA's compiler; its toolkit leaves it off the PATH."""
    toolkits = [os.environ.get("CUDA_PATH") or "", *sorted(glob.glob("/usr/local/cuda*"), reverse=True)]
    return shutil.which("nvcc") or next(
        (f for d in toolkits if d for f in glob.glob(os.path.join(d, "bin", "nvcc*")) if os.access(f, os.X_OK)), None)


def engine_builds(maker: str, nvcc: Optional[str], hip: bool, vulkan: bool) -> List[Dict[str, str]]:
    """The settings to compile the engine with, the best first: for the card (its `maker`, "" for none) by whichever
    compilers are installed for it, then for the processor alone."""
    found: List[Dict[str, str]] = []
    if maker == "nvidia" and nvcc:
        found.append({"CMAKE_ARGS": "-DGGML_CUDA=on", "CUDACXX": nvcc})
    if maker == "amd" and hip:
        found.append({"CMAKE_ARGS": "-DGGML_HIP=on"})
    if maker not in ("", "apple") and vulkan:
        found.append({"CMAKE_ARGS": "-DGGML_VULKAN=on"})
    found.append({"CMAKE_ARGS": "-DGGML_VULKAN=off"})
    return [dict(settings, CMAKE_ARGS="-DGGML_NATIVE=ON " + settings["CMAKE_ARGS"]) for settings in found]


_CARD_LIBRARY = """
import importlib.util, pathlib, sys
for f in (pathlib.Path(importlib.util.find_spec("llama_cpp").origin).parent / "lib").glob("*ggml-vulkan*"):
    f.rename(f.with_name(f.name.replace(".off", "") + sys.argv[1]))
"""


def _use_card(root: str, wanted: bool) -> None:
    """Keep the engine from the card for one who asked for the processor alone, or give it back."""
    subprocess.run([venv_python(root), "-c", _CARD_LIBRARY, "" if wanted else ".off"], cwd=os.path.abspath(os.sep))


def install_llama(root: str, options: Iterable[str] = ()) -> Dict[str, object]:
    """Install ELI's own llama-cpp-python into ROOT/.venv and start it. The build ELI publishes for this system starts on
    every processor of its kind and runs every maker's cards; an NVIDIA card gets the faster CUDA pack beside it. Where
    there is none, or it does not start here, the same pinned, checked source is compiled for this computer. No other
    llama-cpp-python is installed in its place."""
    root, options = os.path.abspath(root), list(options)
    python, again = venv_python(root), llama_command(root)
    source = os.path.join(root, LLAMA_SOURCE)
    cmake = os.environ.get("CMAKE_ARGS", "").strip()
    cpu_only, build = "--cpu-only" in options, bool(cmake) or "--build" in options
    options = [o for o in options if o not in ("--cpu-only", "--build")]
    if not os.path.isfile(source):
        return {"ok": False, "say": "%s is missing, and ELI's llama-cpp-python is made from it." % source,
                "fix": "Install from a complete copy of ELI (a git checkout or a release package)."}
    if not os.path.isfile(python):
        return {"ok": False, "say": "%s has no Python to install llama-cpp-python for." % venv_dir(root),
                "fix": "Make it first: \"%s\" \"%s\" create \"%s\"" % (sys.executable, os.path.abspath(__file__), root)}
    pin = llama_pin(root, python)
    if not pin:
        return {"ok": False, "say": "%s did not name the llama-cpp-python it builds (packaging/llama_cpp_constraints.txt)." % source}
    pip = [python, "-m", "pip", "install", "--disable-pip-version-check", *options]
    had = _installed_version(python, "llama-cpp-python") == pin
    if had:
        _use_card(root, not cpu_only)
    if had and not build and "--force-reinstall" not in options and not _engine_fault(root):
        return {"ok": True, "pin": pin, "say": "llama-cpp-python %s, ELI's own build, is already installed." % pin}
    work = tempfile.mkdtemp(prefix="eli-llama-")
    try:
        if not build:
            why = _published_engine(root, pin, pip + (["--force-reinstall", "--no-deps"] if had else []), work, cpu_only)
            if not why:
                return {"ok": True, "pin": pin, "say": "llama-cpp-python %s installed: ELI's own build for this system." % pin}
            print("[ELI] ELI's ready-made engine is not used here: %s" % why, flush=True)
        try:
            made = subprocess.run([python, source, work], capture_output=True, text=True)
            prepared = _last_line(made.stdout) if made.returncode == 0 else ""
            why = _last_line(made.stderr) or "it ended with exit status %d" % made.returncode
        except (OSError, subprocess.SubprocessError) as exc:
            prepared, why = "", str(exc)
        if not prepared or not os.path.isdir(prepared):
            return {"ok": False, "pin": pin,
                    "say": "The source of llama-cpp-python %s could not be prepared: %s" % (pin, why),
                    "fix": "It is downloaded from github.com and checked by its SHA-256 (%s). With a connection, run: %s"
                           % (LLAMA_SOURCE, again)}
        maker = "" if cpu_only or cmake else _detected().gpu_vendor
        for settings in [{"CMAKE_ARGS": cmake}] if cmake else engine_builds(
                maker, _nvcc(), bool(shutil.which("hipconfig")), bool(shutil.which("glslc"))):
            built_with = "%s with %s" % (LLAMA_SOURCE, settings["CMAKE_ARGS"])
            print("[ELI] Building llama-cpp-python %s from %s; this takes several minutes." % (pin, built_with), flush=True)
            if subprocess.run(pip + [prepared], env=dict(os.environ, **settings)).returncode != 0:
                why = "it did not build (pip's output above says why)"
            else:
                why = _engine_fault(root)
            if not why:
                return {"ok": True, "pin": pin, "say": "llama-cpp-python %s installed, built from %s." % (pin, built_with)}
            print("[ELI] Built with %s: %s" % (settings["CMAKE_ARGS"], why), flush=True)
        return {"ok": False, "pin": pin, "say": "llama-cpp-python %s does not run here: %s." % (pin, why),
                "fix": "It is compiled here, which takes CMake and a C++ compiler (%s). Then run: %s" % (
                    "Visual Studio's Build Tools, 'Desktop development with C++'" if WINDOWS else "xcode-select --install"
                    if sys.platform == "darwin" else "your system's build-essential, base-devel or gcc-c++", again)}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _published_engine(root: str, pin: str, pip: List[str], work: str, cpu_only: bool) -> str:
    """Install the build ELI publishes for this system, and an NVIDIA card's CUDA pack beside it: "" when the engine
    starts, else why not."""
    try:
        packs = _gpu_packs()
        name = packs.engine_wheel(pin)
        if not name:
            return "there is none for this system"
        wheel = os.path.join(work, name.split("-", 1)[1])                 # pip reads what a wheel is from its name
        carried = os.path.join(root, "gpu-packs", name)                   # a copy of ELI that brings its packs along
        if os.path.isfile(carried):
            shutil.copyfile(carried, wheel)
        else:
            print("[ELI] Downloading ELI's engine for this system (%s)..." % name, flush=True)
            packs._download("%s/%s" % (packs.GPU_PACKS_DOWNLOAD, name), wheel)
    except Exception as exc:
        return "it could not be downloaded (%s)" % exc
    if subprocess.run(pip + [wheel]).returncode != 0:
        return "it could not be installed (pip's output above says why)"
    _use_card(root, not cpu_only)
    why = _engine_fault(root)
    if why and not cpu_only:
        _use_card(root, False)
        if not _engine_fault(root):
            print("[ELI] The engine does not start with this computer's graphics driver (%s), so ELI runs on the processor. "
                  "After a driver update, run: %s" % (why, llama_command(root)), flush=True)
            return ""
    if not why and not cpu_only and "cuda" in packs._ways():
        subprocess.run([venv_python(root), "-c", "import sys; sys.path[:0] = sys.argv[1:3]; import eli_gpu_pack; "
                                                 "sys.exit(eli_gpu_pack.install(['--cuda']))",
                        ROOT, os.path.join(ROOT, "packaging", "pyinstaller")],
                       env=dict(os.environ, ELI_PROJECT_ROOT=root))
    return why


# Run by the environment's Python from outside the checkout, where `import eli` cannot
# succeed off the source tree.
_WHAT_IS_INSTALLED = r"""
import json, re, sys
from importlib import metadata
name = sys.argv[1]
out = {"installed": True, "missing": []}
try:
    declared = metadata.requires(name) or []
except metadata.PackageNotFoundError:
    out["installed"] = False
    declared = []
try:
    from pip._vendor.packaging.requirements import Requirement
except Exception:
    Requirement = None
for text in declared:
    if "extra ==" in text.replace("'", '"').replace('extra=="', 'extra == "'):
        continue                                   # an optional feature, not what ELI needs to run
    if Requirement is not None:
        try:
            wanted = Requirement(text)
            if wanted.marker is not None and not wanted.marker.evaluate():
                continue
            dist = wanted.name
        except Exception:
            continue
    elif ";" in text:
        continue
    else:
        dist = re.split(r"[\s<>=!~\[(]", text.strip(), 1)[0]
    try:
        metadata.version(dist)
    except metadata.PackageNotFoundError:
        out["missing"].append(dist)

# A package that names one exact version of another was built for it. When the two disagree the
# environment holds parts of two builds: installing the newest of everything and then the locked
# versions left Qt add-ons of the newer release beside the older Qt.
def release(version):
    parts = re.findall(r"\d+|[a-z]+", version.split("+")[0].lower())
    while len(parts) > 1 and parts[-1] == "0":
        parts.pop()
    return parts
PIN = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*\(?\s*==\s*([A-Za-z0-9][A-Za-z0-9.+!_-]*)\s*\)?\s*$")
out["mismatched"] = []
for dist in metadata.distributions():
    for text in dist.requires or []:
        need, _, marker = text.partition(";")
        if marker.strip():
            try:
                if not Requirement(text).marker.evaluate({"extra": ""}):
                    continue
            except Exception:
                continue                           # cannot tell whether it applies here
        pin = PIN.match(need)
        if not pin:
            continue
        try:
            have = metadata.version(pin.group(1))
        except Exception:
            continue
        if release(have) != release(pin.group(2)):
            out["mismatched"].append("%s %s is built for %s %s; %s is installed" % (
                dist.metadata["Name"], dist.version, pin.group(1), pin.group(2), have))
out["mismatched"] = sorted(set(out["mismatched"]))
print(json.dumps(out))
"""


def project_name(root: str) -> Optional[str]:
    in_project = False
    for line in _pyproject(root).splitlines():
        text = line.strip()
        if text.startswith("["):
            in_project = text == "[project]"
        elif in_project and text.startswith("name") and "=" in text:
            return text.split("=", 1)[1].strip().strip("\"'")
    return None


def verify(root: str) -> Dict[str, object]:
    """Is ELI installed in ROOT's environment, with every package it cannot run without?"""
    name = project_name(root)
    if not name:
        return {"ok": False, "say": "No pyproject.toml with a project name in %s." % os.path.abspath(root)}
    try:
        got = subprocess.run([venv_python(root), "-c", _WHAT_IS_INSTALLED, name],
                             capture_output=True, text=True, timeout=300, cwd=os.path.abspath(os.sep))
        seen = json.loads(got.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return {"ok": False, "say": "The environment's Python did not answer; it is missing or broken."}
    if not seen["installed"]:
        return {"ok": False, "say": "ELI itself (%s) is not installed in the environment." % name}
    if seen["missing"]:
        return {"ok": False, "missing": seen["missing"],
                "say": "ELI is installed without packages it cannot run without: %s." % ", ".join(seen["missing"])}
    say = "ELI and everything it needs to run are installed."
    mismatched = seen.get("mismatched") or []
    if mismatched:
        say += ("\nPackages here were built for one another at other versions (%s). The environment "
                "holds parts of two builds; making it again gives one: remove %s and run the installer."
                % ("; ".join(mismatched), venv_dir(root)))
    return {"ok": True, "say": say, "mismatched": mismatched}


def main(argv: List[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")                          # a card's name in a console that lacks a letter
    command = argv[1] if len(argv) > 1 else "status"
    named = [a for a in argv[2:3] if not a.startswith("--")]
    root = named[0] if named else ROOT
    if command == "pick":
        python = pick_python(root)
        if not python:
            print("No Python %d.%d or newer was found. Install one from https://www.python.org/downloads/ and run this again."
                  % MINIMUM, file=sys.stderr)
            return 2
        print(python)
        return 0
    if command == "versions":
        print("\n".join("%d.%d" % v for v in declared_versions(root)))
        return 0
    if command == "hardware":
        print("\n".join(hardware()))
        return 0
    if command == "status":
        got = status(root)
        print(got["say"])
        return 0 if got["ok"] else 3
    if command == "repair":
        got = repair(root)
        print("[ELI] %s" % got["say"])
        if got.get("fix"):
            print("[ELI] %s" % got["fix"])
        return 0 if got["ok"] else 4
    if command == "create":
        got = create(root)
        print("[ELI] %s" % got["say"], file=sys.stdout if got["ok"] else sys.stderr)
        if got.get("fix"):
            print("[ELI] %s" % got["fix"], file=sys.stderr)
        return 0 if got["ok"] else 5
    if command == "install-each" and len(argv) > 3:
        done = install_each(root, argv[3], argv[4:])
        older = done["older"]                                          # type: ignore[assignment]
        total = len(done["installed"]) + len(done["failed"]) + len(older)          # type: ignore[arg-type]
        print("[ELI] %d of %d requirements installed as written." % (len(done["installed"]), total))  # type: ignore[arg-type]
        if older:
            print("[ELI] Present in an older version, with no build of the one asked for on this Python: %s"
                  % ", ".join("%s (has %s)" % pair for pair in sorted(older.items())))     # type: ignore[union-attr]
        if done["failed"]:
            print("[ELI] Not installed: %s" % ", ".join(done["failed"]))             # type: ignore[arg-type]
            print("[ELI] What uses them is unavailable until they are; the lines above say why each failed.")
        return 0 if not done["failed"] else 6
    if command in ("llama", "torch"):
        rest = argv[3:] if named else argv[2:]
        build = rest[0] if command == "torch" and rest and not rest[0].startswith("-") else ""
        got = install_llama(root, rest) if command == "llama" else install_torch(root, build, rest[1:] if build else rest)
        print("[ELI] %s" % got["say"], flush=True)
        if got.get("fix"):
            print("[ELI] %s" % got["fix"])
        if got["ok"] and command == "llama":                              # what it runs on here, a line per card
            subprocess.run([venv_python(root), "-m", "eli.core.card_check"], cwd=ROOT,
                           env=dict(os.environ, ELI_PROJECT_ROOT=os.path.abspath(root)))
        return 0 if got["ok"] else 9
    if command == "extras":
        leave = [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "--without"]
        print(",".join(full_extras(root, leave)))
        return 0
    if command == "verify":
        got = verify(root)
        print(got["say"])
        if not got["ok"]:
            return 7
        return 8 if got.get("mismatched") and "--strict" in argv else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
