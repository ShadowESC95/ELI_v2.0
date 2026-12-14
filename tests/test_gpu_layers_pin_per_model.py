"""A pinned GPU-layer count belongs to the model it was chosen for.

n_gpu_layers is an ABSOLUTE layer count stored under one global key, so it meant
something different on every model. Live: 7 layers -- correct for a 15.66GB 27B
on 8GB of VRAM -- carried over to a 4GB model whose 32 layers all fit in VRAM,
stranding 25 of them on the CPU. The tuner measured 32, reported "all layers on
GPU (free VRAM sufficient)", and stood down because the user's value wins. What
was missing was any record of WHICH model the pin was for.
"""
import re
from pathlib import Path

import eli.core.runtime_settings as rs


def _tuner_source() -> str:
    """Read the tuner file from disk.

    The GUI module cannot be imported headlessly (PySide6 symbols are missing),
    so importing it to inspect its source would only ever fail in CI.

    main_window/_mixins/settings_model.py checked FIRST: on a repo where the
    GUI got decomposed into a real package (v3), eli_pro_audio_gui_v2_0.py is
    dead code nothing imports, but it is not deleted -- so it can still
    contain a stale copy of this same logic (down to the same
    `_canonical_layers` name) and would win this search by file order,
    silently checking dead code while the live file went unchecked. Confirmed
    live in v3: a fix landed correctly in settings_model.py but this search
    still picked the untouched dead file and reported the fix missing. Where
    only one of the two exists (v2 has no main_window package), the other is
    used as before.
    """
    root = Path(rs.__file__).resolve().parents[2]
    for rel in ("eli/gui/main_window/_mixins/settings_model.py",
                "eli/gui/eli_pro_audio_gui_v2_0.py"):
        f = root / rel
        if f.is_file() and "_canonical_layers" in f.read_text(encoding="utf-8"):
            return f.read_text(encoding="utf-8")
    raise AssertionError("tuner source not found under %s" % root)


def test_the_provenance_key_exists_and_defaults_to_unknown():
    assert "n_gpu_layers_model" in rs.DEFAULTS
    assert rs.DEFAULTS["n_gpu_layers_model"] == ""


def test_the_key_survives_a_settings_load():
    """A key the schema drops would make the whole fix a no-op."""
    loaded = rs.load_settings() or {}
    assert "n_gpu_layers_model" in loaded


def test_all_layers_is_a_policy_and_survives_a_model_swap():
    """-1 means "offload everything" -- correct on EVERY model.

    Treating it as stale would quietly downgrade "try them all, then fall back
    to the measured fit" into "just use the fallback", which is a different and
    worse behaviour on capable hardware. The loader already reduces to fit.
    """
    got = rs.pinned_gpu_layers_for_model(
        "/models/phi3.gguf", {"n_gpu_layers": -1, "n_gpu_layers_model": "some-other-27b.gguf"})
    assert got == -1, "'all layers' was discarded on a model swap"


def test_the_99_earlier_releases_wrote_for_every_layer_is_read_as_every_layer(tmp_path, monkeypatch):
    """99 stood for every layer and fell short on a model of more than 99 layers; a settings file
    carrying it is read as llama.cpp's -1."""
    import json
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({"n_gpu_layers": 99, "vision_n_gpu_layers": 99, "vision_fast_n_gpu_layers": 99}))
    monkeypatch.setenv("ELI_SETTINGS_FILE", str(f))
    for var in ("ELI_GGUF_N_GPU_LAYERS", "ELI_N_GPU_LAYERS", "ELI_GPU_LAYERS"):
        monkeypatch.delenv(var, raising=False)
    s = rs._load_settings_unsanitized()
    assert (s["n_gpu_layers"], s["vision_n_gpu_layers"], s["vision_fast_n_gpu_layers"]) == (-1, -1, -1)


def test_a_specific_count_from_another_model_is_dropped():
    got = rs.pinned_gpu_layers_for_model(
        "/models/phi3.gguf",
        {"n_gpu_layers": 7, "n_gpu_layers_model": "qwen-27b.gguf"})
    assert got is None


def test_a_specific_count_for_this_model_is_honoured():
    got = rs.pinned_gpu_layers_for_model(
        "/models/phi3.gguf",
        {"n_gpu_layers": 7, "n_gpu_layers_model": "phi3.gguf"})
    assert got == 7


