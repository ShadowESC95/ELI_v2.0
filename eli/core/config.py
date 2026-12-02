"""
Configuration manager for ELI - thin shim over runtime_settings.

All reads/writes go through eli.core.runtime_settings which reads and writes
a single canonical settings.json. Legacy key names are mapped on the fly so
old callers keep working, but the on-disk file uses canonical names only.

Canonical key mapping (legacy -> canonical):
  gguf_n_ctx       -> n_ctx
  gguf_n_gpu_layers-> n_gpu_layers
  gguf_n_batch     -> batch_size
  num_predict      -> max_tokens
  gguf_model_path  -> model_path
  n_batch          -> batch_size
"""

from typing import Optional
import os
import sys
import json

from eli.core.runtime_settings import (
    load_settings as _rs_load,
    save_settings as _rs_save,
    _settings_file as _rs_file,
)
from eli.core.paths import (
    gguf_models_dir,
    models_dir as _paths_models_dir,
    project_root,
    resolve_runtime_path,
)
from eli.utils.log import get_logger

log = get_logger(__name__)


def _running_under_pytest() -> bool:
    if os.getenv("PYTEST_CURRENT_TEST"):
        return True
    return "pytest" in sys.modules


# Exposed for back-compat with any caller that reads the path directly.
CONFIG_PATH = _rs_file()


# Legacy -> canonical key translation for get/set.
_KEY_ALIASES = {
    "gguf_n_ctx": "n_ctx",
    "gguf_n_gpu_layers": "n_gpu_layers",
    "gguf_n_batch": "batch_size",
    "n_batch": "batch_size",
    "num_predict": "max_tokens",
    "gguf_model_path": "model_path",
}


def _canonical(key: str) -> str:
    return _KEY_ALIASES.get(key, key)


def get(key: str, default=None):
    """Read a config value. Legacy key names transparently mapped to canonical."""
    try:
        s = _rs_load()
        return s.get(_canonical(key), default)
    except Exception:
        return default


def set(key: str, value):
    """Write a config value. Legacy key names transparently mapped to canonical."""
    try:
        _rs_save({_canonical(key): value})
        return True
    except Exception:
        return False


def delete(key: str):
    """Delete a config key from settings.json."""
    try:
        settings_file = _rs_file()
        if not settings_file.exists():
            return False
        data = json.loads(settings_file.read_text(encoding="utf-8"))
        ck = _canonical(key)
        if ck in data:
            del data[ck]
            # settings may hold secrets — write born-0600, never world-readable.
            from eli.core.secure_io import secure_write_text as _secure_write
            _secure_write(settings_file, json.dumps(data, indent=2, ensure_ascii=False), mode=0o600)
            return True
    except Exception:
        log.debug("suppressed exception", exc_info=True)
    return False


def list_keys():
    """List all top-level keys in settings.json."""
    try:
        return list(_rs_load().keys())
    except Exception:
        return []


# ---------- Web automation ----------

def set_web_headless(headless: bool):
    set("web_headless", bool(headless))


def get_web_headless() -> bool:
    return bool(get("web_headless", True))


# ---------- Model discovery ----------

ROOT = project_root()
MODEL_DIR = gguf_models_dir()


def get_model_dir():
    env = os.getenv("ELI_MODELS_DIR")
    if env:
        return resolve_runtime_path(env)
    return _paths_models_dir()


def get_available_gguf_models():
    d = get_model_dir()
    if not d.exists():
        return []
    return sorted(d.rglob("*.gguf"))


def get_default_gguf_model():
    env = os.getenv("ELI_GGUF_MODEL_PATH")
    if env:
        p = resolve_runtime_path(env)
        if p.exists():
            return str(p)
    name = os.getenv("ELI_GGUF_MODEL")
    if name:
        p = get_model_dir() / name
        if p.exists():
            return str(p)
    models = get_available_gguf_models()
    if models:
        return str(models[0])
    return None


# ---------- GGUF parameters (canonical + legacy getter/setter names) ----------

def set_gguf_model_path(path: str):
    set("model_path", path)


