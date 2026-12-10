"""Say why a GGUF would not load — for ANY model, not a known list of them.

Loading `Qwen3.8-27B-Uncensored-Q4_K_M.gguf` reported this to the user:

    AttributeError: 'LlamaModel' object has no attribute 'sampler'

which is not the reason and mentions a component that was never involved. The
actual reason, visible only in llama.cpp's own log, was:

    llama_model_load: error loading model: missing tensor 'blk.64.ssm_conv1d.weight'

Two independent faults produced that:

1. llama-cpp-python's ``LlamaModel.__del__`` calls ``close()``, which reads
   ``self.sampler``. When ``__init__`` raises partway — exactly what a failed
   load does — that attribute was never assigned, so the destructor raises a
   second, unrelated exception that lands *after* the real one and reads like
   a sampler problem.
2. ELI constructs ``Llama(..., verbose=False)``, which silences llama.cpp
   entirely. The one line that says what is wrong is discarded before anyone
   can read it.

Nothing here is model-specific. It reads the architecture out of the GGUF
header, captures llama.cpp's log through the official callback, and turns
whatever llama.cpp said into a sentence with a remedy. A model this file has
never heard of gets the same treatment.
"""
from __future__ import annotations

import ctypes
import inspect
import re
import struct
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional
from unittest.mock import Mock

from eli.utils.log import get_logger

log = get_logger(__name__)

_HARDENED = False
_hard_lock = threading.Lock()

# ctypes callbacks must outlive the C side's use of them: llama.cpp keeps the raw function
# pointer, and once Python frees it the next log line segfaults. Both callbacks are module-level
# and permanent (building one inline crashed the first inference after a load).
_LOG_SINK_LOCK = threading.Lock()
_LOG_CAPTURE_CB = None          # our capturing callback (installed while capturing)
_LOG_NULL_CB = None             # the no-op we restore to (never garbage collected)
_LOG_BUFFER: list = []          # capture target; swapped, never reallocated by C


class ModelLoadError(RuntimeError):
    """A GGUF could not be loaded, carrying the real reason and a remedy.

    RuntimeError rather than a bare Exception so existing broad handlers keep
    catching it; nothing in the tree catches the old ValueError specifically,
    so no caller loses its handler by this change.
    """


def harden_llama_destructor() -> bool:
    """Stop a failed load from raising a phantom 'sampler' AttributeError.

    Gives LlamaModel a class-level ``sampler = None`` so the destructor's
    ``self.sampler`` resolves even when ``__init__`` never reached the
    assignment. Purely additive: an instance that sets its own sampler shadows
    this and behaves exactly as before.
    """
    global _HARDENED
    with _hard_lock:
        if _HARDENED:
            return True
        try:
            from llama_cpp import _internals
            for cls_name in ("LlamaModel", "LlamaContext", "LlamaSampler"):
                cls = getattr(_internals, cls_name, None)
                if cls is not None and not hasattr(cls, "sampler"):
                    setattr(cls, "sampler", None)
            _HARDENED = True
            return True
        except Exception:
            log.debug("could not harden llama destructor", exc_info=True)
            return False


_SCALAR_SIZES = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
_PROFILE_CACHE: dict[str, "GGUFModelProfile"] = {}
_METADATA_CACHE: dict[str, dict[str, Any]] = {}


def _read_gguf_string(f) -> str:
    n = struct.unpack("<Q", f.read(8))[0]
    return f.read(n).decode("utf-8", "replace")


def _skip_gguf_value(f, vtype: int) -> None:
    if vtype == 8:
        n = struct.unpack("<Q", f.read(8))[0]
        f.read(n)
        return
    if vtype == 9:
        etype = struct.unpack("<I", f.read(4))[0]
        ln = struct.unpack("<Q", f.read(8))[0]
        if etype == 8:
            for _ in range(ln):
                n = struct.unpack("<Q", f.read(8))[0]
                f.read(n)
        else:
            esz = _SCALAR_SIZES.get(etype, 4)
            f.read(esz * ln)
        return
    sz = _SCALAR_SIZES.get(vtype)
    if sz:
        f.read(sz)


