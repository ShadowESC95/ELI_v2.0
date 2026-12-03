"""The llama-cpp-python source every release and GPU pack is built from.

Upstream's newest release (0.3.36) carries a llama.cpp from before several model families existed;
loading one fails with "unknown model architecture". So this takes upstream's release, swaps in a
newer llama.cpp and updates the bindings for what changed in its C structures. A wrong field offset
here is a crash, so a change that no longer applies stops the build.

The version comes from llama_cpp_constraints.txt and has to differ from upstream's. A pack and the
bundled runtime share native library names and two builds in one process crash, and that check goes
by version: under upstream's number an installed 0.3.36 pack would look current.

Standard library only: it runs before anything is installed, on every system.

usage: python packaging/llama_source.py [folder]     (prints the folder to give to pip)

    llama_src="$(python packaging/llama_source.py)"
    pip install "$llama_src"

On a line of its own: inside `pip install "$(...)"` a failure here hands pip "", which installs
nothing and succeeds.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PIN = HERE / "llama_cpp_constraints.txt"

# release v0.3.36, then llama.cpp v0.8.0. A moved tag or a changed archive stops the build.
BINDINGS = ("https://github.com/abetlen/llama-cpp-python/archive/1652066e0af45f2313b339670ef9555e8a54e545.tar.gz",
            "232bf52f8219c82271de139a9134863fcd34b58d0c8c2c5da571225e1159b987")
LLAMA_CPP = ("https://github.com/ggml-org/llama.cpp/archive/8642541b255bfb5dc39cd351a178be09013a55d6.tar.gz",
             "1688a167a8edd9499cdd0c19b8bd044f0fa184b466981977bbf2222d884953a4")

# What the bindings do first, once libllama is open: load the backends of a build that keeps them in
# libraries of their own (GGML_BACKEND_DL). The packaged apps for Linux and Windows are such a build,
# with one CPU backend for each level of x86 instructions (GGML_CPU_ALL_VARIANTS), and ggml loads the one
# this processor runs best. llama.cpp looks for them only beside the program and in the current folder,
# never in llama_cpp/lib, so the bindings load them from there. A build with its backends linked in has
# them registered already, and nothing more is loaded.
_LOAD_BACKENDS = '''

# ELI (packaging/llama_source.py): a build whose backends are libraries of their own (GGML_BACKEND_DL)
# keeps them here, where llama.cpp does not look; they are loaded into the registry libllama uses.
try:
    _ggml = _lib
    _ggml["ggml_backend_reg_count"]
except AttributeError:  # Windows: a DLL exports only its own functions
    _ggml = load_shared_library("ggml", _base_path)

ggml_function = ctypes_function_for_shared_library(_ggml)


# GGML_API size_t ggml_backend_reg_count(void);
@ggml_function("ggml_backend_reg_count", [], ctypes.c_size_t)
def ggml_backend_reg_count() -> int:
    ...


# GGML_API void ggml_backend_load_all_from_path(const char * dir_path);
@ggml_function("ggml_backend_load_all_from_path", [ctypes.c_char_p], None)
def ggml_backend_load_all_from_path(dir_path: bytes, /):
    ...


if ggml_backend_reg_count() == 0:
    ggml_backend_load_all_from_path(os.fsencode(_base_path))
'''

# Every backend library a GGML_BACKEND_DL build makes (one per CPU variant) goes beside libllama, where
# the bindings load them from: upstream's CMakeLists installs only the backends it names.
_INSTALL_BACKENDS = '''
    # ELI (packaging/llama_source.py): the backends of a GGML_BACKEND_DL build, beside libllama
    if (GGML_BACKEND_DL)
        foreach(backend IN LISTS GGML_AVAILABLE_BACKENDS)
            llama_cpp_python_install_target(${backend})
        endforeach()
    endif()
'''

# (file, text upstream has, text ELI's build needs), each found exactly once or the build stops: what
# include/llama.h and tools/mtmd/mtmd.h changed for llama.cpp v0.8.0, and the loading of backends kept
# in libraries of their own.
BINDING_CHANGES = (
    ("llama_cpp/llama_cpp.py", "LLAMA_SESSION_VERSION = 10\n", "LLAMA_SESSION_VERSION = 11\n"),
    ("llama_cpp/llama_cpp.py", "LLAMA_STATE_SEQ_VERSION = 3\n", "LLAMA_STATE_SEQ_VERSION = 4\n"),
    ("llama_cpp/llama_cpp.py",
     '        ("type_v", ctypes.c_int),\n        ("abort_callback", ggml_abort_callback),\n',
     '        ("type_v", ctypes.c_int),\n        ("moe_cache_size", ctypes.c_size_t),\n'
     '        ("abort_callback", ggml_abort_callback),\n'),
    ("llama_cpp/llama_cpp.py",
     '        ("n_reused", ctypes.c_int32),\n    ]\n',
     '        ("n_reused", ctypes.c_int32),\n        ("n_reallocs_same", ctypes.c_int32),\n'
     '        ("n_reallocs_diff", ctypes.c_int32),\n    ]\n'),
    ("llama_cpp/mtmd_cpp.py",
     '        ("inp_vision", c_bool),\n        ("inp_audio", c_bool),\n    ]\n',
     '        ("inp_vision", c_bool),\n        ("inp_audio", c_bool),\n        ("gen_audio", c_bool),\n    ]\n'),
    ("llama_cpp/llama_cpp.py", "ctypes_function = ctypes_function_for_shared_library(_lib)\n",
     "ctypes_function = ctypes_function_for_shared_library(_lib)\n" + _LOAD_BACKENDS),
    ("CMakeLists.txt", "    llama_cpp_python_install_target(ggml-vulkan)\n",
     "    llama_cpp_python_install_target(ggml-vulkan)\n" + _INSTALL_BACKENDS),
)


def pinned_version() -> str:
    pins = re.findall(r"^llama-cpp-python==(\S+)\s*$", PIN.read_text(encoding="utf-8"), re.M)
    if len(pins) != 1:
        raise SystemExit(f"{PIN.name}: expected one llama-cpp-python pin, found {pins}")
    return pins[0]


def _fetch(source: tuple, into: Path) -> None:
    url, sha256 = source
    into.parent.mkdir(parents=True, exist_ok=True)
    archive = into.parent / (sha256 + ".tar.gz")
    with urllib.request.urlopen(url, timeout=300) as reply, open(archive, "wb") as out:
        shutil.copyfileobj(reply, out)
    found = hashlib.sha256(archive.read_bytes()).hexdigest()
    if found != sha256:
        raise SystemExit(f"{url}: sha256 is {found}, expected {sha256}")
    unpacked = into.parent / (sha256 + ".src")
    _unpack(archive, unpacked)
    # an archive holds one folder, named after the repository and commit
    (top,) = unpacked.iterdir()
    top.rename(into)
    shutil.rmtree(unpacked)
    archive.unlink()


def _unpack(archive: Path, dest: Path) -> None:
    with tarfile.open(archive) as tar:
        if hasattr(tarfile, "data_filter"):
            tar.extractall(dest, filter="data")
            return
        # A Python from before extraction filters (the last 3.10 with installers is one): the same
        # rule by hand, every entry a file, folder or link that stays inside the folder.
        inside = dest.resolve()
        for entry in tar.getmembers():
            path = dest / entry.name
            if entry.issym():
                target = path.parent / entry.linkname
            elif entry.islnk():
                target = dest / entry.linkname
            else:
                target = path
            plain = entry.isfile() or entry.isdir() or entry.issym() or entry.islnk()
            if not plain or any(p != inside and inside not in p.parents for p in (path.resolve(), target.resolve())):
                raise SystemExit(f"{archive.name}: {entry.name} is not a file, folder or link inside the archive")
        tar.extractall(dest)


def apply_binding_changes(root: Path) -> None:
    for name, old, new in BINDING_CHANGES:
        path = root / name
        text = path.read_text(encoding="utf-8")
        if text.count(old) != 1:
            raise SystemExit(f"{name}: expected this once, found it {text.count(old)} times:\n{old}")
        path.write_text(text.replace(old, new), encoding="utf-8")


def stamp_version(root: Path, version: str) -> None:
    path = root / "llama_cpp" / "__init__.py"
    text, n = re.subn(r'__version__ = "[^"]+"', f'__version__ = "{version}"', path.read_text(encoding="utf-8"))
    if n != 1:
        raise SystemExit(f"{path}: no __version__ line")
    path.write_text(text, encoding="utf-8")


def prepare(dest: Path) -> Path:
    if dest.exists() and any(dest.iterdir()):
        raise SystemExit(f"{dest} is not empty")
    dest.mkdir(parents=True, exist_ok=True)
    root = dest / "llama-cpp-python"
    _fetch(BINDINGS, root)
    vendor = root / "vendor" / "llama.cpp"
    if vendor.exists():
        shutil.rmtree(vendor)  # an empty submodule folder in the archive
    _fetch(LLAMA_CPP, vendor)
    apply_binding_changes(root)
    stamp_version(root, pinned_version())
    return root


if __name__ == "__main__":
    print(prepare(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="llama-source-"))))