def test_the_headless_loader_uses_the_same_rule():
    """The desktop GUI is not the only loader: server/API must not diverge."""
    root = Path(rs.__file__).resolve().parents[2]
    src = (root / "eli/cognition/gguf_inference.py").read_text(encoding="utf-8")
    assert "pinned_gpu_layers_for_model" in src, (
        "the headless/server load path resolves n_gpu_layers straight from "
        "settings again, so a stale pin still strands models on the CPU there")


def test_saving_settings_does_not_turn_the_setting_into_a_global_override(tmp_path, monkeypatch):
    """apply_env, run after every save, copied n_gpu_layers into ELI_GGUF_N_GPU_LAYERS, which the
    loader reads first: an unpinned 0 became "processor only" and one model's pin applied to all."""
    from eli.cognition.gguf_inference import load_request
    monkeypatch.setenv("ELI_SETTINGS_FILE", str(tmp_path / "settings.json"))
    for var in ("ELI_GGUF_N_GPU_LAYERS", "ELI_N_GPU_LAYERS", "ELI_GPU_LAYERS"):
        monkeypatch.delenv(var, raising=False)
    rs.save_settings({"model_path": "/m/a.gguf"})
    assert load_request("/m/a.gguf").n_gpu_layers is None
    rs.save_settings({"n_gpu_layers": 7, "n_gpu_layers_model": "a.gguf", "n_gpu_layers_source": "user"})
    assert load_request("/m/a.gguf").n_gpu_layers == 7
    assert load_request("/m/b.gguf").n_gpu_layers is None


_LAYER_VARS = ("ELI_GGUF_N_GPU_LAYERS", "ELI_N_GPU_LAYERS", "ELI_GPU_LAYERS", "ELI_SETTINGS_PUBLISHED")


def test_an_exported_layer_count_is_honoured_for_any_model(tmp_path, monkeypatch):
    """ELI_N_GPU_LAYERS and ELI_GPU_LAYERS were read into the settings and then dropped, because no
    pin was recorded for the model being loaded: an exported count did nothing."""
    from eli.cognition.gguf_inference import load_request
    monkeypatch.setenv("ELI_SETTINGS_FILE", str(tmp_path / "settings.json"))
    for var in _LAYER_VARS:
        monkeypatch.delenv(var, raising=False)
    for var, count in (("ELI_N_GPU_LAYERS", 20), ("ELI_GPU_LAYERS", 12), ("ELI_GGUF_N_GPU_LAYERS", 0)):
        monkeypatch.setenv(var, str(count))
        assert load_request("/m/a.gguf").n_gpu_layers == count, var
        assert rs.pinned_gpu_layers_for_model(
            "/m/b.gguf", {"n_gpu_layers": 7, "n_gpu_layers_model": "a.gguf"}, current_ctx=4096) == count, var
        monkeypatch.delenv(var)
    assert load_request("/m/a.gguf").n_gpu_layers is None


def test_a_count_set_through_the_api_applies_to_the_model_in_force(tmp_path, monkeypatch):
    """config.set_gguf_n_gpu_layers, or any save of a count that does not say for which model, saved
    a count with no model recorded, which pinned_gpu_layers_for_model applies to none; and the
    "tuner" source the last measurement left on the file made the new count a measurement too."""
    from eli.core import config
    from eli.cognition.gguf_inference import load_request
    monkeypatch.setenv("ELI_SETTINGS_FILE", str(tmp_path / "settings.json"))
    # every variable a save writes (apply_env) is put back as it was when the test ends
    for var in set(_LAYER_VARS + rs._PUBLISHED_VARS + ("ELI_MODEL_PATH", "ELI_N_CTX")):
        monkeypatch.setenv(var, "")
        monkeypatch.delenv(var)
    rs.save_settings({"model_path": "/m/a.gguf", "n_gpu_layers": 30, "n_gpu_layers_source": "tuner",
                      "n_gpu_layers_model": "a.gguf", "n_gpu_layers_ctx": 4096})
    assert load_request("/m/a.gguf").n_gpu_layers is None          # a measurement is not a pin
    config.set_gguf_n_gpu_layers(12)
    assert load_request("/m/a.gguf").n_gpu_layers == 12
    assert rs.pinned_gpu_layers_for_model("/m/a.gguf", current_ctx=8192) == 12   # set at auto context
    assert load_request("/m/b.gguf").n_gpu_layers is None          # for the model it was set with
    monkeypatch.setenv("ELI_GGUF_MODEL_PATH", "/m/c.gguf")         # an exported model is the one in force
    rs.update_settings(n_gpu_layers=9)
    assert load_request("/m/c.gguf").n_gpu_layers == 9
    assert load_request("/m/a.gguf").n_gpu_layers is None