def _read_gguf_value(f, vtype: int) -> Any:
    if vtype == 8:
        return _read_gguf_string(f)
    if vtype == 9:
        _skip_gguf_value(f, 9)
        return None
    if vtype == 0:
        return struct.unpack("<?", f.read(1))[0]
    if vtype == 4:
        return struct.unpack("<I", f.read(4))[0]
    if vtype == 5:
        return struct.unpack("<i", f.read(4))[0]
    if vtype == 6:
        return struct.unpack("<f", f.read(4))[0]
    if vtype == 10:
        return struct.unpack("<Q", f.read(8))[0]
    if vtype == 11:
        return struct.unpack("<q", f.read(8))[0]
    if vtype == 12:
        return struct.unpack("<d", f.read(8))[0]
    _skip_gguf_value(f, vtype)
    return None


def gguf_metadata(path) -> dict[str, Any]:
    """Read scalar/string GGUF header metadata. No weights, no llama.cpp."""
    key = str(Path(path).expanduser().resolve())
    if key in _METADATA_CACHE:
        return dict(_METADATA_CACHE[key])
    out: dict[str, Any] = {}
    try:
        with open(key, "rb") as f:
            if f.read(4) != b"GGUF":
                _METADATA_CACHE[key] = out
                return dict(out)
            struct.unpack("<I", f.read(4))[0]          # version
            struct.unpack("<Q", f.read(8))[0]          # tensor count
            n_kv = struct.unpack("<Q", f.read(8))[0]
            for _ in range(n_kv):
                k = _read_gguf_string(f)
                vtype = struct.unpack("<I", f.read(4))[0]
                val = _read_gguf_value(f, vtype)
                if val is not None:
                    out[k] = val
    except Exception:
        log.debug("gguf metadata read failed for %s", path, exc_info=True)
    _METADATA_CACHE[key] = out
    return dict(out)


@dataclass(frozen=True)
class GGUFModelProfile:
    """Model-agnostic dimensions read from a GGUF header."""

    path: str = ""
    architecture: Optional[str] = None
    block_count: Optional[int] = None
    context_length: Optional[int] = None
    expert_count: Optional[int] = None
    expert_used_count: Optional[int] = None
    sliding_window: Optional[int] = None

    def layer_count(self, size_gb: float = 0.0) -> int:
        if self.block_count and self.block_count > 0:
            return int(self.block_count)
        from eli.core.hardware_profile import _layers_for_size
        return _layers_for_size(size_gb)

    @property
    def is_moe(self) -> bool:
        if (self.expert_count or 0) > 1:
            return True
        return "moe" in (self.architecture or "").lower()

    @property
    def uses_swa_kv(self) -> bool:
        if self.sliding_window and self.sliding_window > 0:
            return True
        arch = (self.architecture or "").lower().replace("_", "-")
        return arch in ("gpt-oss",)


def _meta_int(meta: dict[str, Any], *keys: str) -> Optional[int]:
    for key in keys:
        if not key:
            continue
        raw = meta.get(key)
        if raw is None:
            continue
        try:
            val = int(raw)
        except (TypeError, ValueError):
            continue
        if val > 0:
            return val
    return None


def gguf_model_profile(path) -> GGUFModelProfile:
    """Architecture + layer/context counts from the GGUF header only."""
    resolved = str(Path(path).expanduser().resolve())
    if resolved in _PROFILE_CACHE:
        return _PROFILE_CACHE[resolved]
    meta = gguf_metadata(resolved)
    arch_raw = meta.get("general.architecture")
    arch = str(arch_raw).strip() if arch_raw is not None else None
    if not arch:
        arch = None
    prefix = f"{arch}." if arch else ""
    profile = GGUFModelProfile(
        path=resolved,
        architecture=arch,
        block_count=_meta_int(
            meta,
            f"{prefix}block_count",
            "block_count",
            f"{prefix}n_layer",
            "llama.block_count",
        ),
        context_length=_meta_int(
            meta,
            f"{prefix}context_length",
            "context_length",
            f"{prefix}n_ctx",
        ),
        expert_count=_meta_int(meta, f"{prefix}expert_count", "expert_count"),
        expert_used_count=_meta_int(
            meta, f"{prefix}expert_used_count", "expert_used_count"
        ),
        sliding_window=_meta_int(
            meta,
            f"{prefix}attention.sliding_window",
            f"{prefix}sliding_window",
            "sliding_window",
        ),
    )
    _PROFILE_CACHE[resolved] = profile
    return profile


