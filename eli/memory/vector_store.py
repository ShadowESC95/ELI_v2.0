from __future__ import annotations
import os, sys, threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from eli.core.paths import models_dir, project_root as _project_root


from eli.utils.log import get_logger
log = get_logger(__name__)

_EMBEDDER_REL = ('models', 'embeddings', 'nomic-embed-text-v1.5.Q4_K_M.gguf')


def resolve_embedder_path() -> str:
    """Where the vector-store embedder GGUF actually is, honouring overrides and frozen builds.

    Single source of truth for both loading it (_init_embedder) and reserving RAM for it
    before it loads (embedder_footprint_gib) — two call sites disagreeing on the path would
    make the reservation silently measure the wrong file.
    """
    env_embed = os.getenv('ELI_EMBED_MODEL_PATH', '').strip()
    if env_embed:
        return str(Path(env_embed).expanduser().resolve())
    # First where the download puts it (eli.core.model_download: models_dir()/embeddings). Only
    # <project root>/models was looked in, and the folder above ELI_MODELS_DIR: an installed ELI keeps
    # its models in its data folder and ELI_MODELS_DIR may be any folder, so the embedder fetched there
    # was never found and memory recall ran on keywords alone.
    own = models_dir().joinpath(*_EMBEDDER_REL[1:])
    candidates = [own, _project_root().joinpath(*_EMBEDDER_REL)]
    # A frozen build (PyInstaller/AppImage) may carry one in the bundle when the data folder has none.
    _meipass = getattr(sys, '_MEIPASS', '')
    if _meipass:
        candidates.append(Path(_meipass).joinpath(*_EMBEDDER_REL))
    if getattr(sys, 'frozen', False):
        candidates.append(Path(sys.executable).resolve().parent.joinpath(*_EMBEDDER_REL))
    for _cand in candidates:
        if _cand.exists():
            return str(_cand.resolve())
    return str(own.resolve())


def embedder_footprint_gib() -> float:
    """On-disk size of the vector-store embedder, as a RAM-reservation proxy.

    Like whisper, this loads once at startup (n_gpu_layers=0, always CPU/RAM) and stays
    resident all session. Reserved explicitly so a hardware-capacity check that runs
    before the embedder exists yet (the startup dialog's tuning pass) doesn't overcommit
    the RAM it's about to take.
    """
    try:
        from eli.core.mem_units import file_size_gib
        path = resolve_embedder_path()
        if path and os.path.exists(path):
            return file_size_gib(path)
    except Exception:
        pass
    return 0.0

from eli.runtime.native_locks import FAISS_IO_LOCK, hold_llama_lock

try:
    import numpy as np
    import faiss
    FAISS_AVAILABLE = faiss.__class__.__name__ == "module"
except ImportError:
    FAISS_AVAILABLE = False

MAX_ENTRIES  = 50_000
SAVE_EVERY   = 50
EMBED_DIM    = 768

_store: Optional["VectorStore"] = None
_store_lock = threading.Lock()


def reset_vector_store() -> None:
    """Discard the singleton so the next call to get_vector_store() returns a fresh instance."""
    global _store
    with _store_lock:
        _store = None


def embedder_in_ram(Llama) -> Dict[str, Any]:
    """Every part of the embedder in RAM, where its room is reserved (embedder_footprint_gib). With
    every layer on the processor, llama.cpp still put its working buffers on the GPU: 54 MB measured on
    a CUDA build, taken after the language model's plan had left the card that little, and the next
    reply aborted. A runtime without these switches does not take them."""
    import inspect
    known = inspect.signature(Llama.__init__).parameters
    return {"n_gpu_layers": 0, **{k: False for k in ("offload_kqv", "op_offload") if k in known}}