def test_a_new_count_saved_with_the_settings_it_was_loaded_with_is_kept(tmp_path, monkeypatch):
    """load_settings() carries the legacy gpu_layers beside n_gpu_layers, a copy of the count
    loaded; saving the dict back folded it in after the new count and wrote the old one over it
    (the window's tuner saves this way, so its count was never kept)."""
    import json
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({"n_gpu_layers": 0, "model_path": "/m/a.gguf"}), encoding="utf-8")
    monkeypatch.setenv("ELI_SETTINGS_FILE", str(f))
    for var in set(_LAYER_VARS + rs._PUBLISHED_VARS + ("ELI_MODEL_PATH", "ELI_N_CTX")):
        monkeypatch.setenv(var, "")
        monkeypatch.delenv(var)
    loaded = rs.load_settings()
    loaded.update(n_gpu_layers=33, n_gpu_layers_source="tuner", n_gpu_layers_model="a.gguf")
    rs.save_settings(loaded)
    assert json.loads(f.read_text())["n_gpu_layers"] == 33
    rs.save_settings({"gpu_layers": 5})                 # a legacy key on its own still stands for it
    assert json.loads(f.read_text())["n_gpu_layers"] == 5


def test_a_count_set_in_the_app_takes_over_from_the_exported_one(tmp_path, monkeypatch):
    from eli.cognition.gguf_inference import load_request
    monkeypatch.setenv("ELI_SETTINGS_FILE", str(tmp_path / "settings.json"))
    for var in _LAYER_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ELI_N_GPU_LAYERS", "20")
    rs.save_settings({"model_path": "/m/a.gguf"})
    rs.save_settings({"n_gpu_layers": 20, "n_gpu_layers_source": "user"})   # the count in force, saved back
    rs.save_settings({"n_gpu_layers": 9, "n_gpu_layers_source": "tuner"})   # a measurement, not the user's
    assert load_request("/m/a.gguf").n_gpu_layers == 20
    rs.save_settings({"n_gpu_layers": 7, "n_gpu_layers_model": "a.gguf", "n_gpu_layers_source": "user"})
    assert "ELI_N_GPU_LAYERS" not in __import__("os").environ
    assert load_request("/m/a.gguf").n_gpu_layers == 7
    assert load_request("/m/b.gguf").n_gpu_layers is None


def test_the_tuner_counts_an_exported_context_as_the_operators(tmp_path, monkeypatch):
    """The window's tuner counts the context box as the operator's only when it was changed this
    session or saved for this model. An exported ELI_N_CTX was taken for a leftover, auto was saved
    in its place, and that save, read as the user setting auto, removed the export."""
    monkeypatch.setenv("ELI_SETTINGS_FILE", str(tmp_path / "settings.json"))
    for var in ("ELI_N_CTX", "ELI_GGUF_N_CTX", "ELI_SETTINGS_PUBLISHED"):
        monkeypatch.delenv(var, raising=False)
    assert rs.exported_setting("n_ctx") is None
    monkeypatch.setenv("ELI_N_CTX", "16384")
    assert rs.exported_setting("n_ctx") == 16384
    rs.save_settings({"n_ctx": 8192})                 # set in the app: the export no longer governs
    assert rs.exported_setting("n_ctx") is None
    src = _tuner_source()
    assert re.search(r'_rs_exported\("n_ctx"\)', src) and "or _ctx_exported)" in src, (
        "the tuner decides whether the context is the operator's without looking at what they exported")


def test_the_gui_defers_to_the_shared_rule():
    """GUI and headless must decide identically or they will drift apart."""
    src = _tuner_source()
    assert "pinned_gpu_layers_for_model" in src, (
        "the tuner decides pin staleness on its own again; it must share the "
        "helper with the headless loader or the two will disagree")


def test_the_pin_is_stamped_with_the_model_when_saved():
    src = _tuner_source()
    assert re.search(r'_s\["n_gpu_layers_model"\]\s*=\s*_this_model', src), (
        "the model is never recorded, so provenance stays unknown forever and "
        "a deliberate pin can never be told from an inherited one")


def test_model_identity_is_case_insensitive():
    """NTFS and default macOS filesystems are case-insensitive.

    "Phi3.gguf" and "phi3.gguf" are the same file to those users; comparing
    exactly discarded a pin they had just set, on every load.
    """
    got = rs.pinned_gpu_layers_for_model(
        "/models/phi3.gguf",
        {"n_gpu_layers": 7, "n_gpu_layers_model": "Phi3.GGUF"})
    assert got == 7