def gguf_architecture(path) -> Optional[str]:
    """``general.architecture`` from a GGUF header. Reads bytes only — no
    weights, no llama.cpp, no allocation. Returns None if unreadable."""
    try:
        return gguf_model_profile(path).architecture
    except Exception:
        log.debug("gguf header read failed", exc_info=True)
        return None


@contextmanager
def capture_llama_log():
    """Collect llama.cpp's log lines regardless of ``verbose``.

    llama.cpp writes through its own C log callback, so redirecting Python's
    stderr does not see it and ``verbose=False`` throws it away. Installing a
    callback for the duration of the load is the only way to keep the one line
    that explains a failure.

    The callbacks are created once at module level and kept forever. A ctypes
    callback handed to C must never be garbage collected while C can still call
    it -- doing so is a use-after-free that segfaults the process. Only the
    BUFFER is swapped per call; the function pointers C sees never change.
    """
    global _LOG_CAPTURE_CB, _LOG_NULL_CB

    lines: list = []
    installed = False
    with _LOG_SINK_LOCK:
        try:
            import llama_cpp
            # A Mock is not the native library; calling Mock prototypes with real callbacks segfaults.
            proto = None if isinstance(llama_cpp, Mock) else getattr(
                llama_cpp, "llama_log_callback", None)
            setter = None if isinstance(llama_cpp, Mock) else getattr(
                llama_cpp, "llama_log_set", None)
            if proto is not None and setter is not None:
                if _LOG_CAPTURE_CB is None:
                    def _cb(level, text, user_data):        # noqa: ARG001
                        # Runs inside llama.cpp's C callback. Logging from here could re-enter the
                        # callback being installed, so the failure goes into the buffer itself, not
                        # through `log`.
                        try:
                            s = (text.decode("utf-8", "replace")
                                 if isinstance(text, bytes) else str(text))
                            if s:
                                _LOG_BUFFER.append(s)
                        except Exception as _cb_err:   # pragma: no cover
                            _LOG_BUFFER.append(
                                f"<log callback error: {type(_cb_err).__name__}>")
                    _LOG_CAPTURE_CB = proto(_cb)
                if _LOG_NULL_CB is None:
                    _LOG_NULL_CB = proto(lambda *_a: None)
                _LOG_BUFFER.clear()
                setter(_LOG_CAPTURE_CB, ctypes.c_void_p(0))
                installed = True
        except Exception:
            log.debug("llama log capture unavailable", exc_info=True)
    try:
        yield lines
    finally:
        if installed:
            with _LOG_SINK_LOCK:
                try:
                    import llama_cpp
                    # Restore the PERMANENT no-op, never a fresh temporary.
                    llama_cpp.llama_log_set(_LOG_NULL_CB, ctypes.c_void_p(0))
                except Exception:
                    log.debug("could not restore llama log callback", exc_info=True)
                lines.extend(_LOG_BUFFER)
                _LOG_BUFFER.clear()


def llama_accepts(llama_cls, kwargs: dict) -> dict:
    """`kwargs` without the names this llama-cpp-python's Llama does not take.

    Llama takes any unknown name in **kwargs and does nothing with it, so a misnamed argument is
    silent: the KV cache type was passed as `cache_type_k` for months and never applied. A name
    dropped here is logged. A class that names no parameters of its own (a stand-in) is given
    everything."""
    if isinstance(llama_cls, Mock):
        return dict(kwargs)
    try:
        params = inspect.signature(llama_cls.__init__).parameters
    except (TypeError, ValueError):
        return dict(kwargs)
    named = {n for n, p in params.items()
             if n != "self" and p.kind not in (p.VAR_KEYWORD, p.VAR_POSITIONAL)}
    if not named:
        return dict(kwargs)
    unknown = sorted(k for k in kwargs if k not in named)
    if unknown:
        log.warning("llama.cpp does not take %s; left out of the load", ", ".join(unknown))
    return {k: v for k, v in kwargs.items() if k in named}