def embedder_placement(Llama) -> Dict[str, Any]:
    """Where the embedder runs. On a GPU it embeds a memory in about 4 ms against over a second in RAM
    while the processor is busy, for about 130 MB of the card. It goes on the GPU with the most room
    when it takes its place before the language model is planned (the model loader sees to that), so
    the plan sees what it holds: discrete cards and shared-memory GPUs alike. In RAM with no GPU, or
    once the language model is loaded: its plan left the cards only what its replies need."""
    from eli.cognition import gguf_inference
    from eli.core import card_check
    from eli.core.load_plan import devices
    card_check.ensure()
    cards = [] if gguf_inference.is_loaded() else [d for d in devices() if d.right]
    if not cards:
        return embedder_in_ram(Llama)
    best = max(cards, key=lambda d: d.free_mb)
    return {"n_gpu_layers": -1, "main_gpu": best.index, "split_mode": 0}    # 0: LLAMA_SPLIT_MODE_NONE, one card


def get_vector_store() -> Optional["VectorStore"]:
    global _store
    if _store is not None:
        return _store
    if not FAISS_AVAILABLE:
        log.debug("[VECTOR_STORE] faiss not installed — vector search disabled")
        return None
    with _store_lock:
        if _store is None:
            try:
                _store = VectorStore()
            except Exception as e:
                log.debug(f"[VECTOR_STORE] Init failed: {e}")
                return None
    return _store




# Relative, never absolute. On a real index the worst real query scored 0.5294 and the best
# nonsense one 0.5377, so any absolute floor that rejects gibberish rejects real questions too.
# The cutoff is relative to each query's own best hit. 0.94 was the knee on the real index;
# 0.96 starts cutting good results. It tightens the pool, it can't detect nonsense.
SIM_RELATIVE_FLOOR = 0.94
SIM_MIN_KEEP = 3


def _entry_id(entry: Dict[str, Any]) -> Any:
    """The memory row an index entry belongs to. add() stores it as memory_id and the rebuild
    stored it as id; tombstones only ever read id, so 483 deleted memories kept being found."""
    return entry.get("memory_id", entry.get("id"))


def _embeddable_sql(con: Any) -> str:
    """Rows the storage policy embeds (not ELI's telemetry), as a WHERE fragment. The rebuild
    used to embed every row, so the index filled with "Top topics: ..." bookkeeping."""
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(memories)")}
    except Exception:
        return ""
    return " AND COALESCE(origin, '') != 'telemetry'" if "origin" in cols else ""


def _trim_weak_tail(results, min_ratio=None):
    """Drop candidates far below the best hit for this query.

    Keeps at least SIM_MIN_KEEP so a thin-but-valid result set is never starved —
    recall now fuses these with FTS5 by rank, and an empty vector side would hand
    the whole answer to keyword matching.
    """
    if not results:
        return results
    ratio = SIM_RELATIVE_FLOOR if min_ratio is None else float(min_ratio)
    if ratio <= 0:
        return results
    try:
        best = max(float(r.get("score") or 0.0) for r in results)
    except (TypeError, ValueError):
        return results
    if best <= 0:
        return results
    floor = best * ratio
    kept = [r for r in results if float(r.get("score") or 0.0) >= floor]
    if len(kept) < SIM_MIN_KEEP:
        kept = sorted(results, key=lambda r: float(r.get("score") or 0.0),
                      reverse=True)[:SIM_MIN_KEEP]
    return kept