def test_windows_paths_resolve_on_any_host():
    """A backslash path must resolve even when a POSIX host reads it."""
    got = rs.pinned_gpu_layers_for_model(
        r"C:\models\phi3.gguf",
        {"n_gpu_layers": 7, "n_gpu_layers_model": "phi3.gguf"})
    assert got == 7
    assert rs.model_identity_key(r"C:\models\Phi3.gguf") == "phi3.gguf"
    assert rs.model_identity_key("/home/u/models/Phi3.gguf") == "phi3.gguf"


def test_a_different_model_is_still_rejected_after_normalisation():
    """Normalising must not make everything match."""
    assert rs.pinned_gpu_layers_for_model(
        "/models/phi3.gguf",
        {"n_gpu_layers": 7, "n_gpu_layers_model": "qwen-27b.gguf"}) is None


# ── ctx-awareness (2.4.56) ── a pinned layer count is only valid at the ctx it was measured at.
def test_a_pin_from_a_much_smaller_ctx_is_dropped():
    got = rs.pinned_gpu_layers_for_model(
        "/models/phi3.gguf",
        {"n_gpu_layers": 7, "n_gpu_layers_model": "phi3.gguf", "n_gpu_layers_ctx": 2048},
        current_ctx=12200)
    assert got is None, "a pin measured at ctx=2048 must not cap a load at ctx=12200"


def test_a_pin_at_the_same_ctx_is_still_honoured():
    got = rs.pinned_gpu_layers_for_model(
        "/models/phi3.gguf",
        {"n_gpu_layers": 7, "n_gpu_layers_model": "phi3.gguf", "n_gpu_layers_ctx": 2048},
        current_ctx=2048)
    assert got == 7


def test_ctx_is_ignored_when_the_caller_does_not_check_it():
    """Backward compatible: a caller that never passes current_ctx keeps the
    old (model-only) behaviour, e.g. a settings inspector with no load ctx."""
    got = rs.pinned_gpu_layers_for_model(
        "/models/phi3.gguf",
        {"n_gpu_layers": 7, "n_gpu_layers_model": "phi3.gguf", "n_gpu_layers_ctx": 2048})
    assert got == 7


def test_a_pin_saved_before_ctx_was_ever_stamped_is_not_spuriously_invalidated():
    """settings.json written before this fix has no n_gpu_layers_ctx key at
    all -- absence must not be treated as "definitely a different ctx"."""
    got = rs.pinned_gpu_layers_for_model(
        "/models/phi3.gguf",
        {"n_gpu_layers": 7, "n_gpu_layers_model": "phi3.gguf"},
        current_ctx=12200)
    assert got == 7


def test_all_layers_pin_survives_a_ctx_change_too():
    """-1 is a policy, correct at every ctx as well as every model."""
    got = rs.pinned_gpu_layers_for_model(
        "/models/phi3.gguf",
        {"n_gpu_layers": -1, "n_gpu_layers_model": "phi3.gguf", "n_gpu_layers_ctx": 2048},
        current_ctx=12200)
    assert got == -1


def test_the_pin_is_stamped_with_ctx_when_saved():
    src = _tuner_source()
    assert re.search(r'_s\["n_gpu_layers_ctx"\]\s*=\s*_canonical_ctx', src), (
        "the ctx a pin was measured at is never recorded, so a stale-ctx pin "
        "can never be told from a fresh one")


def test_the_tuner_checks_ctx_before_honouring_a_pin():
    src = _tuner_source()
    assert re.search(r"_users_gpu_layers\(model_path, _canonical_ctx\)", src) and \
        "pinned_gpu_layers_for_model(model_path, load_settings() or {}, current_ctx=ctx)" in src, (
        "the tuner calls pinned_gpu_layers_for_model without current_ctx, so "
        "a pin measured at a different ctx is honoured as if it still applied")


def test_the_headless_loader_checks_ctx_before_honouring_a_pin():
    root = Path(rs.__file__).resolve().parents[2]
    src = (root / "eli/cognition/gguf_inference.py").read_text(encoding="utf-8")
    assert re.search(r"pinned_gpu_layers_for_model\([^)]*current_ctx\s*=", src), (
        "the headless/server load path resolves n_gpu_layers without "
        "checking ctx, so it can diverge from the GUI on the exact same "
        "stale-ctx-pin scenario")


# ── the Settings box: only a typed count is the user's ──────────────────────
# The box shows the saved count and the tuner's last figure too. Read as the user's, the tuner's
# figure (planned while the previous model still held the cards) capped every later load: 21 of
# 42 layers with 14 GB free, at every launch.