def kv_cache_refused(log_lines) -> bool:
    """Whether llama.cpp refused the context over the KV cache type: a quantized cache needs
    flash attention, which a backend or an older build may not have. The same load with the
    default cache can succeed."""
    text = "\n".join(str(l) for l in (log_lines or [])).lower()
    return "flash" in text and any(k in text for k in ("requires", "not supported", "unsupported",
                                                        "not compatible", "disabled"))


# What llama.cpp says when a file describes the model in a way this build cannot read: settings
# stored in a newer form (Nemotron 3.5 keeps one expert count per layer; 0.3.35 expects one number)
# or under keys it does not know. Properties of the file and the runtime: retrying cannot help.
_NEWER_THAN_RUNTIME = ("error loading model hyperparameters", "error loading model vocabulary",
                       "has wrong type", "has wrong array type", "key not found in model", "exceeds max")
# What it says when the file's tensors are not the set this build expects for the architecture: a
# tensor missing ("check_tensor_dims: tensor 'blk.0.ssm_beta.weight' not found", from a file made by
# a newer llama.cpp for an architecture this one knows in an older form), or of another shape.
_TENSOR_SET_DIFFERS = ("missing tensor", "check_tensor_dims", "has wrong shape", "wrong number of tensors")


# A GPU asked for that the machine does not have. The ladder changes context, layers and batch, never
# the device, so it re-issued the same load three or four times.
_NO_SUCH_DEVICE = ("invalid value for main_gpu", "available devices: 0")


def is_retryable_load_failure(log_lines) -> bool:
    """Whether retrying with different ctx/layers/batch could ever succeed.

    The adaptive ladder tried thirteen combinations against a model whose
    tensor set this build cannot read, failing identically every time and
    emitting a spurious sampler traceback on each one. Only resource failures
    change with the settings; a missing tensor, an unknown architecture and a
    corrupt file are properties of the file and the build, and no amount of
    reducing the context will alter them.

    Unknown failures are treated as retryable, so an unrecognised transient
    still gets its retries -- the ladder only stops when we are sure.
    """
    text = "\n".join(str(l) for l in (log_lines or [])).lower()
    if not text:
        return True
    terminal = ("unknown model architecture",
                "unsupported model architecture", "invalid magic",
                "not a valid gguf", "wrong magic", "unexpected eof",
                "no such file", "failed to open") + _NEWER_THAN_RUNTIME + _NO_SUCH_DEVICE + _TENSOR_SET_DIFFERS
    if any(k in text for k in terminal):
        return False
    return True


# A model too new for the runtime usually means "upgrade llama-cpp-python". In a frozen build it's
# more specific: the GPU pack shadows a newer bundled runtime that would read the model, so the
# remedy is a switch, not an install. Say that.
MIN_MODERN_ARCH_VERSION = (0, 3, 30)


def installed_llama_version() -> str:
    try:
        import importlib.metadata as _md
        return str(_md.version("llama-cpp-python"))
    except Exception:
        # a packaged app carries no package metadata: the version is the module's own, read next
        log.debug("llama-cpp-python has no package metadata here; its module gives the version")
    try:
        import llama_cpp
        return str(getattr(llama_cpp, "__version__", "") or "")
    except Exception:
        return ""


def installed_llama_version_tuple() -> tuple:
    return _version_tuple(installed_llama_version())


