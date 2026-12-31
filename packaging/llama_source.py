"""The llama-cpp-python source every release and GPU pack is built from.

Upstream's releases carry a llama.cpp from days or weeks before they are published, and a model
family newer than that fails with "unknown model architecture". So this takes upstream's release,
swaps in a newer llama.cpp and updates the bindings for what changed in its C headers, and has a build
whose backends are libraries of their own (the packaged apps' one CPU backend per processor level)
install and load them beside libllama. A wrong field offset here is a crash, so a change that no
longer applies stops the build, and so does any structure, function or constant the bindings still
disagree with the headers on (check_bindings).

The version comes from llama_cpp_constraints.txt and has to differ from upstream's. A pack and the
bundled runtime share native library names and two builds in one process crash, and that check goes
by version: under upstream's number an installed upstream pack would look current.

Standard library only: it runs before anything is installed, on every system.

usage: python packaging/llama_source.py [folder]     (prints the folder to give to pip)
       python packaging/llama_source.py --pin        (prints the version it builds, for workflows)
       python packaging/llama_source.py --tag        (prints the llama.cpp release it builds)
       python packaging/llama_source.py --propose T  (moves the pin to llama.cpp release T; prints what T adds)

    llama_src="$(python packaging/llama_source.py)"
    pip install "$llama_src"

On a line of its own: inside `pip install "$(...)"` a failure here hands pip "", which installs
nothing and succeeds.
"""
from __future__ import annotations

import hashlib
import platform
import re
import shutil
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PIN = HERE / "llama_cpp_constraints.txt"

LLAMA_CPP_TAG = "v1.1.1"
BINDINGS = ("https://github.com/abetlen/llama-cpp-python/archive/12b4de4141a7419080b451b8254a21abc99fb97f.tar.gz",
            "c36e3f5e18be4022ce4796b500964878a6440ebe57d0ffc366195c9115715f7e")
LLAMA_CPP = ("https://github.com/ggml-org/llama.cpp/archive/1579b02545274244eb159d204218d8dfab37baf0.tar.gz",
             "4dbb399c78926173db017bf6305c2293193d6701def327ecb886790ec8016862")
# Vulkan on macOS (Apache 2.0): what an Intel Mac's engine reaches its card through (_MAC_ENGINE).
MOLTENVK = ("https://github.com/KhronosGroup/MoltenVK/releases/download/v1.4.2/MoltenVK-macos.tar",
            "f95765a6229cb7b915990a2890ce12ebe36a730b021545d3d52ae69ce4c4024e")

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
    if os.name == "nt":  # Windows looks for what a backend needs beside the program, not beside the backend
        for _needed in ("cudart64*.dll", "cublasLt64*.dll", "cublas64*.dll"):
            for _found in _base_path.glob(_needed):
                ctypes.CDLL(str(_found))
    # MoltenVK, an Intel Mac's way to its card: quiet, and without the Metal feature that ends the program on some cards
    os.environ.setdefault("MVK_CONFIG_LOG_LEVEL", "1")
    os.environ.setdefault("MVK_CONFIG_USE_METAL_ARGUMENT_BUFFERS", "0")
    ggml_backend_load_all_from_path(os.fsencode(_base_path))
'''

# A graphics library can end the program as it is loaded (a broken driver): with ELI's switch on it is left alone. The
# CUDA pack has Vulkan's too, for another maker's card beside the NVIDIA one; ELI names it here on every other computer.
_LOAD_ONE = "bool silent, const char * user_search_path) {\n"
_LOAD_ONE_OR_NOT = _LOAD_ONE + '''    // ELI (packaging/llama_source.py)
    const char * processor_only = std::getenv("ELI_DISABLE_GPU_PACK");
    const char * without = std::getenv("ELI_ENGINE_WITHOUT");
    if ((processor_only && std::string(processor_only) == "1" && std::string(name) != "cpu" && std::string(name) != "blas") ||
        (without && std::string(without) == name)) {
        return nullptr;
    }
'''

_INSTALL_BACKENDS = '''
    # ELI (packaging/llama_source.py): the backends of a GGML_BACKEND_DL build, beside libllama
    if (GGML_BACKEND_DL)
        foreach(backend IN LISTS GGML_AVAILABLE_BACKENDS)
            llama_cpp_python_install_target(${backend})
        endforeach()
    endif()
    if (APPLE AND GGML_VULKAN AND TARGET ggml-vulkan)
        # found beside the backend that needs it, never in the folder it was built from
        set_target_properties(ggml-vulkan PROPERTIES INSTALL_RPATH_USE_LINK_PATH FALSE)
        install(FILES ${Vulkan_LIBRARY} DESTINATION ${SKBUILD_PLATLIB_DIR}/llama_cpp/lib)
    endif()
