"""The model dropdown and the custom path must never disagree about what will load."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["ELI_OFFLINE"] = "1"

# Real widgets only: the full suite mocks PySide6, so this runs in the offscreen lane (--noconftest).
try:
    from PySide6.QtWidgets import QApplication
    if type(QApplication).__name__ == "MagicMock":
        raise RuntimeError("PySide6 mocked")
except Exception as _e:  # pragma: no cover
    pytest.skip(f"needs real PySide6 ({_e}); run with --noconftest", allow_module_level=True)

from eli.gui.panels.startup import StartupModelSelectionDialog as StartupModelDialog  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _dialog(models, path):
    return StartupModelDialog(models=models, current_provider="custom_gguf", current_model_path=path)


def test_a_saved_path_outside_the_scanned_list_is_shown_and_selected(app, tmp_path):
    other = tmp_path / "other.gguf"
    saved = tmp_path / "saved-model.gguf"
    other.write_bytes(b"x" * 10)
    saved.write_bytes(b"x" * 20)
    d = _dialog([{"source": "custom", "name": "other.gguf", "path": str(other), "size_gb": 0.1}], str(saved))
    assert d.gguf_combo.currentData() == str(saved)
    assert "saved-model.gguf" in d.gguf_combo.currentText()
    assert d.selected_model_path() == str(saved) == d.model_path_input.text()


def test_a_listed_path_selects_its_own_entry(app, tmp_path):
    a, b = tmp_path / "a.gguf", tmp_path / "b.gguf"
    for f in (a, b):
        f.write_bytes(b"x")
    d = _dialog([{"source": "custom", "name": n.name, "path": str(n), "size_gb": 0.1} for n in (a, b)], str(b))
    assert d.gguf_combo.currentData() == str(b) and d.gguf_combo.count() == 2


def test_choosing_another_entry_updates_the_path(app, tmp_path):
    a, b = tmp_path / "a.gguf", tmp_path / "b.gguf"
    for f in (a, b):
        f.write_bytes(b"x")
    d = _dialog([{"source": "custom", "name": n.name, "path": str(n), "size_gb": 0.1} for n in (a, b)], str(a))
    d.gguf_combo.setCurrentIndex(1)
    assert d.model_path_input.text() == str(b)


def test_dropdown_matches_the_path_even_when_is_file_check_fails(app, tmp_path):
    """Regression: the dropdown was observed showing a different (scanned,
    unrelated) model than the one that actually loaded — a live session's
    "Custom path" field correctly named the real model (and that model DID
    load) while the dropdown showed a completely different, smaller model
    that happened to also be on disk. Root cause: the fallback that lists an
    unscanned saved path was gated on Path(target).is_file(), which can
    transiently miss (observed at early AppImage startup) even for a path
    that resolves fine moments later — the dropdown then silently kept
    whatever the scan's first match was. The fallback must not depend on a
    live filesystem check succeeding at that exact instant."""
    scanned = tmp_path / "other-model.gguf"
    scanned.write_bytes(b"x" * 10)
    missing = tmp_path / "not-yet-visible.gguf"  # deliberately NOT created
    d = _dialog(
        [{"source": "custom", "name": "other-model.gguf", "path": str(scanned), "size_gb": 0.1}],
        str(missing),
    )
    assert d.gguf_combo.currentData() == str(missing), (
        "dropdown must name the same model as the path field, not silently "
        "fall back to the first scanned entry"
    )
    assert d.model_path_input.text() == str(missing)
    assert d.selected_model_path() == str(missing)


def test_a_browsed_model_is_what_the_list_shows(app, tmp_path, monkeypatch):
    """Browse set the path but left the list on the model before: "[custom] Qwen2.5-7B" over a Qwen3.6 path."""
    from PySide6.QtWidgets import QFileDialog
    listed, picked = tmp_path / "listed.gguf", tmp_path / "picked.gguf"
    listed.write_bytes(b"x" * 10)
    picked.write_bytes(b"x" * 20)
    d = _dialog([{"source": "custom", "name": "listed.gguf", "path": str(listed), "size_gb": 0.1}], str(listed))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(picked), "")))
    d._browse_gguf_file()
    assert d.gguf_combo.currentData() == str(picked) == d.model_path_input.text()


def test_typing_a_path_never_reads_the_machine_on_the_windows_thread(monkeypatch):
    """Every key typed in the path box read the whole machine on the window's thread (nvidia-smi,
    the programs holding VRAM: seconds each), and the window froze while a path was typed."""
    import threading
    import eli.core.hardware_profile as hp
    read_on = []

    def _detect(*a, **k):
        read_on.append(threading.current_thread() is threading.main_thread())
        raise RuntimeError("stand-in: the machine is not read here")
    monkeypatch.setattr(hp, "detect_hardware", _detect)
    monkeypatch.setattr(hp, "vram_holders", lambda *a, **k: read_on.append(True) or [])
    scheduled = []

    class _Value:
        def __init__(self, v):
            self._v = v

        def value(self):
            return self._v

        def currentData(self):
            return self._v

    class _Label:
        def setText(self, text):
            pass

    class _Window:
        _refresh_hw_summary = StartupModelDialog._refresh_hw_summary
        ram_budget_spin = _Value(80)
        fit_priority_combo = _Value("balanced")
        hw_summary_label = _Label()

        def _schedule_plan_preview(self):
            scheduled.append(1)
    _Window()._refresh_hw_summary()
    assert scheduled and not any(read_on), "the machine was read on the window's thread"


def test_the_windows_workers_outlive_it_until_they_finish():
    """A plan or machine reader made with the window as its parent was destroyed with the window if it
    closed while the reader ran, and a running thread destroyed ends the process."""
    import inspect
    from eli.gui.panels import startup
    src = inspect.getsource(startup.StartupModelSelectionDialog)
    assert "_PlanPreviewThread(self._plan_generation, model_path, overrides, self)" not in src
    assert "_run_worker(" in src and hasattr(startup, "_WORKERS")


def test_the_options_scroll_and_ok_and_cancel_stay_on_a_short_screen(app, tmp_path):
    """On a smaller monitor the last options and the buttons were below the bottom of the screen."""
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QAbstractSpinBox, QDialogButtonBox
    model = tmp_path / "a.gguf"
    model.write_bytes(b"x")
    d = _dialog([{"source": "custom", "name": "a.gguf", "path": str(model), "size_gb": 0.1}], str(model))
    room = (d.screen() or app.primaryScreen()).availableGeometry()
    assert d.height() <= room.height() and d.width() <= room.width()
    buttons = d.findChild(QDialogButtonBox)
    assert not d._options.isAncestorOf(buttons), "OK and Cancel are outside what scrolls"
    assert d._options.isAncestorOf(d.load_now_checkbox), "the last option scrolls into view"
    # the wheel over a box that was not clicked into scrolls the options and leaves the box's value
    box = next(b for b in d._options.widget().findChildren(QAbstractSpinBox) if b.isEnabled())
    before = box.value()
    wheel = QWheelEvent(QPointF(1, 1), QPointF(1, 1), QPoint(0, 0), QPoint(0, 120), Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    app.sendEvent(box, wheel)
    assert box.value() == before