def architecture_requires_modern_runtime(arch: str) -> bool:
    """True when this GGUF architecture needs llama-cpp-python >= MIN_MODERN_ARCH_VERSION.

    Classification is by architecture string from the file header — not by
    filename — so redistribution to unknown future models stays honest.
    """
    if not arch or arch == "unknown":
        return False
    low = arch.lower()
    legacy = (
        "llama", "llama2", "llama3", "mistral", "gemma", "gemma2", "phi", "phi3",
        "qwen2", "qwen2vl", "stablelm", "gpt2", "falcon", "starcoder", "gptneox",
        "mpt", "bert", "nomic-bert",
    )
    if low in legacy or any(low.startswith(p + "-") for p in legacy):
        return False
    modern_markers = (
        "nemotron", "mamba", "ssm", "qwen3", "qwen35", "deepseek_v3", "gemma3n",
        "ernie4", "granitehybrid", "gpt-oss", "gpt_oss", "gptoss", "mxfp4",
    )
    if any(m in low for m in modern_markers):
        return True
    if "moe" in low and "llama" not in low:
        return True
    return False


def is_draft_only_gguf(model_path, arch: Optional[str] = None) -> bool:
    """True when the file is a speculative-decoding *draft* head, not a chat LM.

    Draft GGUFs (EAGLE / Medusa / DFlash / DSpark, …) cannot answer chat prompts
    alone — llama.cpp rejects them (`dflash-draft`) or they produce garbage if
    somehow forced. Detect by architecture first, then filename markers.
    """
    low_arch = str(arch or gguf_architecture(model_path) or "").lower().strip()
    if low_arch:
        if low_arch in {"dflash-draft", "eagle", "medusa", "speculative"}:
            return True
        if low_arch.endswith("-draft") or low_arch.startswith("draft-"):
            return True
        if "dflash" in low_arch or "dspark" in low_arch:
            return True
    name = Path(str(model_path)).name.lower()
    name_markers = (
        "dflash-draft", "dflash_draft", "-dspark", "_dspark", "dspark-",
        "-eagle-", "_eagle_", "-medusa", "_medusa",
        "-draft.gguf", "_draft.gguf", ".draft.gguf",
    )
    return any(m in name for m in name_markers)


# What a file with no tokenizer makes, told by the words of its own metadata: its architecture, the names of
# its keys and the model classes a configuration it carries names. Video first: a speech model's keys speak of
# frames too, and an audio-video model is a video model.
_KIND_BY_ITS_WORDS = (
    ("a video model", re.compile(r"video|3d|temporal", re.I)),
    ("a speech or audio model", re.compile(r"audio|codec|speech|vocoder|sample_rate", re.I)),
    ("an image model", re.compile(r"image|unet|vae|diffusion", re.I)),
    ("an embedding model", re.compile(r"contrastive|embedder", re.I)),
)


def _kind_without_tokenizer(arch: str, md: dict) -> str:
    words = [arch] + [str(k) for k in md] + [
        c for v in md.values() if isinstance(v, str) for c in re.findall(r'"_class_name"\s*:\s*"([^"]+)"', v)]
    said = " ".join(words)
    for kind, pattern in _KIND_BY_ITS_WORDS:
        if pattern.search(said):
            return kind
    return "an image, video or audio model"


def not_a_chat_model(model_path, arch: Optional[str] = None, metadata: Optional[dict] = None) -> str:
    """What a GGUF is when it cannot hold a conversation, read from the file's own metadata: a
    speculative-decoding draft head, a vision projector (architecture "clip", used beside its
    language model), a model with no tokenizer (it makes or reads pictures, video or sound), or an
    embedding or classifier model (it pools its output into one vector, under whatever key its
    architecture keeps it). "" for a chat model."""
    arch = str(arch or gguf_architecture(model_path) or "").lower()
    if is_draft_only_gguf(model_path, arch):
        return "a draft model for speculative decoding"
    md = metadata if metadata is not None else (gguf_metadata(model_path) or {})
    if arch == "clip" or any(str(k).startswith("clip.") for k in md):
        return "a vision projector, used beside its language model"
    if md and not any(str(k).startswith("tokenizer.") for k in md):
        return f"{_kind_without_tokenizer(arch, md)}, not a language model: it has no tokenizer"
    for key, value in md.items():
        if str(key).startswith(f"{arch}.") and str(key).endswith("pooling_type"):
            try:
                if int(value or 0) > 0:
                    return "an embedding or classifier model: it pools its output into one vector, it does not write replies"
            except (TypeError, ValueError):
                log.debug("pooling type unreadable", exc_info=True)
    return ""