'''

# One build for every computer of a kind: it carries a CPU backend per processor level and ggml loads the best this
# processor runs, so nothing is compiled for one computer's processor and dies on another's.
_APPLE = "    # Architecture detection and settings for Apple platforms\n"
_EVERY_PROCESSOR = '''    # ELI (packaging/llama_source.py): what a build has unless told otherwise; -DGGML_NATIVE=ON is for this processor alone
    if (APPLE AND NOT GGML_NATIVE AND CMAKE_SYSTEM_PROCESSOR STREQUAL "arm64")  # every Apple chip runs the M1's instructions
        set(GGML_NATIVE "OFF" CACHE BOOL "ggml: optimize for this processor")
        string(APPEND CMAKE_C_FLAGS " -mcpu=apple-m1")
        string(APPEND CMAKE_CXX_FLAGS " -mcpu=apple-m1")
    elseif (NOT GGML_NATIVE AND CMAKE_SYSTEM_PROCESSOR MATCHES "^(x86_64|AMD64|amd64|aarch64)$")
        set(GGML_NATIVE "OFF" CACHE BOOL "ggml: optimize for this processor")
        set(GGML_BACKEND_DL "ON" CACHE BOOL "ggml: backends as libraries of their own")
        set(GGML_CPU_ALL_VARIANTS "ON" CACHE BOOL "ggml: a CPU backend per processor level")
    endif()

'''

# One file per library. A wheel holds no links, so libllama.so, .so.0 and .so.0.0.1 were three copies in it, and
# llama.cpp's own install folders held three more: the CUDA pack was 1.2 GB for a library of 0.7 GB.
_TARGET = '''    if(NOT TARGET ${target})
        return()
    endif()
'''
_ONE_NAME = '''    # ELI (packaging/llama_source.py): one name per library
    set_property(TARGET ${target} PROPERTY VERSION)
    set_property(TARGET ${target} PROPERTY SOVERSION)
'''

# Upstream switches Metal on for every Mac, whatever was asked for. llama.cpp's Metal programs are written for Apple's
# chips: on an Intel Mac's card they fail or give wrong text. Its card is used through Vulkan instead, which MoltenVK
# passes to Metal.
_UPSTREAM_MAC = '''            set(GGML_F16C "OFF" CACHE BOOL "ggml: enable F16C" FORCE)
        endif()

        # Metal settings (enable for both architectures)
        set(GGML_METAL "ON" CACHE BOOL "ggml: enable Metal" FORCE)
'''
_MAC_ENGINE = '''            set(GGML_F16C "OFF" CACHE BOOL "ggml: enable F16C" FORCE)
            # ELI (packaging/llama_source.py): a setting given to the build counts, these are what it has without one
            set(GGML_METAL "OFF" CACHE BOOL "ggml: enable Metal")
            set(GGML_VULKAN "ON" CACHE BOOL "ggml: use Vulkan")
            set(Vulkan_LIBRARY "${CMAKE_CURRENT_SOURCE_DIR}/vendor/MoltenVK/libMoltenVK.dylib" CACHE FILEPATH "MoltenVK")
        endif()

        set(GGML_METAL "ON" CACHE BOOL "ggml: enable Metal")
