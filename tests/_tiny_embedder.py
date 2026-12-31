"""An embedding model of a few kilobytes that llama.cpp really loads. `seed`, `width` and the file's name make another
model of it; `pooling` 4 makes a reranker. Its vectors carry a text's letters, not its meaning."""
from __future__ import annotations

from pathlib import Path

from eli.core.gguf_file import tiny_llama


def use(monkeypatch, path: Path, **made):
    """Memory's embedder is now this one, as after choosing it and starting ELI again: gives the store that uses it."""
    from eli.memory import vector_store
    monkeypatch.setenv("ELI_EMBED_MODEL_PATH", str(tiny_llama(path, **{"pooling": 1, **made})))
    if vector_store._store is not None:
        vector_store._store.close()
    monkeypatch.setattr(vector_store, "_store", None)
    return vector_store.get_vector_store()
