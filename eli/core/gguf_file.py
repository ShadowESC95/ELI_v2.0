"""GGUF files written here: the small model the card check runs (eli.core.card_check) and the ones the tests load.
eli.core.gguf_sizes reads them."""
from __future__ import annotations

import struct
from pathlib import Path
from typing import Any, Dict

ALIGNED = 32
_KINDS = {bool: (7, "<?"), int: (4, "<I"), float: (6, "<f")}
_IN_LISTS = {**_KINDS, int: (5, "<i")}


def _text(s: str) -> bytes:
    raw = s.encode("utf-8")
    return struct.pack("<Q", len(raw)) + raw


def _value(v: Any) -> bytes:
    if isinstance(v, str):
        return struct.pack("<I", 8) + _text(v)
    if not isinstance(v, (list, tuple)):
        kind, form = _KINDS[type(v)]
        return struct.pack("<I", kind) + struct.pack(form, v)
    if isinstance(v[0], str):
        return struct.pack("<IIQ", 9, 8, len(v)) + b"".join(map(_text, v))
    kind, form = _IN_LISTS[type(v[0])]
    return struct.pack("<IIQ", 9, kind, len(v)) + b"".join(struct.pack(form, x) for x in v)


def header(meta: Dict[str, Any], tensors: Dict[str, Any] | None = None) -> bytes:
    """A file's head: its values, and per tensor an array of numbers or only a size in bytes."""
    tensors = tensors or {}
    head = [b"GGUF", struct.pack("<IQQ", 3, len(tensors), len(meta)), *(_text(k) + _value(v) for k, v in meta.items())]
    at = 0
    for name, held in tensors.items():
        shape, size = ((held,), held) if isinstance(held, int) else (held.shape, held.nbytes)
        head.append(_text(name) + struct.pack(f"<I{len(shape)}QIQ", len(shape), *reversed(shape), 0, at))
        at += size + -size % ALIGNED
    whole = b"".join(head)
    return whole + b"\0" * (-len(whole) % ALIGNED)


def write(path: str | Path, meta: Dict[str, Any], tensors: Dict[str, Any] | None = None) -> Path:
    """The file, whole or not at all: one that is open now keeps what it had."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    with open(part, "wb") as out:
        out.write(header(meta, tensors))
        for held in (tensors or {}).values():
            raw = b"\0" * held if isinstance(held, int) else held.tobytes()
            out.write(raw + b"\0" * (-len(raw) % ALIGNED))
    return part.replace(path)


def tiny_llama(path: str | Path, *, width: int = 32, layers: int = 1, heads: int = 2, kv_heads: int = 0, seed: int = 1,
               context: int = 2048, pooling: int | None = None, spread: float = 0.05) -> Path:
    """A llama over the 256 bytes that llama.cpp loads like any other, its weights fixed random numbers. `pooling` makes
    an embedder of it (1, the mean of its tokens) or a reranker (4)."""
    import numpy as np
    path, kv_heads, w = Path(path), kv_heads or heads, width
    tokens = ["<unk>", "<s>", "</s>"] + [f"<0x{b:02X}>" for b in range(256)]
    meta = {"general.architecture": "llama", "general.name": path.stem, "general.alignment": ALIGNED,
            "llama.context_length": context, "llama.embedding_length": w, "llama.block_count": layers,
            "llama.feed_forward_length": 2 * w, "llama.attention.head_count": heads,
            "llama.attention.head_count_kv": kv_heads, "llama.rope.dimension_count": w // heads,
            "llama.attention.layer_norm_rms_epsilon": 1e-5, "tokenizer.ggml.model": "llama",
            "tokenizer.ggml.tokens": tokens, "tokenizer.ggml.scores": [0.0] * len(tokens),
            "tokenizer.ggml.token_type": [2, 3, 3] + [6] * 256, "tokenizer.ggml.bos_token_id": 1,
            "tokenizer.ggml.eos_token_id": 2, "tokenizer.ggml.unknown_token_id": 0}
    shapes = {"token_embd.weight": (len(tokens), w), "output_norm.weight": (w,)}
    if pooling is None:
        shapes["output.weight"] = (len(tokens), w)
    else:
        meta["llama.pooling_type"] = pooling
    for n in range(layers):
        shapes.update({f"blk.{n}.attn_norm.weight": (w,), f"blk.{n}.ffn_norm.weight": (w,),
                       f"blk.{n}.attn_q.weight": (w, w), f"blk.{n}.attn_k.weight": (w * kv_heads // heads, w),
                       f"blk.{n}.attn_v.weight": (w * kv_heads // heads, w), f"blk.{n}.attn_output.weight": (w, w),
                       f"blk.{n}.ffn_gate.weight": (2 * w, w), f"blk.{n}.ffn_up.weight": (2 * w, w),
                       f"blk.{n}.ffn_down.weight": (w, 2 * w)})
    random = np.random.default_rng(seed)
    return write(path, meta, {name: (np.ones(shape) if len(shape) == 1 else
                                     random.normal(0, 1 if "embd" in name else spread, shape)).astype("<f4")
                              for name, shape in shapes.items()})