'''

# The wheel carries llama.cpp's licence and the licences of what its libraries compile in (libmtmd: xxHash,
# the SHA-256 and rotate-bits code), beside the bindings' own: upstream's wheel holds only its LICENSE.md,
# scikit-build-core copies each match to the wheel's .dist-info/licenses/, under its path here.
_LICENSE_FILES = (
    'wheel.license-files = ["LICEN[CS]E*", "vendor/llama.cpp/LICENSE", "vendor/llama.cpp/AUTHORS", '
    '"vendor/llama.cpp/licenses/*", "vendor/llama.cpp/vendor/**/LICEN[CS]E*", "vendor/MoltenVK/LICENSE"]\n'
    'wheel.exclude = ["/bin", "/lib"]\n')

# (file, upstream's text, what this build has there); each has to be found exactly once.
BINDING_CHANGES = (
    ("llama_cpp/llama_cpp.py", "LLAMA_SESSION_VERSION = 10\n", "LLAMA_SESSION_VERSION = 11\n"),
    ("llama_cpp/llama_cpp.py", "LLAMA_STATE_SEQ_VERSION = 3\n", "LLAMA_STATE_SEQ_VERSION = 4\n"),
    ("llama_cpp/llama_cpp.py", "GGML_TYPE_Q2_0 = 42\nGGML_TYPE_COUNT = 43\n",
     "GGML_TYPE_Q2_0 = 42\nGGML_TYPE_F8_E4M3 = 43\nGGML_TYPE_COUNT = 44\n"),
    ("llama_cpp/llama_cpp.py",
     '        ("max_buf_size", ctypes.c_size_t),\n    ]\n',
     '        ("max_buf_size", ctypes.c_size_t),\n'
     '        ("activations", ctypes.POINTER(llama_model_imatrix_data)),\n'
     '        ("statistics", ctypes.POINTER(llama_model_imatrix_data)),\n'
     '        ("stats_schema", ctypes.POINTER(ctypes.c_char_p)),\n'
     '        ("target_bpw", ctypes.c_float),\n'
     '        ("target_size", ctypes.c_int64),\n'
     '        ("state_file", ctypes.c_char_p),\n'
     '        ("target_exclude", ctypes.POINTER(ctypes.c_int)),\n'
     '        ("abort_callback", ggml_abort_callback),\n'
     '        ("abort_callback_data", ctypes.c_void_p),\n    ]\n'),
    ("llama_cpp/llama_cpp.py",
     '        ("get_opt_pars_ud", ctypes.c_void_p),\n    ]\n',
     '        ("get_opt_pars_ud", ctypes.c_void_p),\n        ("optimizer_type", ctypes.c_int),\n    ]\n'),
    ("llama_cpp/llama_cpp.py", "ctypes_function = ctypes_function_for_shared_library(_lib)\n",
     "ctypes_function = ctypes_function_for_shared_library(_lib)\n" + _LOAD_BACKENDS),
    ("CMakeLists.txt", "    llama_cpp_python_install_target(ggml-vulkan)\n",
     "    llama_cpp_python_install_target(ggml-vulkan)\n" + _INSTALL_BACKENDS),
    ("vendor/llama.cpp/ggml/src/ggml-backend-reg.cpp", _LOAD_ONE, _LOAD_ONE_OR_NOT),
    ("CMakeLists.txt", _TARGET, _TARGET + _ONE_NAME),
    ("CMakeLists.txt", _APPLE, _EVERY_PROCESSOR + _APPLE),
    ("CMakeLists.txt", _UPSTREAM_MAC, _MAC_ENGINE),
    ("pyproject.toml", 'wheel.packages = ["llama_cpp"]\n', 'wheel.packages = ["llama_cpp"]\n' + _LICENSE_FILES),
)


LOG_FORMATS = (
    ("src/llama-model.cpp", r"load_tensors: layer %3d assigned to device %s, is_swa = %d\n", (3, "CUDA0", 0)),
    ("src/llama-kv-cache.cpp", r"%s: layer %3d: dev = %s\n", ("llama_kv_cache", 3, "CUDA0")),
    ("src/llama-kv-cache.cpp",
     r"%s: size = %7.2f MiB (%6u cells, %3d layers, %2u/%u seqs), K (%s): %7.2f MiB, V (%s): %7.2f MiB\n",
     ("llama_kv_cache", 64.0, 4096, 8, 1, 1, "f16", 32.0, "f16", 32.0)),
    ("src/llama-memory-recurrent.cpp", r"%s, layer %3d: dev = %s\n", ("llama_memory_recurrent", 4, "CUDA0")),
    ("src/llama-memory-recurrent.cpp",
     r"%s: size = %7.2f MiB (%6u cells, %3d layers, %2u seqs %2u rs_seq%s), R (%s): %7.2f MiB, "
     r"S (%s): %7.2f MiB, P (%s): %7.2f MiB\n",
     ("llama_memory_recurrent", 16.0, 1, 8, 1, 1, "", "f32", 4.0, "f32", 12.0, "f32", 0.0)),
    ("src/llama-context.cpp", r"%s: %10s compute buffer size = %8.2f MiB\n", ("sched_reserve", "CUDA0", 120.0)),
    ("src/llama-context.cpp", r"%s: %s enabled\n", ("llama_context", "Flash Attention")),
    ("src/llama-context.cpp", "Flash Attention", None),
    ("src/llama-context.cpp", r"%s: flash_attn            = %s\n", ("llama_context", "enabled")),
)


BUILD_OPTIONS = ("GGML_BACKEND_DL", "GGML_CPU_ALL_VARIANTS", "GGML_CUDA", "GGML_HIP", "GGML_METAL", "GGML_NATIVE",
                 "GGML_VULKAN")


def missing_build_options(llama_cpp_root: Path) -> list[str]:
    """The BUILD_OPTIONS no CMakeLists.txt of this llama.cpp source defines with option(); a deprecated
    name it only maps to a new one does not count."""
    text = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                     for p in sorted(Path(llama_cpp_root).rglob("CMakeLists.txt")))
    return [name for name in BUILD_OPTIONS if not re.search(rf"\boption\s*\(\s*{name}\s", text)]


def missing_log_formats(llama_cpp_root: Path) -> list[str]:
    """The LOG_FORMATS this llama.cpp source does not write."""
    found = []
    for name, fmt, _args in LOG_FORMATS:
        path = Path(llama_cpp_root) / name
        if not path.is_file() or f'"{fmt}"' not in path.read_text(encoding="utf-8", errors="replace"):
            found.append(f'{name}: "{fmt}"')
    return found


def pinned_version() -> str:
    pins = re.findall(r"^llama-cpp-python==(\S+)\s*$", PIN.read_text(encoding="utf-8"), re.M)
    if len(pins) != 1:
        raise SystemExit(f"{PIN.name}: expected one llama-cpp-python pin, found {pins}")
    return pins[0]


def _open(request):
    """A server that is down for a moment is asked again: one 504 ended a release build."""
    for wait in (5, 30, 120, None):
        try:
            return urllib.request.urlopen(request, timeout=300)
        except urllib.error.URLError as failure:
            if wait is None or getattr(failure, "code", 500) < 500:
                raise
            print(f"{getattr(request, 'full_url', request)}: {failure}; trying again in {wait} s", file=sys.stderr)
            time.sleep(wait)


def _fetch(source: tuple, into: Path) -> None:
    url, sha256 = source
    into.parent.mkdir(parents=True, exist_ok=True)
    archive = into.parent / (sha256 + ".tar.gz")
    with _open(url) as reply, open(archive, "wb") as out:
        shutil.copyfileobj(reply, out)
    found = hashlib.sha256(archive.read_bytes()).hexdigest()
    if found != sha256:
        raise SystemExit(f"{url}: sha256 is {found}, expected {sha256}")
    unpacked = into.parent / (sha256 + ".src")
    _unpack(archive, unpacked)
    (top,) = unpacked.iterdir()
    top.rename(into)
    shutil.rmtree(unpacked)
    archive.unlink()


def intel_mac() -> bool:
    return sys.platform == "darwin" and platform.machine() == "x86_64"


def add_moltenvk(root: Path) -> None:
    """MoltenVK's library and licence into the source tree, where _MAC_ENGINE has the build look for them."""
    whole = root / "vendor" / "MoltenVK.whole"
    _fetch(MOLTENVK, whole)
    into = root / "vendor" / "MoltenVK"
    into.mkdir()
    shutil.copy2(whole / "MoltenVK" / "dynamic" / "dylib" / "macOS" / "libMoltenVK.dylib", into)
    shutil.copy2(whole / "LICENSE", into)
    shutil.rmtree(whole)


def _unpack(archive: Path, dest: Path) -> None:
    with tarfile.open(archive) as tar:
        if hasattr(tarfile, "data_filter"):
            tar.extractall(dest, filter="data")
            return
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


BOUND_MODULES = ("llama_cpp/llama_cpp.py", "llama_cpp/mtmd_cpp.py")
BINDING_DECORATORS = ("ctypes_function", "ggml_function")
SOURCE_HEADER_DIRS = ("vendor/llama.cpp/include", "vendor/llama.cpp/ggml/include", "vendor/llama.cpp/tools/mtmd")

_C_SCALARS = {"bool": "i1", "char": "i1", "int8_t": "i1", "uint8_t": "i1", "int16_t": "i2", "uint16_t": "i2",
              "int": "i4", "unsigned": "i4", "unsigned int": "i4", "int32_t": "i4", "uint32_t": "i4",
              "int64_t": "i8", "uint64_t": "i8", "size_t": "i8", "float": "f4", "double": "f8"}
_CTYPES_SCALARS = {"c_bool": "i1", "c_char": "i1", "c_byte": "i1", "c_ubyte": "i1", "c_int8": "i1",
                   "c_uint8": "i1", "c_int16": "i2", "c_uint16": "i2", "c_short": "i2", "c_ushort": "i2",
                   "c_int": "i4", "c_uint": "i4", "c_int32": "i4", "c_uint32": "i4", "c_int64": "i8",
                   "c_uint64": "i8", "c_longlong": "i8", "c_ulonglong": "i8", "c_size_t": "i8",
                   "c_ssize_t": "i8", "c_float": "f4", "c_double": "f8", "c_void_p": "ptr",
                   "c_char_p": "ptr", "c_wchar_p": "ptr"}
_C_SKIP = re.compile(r'"(?:\\.|[^"\\\n])*"|//[^\n]*|/\*.*?\*/', re.S)
_C_API = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*_API\b")


def _braced(text: str, i: int) -> tuple[str, int]:
    """The text inside the bracket at text[i] and the index after its partner."""
    pair = {"{": "}", "(": ")"}[text[i]]
    depth = 0
    for j in range(i, len(text)):
        if text[j] == text[i]:
            depth += 1
        elif text[j] == pair:
            depth -= 1
            if depth == 0:
                return text[i + 1:j], j + 1
    raise ValueError(f"no closing {pair}")


def _split_top(text: str, sep: str) -> list[str]:
    parts, depth, start = [], 0, 0
    for j, ch in enumerate(text):
        if ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth -= 1
        elif ch == sep and depth == 0:
            parts.append(text[start:j])
            start = j + 1
    parts.append(text[start:])
    return [p.strip() for p in parts if p.strip()]


def _int(text: str, known: dict):
    """A C or Python integer expression of literals and known names, or None."""
    import ast
    text = re.sub(r"\b(0[xX][0-9a-fA-F]+|\d+)[uUlL]+\b", r"\1", text.strip())
    try:
        node = ast.parse(text, mode="eval").body
    except SyntaxError:
        return None

    def ev(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, int) and not isinstance(n.value, bool):
            return n.value
        if isinstance(n, ast.Name) and isinstance(known.get(n.id), int):
            return known[n.id]
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.Invert)):
            v = ev(n.operand)
            return None if v is None else (-v if isinstance(n.op, ast.USub) else ~v)
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left), ev(n.right)
            ops = {ast.LShift: lambda x, y: x << y, ast.BitOr: lambda x, y: x | y, ast.Add: lambda x, y: x + y,
                   ast.Sub: lambda x, y: x - y, ast.Mult: lambda x, y: x * y}
            return ops[type(n.op)](a, b) if a is not None and b is not None and type(n.op) in ops else None
        return None
    return ev(node)


def _c_type_class(ctype: str, typedefs: dict):
    if "*" in ctype:
        return "ptr"
    words = [w for w in re.findall(r"\w+", ctype) if w not in ("const", "volatile", "signed")]
    if not words:
        return None
    if words[0] == "enum":
        return "i4"
    if words[0] in ("struct", "union"):
        return f"struct:{words[-1]}"
    key = " ".join(words)
    return _C_SCALARS.get(key) or typedefs.get(key)


def _c_member(decl: str, typedefs: dict, known: dict):
    """(name, class) of one structure member; class None when it cannot be told."""
    fp = re.search(r"\(\s*\*\s*(\w+)\s*\)\s*\(", decl)
    if fp:
        return fp.group(1), "ptr"
    m = re.search(r"(\w+)\s*((?:\[[^\]]*\]\s*)*)$", decl)
    if not m or ":" in decl:
        return (m.group(1) if m else None), None
    cls = _c_type_class(decl[:m.start()], typedefs)
    for dim in reversed(re.findall(r"\[([^\]]*)\]", m.group(2))):
        n = _int(dim, known)
        cls = (cls, n) if cls is not None and n is not None else None
    return m.group(1), cls


def header_declarations(header_dirs) -> dict:
    """What the headers in these folders declare: structures (their members in order), functions
    (return type and parameters) and integer constants (#define and enum values)."""
    texts = []
    for d in header_dirs:
        for h in sorted(Path(d).glob("*.h")):
            text = _C_SKIP.sub(lambda m: m.group(0) if m.group(0).startswith('"') else " ",
                               h.read_text(encoding="utf-8", errors="replace"))
            texts.append(re.sub(r"\\\n", " ", text))
    known: dict = {}
    for text in texts:
        for name, value in re.findall(r"^[ \t]*#[ \t]*define[ \t]+(\w+)[ \t]+([^\n]+)$", text, re.M):
            v = _int(value, known)
            if v is not None:
                known[name] = v
    code = "\n".join(re.sub(r'"(?:\\.|[^"\\\n])*"', '""', re.sub(r"^[ \t]*#[^\n]*$", " ", t, flags=re.M))
                     for t in texts)
    for m in re.finditer(r"\benum\s+\w*\s*\{", code):
        body, _ = _braced(code, m.end() - 1)
        nxt = 0
        for item in _split_top(body, ","):
            name, _, value = item.partition("=")
            v = _int(value, known) if value.strip() else nxt
            if v is not None:
                known[name.strip()] = v
            nxt = v + 1 if v is not None else None
    typedefs: dict = {}
    for _ in range(3):
        for m in re.finditer(r"\btypedef\s+([^;{}()]+?)\s*\(\s*\*\s*(\w+)\s*\)", code):
            typedefs[m.group(2)] = "ptr"
        for m in re.finditer(r"\btypedef\s+([^;{}()]+?)\b(\w+)\s*;", code):
            cls = _c_type_class(m.group(1), typedefs)
            if cls is not None:
                typedefs[m.group(2)] = cls
        for m in re.finditer(r"\btypedef\s+(struct|union|enum)\s*\w*\s*\{", code):
            body, end = _braced(code, m.end() - 1)
            name = re.match(r"\s*(\w+)\s*;", code[end:])
            if name:
                typedefs[name.group(1)] = "i4" if m.group(1) == "enum" else f"struct:{name.group(1)}"
    structs: dict = {}
    for m in re.finditer(r"\b(?:typedef\s+)?(struct|union)\s+(\w*)\s*\{", code):
        body, end = _braced(code, m.end() - 1)
        name = m.group(2) or (re.match(r"\s*(\w+)\s*;", code[end:]) or [None, None])[1]
        if not name or name in structs:
            continue
        members = []
        for decl in _split_top(body, ";"):
            if "{" in decl:
                after = decl[decl.rindex("}") + 1:].strip()
                members.append((after or None, "agg"))
            else:
                members.append(_c_member(decl, typedefs, known))
        structs[name] = members
    functions: dict = {}
    for m in re.finditer(r"\b(\w+)\s*\(", code):
        name = m.group(1)
        if re.fullmatch(r"[A-Z0-9_]+", name) or name in functions:
            continue
        head = code[max(code.rfind(";", 0, m.start()), code.rfind("{", 0, m.start()),
                        code.rfind("}", 0, m.start())) + 1:m.start()]
        if not _C_API.search(head) or "typedef" in head:
            continue
        params, _ = _braced(code, m.end() - 1)
        ret = re.sub(r"\b[A-Z][A-Z0-9_]*\b|\(", " ", head)
        args = [] if params.strip() in ("", "void") else _split_top(params, ",")
        functions[name] = (_c_type_class(ret, typedefs) if ret.split() != ["void"] else None,
                           [_c_type_class(re.sub(r"\w+\s*$", "", a) if re.search(r"\w\s+\**\s*\w+\s*$", a) else a,
                                          typedefs) for a in args])
    return {"structs": structs, "functions": functions, "constants": known}


def binding_declarations(path: Path, aliases: dict | None = None) -> dict:
    """What a bindings module declares, read without importing it (that loads the library): its
    structures' _fields_, its ctypes_function bindings and its integer constants. `aliases` carries
    the type names of a module this one refers to (mtmd_cpp.py uses llama_cpp.llama_token)."""
    import ast
    tree = ast.parse(path.read_text(encoding="utf-8"))
    aliases = dict(aliases or {})
    known: dict = {}
    classes = {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)
               and any(getattr(b, "attr", getattr(b, "id", "")) in ("Structure", "Union") for b in n.bases)}

    def cls(node):
        name = node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", None)
        if isinstance(node, ast.Call):
            fn = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            return "ptr" if fn in ("POINTER", "CFUNCTYPE", "WINFUNCTYPE") else None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult):
            inner, n = cls(node.left), _int(ast.unparse(node.right), known)
            return (inner, n) if inner is not None and n is not None else None
        if name in _CTYPES_SCALARS:
            return _CTYPES_SCALARS[name]
        if isinstance(node, ast.Name) and name in classes:
            return f"struct:{name}"
        return aliases.get(ast.unparse(node), aliases.get(name) if isinstance(node, ast.Name) else None)

    structs: dict = {}
    functions: dict = {}

    def fields(owner: str, value) -> None:
        if isinstance(value, ast.List):
            structs[owner] = [(e.elts[0].value, cls(e.elts[1])) for e in value.elts
                              if isinstance(e, ast.Tuple) and isinstance(e.elts[0], ast.Constant)]

    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                v = _int(ast.unparse(node.value), known)
                if v is not None:
                    known[target.id] = v
                elif cls(node.value) is not None:
                    aliases[target.id] = cls(node.value)
            elif isinstance(target, ast.Attribute) and target.attr == "_fields_" and isinstance(target.value, ast.Name):
                fields(target.value.id, node.value)
        elif isinstance(node, ast.ClassDef) and node.name in classes:
            aliases[node.name] = f"struct:{node.name}"
            for item in node.body:
                if isinstance(item, ast.Assign) and any(getattr(t, "id", "") == "_fields_" for t in item.targets):
                    fields(node.name, item.value)
        elif isinstance(node, ast.FunctionDef):
            for dec in node.decorator_list:
                if (isinstance(dec, ast.Call) and getattr(dec.func, "id", "") in BINDING_DECORATORS
                        and len(dec.args) >= 3 and isinstance(dec.args[0], ast.Constant)):
                    argtypes = dec.args[1]
                    functions[dec.args[0].value] = (
                        None if isinstance(dec.args[2], ast.Constant) and dec.args[2].value is None else cls(dec.args[2]),
                        [cls(a) for a in argtypes.elts] if isinstance(argtypes, ast.List) else None)
    return {"structs": structs, "functions": functions, "constants": known, "aliases": aliases}


def _same_member(c, py) -> bool:
    (c_name, c_cls), (py_name, py_cls) = c, py
    if c_name is not None and c_name != py_name:
        return False
    if c_cls is None or py_cls is None:
        return True
    if c_cls == "agg":
        return isinstance(py_cls, str) and py_cls.startswith("struct:")
    return c_cls == py_cls


def binding_mismatches(bound: dict, headers: dict) -> list[str]:
    """Where bindings and headers disagree: structures, functions, constants. [] when they agree."""
    problems = []
    for name, members in bound["structs"].items():
        c = headers["structs"].get(name)
        if c is None:
            continue
        if len(c) != len(members) or not all(_same_member(a, b) for a, b in zip(c, members)):
            problems.append(f"struct {name}: the header has {c}, the bindings {members}")
    for name, (restype, argtypes) in bound["functions"].items():
        c = headers["functions"].get(name)
        if c is None:
            problems.append(f"{name}: bound, but no header declares it (the import stops at it)")
            continue
        c_ret, c_args = c
        if argtypes is not None and len(argtypes) != len(c_args):
            problems.append(f"{name}: the header takes {len(c_args)} arguments, the bindings pass {len(argtypes)}")
            continue
        by_value = [(i, a, b) for i, (a, b) in enumerate(zip(c_args, argtypes or ()))
                    if isinstance(a, str) and a.startswith("struct:") and a != b]
        if by_value or (isinstance(c_ret, str) and c_ret.startswith("struct:") and c_ret != restype):
            problems.append(f"{name}: a structure passed by value differs: header {c}, bindings {(restype, argtypes)}")
    for name, value in bound["constants"].items():
        if name in headers["constants"] and headers["constants"][name] != value:
            problems.append(f"{name}: the header says {headers['constants'][name]}, the bindings {value}")
    return problems


def check_bindings(root: Path, header_dirs) -> list[str]:
    """Every bound module of the llama-cpp-python at `root` against the headers in `header_dirs`."""
    headers = header_declarations(header_dirs)
    problems, aliases = [], {}
    for name in BOUND_MODULES:
        bound = binding_declarations(Path(root) / name, aliases)
        aliases.update({f"llama_cpp.{k}": v for k, v in bound["aliases"].items()} if name.endswith("/llama_cpp.py") else {})
        problems += [f"{name}: {p}" for p in binding_mismatches(bound, headers)]
    return problems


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
        shutil.rmtree(vendor)
    _fetch(LLAMA_CPP, vendor)
    if intel_mac():
        add_moltenvk(root)
    apply_binding_changes(root)
    problems = check_bindings(root, [root / d for d in SOURCE_HEADER_DIRS])
    problems += [f"the load planner reads a log line this llama.cpp does not write: {f}"
                 for f in missing_log_formats(vendor)]
    problems += [f"ELI's installers pass a build option this llama.cpp does not define: {name}"
                 for name in missing_build_options(vendor)]
    if problems:
        raise SystemExit("the bindings, the load planner or the installers disagree with this llama.cpp:\n  "
                         + "\n  ".join(problems))
    stamp_version(root, pinned_version())
    return root


_ARCH_NAME = re.compile(r'\{\s*LLM_ARCH_[A-Z0-9_]+\s*,\s*"([^"]+)"\s*\}')
_PRE_TOKENIZER = re.compile(r'tokenizer_pre\s*==\s*"([^"]+)"')
_LLAMA_REPO = "ggml-org/llama.cpp"


def runtime_names(arch_source: str, vocab_source: str) -> dict:
    """The architectures and pre-tokenizers a llama.cpp source reads, each sorted."""
    return {"architectures": sorted(set(_ARCH_NAME.findall(arch_source))),
            "pre_tokenizers": sorted(set(_PRE_TOKENIZER.findall(vocab_source)))}


def _github(url: str, accept: str = "application/vnd.github+json") -> bytes:
    import os
    request = urllib.request.Request(url, headers={"Accept": accept})
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token and url.startswith("https://api.github.com/"):
        request.add_header("Authorization", f"Bearer {token}")
    with _open(request) as reply:
        return reply.read()


def _tag_commit(tag: str) -> str:
    import json
    ref = json.loads(_github(f"https://api.github.com/repos/{_LLAMA_REPO}/git/ref/tags/{tag}"))["object"]
    if ref["type"] == "tag":
        ref = json.loads(_github(f"https://api.github.com/repos/{_LLAMA_REPO}/git/tags/{ref['sha']}"))["object"]
    return ref["sha"]


def _archive(commit: str) -> tuple:
    url = f"https://github.com/{_LLAMA_REPO}/archive/{commit}.tar.gz"
    return url, hashlib.sha256(_github(url, accept="application/octet-stream")).hexdigest()


def _names_at(ref: str) -> dict:
    raw = "application/vnd.github.raw"
    base = f"https://api.github.com/repos/{_LLAMA_REPO}/contents/src"
    return runtime_names(_github(f"{base}/llama-arch.cpp?ref={ref}", raw).decode("utf-8", "replace"),
                         _github(f"{base}/llama-vocab.cpp?ref={ref}", raw).decode("utf-8", "replace"))


def _next_label(version: str) -> str:
    head, _, last = version.rpartition(".")
    return f"{head}.{int(last) + 1}"


def propose(tag: str, root: Path = HERE.parent, *, commit=None, archive=None, names=None) -> dict:
    """Move the pin to llama.cpp release `tag` in the checkout at `root`: LLAMA_CPP and LLAMA_CPP_TAG here, and the
    build's own label (the constraints and pyproject.toml), one up so installed packs are replaced. The bindings stay:
    the build checks (prepare) say whether they still agree with its headers. Says what the release adds."""
    import json
    commit, archive, names = commit or _tag_commit, archive or _archive, names or _names_at
    here = Path(root) / "packaging" / "llama_source.py"
    pin_file = Path(root) / "packaging" / "llama_cpp_constraints.txt"
    project = Path(root) / "pyproject.toml"
    text = here.read_text(encoding="utf-8")
    old_tag = re.search(r'^LLAMA_CPP_TAG = "([^"]+)"$', text, re.M).group(1)
    sha = commit(tag)
    url, digest = archive(sha)
    text, n = re.subn(r'^LLAMA_CPP = \("[^"]+",\n\s+"[0-9a-f]+"\)$',
                      f'LLAMA_CPP = ("{url}",\n             "{digest}")', text, count=1, flags=re.M)
    if n != 1:
        raise SystemExit(f"{here.name}: no LLAMA_CPP pin to move")
    text = re.sub(r'^LLAMA_CPP_TAG = "[^"]+"$', f'LLAMA_CPP_TAG = "{tag}"', text, count=1, flags=re.M)
    old_label = re.findall(r"^llama-cpp-python==(\S+)\s*$", pin_file.read_text(encoding="utf-8"), re.M)[0]
    label = _next_label(old_label)
    here.write_text(text, encoding="utf-8")
    for path in (pin_file, project):
        body = path.read_text(encoding="utf-8")
        path.write_text(body.replace(f"llama-cpp-python=={old_label}", f"llama-cpp-python=={label}"), encoding="utf-8")
    before, after = names(old_tag), names(tag)
    return {"from": old_tag, "to": tag, "commit": sha, "sha256": digest, "version": label,
            "architectures_added": sorted(set(after["architectures"]) - set(before["architectures"])),
            "pre_tokenizers_added": sorted(set(after["pre_tokenizers"]) - set(before["pre_tokenizers"]))}


if __name__ == "__main__":
    if sys.argv[1:] == ["--pin"]:
        print(pinned_version())
    elif sys.argv[1:] == ["--tag"]:
        print(LLAMA_CPP_TAG)
    elif sys.argv[1:2] == ["--propose"] and len(sys.argv) == 3:
        import json
        print(json.dumps(propose(sys.argv[2]), indent=1))
    else:
        print(prepare(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="llama-source-"))))
