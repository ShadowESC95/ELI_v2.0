"""Whether each graphics card here gives the answers the processor gives, found out once per engine build and driver.

A card can load a model, take every layer and write nonsense, or end the program at its first word: AMD cards in Intel
Macs do both under Metal, and give gibberish through Vulkan with flash attention on. No list of cards is ever complete,
so the card is asked: a model of under a megabyte, quantised the way chat models are, runs on the processor and on each
card, with and without flash attention, in a process of its own, for a card that ends the program ends that one. An
answer may differ from the processor's by less than the quantising itself changed it. What a card fails is not used.
"""
from __future__ import annotations

import ctypes
import functools
import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Tuple

from eli.utils.jsonio import read_json_dict, write_json
from eli.utils.log import get_logger

log = get_logger(__name__)

RIGHT, WRONG, ENDED, UNKNOWN = "right", "wrong", "ended the program", "unknown"
PLAIN, FLASH = "plain", "flash"
_CONTEXT, _READ, _WRITTEN = 256, 96, 8


# ── in the process that asks the cards ────────────────────────────────────────────────────────────

def _quantised(plain: Path, out: Path) -> Path:
    import llama_cpp
    p = llama_cpp.llama_model_quantize_default_params()
    p.ftype, p.nthread = llama_cpp.LLAMA_FTYPE_MOSTLY_Q4_K_M, 1
    if llama_cpp.llama_model_quantize(str(plain).encode(), str(out).encode(), ctypes.byref(p)) != 0:
        raise RuntimeError("the engine could not quantise the test model")
    return out


def _answers(model: Path, *, card: Optional[int] = None, flash: bool = False):
    """What the model says after each word: a text read as one batch, then word by word (other kernels)."""
    import llama_cpp
    import numpy as np
    where = (dict(n_gpu_layers=0, offload_kqv=False, op_offload=False) if card is None else
             dict(n_gpu_layers=-1, main_gpu=card, split_mode=llama_cpp.LLAMA_SPLIT_MODE_NONE))
    llm = llama_cpp.Llama(model_path=str(model), n_ctx=_CONTEXT, n_batch=_READ, logits_all=True, flash_attn=flash,
                          verbose=False, **where)
    said = [int(t) for t in np.random.default_rng(2).integers(3, 259, _READ + _WRITTEN)]
    llm.eval(said[:_READ])
    for token in said[_READ:]:
        llm.eval([token])
    got = np.array(llm._scores[:len(said)], dtype="f8")
    llm.close()
    return got


def alike(a, b) -> float:
    """The least alike pair of two runs' answers: 1 the same, 0 unrelated, -1 when one holds no numbers."""
    import numpy as np
    if a.shape != b.shape or not (np.isfinite(a).all() and np.isfinite(b).all()):
        return -1.0
    a, b = a - a.mean(1, keepdims=True), b - b.mean(1, keepdims=True)
    size = np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1)
    return float(((a * b).sum(1) / np.where(size == 0, 1, size)).min())


def _say(**line: Any) -> None:
    print("card-check " + json.dumps(line), flush=True)


def main(pack: str = "", done: Sequence[str] = ()) -> int:
    """Run every card not in `done` ("0 plain"), each step said before it starts and when it is over."""
    from eli.core import gguf_file, gpu_pack_runtime, load_plan
    if pack:
        gpu_pack_runtime._import_gpu_pack_module().preload_native_libs(pack)
        sys.path.insert(0, pack)
        import llama_cpp  # noqa: F401 - before anything can choose the installed pack
    cards = load_plan.listed()
    _say(cards=[_name(c) for c in cards])
    if not cards:
        return 0
    with tempfile.TemporaryDirectory(prefix="eli-card-") as folder:
        plain = gguf_file.tiny_llama(Path(folder) / "plain.gguf", width=256, layers=2, heads=8, kv_heads=4, spread=0.08)
        small = _quantised(plain, Path(folder) / "small.gguf")
        right = _answers(small)
        least = alike(_answers(plain), right)
        for card in cards:
            for way in (PLAIN, FLASH):
                step = f"{card.index} {way}"
                if step in done:
                    continue
                _say(step=step)
                try:
                    near = alike(right, _answers(small, card=card.index, flash=way == FLASH))
                    _say(step=step, got=RIGHT if near > least else WRONG, alike=round(near, 5), least=round(least, 5))
                except Exception as err:
                    # a model that could not be placed says nothing of the card's answers; a word it could not work out does
                    said = f"{type(err).__name__}: {err}"[:300]
                    _say(step=step, got=WRONG if "llama_decode" in said else UNKNOWN, why=said)
    return 0