class VectorStore:
    @property
    def ntotal(self) -> int:
        return int(getattr(getattr(self, "_index", None), "ntotal", 0) or 0)

    @property
    def index_path(self) -> str:
        return self._index_path

    @property
    def meta_path(self) -> str:
        return self._meta_path

    @property
    def meta_count(self) -> int:
        return len(self._meta)

    def __init__(self) -> None:
        self._lock = threading.RLock()
        # Separate lock for _embed serialisation. RLock keeps re-entrant
        # callers (e.g. add() -> _embed -> ... ) from self-deadlocking.
        self._embed_lock = threading.RLock()
        self._embedder: Any = None
        self._closed = False
        self._embedder_error: Optional[str] = None
        self._index: Any = None
        self._meta: List[Dict[str, Any]] = []
        self._adds_since_save = 0
        self._save_generation = 0
        self._needs_rebuild = False
        self._tombstone_ids: set[int] = set()
        self._index_path, self._meta_path = _get_index_paths()
        self._load()
        self._load_tombstones()
        self._init_embedder()
        # Saves are batched (SAVE_EVERY, and at shutdown), so an unclean exit can leave the newest
        # memories out of the saved index: the catch-up embeds whatever the index is missing.
        if self._embedder is not None:
            threading.Thread(target=self._auto_rebuild, daemon=True, name="eli-vs-rebuild").start()

    def add(self, text: str, metadata: Optional[Dict[str, Any]] = None) -> bool:
        vec = self._embed(text)
        if vec is None:
            return False
        with self._lock:
            self._index.add(vec)
            self._meta.append({"text": text, **(metadata or {})})
            self._adds_since_save += 1
            _needs_prune = len(self._meta) > MAX_ENTRIES
            if self._adds_since_save >= SAVE_EVERY:
                self._save_async()
        # Prune outside the store lock. It re-embeds up to MAX_ENTRIES texts, and holding the lock
        # across that froze every read and write. _prune's own comment said to embed outside the
        # lock, but the call site was inside it.
        if _needs_prune:
            self._prune()
        return True

    def search(self, query: str, top_k: int = 5, limit: int | None = None,
               k: int | None = None, min_ratio: float | None = None) -> List[Dict[str, Any]]:
        vec = self._embed(query)
        if limit is not None:
            top_k = int(limit)
        if k is not None:
            top_k = int(k)
        if vec is None:
            return self._keyword_fallback(query, top_k)
        with self._lock:
            if self._index.ntotal == 0:
                return []
            k = min(top_k, self._index.ntotal)
            distances, indices = self._index.search(vec, k)
        results = []
        for dist, idx in zip(distances[0], indices[0]):
            if idx < 0 or idx >= len(self._meta):
                continue
            entry = dict(self._meta[idx])
            _mid = _entry_id(entry)
            if _mid is not None:
                try:
                    if int(_mid) in self._tombstone_ids:
                        continue
                except (TypeError, ValueError):
                    log.debug("suppressed exception", exc_info=True)
            score = float(1.0 / (1.0 + dist))
            entry["score"] = score
            results.append(entry)
        return _trim_weak_tail(results, min_ratio=min_ratio)

    def mark_memory_deleted(self, memory_id: int) -> bool:
        """Tombstone a memory id so search skips stale vectors without full rebuild."""
        try:
            mid = int(memory_id)
        except (TypeError, ValueError):
            return False
        with self._lock:
            self._tombstone_ids.add(mid)
            self._persist_tombstones()
        return True

    def mark_memories_deleted(self, memory_ids) -> int:
        count = 0
        for mid in memory_ids or []:
            if self.mark_memory_deleted(mid):
                count += 1
        return count

    def _tombstone_path(self) -> str:
        return self._meta_path[:-5] + ".tombstones.json" if self._meta_path.endswith(".json") else self._meta_path + ".tombstones.json"

    def _load_tombstones(self) -> None:
        import json as _json
        path = self._tombstone_path()
        try:
            if os.path.exists(path):
                data = _json.loads(open(path, "r", encoding="utf-8").read())
                if isinstance(data, list):
                    self._tombstone_ids = {int(x) for x in data}
        except Exception:
            self._tombstone_ids = set()

    def _persist_tombstones(self) -> None:
        import json as _json
        path = self._tombstone_path()
        try:
            with open(path, "w", encoding="utf-8") as f:
                _json.dump(sorted(self._tombstone_ids), f)
        except Exception as e:
            log.debug(f"[VECTOR_STORE] tombstone persist failed: {e}")

    def _buried(self, entry: Dict[str, Any]) -> bool:
        """The entry belongs to a memory that was deleted (forgotten, merged, archived)."""
        mid = _entry_id(entry)
        try:
            return mid is not None and int(mid) in self._tombstone_ids
        except (TypeError, ValueError):
            return False

    def compact_tombstones(self, live_memory_ids: set[int] | None = None) -> int:
        """Take deleted memories out of the index and its files for good, and return how many went.

        A tombstone only hides a row from search: the forgotten text stayed in the metadata file
        and its vector in the index, and nothing ever compacted them. The kept vectors are copied
        from the index as they are (no re-embedding, so it is cheap enough to run after every
        forget), and a tombstone is cleared only once its rows are gone from disk. With
        `live_memory_ids`, rows whose memory no longer exists go too."""
        with self._lock, FAISS_IO_LOCK:
            n = int(getattr(self._index, "ntotal", 0) or 0)
            if n != len(self._meta):
                log.debug("[VECTOR_STORE] index and metadata differ in length; compaction left to a rebuild")
                return 0
            gone = [i for i, e in enumerate(self._meta)
                    if self._buried(e) or (live_memory_ids is not None and _entry_id(e) is not None
                                           and int(_entry_id(e)) not in live_memory_ids)]
            if not gone:
                if self._tombstone_ids:
                    self._tombstone_ids.clear()      # nothing of theirs is left to hide
                    self._persist_tombstones()
                return 0
            drop = set(gone)
            keep = [i for i in range(n) if i not in drop]
            try:
                vectors = self._index.reconstruct_n(0, n) if n else None
            except Exception:
                log.debug("[VECTOR_STORE] index cannot give back its vectors; compaction left to a rebuild",
                          exc_info=True)
                return 0
            new_index = faiss.IndexFlatL2(EMBED_DIM)
            if keep:
                import numpy as _np
                new_index.add(_np.ascontiguousarray(vectors[keep], dtype="float32"))
            self._index = new_index
            self._meta = [self._meta[i] for i in keep]
            self._save_generation += 1
            try:
                faiss.write_index(self._index, self._index_path)
                _dump_meta(self._meta_path, self._meta)
                self._adds_since_save = 0
                self._tombstone_ids.clear()
                self._persist_tombstones()
            except Exception as e:
                log.debug(f"[VECTOR_STORE] compaction save failed, tombstones kept: {e}")
            return len(gone)

    def _get_embedder(self):
        if self._embedder is None and not self._closed:
            self._init_embedder()
        return self._embedder

    def ready(self) -> bool:
        """Load the embedder now if it is not: the model loader asks before the language model is
        planned, so the embedder's place is taken first."""
        with self._embed_lock:
            return self._get_embedder() is not None

    def close(self) -> None:
        """Free the embedding model for good. Engine shutdown used to close the model underneath the
        store and leave it in place: the next embed (a late memory, a search, the document indexer)
        read freed native memory and the process died with a segmentation fault. Keyword search
        still works without it."""
        with self._embed_lock, hold_llama_lock(foreground=False):
            embedder, self._embedder, self._closed = self._embedder, None, True
            close = getattr(getattr(embedder, "_llm", None), "close", None)
            if callable(close):
                close()

    def _init_embedder(self) -> None:
        try:
            from llama_cpp import Llama
            _model_path = resolve_embedder_path()
            if not _model_path or not os.path.exists(_model_path):
                raise FileNotFoundError('Embed model not found: ' + str(_model_path))
            # the embedder's own trained context and the CPU rule the main model uses
            try:
                from eli.cognition.model_load_diagnostics import gguf_model_profile
                _embed_ctx = int(gguf_model_profile(_model_path).context_length or 0)
            except Exception:
                _embed_ctx = 0
            try:
                from eli.core.hardware_profile import recommend_cpu_threads
                _embed_threads = int(recommend_cpu_threads())
            except Exception:
                _embed_threads = max(1, (os.cpu_count() or 1) - 1)
            _common = dict(model_path=_model_path, embedding=True,
                           n_ctx=_embed_ctx,        # 0: llama.cpp uses the model's trained context
                           verbose=False, n_threads=_embed_threads)
            _where = embedder_placement(Llama)
            try:
                _llm = Llama(**_common, **_where)
            except (ValueError, RuntimeError) as _on_gpu:
                if not _where.get("n_gpu_layers"):
                    raise
                log.warning("[VECTOR_STORE] the embedder did not load on the GPU (%s); in RAM", _on_gpu)
                _where = embedder_in_ram(Llama)
                _llm = Llama(**_common, **_where)
            class _EmbedShim:
                def __init__(self, llm): self._llm = llm
                def _get_llm(self): return self._llm
                def get_llm(self): return self._llm
                def embed(self, text):
                    pfx = '' if text.startswith(('search_query:', 'search_document:', 'classification:', 'clustering:')) else 'search_query: '
                    # llama.cpp prints "init: embeddings required but some input tokens were not marked as
                    # outputs -> overriding" from C on every embedding, out of reach of verbose=False. Harmless,
                    # but memory/RAG embeds many times per turn and it dominated the startup console, making a
                    # healthy boot look like it was failing. Scoped narrowly to this call so a real error surfaces.
                    from eli.utils.native_io import quiet_native_stderr
                    with quiet_native_stderr():
                        r = self._llm.create_embedding(pfx + text)
                    return r['data'][0]['embedding']
            self._embedder = _EmbedShim(_llm)
            _on = ("on GPU %d" % _where.get("main_gpu", 0)) if _where.get("n_gpu_layers") else "in RAM"
            log.debug('[VECTOR_STORE] Embedder ready (%s, %s)', os.path.basename(_model_path), _on)
        except Exception as e:
            self._embedder_error = str(e)
            log.debug('[VECTOR_STORE] Embedder unavailable, keyword fallback: ' + str(e))

    def _db_entries(self) -> Optional[List[Dict[str, Any]]]:
        """The memories the index should hold: the rows the storage policy embeds, with their ids.
        None when the database cannot be read."""
        import sqlite3 as _sq
        try:
            from eli.core.paths import user_db_path
            db_path = str(user_db_path())
        except Exception:
            return None
        try:
            con = _sq.connect(db_path)
            try:
                raw = con.execute(
                    "SELECT COALESCE(text, content, ''), COALESCE(source,'user'), "
                    "COALESCE(tags,''), COALESCE(kind,'memory'), id "
                    "FROM memories "
                    "WHERE length(COALESCE(text, content, '')) > 10" + _embeddable_sql(con) + " "
                    "ORDER BY id"
                ).fetchall()
            finally:
                con.close()
        except Exception as e:
            log.debug(f"[VECTOR_STORE] memory database read failed: {e}")
            return None
        return [{"text": row[0].strip(), "source": row[1], "tags": row[2], "kind": row[3],
                 "memory_id": row[4], "id": row[4]} for row in raw if row[0].strip()]

    def _auto_rebuild(self) -> None:
        """At startup: rebuild an empty or unreadable index from the database, or add the memories a
        saved index is missing."""
        entries = self._db_entries()
        if not entries:
            return
        with self._lock:
            have = {_entry_id(m) for m in self._meta}
        if not self._needs_rebuild and None not in have:   # entries from before ids were kept: rebuild
            missing = [e for e in entries if e["memory_id"] not in have]
            for e in missing:
                self.add(e["text"], {k: v for k, v in e.items() if k != "text"})
            self.flush(pending_only=True)
            if missing:
                log.debug(f"[VECTOR_STORE] added {len(missing)} memories the saved index was missing")
            return
        log.debug(f"[VECTOR_STORE] Auto-rebuilding index from {len(entries)} memories…")
        self.rebuild_full(entries)
        log.debug(f"[VECTOR_STORE] Auto-rebuild complete: {self.ntotal} vectors")

    def rebuild_from_db(self) -> Dict[str, Any]:
        """Re-embed every memory the storage policy indexes (the upgrade step and the settings button).
        A second rebuild in memory.py emptied the live index before embedding, ignored the policy, and
        wrote the first database rows as the metadata whenever the counts differed, pairing vectors
        with the wrong texts."""
        entries = self._db_entries()
        if entries is None:
            return {"ok": False, "indexed": 0, "source_count": 0, "error": "the memory database could not be read"}
        if self._get_embedder() is None:
            return {"ok": False, "indexed": 0, "source_count": len(entries),
                    "error": getattr(self, "_embedder_error", "") or "no embedding model"}
        done = self.rebuild_full(entries)
        result = {"ok": done, "indexed": self.ntotal if done else 0, "source_count": len(entries),
                  "faiss_index_path": self._index_path}
        if not done:
            result["error"] = "stopped before it finished; the saved index is kept"
        return result

    def embed_text(self, text: str) -> Optional[List[float]]:
        """The embedding model's vector for `text`, or None. Every embed goes through here:
        serialised (llama-cpp embedding models are not thread-safe and concurrent calls corrupt
        their state) and never after close(). During the user's turn the wait makes a background
        generation holding the lock yield."""
        if self._embedder is None:
            return None
        from eli.kernel.request_context import in_user_turn
        with self._embed_lock, hold_llama_lock(foreground=in_user_turn()):
            if self._embedder is None:        # closed while this call waited
                return None
            try:
                return self._embedder.embed(text)
            except Exception as e:
                log.debug(f"[VECTOR_STORE] embed failed: {e}")
                return None

    def _embed(self, text: str) -> Optional[Any]:
        vec = self.embed_text(text)
        if vec is None:
            return None
        arr = np.array(vec, dtype="float32").reshape(1, -1)
        faiss.normalize_L2(arr)
        return arr

    def _keyword_fallback(self, query: str, top_k: int) -> List[Dict[str, Any]]:
        terms = query.lower().split()
        scored = []
        with self._lock:
            entries = [e for e in self._meta if not self._buried(e)]   # a forgotten memory is not found
        for entry in entries:
            text = (entry.get("text") or "").lower()
            hit_count = sum(1 for t in terms if t in text)
            if hit_count:
                scored.append((hit_count, entry))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [
            {**e, "score": hits / max(len(terms), 1)}
            for hits, e in scored[:top_k]
        ]

    def _load(self) -> None:
        _meta_exists = os.path.exists(self._meta_path) or os.path.exists(_legacy_meta_path(self._meta_path))
        if os.path.exists(self._index_path) and _meta_exists:
            try:
                self._index = faiss.read_index(self._index_path)
                self._meta, _migrated = _load_meta(self._meta_path)
                if _migrated:
                    # Rewrite as JSON immediately and retire the legacy pickle.
                    try:
                        _dump_meta(self._meta_path, self._meta)
                    except Exception as _mig_e:
                        log.debug(f"[VECTOR_STORE] meta migration save failed: {_mig_e}")
                loaded = self._index.ntotal
                log.debug(f"[VECTOR_STORE] Loaded {loaded} vectors")
                if loaded == 0:
                    # Saved index is empty — schedule a background rebuild after embedder init
                    self._needs_rebuild = True
                return
            except Exception as e:
                log.debug(f"[VECTOR_STORE] Load failed, starting fresh: {e}")
        self._index = faiss.IndexFlatL2(EMBED_DIM)
        self._meta = []
        self._needs_rebuild = True

    def _save_async(self) -> None:
        with self._lock, FAISS_IO_LOCK:
            self._save_generation += 1
            generation = self._save_generation
            idx_snapshot = faiss.clone_index(self._index)
            meta_snapshot = list(self._meta)
            self._adds_since_save = 0
        def _write():
            # FAISS_IO_LOCK only. Every change of _save_generation happens under it (here, in
            # _save_async and in flush), so the check needs nothing else, and taking self._lock
            # inside it reversed the order add() -> _save_async and flush take them in: each side
            # could hold one and wait for the other, and every recall then stopped.
            try:
                with FAISS_IO_LOCK:
                    if generation != self._save_generation:
                        return
                    faiss.write_index(idx_snapshot, self._index_path)
                    _dump_meta(self._meta_path, meta_snapshot)
            except Exception as e:
                log.debug(f"[VECTOR_STORE] Background save failed: {e}")
        threading.Thread(target=_write, daemon=True, name="eli-vs-save").start()

    def _prune(self) -> None:
        """Rebuild the index from the newest MAX_ENTRIES entries.

        The vector and its metadata row must be kept in LOCKSTEP. The previous
        version skipped the vector when an embed failed but kept the metadata row,
        so from the first failure onward every FAISS position mapped to the wrong
        `_meta` entry — search returned a memory whose text did not belong to the
        matched vector, with a confident score, and the misalignment was flushed
        to disk. `add()` and `rebuild_full()` both get this right; only this path
        did not.

        Runs with the lock released around the embedding work (see add()).
        """
        with self._lock:
            keep = list(self._meta[-MAX_ENTRIES:])

        new_index = faiss.IndexFlatL2(EMBED_DIM)
        new_meta: List[Dict[str, Any]] = []
        dropped = 0
        for entry in keep:
            vec = self._embed(entry.get("text", ""))
            if vec is None:
                # Drop the row with its vector instead of desynchronising the two. The entry
                # survives in the durable stores and rebuild_full() can restore it; a misaligned
                # index can't be detected by the caller and silently returns wrong memories.
                dropped += 1
                continue
            new_index.add(vec)
            new_meta.append(entry)

        if self._closed:
            return              # closed part-way: keep the index, as rebuild_full does
        with self._lock:
            self._index = new_index
            self._meta = new_meta
            self._adds_since_save = 0
        if dropped:
            log.warning(
                "[VECTOR_STORE] Pruned to %d entries; %d dropped because they could "
                "not be re-embedded (index and metadata kept in lockstep)",
                len(new_meta), dropped)
        else:
            log.debug(f"[VECTOR_STORE] Pruned to {len(new_meta)} entries")

    def flush(self, *, pending_only: bool = False) -> None:
        """Save index and metadata to disk; with pending_only, only when there are unsaved adds.
        Each save rewrites both files whole, so callers batch (add() saves every SAVE_EVERY)."""
        with self._lock, FAISS_IO_LOCK:
            if pending_only and not self._adds_since_save:
                return
            try:
                self._save_generation += 1
                faiss.write_index(self._index, self._index_path)
                _dump_meta(self._meta_path, self._meta)
                self._adds_since_save = 0
            except Exception as e:
                log.debug(f"[VECTOR_STORE] flush failed: {e}")

    def rebuild_full(self, texts_and_meta: List[Dict[str, Any]]) -> bool:
        """Rebuild the entire FAISS index from a list of {text, ...metadata} dicts. The new index is built
        off to the side and swapped in only when it is finished. A background rebuild cut short by
        close() at shutdown replaced the index with the few entries it had reached and saved that: the
        next start loaded 2 vectors. Returns whether the new index was swapped in."""
        new_index = faiss.IndexFlatL2(EMBED_DIM)
        new_meta: List[Dict[str, Any]] = []
        for entry in texts_and_meta:
            if self._closed:
                break
            vec = self._embed(entry.get("text", ""))
            if vec is not None:
                new_index.add(vec)
                new_meta.append(entry)
        if self._closed or self._embedder is None or (texts_and_meta and not new_meta):
            log.debug("[VECTOR_STORE] rebuild not finished (store closed or no embedding model); "
                      "the index on disk is kept")
            return False
        with self._lock:
            self._index = new_index
            self._meta = new_meta
            self._adds_since_save = 0
        self.flush()
        log.debug(f"[VECTOR_STORE] Rebuilt index with {new_index.ntotal} vectors")
        return True