class _Box:
    """The GPU-layer box: a value, and the window's own handler for a change."""

    def __init__(self, on_change):
        self._value, self._on_change = 0, on_change

    def setValue(self, value):
        self._value = int(value)
        self._on_change(self._value)

    def value(self):
        return self._value


def _settings_window(model):
    import pytest
    try:
        import eli.gui.eli_pro_audio_gui_v2_0 as gui
    except (ImportError, SystemExit) as exc:      # with no Qt binding to load, the window module exits
        pytest.skip(f"the window cannot load here: {exc!r}")
    W = gui.EliMainWindow

    class _Window:
        _set_gpu_layers_box = W._set_gpu_layers_box
        _note_gpu_layers_typed = W._note_gpu_layers_typed
        _typed_gpu_layers = W._typed_gpu_layers
        _users_gpu_layers = W._users_gpu_layers
        _set_batch_box = W._set_batch_box
        _note_batch_typed = W._note_batch_typed

        def resolve_selected_model_path(self):
            return model[0]
    w = _Window()
    w.n_gpu_layers_input = _Box(w._note_gpu_layers_typed)
    w.batch_size_input = _Box(w._note_batch_typed)
    return w


def test_a_count_the_window_put_in_the_box_is_no_ceiling(tmp_path, monkeypatch):
    monkeypatch.setenv("ELI_SETTINGS_FILE", str(tmp_path / "settings.json"))
    rs.save_settings({"n_gpu_layers": 21, "n_gpu_layers_model": "a.gguf", "n_gpu_layers_source": "tuner"})
    w = _settings_window(["/m/a.gguf"])
    w._set_gpu_layers_box(21)                     # the saved figure, the tuner's
    assert w._typed_gpu_layers("/m/a.gguf") is None and w._users_gpu_layers("/m/a.gguf") is None


def test_a_count_the_user_typed_is_theirs_for_that_model(tmp_path, monkeypatch):
    monkeypatch.setenv("ELI_SETTINGS_FILE", str(tmp_path / "settings.json"))
    w = _settings_window(["/m/a.gguf"])
    w._set_gpu_layers_box(31)
    w.n_gpu_layers_input.setValue(12)             # the user
    assert w._typed_gpu_layers("/m/a.gguf") == 12 == w._users_gpu_layers("/m/a.gguf")
    assert w._typed_gpu_layers("/m/b.gguf") is None, "typed for another model"


def test_the_load_and_the_tuner_read_the_box_only_as_typed():
    text = (Path(__file__).resolve().parents[1] / "eli/gui/eli_pro_audio_gui_v2_0.py").read_text(encoding="utf-8")
    i = text.index("    def load_model(self):")
    load = text[i:text.index("\n    def ", i + 10)]
    assert "n_gpu_layers = self.n_gpu_layers_input.value()" not in load
    assert "self._typed_gpu_layers(" in load
    i = text.index("    def _apply_hardware_recommendation_for_model")
    tune = text[i:text.index("\n    def ", i + 10)]
    assert "_user_pinned_layers = int(self.n_gpu_layers_input.value())" not in tune
    assert text.count("self.n_gpu_layers_input.setValue(") == 1, \
        "a count set without _set_gpu_layers_box reads as typed"


# ── the batch: likewise only a typed one is the user's ──────────────────────
# The tuner kept whatever batch the box held as "the user's choice", and nothing told a typed batch
# from the window's: the planner could not choose a larger one for a model whose experts stay in RAM,
# which llama.cpp copies to the cards once per batch of a prompt.

def test_a_batch_is_the_users_only_when_typed():
    w = _settings_window(["/m/a.gguf"])
    w._set_batch_box(256)                          # the saved batch, or the tuner's
    assert not getattr(w, "_batch_typed", False)
    w.batch_size_input.setValue(1024)              # the user
    assert w._batch_typed


def test_the_load_keeps_a_batch_only_as_set_when_it_was_typed(monkeypatch):
    from eli.cognition.gguf_inference import load_request
    monkeypatch.delenv("ELI_GGUF_N_BATCH", raising=False)
    assert load_request("/m/a.gguf", {"batch_size": 256}).batch_typed is False
    assert load_request("/m/a.gguf", {"batch_size": 256, "batch_size_source": "tuner"}).batch_typed is False
    assert load_request("/m/a.gguf", {"batch_size": 256, "batch_size_source": "user"}).batch_typed is True
    monkeypatch.setenv("ELI_GGUF_N_BATCH", "128")
    assert load_request("/m/a.gguf", {"batch_size": 256}).batch_typed is True, "the operator's variable"