# ── asking ────────────────────────────────────────────────────────────────────────────────────────

_CHILD = ("import sys; sys.path.insert(0, {root!r}); from eli.core import card_check; "
          "raise SystemExit(card_check.main({pack!r}, {done!r}))")


def ask(pack: str = "", *, timeout_s: float = 180.0, child: str = "") -> Tuple[Optional[Dict[str, Dict[str, str]]], str]:
    """Ask every card now, with the engine this process would use or the pack in the folder `pack`: ({card: {way: what
    it did}}, what the process last said), None for the cards when the engine did not start. A process that ends in the
    middle of a step is started again for the steps after it, and that step is asked a second time first: a card with
    no memory left for a moment ends a program too."""
    root = str(Path(__file__).resolve().parents[2])
    env = {k: v for k, v in os.environ.items() if not (pack and k == "ELI_DISABLE_GPU_PACK")}
    cards: Optional[list] = None
    got: Dict[str, str] = {}
    ended: Dict[str, int] = {}
    until = time.monotonic() + timeout_s
    while True:
        code = (child or _CHILD).format(root=root, pack=str(pack), done=sorted(got))
        running, over = "", False
        try:
            out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, errors="replace",
                                 timeout=max(1.0, until - time.monotonic()), env=env)
            text, over, tail = out.stdout or "", out.returncode == 0, (out.stderr or "").strip()[-800:]
        except subprocess.TimeoutExpired as late:
            text, tail = late.stdout or "", f"no answer in {timeout_s:.0f} s"
            text = text.decode("utf-8", "replace") if isinstance(text, bytes) else text
        for line in text.splitlines():
            if not line.startswith("card-check "):
                continue
            said = json.loads(line.split(" ", 1)[1])
            cards = said.get("cards", cards)
            running = said["step"] if "step" in said and "got" not in said else ""
            if "got" in said:
                got[said["step"]] = said["got"]
            log.debug("[CARD] %s", line)
        if over or not running or time.monotonic() >= until:
            break
        ended[running] = ended.get(running, 0) + 1
        if ended[running] > 1:
            got[running] = ENDED
            log.debug("[CARD] step %s ended the test twice: %s", running, tail)
    if cards is None:
        return None, tail
    return {name: {way: got.get(f"{i} {way}", UNKNOWN) for way in (PLAIN, FLASH)} for i, name in enumerate(cards)}, tail


# ── what is remembered ────────────────────────────────────────────────────────────────────────────

def _name(card: Any) -> str:
    return f"{card.name} {card.description}".strip()


def _file() -> Path:
    from eli.core.paths import get_paths
    return Path(get_paths().artifacts_dir) / "card_check.json"


def _drivers() -> str:
    """The graphics drivers here, by the driver's own files; on Windows by its registry, on a Mac by the system's version."""
    said = [platform.version()]
    if sys.platform == "win32":
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Class"
                                                       r"\{4d36e968-e325-11ce-bfc1-08002be10318}") as display:
            for i in range(winreg.QueryInfoKey(display)[0]):
                try:
                    with winreg.OpenKey(display, winreg.EnumKey(display, i)) as card:
                        said.append(str(winreg.QueryValueEx(card, "DriverVersion")[0]))
                except OSError:
                    continue
    for file in (Path("/proc/driver/nvidia/version"), *sorted(Path("/usr/share/vulkan/icd.d").glob("*.json"))):
        if file.is_file():
            said.append(file.read_text(encoding="utf-8", errors="replace") + str(file.suffix and file.stat().st_mtime_ns))
    return "|".join(said)