def get_gguf_model_path() -> Optional[str]:
    env = os.getenv("ELI_GGUF_MODEL_PATH")
    if env:
        p = resolve_runtime_path(env)
        if p.exists():
            return str(p)
    models_dir = os.getenv("ELI_MODELS_DIR")
    model_name = os.getenv("ELI_GGUF_MODEL")
    if models_dir and model_name:
        return str((resolve_runtime_path(models_dir) / model_name).resolve())
    v = get("model_path")
    if v:
        return str(resolve_runtime_path(str(v)))
    try:
        from eli.core.paths import PATHS
        model = PATHS.model
        # none configured is None: str(None) read as a file named "None", whose folder was the one ELI
        # was started in, and vision searched every folder under it for GGUFs before the window opened
        return str(model) if model else None
    except Exception:
        return None


def set_gguf_n_gpu_layers(layers: int):
    set("n_gpu_layers", int(layers))


def get_gguf_n_gpu_layers() -> int:
    env = os.getenv("ELI_GGUF_N_GPU_LAYERS") or os.getenv("ELI_N_GPU_LAYERS")
    if env is not None:
        try:
            return int(env)
        except Exception:
            log.debug("suppressed exception", exc_info=True)
    return int(get("n_gpu_layers", -1))        # -1: every layer, llama.cpp's own value


def set_gguf_n_ctx(ctx: int):
    set("n_ctx", int(ctx))


def get_gguf_n_ctx() -> int:
    """The operator's context (env, then settings); 0 / unset is auto, sized for the configured
    model on this machine. 0 only when there is no model to size for."""
    for raw in (os.getenv("ELI_GGUF_N_CTX"), os.getenv("ELI_N_CTX"), get("n_ctx", 0)):
        try:
            value = int(raw or 0)
        except (TypeError, ValueError):
            log.debug("ignoring a non-numeric n_ctx: %r", raw)
            continue
        if value > 0:
            return value
    try:
        from eli.core.hardware_profile import auto_ctx_for
        return int(auto_ctx_for(get_gguf_model_path()) or 0)
    except Exception:
        log.debug("auto context unavailable", exc_info=True)
        return 0


def set_gguf_n_batch(batch: int):
    set("batch_size", int(batch))


def get_gguf_n_batch() -> int:
    env = os.getenv("ELI_GGUF_N_BATCH") or os.getenv("ELI_BATCH_SIZE")
    if env is not None:
        try:
            return int(env)
        except Exception:
            log.debug("suppressed exception", exc_info=True)
    return int(get("batch_size", 512))


# ---------- Persona (delegates to canonical persona authority) ----------

def set_persona(text: str):
    try:
        from eli.cognition.persona import write_base_persona
        write_base_persona(text)
        return
    except Exception:
        log.debug("suppressed exception", exc_info=True)
    set("eli_persona", text)


DEFAULT_PERSONA = ("You are ELI, a local reasoning and automation assistant. "
                   "Be direct, accurate, grounded, privacy-preserving, and useful.")


def get_persona() -> str:
    try:
        from eli.cognition.persona import get_persona as _get_persona
        val = (_get_persona() or "").strip()
        if val:
            return val
    except Exception:
        log.debug("suppressed exception", exc_info=True)
    return get("eli_persona", DEFAULT_PERSONA)


def get_eli_persona() -> str:
    return get_persona()


# ---------- Generation parameters ----------

def set_temperature(value: float):
    set("temperature", float(value))


def get_temperature() -> float:
    cur = get("temperature", None)
    if cur is not None:
        try:
            return float(cur)
        except Exception:
            log.debug("suppressed exception", exc_info=True)
    env = os.getenv("ELI_TEMP") or os.getenv("ELI_TEMPERATURE")
    if env:
        try:
            return float(env)
        except Exception:
            log.debug("suppressed exception", exc_info=True)
    return 0.55


def set_top_p(value: float):
    set("top_p", float(value))


def get_top_p() -> float:
    return float(get("top_p", 0.9))


def set_top_k(value: int):
    set("top_k", int(value))