def not_a_chat_model_message(model_path, arch: Optional[str] = None) -> str:
    """The answer for a file chosen as the model to talk to that cannot be one: what it is, and what to
    choose instead. "" for a chat model."""
    a = str(arch or gguf_architecture(model_path) or "unknown")
    what = not_a_chat_model(model_path, a)
    if not what:
        return ""
    if is_draft_only_gguf(model_path, a):
        return draft_only_load_message(model_path, a)
    name = Path(str(model_path)).name
    if what.startswith("a vision projector"):
        tail = (" Choose the language model it belongs to: ELI pairs a projector with its model by itself "
                "when both are in the same folder.")
    else:
        tail = " ELI talks through a language model: choose one of those."
    return f"{name} (architecture '{a}') is {what}.{tail}"


# The first four bytes of llama.cpp's formats before GGUF (2023): ggml, ggmf, ggjt and the LoRA ggla, as their
# little-endian magic numbers are written.
_OLD_GGML_MAGIC = frozenset((b"lmgg", b"fmgg", b"tjgg", b"algg", b"ggml", b"ggmf", b"ggjt", b"ggla"))


def old_ggml_message(model_path) -> str:
    """What to do with a model in llama.cpp's format from before GGUF, which no llama.cpp of today reads; "" for any
    other file. It is no truncated or broken GGUF, as a file with the wrong magic was said to be."""
    try:
        with open(str(model_path), "rb") as f:
            magic = f.read(4)
    except OSError:
        return ""
    if magic not in _OLD_GGML_MAGIC:
        return ""
    return (f"{Path(str(model_path)).name} is a GGML file, llama.cpp's format from before GGUF, which this llama.cpp "
            "no longer reads. Download the model's GGUF version, or convert this file with llama.cpp's "
            "convert_llama_ggml_to_gguf.py.")


def draft_only_load_message(model_path, arch: Optional[str] = None) -> str:
    name = Path(str(model_path)).name
    a = str(arch or gguf_architecture(model_path) or "unknown")
    return (
        f"{name} (architecture '{a}') is a speculative-decoding draft model, not a "
        "standalone chat model. Pick a full GGUF (e.g. Qwen / Gemma / Llama / SmolLM) "
        "for the main assistant. Draft heads are only used with a matching target model "
        "in a speculative-decoding setup."
    )


def preflight_gguf_model(model_path) -> Optional[str]:
    """Return a user-facing load failure message before calling llama.cpp, else None."""
    p = Path(str(model_path))
    if not p.is_file():
        return None
    old = old_ggml_message(p)
    if old:
        return old
    arch = gguf_architecture(p) or "unknown"
    said = not_a_chat_model_message(p, arch)    # a video, speech or image model is never llama.cpp's to refuse
    if said:
        return said
    if installed_llama_version_tuple() >= MIN_MODERN_ARCH_VERSION:
        return None
    if not architecture_requires_modern_runtime(arch):
        return None
    fake_log = [f"error loading model: unknown model architecture: '{arch}'"]
    return explain_load_failure(ValueError("preflight"), fake_log, p)


def _active_llama_is_gpu_pack() -> "tuple[bool, str]":
    """(is_the_gpu_pack, version) for the llama_cpp actually imported."""
    try:
        import llama_cpp
        path = str(getattr(llama_cpp, "__file__", "") or "")
    except Exception:
        return False, ""
    ver = ""
    try:
        import importlib.metadata as _md
        ver = _md.version("llama-cpp-python")
    except Exception:
        # Not fatal: a GPU pack is a plain directory on sys.path and may carry
        # no installed-distribution metadata at all, which is exactly why the
        # dist-info path regex below exists as the fallback.
        log.debug("llama-cpp-python version not readable from metadata", exc_info=True)
    if not ver:
        import re as _re
        m = _re.search(r"llama_cpp_python-([0-9.]+)\.dist-info", path)
        if m:
            ver = m.group(1)
    return ("runtime/gpu" in path.replace("\\", "/")), ver


def _version_tuple(ver: str) -> tuple:
    out = []
    for part in str(ver or "").split("."):
        try:
            out.append(int(part))
        except ValueError:
            break
    return tuple(out)