@functools.lru_cache(maxsize=None)
def _key(package_dir: Path) -> str:
    """This engine build with these drivers: another of either is asked again."""
    from eli.core.llama_cpu_compat import runtime_identity
    try:
        drivers = _drivers()
    except OSError:
        log.debug("card_check: the drivers could not be told", exc_info=True)
        drivers = platform.version()
    return hashlib.sha1(f"{runtime_identity(Path(package_dir).resolve())}|{drivers}".encode()).hexdigest()


@functools.lru_cache(maxsize=None)
def _remembered(key: str) -> Dict[str, Any]:
    saved = read_json_dict(_file())
    return saved["cards"] if saved.get("key") == key and isinstance(saved.get("cards"), dict) else {}


def _remember(package_dir: Path, cards: Dict[str, Any]) -> None:
    write_json(_file(), {"key": _key(package_dir), "cards": cards})
    _remembered.cache_clear()


def _engine() -> Path:
    import llama_cpp
    return Path(llama_cpp.__file__).parent


def found(card: Any) -> Dict[str, str]:
    """{"plain": ..., "flash": ...} as this card did, {} when it was never asked."""
    try:
        return _remembered(_key(_engine())).get(_name(card)) or {}
    except Exception:
        log.debug("card_check: nothing is known of this card", exc_info=True)
        return {}


def fails(card: Any, way: str = PLAIN) -> bool:
    return found(card).get(way) in (WRONG, ENDED)


def why_not(card: Any) -> str:
    """Why a card is not used, in a sentence."""
    what = "ended the test" if found(card).get(PLAIN) == ENDED else "gave other answers than the processor"
    return f"{card.description or card.name} is not used: in ELI's test on this computer it {what}"


def how_to_get_it() -> str:
    return ("install ELI again" if sys.platform == "darwin" else
            "install the GPU pack (ELI --install-gpu-pack, or the button in the start-up window), after the card's own driver")


def why_on_the_processor() -> str:
    """For a model that was to use a card and runs without one."""
    from eli.core import load_plan
    cards = load_plan.listed()
    said = " ".join(why_not(c) + "." for c in cards if fails(c))
    if not cards:
        said = f"ELI's engine finds no graphics card it can use: {how_to_get_it()}."
    return "⚠️ This model runs on the processor. " + (said or "It did not fit beside what the graphics card already holds.")


def ensure() -> None:
    """Ask the cards this engine sees when one of them was never asked with this build of it."""
    if (os.environ.get("ELI_CARD_CHECK", "1") or "1").strip().lower() in ("0", "false", "no", "off"):
        return
    from eli.core import load_plan
    cards = load_plan.listed()
    if not cards or all(found(c) for c in cards):
        return
    log.info("[CARD] testing %s once, against the processor's answers", " and ".join(_name(c) for c in cards))
    began = time.monotonic()
    got = ask()[0] or {}
    _remember(_engine(), {_name(c): got.get(_name(c)) or {PLAIN: UNKNOWN, FLASH: UNKNOWN} for c in cards})
    log.info("[CARD] %s (%.0f s)", "; ".join(f"{_name(c)}: {found(c)[PLAIN]}, with flash attention {found(c)[FLASH]}"
                                              for c in cards), time.monotonic() - began)


def pack_fails(pack: str | Path) -> str:
    """Why the GPU pack in this folder is no use here, "" when a card of it answers rightly. What is found is kept, so
    the first model that loads with the pack does not ask again."""
    got, tail = ask(str(pack))
    if got is None:
        return f"it did not start: {tail or 'it said nothing'}"
    _remember(Path(pack) / "llama_cpp", got)
    if any(ways[PLAIN] in (RIGHT, UNKNOWN) for ways in got.values()):
        return ""
    return "; ".join(f"{name}: {ways[PLAIN]}" for name, ways in got.items()) or "it finds no card it can use"


def summary() -> str:
    """What the engine runs on here, a line per card."""
    from eli.core import load_plan
    ensure()
    return "\n".join(why_not(c) if fails(c) else f"{c.description or c.name} is used: it gives the processor's answers"
                     for c in load_plan.listed()) or "no graphics card is used: models run on the processor"


if __name__ == "__main__":
    print(summary())