def _get_index_paths() -> tuple:
    """
    Resolve FAISS artifacts into the vector dir, honouring the standard overrides.

    Expected files:
    - <artifacts>/vectors/index.faiss
    - <artifacts>/vectors/meta.json   (canonical; legacy meta.pkl is migrated)

    This used to hardcode `_project_root() / "artifacts" / "vectors"`, which was wrong
    in two ways:

    * **Installed builds.** `_is_dev_mode()` is False when frozen, so every other
      store resolves to the platform data dir while this one kept pointing inside the
      installation — a read-only AppImage mount, where the mkdir below cannot succeed.
    * **Redirection.** It ignored ELI_ARTIFACTS_DIR/ELI_DATA_DIR, so a run that had
      redirected every database still wrote its vectors into the real semantic memory.
      Observed live: a throwaway test session appended five auto-reflections about
      itself into the user's index (292 -> 297 vectors), and only the absence of faiss
      in the test environment kept the suite from doing the same.

    Dev-tree behaviour is unchanged: `artifacts_dir()` IS `<project_root>/artifacts`
    in dev mode, so an existing checkout resolves to exactly the same directory.
    """
    from pathlib import Path
    env = os.environ.get("ELI_ARTIFACTS_DIR") or os.environ.get("ELI_DATA_DIR")
    if env:
        base = Path(env).expanduser()
        if not base.is_absolute():
            base = _project_root() / base
    else:
        try:
            from eli.core.paths import artifacts_dir
            base = artifacts_dir()
        except Exception:
            base = _project_root() / "artifacts"

    vdir = base / "vectors"
    try:
        vdir.mkdir(parents=True, exist_ok=True)
    except OSError:
        # Read-only or otherwise unwritable target — fall back to the user data dir
        # rather than letting VectorStore.__init__ raise and take semantic memory
        # down with it.
        from eli.core.paths import artifacts_dir
        vdir = artifacts_dir() / "vectors"
        vdir.mkdir(parents=True, exist_ok=True)
        log.warning("[VECTOR_STORE] %s unwritable — using %s", base / "vectors", vdir)

    index_path = (vdir / "index.faiss").resolve()
    _migrate_legacy_index_location(index_path, vdir)
    return str(index_path), str((vdir / "meta.json").resolve())