def gpu_pack_is_too_old() -> bool:
    """True when the ACTIVE runtime is the GPU pack and it predates the
    architectures current models use."""
    is_pack, ver = _active_llama_is_gpu_pack()
    if not is_pack or not ver:
        return False
    return _version_tuple(ver) < MIN_MODERN_ARCH_VERSION


def deactivate_gpu_pack() -> bool:
    """Unload the GPU pack so the BUNDLED llama_cpp is used instead.

    Returns True when a pack was active and has been removed. The caller is
    expected to retry the load immediately: the bundled runtime is newer than
    any pack the wheel indexes publish, so it reads architectures the pack
    cannot.

    Removing it from sys.path is not enough on its own -- the already-imported
    module object would keep serving from sys.modules -- so both are cleared.
    """
    import sys as _sys

    pack_paths = [q for q in _sys.path
                  if "runtime/gpu" in str(q).replace("\\", "/")]
    if not pack_paths:
        return False
    for q in pack_paths:
        try:
            _sys.path.remove(q)
        except ValueError:
            continue
    for name in [k for k in list(_sys.modules)
                 if k == "llama_cpp" or k.startswith("llama_cpp.")]:
        _sys.modules.pop(name, None)
    log.warning(
        "[GPU-PACK] deactivated for this process: it cannot read this model's "
        "architecture. Falling back to the bundled runtime (CPU) so the model "
        "loads."
    )
    return True


def _runtime_note() -> str:
    """The installed llama-cpp-python version, so a version-shaped failure names
    the version. Architecture support moves with the runtime, and "upgrade it"
    is not actionable without knowing what is installed."""
    try:
        import importlib.metadata as _md
        return f", llama-cpp-python {_md.version('llama-cpp-python')}"
    except Exception:
        log.debug("could not read llama-cpp-python version", exc_info=True)
        return ""


def _newer_than_runtime(what: str, hint: str) -> str:
    """The answer for a file made for a newer llama.cpp than this ELI's, said once for every way it
    shows. ELI's llama.cpp is part of ELI (a pinned build that is not on PyPI, bundled in the packaged
    app, and the GPU pack made from the same version): upgrading it with pip is not a remedy, a newer
    ELI is."""
    if gpu_pack_is_too_old():
        _is_pack, _pv = _active_llama_is_gpu_pack()
        return ("could not load: the active runtime is the downloaded GPU pack "
                f"(llama-cpp-python {_pv}), which predates this model.{hint} This build also ships a NEWER "
                "runtime that can read it, so the quickest fix is to run once with the pack disabled:\n"
                "    ELI_DISABLE_GPU_PACK=1 <the ELI command you used>\n"
                "  That runs on CPU (slower) but loads the model. For GPU speed the pack itself has to be "
                "rebuilt against a newer llama.cpp.")
    return (f"cannot run on this ELI: its llama.cpp (llama-cpp-python {installed_llama_version() or 'of unknown version'}) "
            f"{what}.{hint} The file was made by a newer llama.cpp; an ELI release with a newer llama.cpp "
            "may run it. Choose another model, or a copy of this one converted for this llama.cpp.")