def get_top_k() -> int:
    return int(get("top_k", 40))


def set_repeat_penalty(value: float):
    set("repeat_penalty", float(value))


def get_repeat_penalty() -> float:
    return float(get("repeat_penalty", 1.15))


def set_num_predict(value: int):
    set("max_tokens", int(value))


def get_num_predict() -> int:
    cur = get("max_tokens", None)
    if cur is not None:
        try:
            return int(cur)
        except Exception:
            log.debug("suppressed exception", exc_info=True)
    env = os.getenv("ELI_NUM_PREDICT") or os.getenv("ELI_MAX_TOKENS")
    if env:
        try:
            return int(env)
        except Exception:
            log.debug("suppressed exception", exc_info=True)
    return 2048


# ---------- Threads ----------

def get_n_threads() -> int:
    env = os.getenv("ELI_GGUF_THREADS") or os.getenv("ELI_N_THREADS") or os.getenv("ELI_CPU_THREADS")
    if env:
        try:
            return int(env)
        except Exception:
            log.debug("suppressed exception", exc_info=True)
    cur = get("n_threads", None)
    if cur is not None:
        try:
            if int(cur) > 0:
                return int(cur)
        except Exception:
            log.debug("suppressed exception", exc_info=True)
    from eli.core.hardware_profile import recommend_cpu_threads   # auto: the one thread rule
    return int(recommend_cpu_threads())


def set_n_threads(n: int) -> None:
    set("n_threads", int(n))


# ---------- Network / offline policy ----------

_OFFLINE_VALUES_UNREAD: dict = {}        # values said once (this module's set() is the setter)


def network_allowed() -> bool:
    """Return True only if networked features are explicitly enabled.

    Defaults OFF so ELI's 'fully offline' claim is true out of the box. Opt-in via settings
    (network_enabled=true) or ELI_OFFLINE set to an explicit false: 0, false, no or off.
    ELI_OFFLINE=1 (true, yes, on) keeps ELI offline whatever the setting says. Any other value, an
    empty one included, is read as unset. Every value but 1, true and yes used to turn the network
    on, an empty ELI_OFFLINE= and a misspelt one among them.
    """
    env = (os.getenv("ELI_OFFLINE") or "").strip().lower()
    if env in ("0", "false", "no", "off"):
        return True
    if env in ("1", "true", "yes", "on"):
        return False
    if env and env not in _OFFLINE_VALUES_UNREAD:
        _OFFLINE_VALUES_UNREAD[env] = True
        log.warning("ELI_OFFLINE=%r is neither on (1, true, yes, on) nor off (0, false, no, off); "
                    "the network setting decides", env)
    return bool(get("network_enabled", False))


# ---------- Safe mode ----------

def safe_mode() -> bool:
    """True when ELI was started in safe mode: ELI_SAFE_MODE=1, which `scripts/eli_startup.sh
    --safe-mode` (RUN_ELI.sh --safe-mode) sets. Nothing starts on its own (background_start_allowed):
    no daemon, loop or scheduler, no plugin code, and no job or reminder restored from an earlier
    session, so a fault in that work can be told apart from ELI itself. What the user starts in the
    session still runs: a plugin enabled, the daemon started, a job or reminder set; MCP servers
    start only when one of their tools is used, as always."""
    return (os.getenv("ELI_SAFE_MODE") or "").strip().lower() in ("1", "true", "yes", "on")


# What safe mode has held back so far, by name: each is logged once. (This module's own set() is
# the settings setter, so it is a dict.)
_HELD_BACK: dict = {}


def background_start_allowed(what: str) -> bool:
    """Whether ELI may start `what` at start-up: work that then runs on its own (a daemon, a loop,
    a scheduler, a warm-up, plugin code, the jobs and reminders restored from an earlier session).
    Every such starter asks here, so safe mode holds all of them back from this one place; each
    one held back is logged once, by name."""
    if not safe_mode():
        return True
    if what not in _HELD_BACK:
        _HELD_BACK[what] = True
        log.info("Safe mode (ELI_SAFE_MODE=1): %s not started", what)
    return False