def _migrate_legacy_index_location(index_path, vdir) -> None:
    """Carry a pre-existing index over from the old hardcoded project-local path.

    Only runs when the resolved location has no index yet and the legacy one does, so
    it cannot clobber a live index, and it copies rather than moves — an installed
    build sharing a checkout keeps working either way.
    """
    from pathlib import Path
    import shutil
    try:
        legacy_dir = _project_root() / "artifacts" / "vectors"
        if legacy_dir.resolve() == Path(vdir).resolve():
            return
        legacy_index = legacy_dir / "index.faiss"
        if index_path.exists() or not legacy_index.exists():
            return
        for name in ("index.faiss", "meta.json", "meta.pkl"):
            src = legacy_dir / name
            if src.exists():
                shutil.copy2(src, Path(vdir) / name)
        log.info("[VECTOR_STORE] migrated index from %s to %s", legacy_dir, vdir)
    except Exception:
        log.debug("[VECTOR_STORE] legacy index migration skipped", exc_info=True)


def _legacy_meta_path(meta_path: str) -> str:
    """Path to the pre-migration pickle file for a given JSON meta path."""
    return meta_path[:-5] + ".pkl" if meta_path.endswith(".json") else meta_path + ".pkl"


def _load_meta(meta_path: str):
    """Load vector metadata as JSON (canonical) or migrate a legacy pickle once.

    JSON-only going forward: pickle deserialization executes arbitrary code, so
    a poisoned meta file shipped with a redistributed ELI would be an RCE-on-load
    vector. A pre-existing *local* meta.pkl (the user's own trusted artifact) is
    read once here and rewritten as JSON by the next save, after which the pickle
    is retired. Returns (meta_list, migrated_from_pickle).
    """
    import json as _json
    if os.path.exists(meta_path):
        with open(meta_path, "r", encoding="utf-8") as f:
            return _json.load(f), False
    legacy = _legacy_meta_path(meta_path)
    if os.path.exists(legacy):
        import pickle as _pickle
        with open(legacy, "rb") as f:
            meta = _pickle.load(f)
        log.debug("[VECTOR_STORE] migrating legacy meta.pkl → meta.json (pickle load retired)")
        return meta, True
    raise FileNotFoundError(meta_path)


def _dump_meta(meta_path: str, meta) -> None:
    """Persist vector metadata as JSON, then retire any legacy pickle."""
    import json as _json
    with open(meta_path, "w", encoding="utf-8") as f:
        _json.dump(meta, f, ensure_ascii=False, default=str)
    legacy = _legacy_meta_path(meta_path)
    try:
        if os.path.exists(legacy):
            os.remove(legacy)
    except Exception:
        log.debug("suppressed exception", exc_info=True)