def explain_load_failure(exc: BaseException, log_lines, model_path,
                         *, gpu_layers: Optional[int] = None) -> str:
    """A sentence saying what went wrong and what to do about it.

    Classification is by what llama.cpp reported, not by model name, so it
    applies to any GGUF including ones released after this code was written.
    """
    text = "\n".join(str(l) for l in (log_lines or []))
    low = text.lower()
    name = Path(str(model_path)).name
    arch = gguf_architecture(model_path) or ""
    if not arch:                         # the header unread: llama.cpp names it when it refuses it
        said = re.search(r"model architecture: '([^']+)'", text)
        arch = said.group(1) if said else "unknown"
    from eli.core.gguf_sizes import missing_parts, model_parts
    absent = missing_parts(model_path)
    if absent and len(model_parts(model_path)) > 1:
        return f"{name} is split into parts and these are missing beside it: {', '.join(absent)}. Download them to the same folder."

    # The precise llama.cpp line, if it emitted one.
    detail = ""
    for line in text.splitlines():
        if "error loading model" in line.lower() or "error:" in line.lower():
            detail = line.strip()
            break

    def _msg(body: str) -> str:
        tail = f"\n  llama.cpp said: {detail}" if detail else ""
        # an answer that names this ELI's llama.cpp itself does not name it twice
        note = "" if "llama-cpp-python" in body else _runtime_note()
        return f"{name} (architecture '{arch}'{note}) {body}{tail}"

    if any(k in low for k in _NO_SUCH_DEVICE):
        # Not the model: it was blamed on the architecture before, and the line that said so was dropped.
        said = next((l.strip() for l in text.splitlines() if any(k in l.lower() for k in _NO_SUCH_DEVICE)), "")
        return (f"{name} could not load because llama.cpp was asked for a GPU this machine does not have"
                + (f" ({said})" if said else "") + ". Set the compute mode to CPU in Settings, or install "
                "the GPU's driver and runtime.")
    if any(k in low for k in _TENSOR_SET_DIFFERS):
        missing = ""
        for line in text.splitlines():
            m = re.search(r"tensor '([^']+)'", line) if any(k in line.lower() for k in _TENSOR_SET_DIFFERS) else None
            if m:
                missing = m.group(1)
                break
            if "missing tensor" in line.lower():
                missing = line.split("missing tensor", 1)[1].strip(" :'\"")
                break
        hint = ""
        if any(k in missing.lower() for k in ("ssm_", "mamba", "conv1d")):
            hint = (" The tensor is a state-space (Mamba/SSM) layer's, so this is a "
                    "hybrid attention+SSM model whose tensor layout this llama.cpp predates.")
        return _msg(_newer_than_runtime(
            f"reads the '{arch}' architecture with another set of tensors than this file has"
            + (f" ({missing})" if missing else ""), hint))
    if any(k in low for k in _NEWER_THAN_RUNTIME):
        return _msg(_newer_than_runtime("cannot read how the file describes the model (its settings are "
                                        "stored in a newer form)", ""))
    if "unknown model architecture" in low or "unsupported model architecture" in low:
        if is_draft_only_gguf(model_path, arch):
            return draft_only_load_message(model_path, arch)
        return _msg(_newer_than_runtime(f"does not know the '{arch}' architecture", ""))
    if any(k in low for k in ("out of memory", "cudamalloc", "failed to allocate",
                              "unable to allocate", "oom")):
        if (gpu_layers or 0) > 0:
            return _msg("ran out of VRAM while loading. Lower the GPU layers or the context size in "
                        "Settings, close what else is using the VRAM, or use a smaller quantisation.")
        # on the processor alone there are no GPU layers to lower
        return _msg("ran out of RAM while loading. Close what else is using the RAM, lower the context "
                    "size in Settings, or use a smaller quantisation.")
    if any(k in low for k in ("invalid magic", "not a valid gguf", "wrong magic",
                              "unexpected eof", "file too small")):
        old = old_ggml_message(model_path)
        if old:
            return old
        return _msg(
            "is not a valid GGUF — the download is truncated or corrupt. Delete it and "
            "fetch it again, and check the file size against the source."
        )
    if "unsupported" in low or "not supported" in low:
        return _msg("could not load: llama.cpp reported an unsupported feature in this file.")
    return _msg(f"could not load. Underlying error: {type(exc).__name__}: {exc}")


__all__ = ["ModelLoadError", "deactivate_gpu_pack", "harden_llama_destructor",
           "GGUFModelProfile", "gguf_architecture", "gguf_metadata",
           "gguf_model_profile", "architecture_requires_modern_runtime",
           "installed_llama_version", "installed_llama_version_tuple",
           "preflight_gguf_model", "is_draft_only_gguf", "not_a_chat_model", "not_a_chat_model_message", "old_ggml_message",
           "draft_only_load_message",
           "gpu_pack_is_too_old", "MIN_MODERN_ARCH_VERSION",
           "capture_llama_log", "explain_load_failure",
           "is_retryable_load_failure", "kv_cache_refused", "llama_accepts"]
